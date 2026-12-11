"""Every outgoing mail builds a valid message: one To header, the right From and Reply-To.

The other tests replace the send functions with fakes, so a bug in building the message never
showed. These call the real builders and only swap the SMTP step.
"""

import pytest

from config import settings
from services import email as mail

TO = "someone@example.com"


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(mail, "smtp_configured", lambda: True)
    monkeypatch.setattr(mail, "_send_email", out.append)
    monkeypatch.setattr(settings, "smtp_from_email", "noreply@example.com")
    monkeypatch.setattr(settings, "contact_email", "contact@example.com")
    monkeypatch.setattr(settings, "smtp_reply_to", "")
    return out


CALLS = {
    "source_alert": lambda: mail.send_source_alert_admin_email(
        to_email=TO, source="Jooble", kind="quota"
    ),
    "billing_alert": lambda: mail.send_billing_alert_admin_email(
        to_email=TO, provider="openai", remaining_usd=1.5, status="low"
    ),
    "admin_message": lambda: mail.send_admin_message_email(
        to_email=TO, subject="Hello", body="Body text"
    ),
    "password_reset": lambda: mail.send_password_reset_email(
        to_email=TO, reset_url="https://example.com/reset?t=abc"
    ),
}


@pytest.mark.parametrize("name", CALLS)
def test_message_has_exactly_one_to_header(sent, name):
    CALLS[name]()
    assert len(sent) == 1
    msg = sent[0]
    assert msg.get_all("To") == [TO]
    assert "noreply@example.com" in msg["From"]
    assert msg["Subject"]


def test_reply_to_falls_back_to_the_contact_address(sent):
    CALLS["admin_message"]()
    assert sent[0]["Reply-To"] == "contact@example.com"


def test_explicit_reply_to_wins(sent, monkeypatch):
    monkeypatch.setattr(settings, "smtp_reply_to", "help@example.com")
    CALLS["admin_message"]()
    assert sent[0]["Reply-To"] == "help@example.com"
