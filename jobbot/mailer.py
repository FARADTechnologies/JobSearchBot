from __future__ import annotations

import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

# Gmail refuses a normal account password over SMTP; an App Password (generated
# by the account owner at myaccount.google.com/apppasswords, 2FA required) is the
# supported way for a program to send as that address. It is scoped to mail
# only, can be revoked on its own, and never unlocks the Google account itself.
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465

ADDRESS_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


class MailError(RuntimeError):
    pass


def valid_address(address: str) -> bool:
    return bool(ADDRESS_RE.match((address or "").strip()))


def build_message(
    sender: str,
    sender_name: str,
    recipient: str,
    subject: str,
    body: str,
    attachment: tuple[str, bytes] | None = None,
    reply_to: str = "",
    cc: str = "",
) -> EmailMessage:
    if not valid_address(sender):
        raise MailError(f"Sender address is not valid: {sender!r}")
    if not valid_address(recipient):
        raise MailError(f"Recipient address is not valid: {recipient!r}")
    if not subject.strip():
        raise MailError("Refusing to send a mail with no subject")
    if not body.strip():
        raise MailError("Refusing to send a mail with an empty body")

    message = EmailMessage()
    message["From"] = formataddr((sender_name or "", sender))
    message["To"] = recipient
    if cc:
        message["Cc"] = cc
    if reply_to:
        message["Reply-To"] = reply_to
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
    message.set_content(body)

    if attachment:
        filename, payload = attachment
        if payload:
            subtype = "pdf" if filename.lower().endswith(".pdf") else "octet-stream"
            message.add_attachment(
                payload, maintype="application", subtype=subtype, filename=filename
            )

    return message


class GmailSender:
    """Sends through Gmail with an App Password.

    One connection is reused for a batch of letters: Gmail counts connections as
    well as messages, and reconnecting per mail looks like abuse.
    """

    def __init__(self, address: str, app_password: str, display_name: str = "") -> None:
        if not valid_address(address):
            raise MailError("GMAIL_ADDRESS is missing or not a valid address")
        if not app_password:
            raise MailError("GMAIL_APP_PASSWORD is missing")
        self.address = address.strip()
        # Google prints app passwords in groups of four; the spaces are display
        # only and SMTP rejects them.
        self.app_password = app_password.replace(" ", "").strip()
        self.display_name = display_name
        self._smtp: smtplib.SMTP_SSL | None = None

    def __enter__(self) -> GmailSender:
        context = ssl.create_default_context()
        try:
            self._smtp = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context, timeout=45)
            self._smtp.login(self.address, self.app_password)
        except smtplib.SMTPAuthenticationError as exc:
            raise MailError(
                "Gmail rejected the credentials. Check that GMAIL_APP_PASSWORD is an "
                "App Password (not the account password) and that 2-Step Verification "
                f"is on for {self.address}."
            ) from exc
        except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
            raise MailError(f"Could not connect to Gmail: {exc}") from exc
        return self

    def __exit__(self, *exc_info) -> None:
        if self._smtp is not None:
            try:
                self._smtp.quit()
            except smtplib.SMTPException:
                pass
            self._smtp = None

    def send(
        self,
        recipient: str,
        subject: str,
        body: str,
        attachment: tuple[str, bytes] | None = None,
        cc: str = "",
    ) -> str:
        """Send one letter and return its Message-ID."""
        if self._smtp is None:
            raise MailError("GmailSender used outside its context manager")

        message = build_message(
            sender=self.address,
            sender_name=self.display_name,
            recipient=recipient,
            subject=subject,
            body=body,
            attachment=attachment,
            cc=cc,
        )
        try:
            self._smtp.send_message(message)
        except smtplib.SMTPRecipientsRefused as exc:
            raise MailError(f"Recipient refused: {recipient}") from exc
        except smtplib.SMTPException as exc:
            raise MailError(f"Gmail refused the message: {exc}") from exc
        return message["Message-ID"]
