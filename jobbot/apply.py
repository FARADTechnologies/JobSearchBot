from __future__ import annotations

import json
from pathlib import Path

from . import applications as app
from .compose import compose_email
from .config import Config
from .mailer import GmailSender, MailError
from .models import Job
from .store import GitHubJsonStore, JsonStore, LocalJsonStore, mutate


class Workspace:
    """Where application state and the user's own profile live.

    Both hold personal data - who has been written to, what was said, the CV
    itself - so neither may ever be committed to the public code repository. In
    production they live in a private repo; locally they fall back to a
    gitignored directory so the flow can be exercised without secrets.
    """

    def __init__(self, config: Config) -> None:
        self.config = config
        self.remote = config.data_repo_enabled

        if self.remote:
            self.applications: JsonStore = GitHubJsonStore(
                repo=config.data_repo,
                path=config.applications_path,
                token=config.data_repo_token,
                branch=config.data_repo_branch,
                default=[],
            )
            self._profile_store: JsonStore = GitHubJsonStore(
                repo=config.data_repo,
                path=config.profile_path,
                token=config.data_repo_token,
                branch=config.data_repo_branch,
                default={},
            )
        else:
            base = Path(config.local_data_dir)
            self.applications = LocalJsonStore(base / "applications.json", default=[])
            self._profile_store = LocalJsonStore(base / "profile.json", default={})

    def profile(self) -> dict:
        data, _ = self._profile_store.read()
        return data if isinstance(data, dict) else {}

    def attachment(self, profile: dict) -> tuple[str, bytes] | None:
        """Fetch the CV named by the profile, if there is one."""
        name = (profile.get("cv_file") or "").strip()
        if not name:
            return None

        if self.remote:
            payload = self._profile_store.read_binary(name)  # type: ignore[attr-defined]
        else:
            path = Path(self.config.local_data_dir) / name
            payload = path.read_bytes() if path.exists() else None

        if not payload:
            return None
        return (Path(name).name, payload)


def queue_matches(
    workspace: Workspace,
    jobs: list[Job],
    scores: dict[str, int] | None = None,
    reasons: dict[str, str] | None = None,
    source: str = "jobsearch.az",
    log=print,
) -> list[dict]:
    """Put freshly matched jobs into the queue, in the lane their channel implies."""
    scores = scores or {}
    reasons = reasons or {}

    candidates = [
        app.record_from_job(
            job,
            source=source,
            match_score=scores.get(job.id, 0),
            match_reason=reasons.get(job.id, ""),
        )
        for job in jobs
    ]
    if not candidates:
        return []

    added = mutate(workspace.applications, lambda records: app.add_new(records, candidates))

    by_lane: dict[str, int] = {}
    for record in added:
        by_lane[record["channel"]] = by_lane.get(record["channel"], 0) + 1
    if added:
        lanes = ", ".join(f"{count} {lane}" for lane, count in sorted(by_lane.items()))
        log(f"Applications queued: {len(added)} new ({lanes}).")
    return added


def draft_pending(workspace: Workspace, log=print) -> int:
    """Write a letter for every email-channel entry that has none yet."""
    profile = workspace.profile()
    if not profile.get("full_name"):
        log("Applications: no profile in the data store, cannot draft letters.")
        return 0

    auto_send = workspace.config.apply_auto_send
    written = 0

    def change(records: list[dict]) -> int:
        nonlocal written
        written = 0
        for record in records:
            if record.get("status") != app.DRAFTED or record.get("body"):
                continue
            subject, body = compose_email(record, profile)
            record["subject"] = subject
            record["body"] = body
            record["attachment"] = (profile.get("cv_file") or "").strip()
            record["updated_at"] = app.now_iso()
            # Approval is the default. Auto-send is opt-in and exists only
            # because the user asked for unattended applying; everything else
            # waits for a click in the web UI.
            if auto_send:
                record["status"] = app.QUEUED
            written += 1
        return written

    count = mutate(workspace.applications, change)
    if count:
        state = "queued for sending" if auto_send else "waiting for approval"
        log(f"Applications: drafted {count} letter(s), {state}.")
    return count


def send_queued(workspace: Workspace, log=print, dry_run: bool = False) -> dict[str, int]:
    """Send approved letters. Returns {sent, failed}."""
    config = workspace.config
    result = {"sent": 0, "failed": 0}

    records, version = workspace.applications.read()
    if not isinstance(records, list):
        return result

    batch = app.sendable(records)[: config.apply_max_per_run]
    if not batch:
        return result

    if dry_run:
        log(f"Applications: would send {len(batch)} letter(s).")
        for record in batch:
            log(f"  -> {record['recipient']} | {record['subject']}")
        return result

    if not config.gmail_enabled:
        log("Applications: GMAIL_ADDRESS / GMAIL_APP_PASSWORD not set, nothing sent.")
        return result

    profile = workspace.profile()
    attachment = workspace.attachment(profile)
    if (profile.get("cv_file") or "").strip() and not attachment:
        log("Applications: CV named in the profile is missing, sending without it.")

    # Claim first, in the shared store: the web UI may be sending at the same
    # moment, and an employer must never get the same letter twice.
    ids = {record["id"] for record in batch}
    batch = mutate(
        workspace.applications, lambda current: app.claim(current, ids, app.SENDABLE_STATUSES)
    )

    outcomes: dict[str, dict] = {}
    try:
        with GmailSender(
            config.gmail_address,
            config.gmail_app_password,
            config.gmail_display_name or profile.get("full_name", ""),
        ) as sender:
            for record in batch:
                try:
                    message_id = sender.send(
                        recipient=record["recipient"],
                        subject=record["subject"],
                        body=record["body"],
                        attachment=attachment,
                    )
                except MailError as exc:
                    outcomes[record["id"]] = {"ok": False, "error": str(exc)}
                    result["failed"] += 1
                    log(f"  FAILED {record['recipient']}: {exc}")
                else:
                    outcomes[record["id"]] = {"ok": True, "message_id": message_id}
                    result["sent"] += 1
                    log(f"  sent -> {record['recipient']} | {record['title']}")
    except MailError as exc:
        log(f"Applications: Gmail unavailable ({exc}).")
        for record in batch:
            if record["id"] not in outcomes:
                outcomes[record["id"]] = {"ok": False, "error": str(exc)}
                result["failed"] += 1

    def change(records: list[dict]) -> None:
        for record in records:
            outcome = outcomes.get(record.get("id", ""))
            if not outcome:
                continue
            if outcome["ok"]:
                app.set_status(
                    record,
                    app.SENT,
                    sent_at=app.now_iso(),
                    error="",
                    message_id=outcome.get("message_id", ""),
                )
            else:
                app.set_status(record, app.FAILED, error=outcome["error"])

    mutate(workspace.applications, change)
    log(f"Applications: {result['sent']} sent, {result['failed']} failed.")
    return result


def run_apply_cycle(
    config: Config,
    jobs: list[Job],
    scores: dict[str, int] | None = None,
    reasons: dict[str, str] | None = None,
    log=print,
    dry_run: bool = False,
) -> None:
    """Queue, draft and (if approved) send, in one pass."""
    workspace = Workspace(config)
    if not workspace.remote and not dry_run:
        log(
            "Applications: DATA_REPO / DATA_REPO_TOKEN not set; using the local "
            "store only. Nothing is shared with the web UI."
        )

    queue_matches(workspace, jobs, scores=scores, reasons=reasons, log=log)
    draft_pending(workspace, log=log)
    send_queued(workspace, log=log, dry_run=dry_run)

    records, _ = workspace.applications.read()
    if isinstance(records, list):
        counts = app.summary(records)
        log("Applications state: " + json.dumps(counts, sort_keys=True))
