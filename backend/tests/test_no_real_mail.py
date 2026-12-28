"""A test run must never reach a mail server, even with real settings in backend/.env."""

import smtplib
from email.message import EmailMessage

from services import email


def test_sending_in_a_test_opens_no_connection():
    with smtplib.SMTP(
        "smtp.invalid", 587
    ) as server:  # a real one would fail to connect
        server.send_message(EmailMessage())
    msg = EmailMessage()
    msg["To"] = "nobody@example.com"
    email._send_email(msg)
