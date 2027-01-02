"""
BookReview API — app/core/mailer.py
────────────────────────────────────
Sends plain emails over SMTP (settings in config.py: SMTP_*). Used for exam links.
"""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, parseaddr

from app.config import SMTP_FROM, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT, SMTP_TIMEOUT_SECONDS, SMTP_USER


def is_configured() -> bool:
    return bool(SMTP_HOST and (SMTP_FROM or SMTP_USER))


def _sender() -> str:
    name, addr = parseaddr(SMTP_FROM or SMTP_USER)
    return formataddr((name, addr)) if name else addr


def connect() -> smtplib.SMTP:
    """An open, signed-in SMTP connection (reuse it for a batch, then .quit())."""
    if not is_configured():
        raise RuntimeError("Email isn't set up: set SMTP_HOST, SMTP_USER, SMTP_PASSWORD (and SMTP_FROM) on the server.")
    ctx = ssl.create_default_context()
    if SMTP_PORT == 465:
        server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS, context=ctx)
    else:
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS)
        server.starttls(context=ctx)
    if SMTP_USER:
        server.login(SMTP_USER, SMTP_PASSWORD)
    return server


def send(server: smtplib.SMTP, to: str, subject: str, text: str, html: str | None = None) -> None:
    msg = EmailMessage()
    msg["From"] = _sender()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    server.send_message(msg)
