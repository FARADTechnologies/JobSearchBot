"""Web UI for the application queue.

Runs on Streamlit Community Cloud (free) and talks to the same private data
repository the bot writes to, so approving a letter here and sending it from the
hourly workflow are two views of one queue.

What it is for: the bot can finish an application that is just a mail, but it
cannot fill in someone else's web form or make a phone call. Those land in the
manual lane, and this is where they become visible instead of scrolling away in
Telegram.
"""

from __future__ import annotations

import hmac
import os
import sys
import time
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobbot import applications as app  # noqa: E402
from jobbot.apply import Workspace  # noqa: E402
from jobbot.compose import compose_email  # noqa: E402
from jobbot.config import load_config  # noqa: E402
from jobbot.mailer import GmailSender, MailError  # noqa: E402
from jobbot.store import mutate  # noqa: E402

st.set_page_config(page_title="JobSearchBot", page_icon="📨", layout="wide")

SETTING_KEYS = (
    "APP_PASSWORD",
    "DATA_REPO",
    "DATA_REPO_TOKEN",
    "DATA_REPO_BRANCH",
    "APPLICATIONS_PATH",
    "PROFILE_PATH",
    "GMAIL_ADDRESS",
    "GMAIL_APP_PASSWORD",
    "GMAIL_DISPLAY_NAME",
    "APPLY_MAX_PER_RUN",
)

STATUS_LABELS = {
    app.DRAFTED: "Awaiting approval",
    app.QUEUED: "Queued to send",
    app.SENDING: "Sending",
    app.SENT: "Sent",
    app.FAILED: "Failed",
    app.MANUAL: "Needs you",
    app.DONE: "Done",
    app.SKIPPED: "Skipped",
}


def settings() -> None:
    """Streamlit keeps secrets out of the repo; feed them to the shared config.

    Reading st.secrets raises when no secrets file exists at all, which is the
    normal case for a local run against the fallback store, so the absence of
    secrets must not take the page down.
    """
    try:
        secrets = dict(st.secrets)
    except Exception:  # noqa: BLE001 - no secrets configured is not an error here.
        return
    for key in SETTING_KEYS:
        value = secrets.get(key)
        if value:
            os.environ[key] = str(value)


def require_login() -> None:
    """Stop the page unless the visitor knows APP_PASSWORD.

    The hosted app has a public address and can read the CV and send mail as the
    user, so without a password it stays closed rather than open.
    """
    settings()
    expected = os.getenv("APP_PASSWORD", "")
    if not expected:
        if not os.getenv("DATA_REPO_TOKEN") and not os.getenv("GMAIL_APP_PASSWORD"):
            return  # Local layout run: nothing private is reachable.
        st.error("APP_PASSWORD is not set. Add it under Settings > Secrets to open this app.")
        st.stop()
    if len(expected) < 12:
        st.error("APP_PASSWORD is too short. Use at least 12 characters.")
        st.stop()
    if st.session_state.get("signed_in"):
        return

    st.title("JobSearchBot")
    with st.form("login"):
        attempt = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Open")
    if submitted:
        if hmac.compare_digest(attempt.encode(), expected.encode()):
            st.session_state["signed_in"] = True
            st.rerun()
        time.sleep(2)
        st.error("Wrong password.")
    st.stop()


@st.cache_resource
def get_workspace():
    settings()
    config = load_config()
    return Workspace(config), config


def load_records(workspace) -> list[dict]:
    records, _ = workspace.applications.read()
    return records if isinstance(records, list) else []


def by_status(records: list[dict], *statuses: str) -> list[dict]:
    wanted = set(statuses)
    picked = [r for r in records if r.get("status") in wanted]
    picked.sort(key=lambda r: (r.get("deadline") or "", r.get("updated_at") or ""), reverse=True)
    return picked


def update_record(workspace, record_id: str, **fields) -> None:
    def change(records: list[dict]) -> None:
        for record in records:
            if record.get("id") == record_id:
                record.update(fields)
                record["updated_at"] = app.now_iso()

    mutate(workspace.applications, change)
    st.cache_data.clear()


def send_one(workspace, config, record: dict) -> tuple[bool, str]:
    profile = workspace.profile()
    attachment = workspace.attachment(profile)
    claimed = mutate(
        workspace.applications,
        lambda current: app.claim(current, {record["id"]}, {app.DRAFTED, app.QUEUED}),
    )
    if not claimed:
        return False, "This letter is already being sent or was handled elsewhere."
    record = claimed[0]
    try:
        with GmailSender(
            config.gmail_address,
            config.gmail_app_password,
            config.gmail_display_name or profile.get("full_name", ""),
        ) as sender:
            message_id = sender.send(
                recipient=record["recipient"],
                subject=record["subject"],
                body=record["body"],
                attachment=attachment,
            )
    except MailError as exc:
        update_record(
            workspace,
            record["id"],
            status=app.FAILED,
            error=str(exc),
        )
        return False, str(exc)

    update_record(
        workspace,
        record["id"],
        status=app.SENT,
        sent_at=app.now_iso(),
        error="",
        message_id=message_id,
    )
    return True, message_id


def job_header(record: dict) -> str:
    bits = [record.get("title") or "Untitled"]
    if record.get("company"):
        bits.append(record["company"])
    if record.get("deadline"):
        bits.append(f"closes {record['deadline']}")
    return "  -  ".join(bits)


def meta_row(record: dict) -> None:
    columns = st.columns(4)
    columns[0].markdown(f"**Company**\n\n{record.get('company') or '-'}")
    columns[1].markdown(f"**Deadline**\n\n{record.get('deadline') or 'not stated'}")
    salary = record.get("salary")
    columns[2].markdown(f"**Salary**\n\n{salary + ' AZN' if salary else 'not stated'}")
    columns[3].markdown(f"**Match**\n\n{record.get('match_score') or '-'}%")
    if record.get("url"):
        st.markdown(f"[Open the listing]({record['url']})")


# ---------------------------------------------------------------------------

require_login()

try:
    workspace, config = get_workspace()
except Exception as exc:  # noqa: BLE001
    st.error(f"Could not reach the data store: {exc}")
    st.stop()

if not workspace.remote:
    st.warning(
        "DATA_REPO / DATA_REPO_TOKEN are not set, so this is reading a local file "
        "rather than the shared queue. Add them under Settings > Secrets."
    )

st.title("JobSearchBot")
st.caption("Applications the bot has prepared, and the ones only you can finish.")

records = load_records(workspace)
counts = app.summary(records)

top = st.columns(5)
top[0].metric("Needs you", counts.get(app.MANUAL, 0))
top[1].metric("Awaiting approval", counts.get(app.DRAFTED, 0))
top[2].metric("Queued", counts.get(app.QUEUED, 0))
top[3].metric("Sent", counts.get(app.SENT, 0))
top[4].metric("Problems", counts.get(app.FAILED, 0) + counts.get(app.SENDING, 0))

if st.button("Refresh"):
    st.cache_data.clear()
    st.rerun()

tabs = st.tabs(["Needs you", "Awaiting approval", "Sent", "Problems", "Everything"])

# --- Needs you: portal forms and phone numbers the bot cannot handle ---------
with tabs[0]:
    manual = by_status(records, app.MANUAL)
    if not manual:
        st.success("Nothing is waiting on you.")
    for record in manual:
        with st.expander(job_header(record), expanded=False):
            meta_row(record)
            st.info(record.get("manual_reason") or "Needs a person.")
            if record.get("apply_link"):
                st.markdown(f"**Application form:** {record['apply_link']}")
            if record.get("apply_phone"):
                st.markdown(f"**Phone:** {record['apply_phone']}")

            actions = st.columns(2)
            if actions[0].button("I applied", key=f"done-{record['id']}"):
                update_record(workspace, record["id"], status=app.DONE)
                st.rerun()
            if actions[1].button("Not interested", key=f"skip-{record['id']}"):
                update_record(workspace, record["id"], status=app.SKIPPED)
                st.rerun()

# --- Awaiting approval: letters ready to go ---------------------------------
with tabs[1]:
    drafts = by_status(records, app.DRAFTED, app.QUEUED)
    if not drafts:
        st.success("No letters are waiting.")
    if drafts and not config.gmail_enabled:
        st.warning("GMAIL_ADDRESS / GMAIL_APP_PASSWORD are not set, so nothing can be sent yet.")

    for record in drafts:
        with st.expander(job_header(record), expanded=False):
            meta_row(record)
            st.markdown(f"**To:** `{record.get('recipient') or '-'}`")

            subject = st.text_input(
                "Subject", value=record.get("subject", ""), key=f"subj-{record['id']}"
            )
            body = st.text_area(
                "Letter", value=record.get("body", ""), height=320, key=f"body-{record['id']}"
            )
            if record.get("attachment"):
                st.caption(f"Attachment: {record['attachment']}")

            actions = st.columns(4)
            if actions[0].button("Send now", key=f"send-{record['id']}", type="primary"):
                if subject != record.get("subject") or body != record.get("body"):
                    update_record(workspace, record["id"], subject=subject, body=body)
                    record = {**record, "subject": subject, "body": body}
                ok, detail = send_one(workspace, config, record)
                if ok:
                    st.success(f"Sent to {record['recipient']}")
                else:
                    st.error(detail)
                st.rerun()

            if actions[1].button("Save changes", key=f"save-{record['id']}"):
                update_record(workspace, record["id"], subject=subject, body=body)
                st.success("Saved.")
                st.rerun()

            if actions[2].button("Rewrite", key=f"redo-{record['id']}"):
                new_subject, new_body = compose_email(record, workspace.profile())
                update_record(workspace, record["id"], subject=new_subject, body=new_body)
                st.rerun()

            if actions[3].button("Not interested", key=f"dskip-{record['id']}"):
                update_record(workspace, record["id"], status=app.SKIPPED)
                st.rerun()

# --- Sent --------------------------------------------------------------------
with tabs[2]:
    sent = by_status(records, app.SENT, app.DONE)
    if not sent:
        st.info("Nothing has been sent yet.")
    else:
        st.dataframe(
            [
                {
                    "Role": r.get("title"),
                    "Company": r.get("company"),
                    "How": "mail" if r.get("status") == app.SENT else "by hand",
                    "To": r.get("recipient") or r.get("apply_link") or "",
                    "When": (r.get("sent_at") or r.get("updated_at") or "")[:16].replace("T", " "),
                }
                for r in sorted(
                    sent, key=lambda r: r.get("sent_at") or r.get("updated_at") or "", reverse=True
                )
            ],
            use_container_width=True,
            hide_index=True,
        )

# --- Problems ----------------------------------------------------------------
with tabs[3]:
    failed = by_status(records, app.FAILED, app.SENDING)
    if not failed:
        st.success("No failures.")
    for record in failed:
        with st.expander(job_header(record), expanded=True):
            if record.get("status") == app.SENDING:
                st.warning(
                    "Sending started but never finished. Check the Sent folder in Gmail "
                    "before trying again, so the employer does not get it twice."
                )
            else:
                st.error(record.get("error") or "Unknown error")
            st.caption(f"Attempts: {record.get('attempts', 0)}  -  To: {record.get('recipient')}")
            actions = st.columns(2)
            if actions[0].button("Try again", key=f"retry-{record['id']}"):
                update_record(workspace, record["id"], status=app.QUEUED, attempts=0, error="")
                st.rerun()
            if actions[1].button("Give up", key=f"drop-{record['id']}"):
                update_record(workspace, record["id"], status=app.SKIPPED)
                st.rerun()

# --- Everything ---------------------------------------------------------------
with tabs[4]:
    if not records:
        st.info("The queue is empty. It fills up as the bot finds matches.")
    else:
        st.dataframe(
            [
                {
                    "Status": STATUS_LABELS.get(r.get("status"), r.get("status")),
                    "Role": r.get("title"),
                    "Company": r.get("company"),
                    "Channel": r.get("channel"),
                    "Deadline": r.get("deadline"),
                    "Updated": (r.get("updated_at") or "")[:16].replace("T", " "),
                }
                for r in sorted(records, key=lambda r: r.get("updated_at") or "", reverse=True)
            ],
            use_container_width=True,
            hide_index=True,
        )
