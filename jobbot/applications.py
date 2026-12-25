from __future__ import annotations

from datetime import datetime, timezone

from .models import Job

# ---------------------------------------------------------------------------
# Status lifecycle
#
#   drafted  -> a letter is written and waiting for the user to approve it
#   queued   -> approved; the next sender run will post it
#   sending  -> claimed by a sender. Left here only if it died mid-send, when
#               nobody knows whether the mail went out: a person has to check
#   sent     -> the mail left Gmail
#   failed   -> sending raised; kept for retry, with the error attached
#   manual   -> the employer wants a portal form or a phone call, so only a
#               person can finish this one
#   done     -> the user confirmed they handled a `manual` one themselves
#   skipped  -> the user decided not to apply
# ---------------------------------------------------------------------------

DRAFTED = "drafted"
QUEUED = "queued"
SENDING = "sending"
SENT = "sent"
FAILED = "failed"
MANUAL = "manual"
DONE = "done"
SKIPPED = "skipped"

OPEN_STATUSES = {DRAFTED, QUEUED, FAILED, MANUAL}
SENDABLE_STATUSES = {QUEUED, FAILED}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def application_id(source: str, job_id: str) -> str:
    return f"{source}:{job_id}"


def record_from_job(
    job: Job,
    source: str = "jobsearch.az",
    match_score: int = 0,
    match_reason: str = "",
) -> dict:
    """Build a queue entry for a job the matcher decided is worth applying to.

    The channel decides the lane: an address means the whole application is one
    mail and the bot can handle it; anything else needs the user, so it lands in
    the manual queue instead of being silently dropped.
    """
    channel = job.apply_channel
    status = DRAFTED if channel == "email" else MANUAL

    reason = ""
    if channel == "portal":
        reason = "Employer uses an external application form"
    elif channel == "phone":
        reason = "Employer only published a phone number"
    elif channel == "unknown":
        reason = "No application channel published on the listing"

    return {
        "id": application_id(source, job.id),
        "job_id": job.id,
        "source": source,
        "title": job.title,
        "company": job.company,
        "url": job.url,
        "deadline": job.deadline,
        "salary": job.salary,
        "channel": channel,
        "recipient": job.apply_email,
        "apply_link": job.apply_link,
        "apply_phone": job.apply_phone,
        "request_type": job.request_type,
        "status": status,
        "manual_reason": reason,
        "subject": "",
        "body": "",
        "attachment": "",
        "match_score": match_score,
        "match_reason": match_reason,
        "attempts": 0,
        "error": "",
        "note": "",
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "sent_at": "",
        # Kept so a draft can be rewritten later without re-fetching the page.
        "job_description": job.description[:6000],
    }


def index_by_id(records: list[dict]) -> dict[str, dict]:
    return {record["id"]: record for record in records if record.get("id")}


def add_new(records: list[dict], candidates: list[dict]) -> list[dict]:
    """Append candidates that are not in the queue yet. Returns the added ones.

    Mutates `records` in place so it can be used inside store.mutate.
    """
    known = index_by_id(records)
    added = []
    for candidate in candidates:
        if candidate["id"] in known:
            continue
        records.append(candidate)
        known[candidate["id"]] = candidate
        added.append(candidate)
    return added


def set_status(record: dict, status: str, **fields) -> dict:
    record["status"] = status
    record["updated_at"] = now_iso()
    for key, value in fields.items():
        record[key] = value
    return record


def pending_drafts(records: list[dict]) -> list[dict]:
    return [r for r in records if r.get("status") == DRAFTED and not r.get("body")]


def sendable(records: list[dict], max_attempts: int = 3) -> list[dict]:
    """Entries the sender should attempt this run."""
    out = []
    for record in records:
        if record.get("status") not in SENDABLE_STATUSES:
            continue
        if not record.get("recipient") or not record.get("body"):
            continue
        if int(record.get("attempts") or 0) >= max_attempts:
            continue
        out.append(record)
    return out


def claim(records: list[dict], ids: set[str], allowed: set[str]) -> list[dict]:
    """Mark entries as being sent. Returns only the ones this caller got."""
    claimed = []
    for record in records:
        if record.get("id") in ids and record.get("status") in allowed:
            set_status(record, SENDING, attempts=int(record.get("attempts") or 0) + 1)
            claimed.append(dict(record))
    return claimed


def summary(records: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        status = record.get("status") or "unknown"
        counts[status] = counts.get(status, 0) + 1
    return counts
