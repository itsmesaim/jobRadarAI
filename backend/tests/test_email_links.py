"""Admin mail opens the admin site; everything else opens the public site."""

from services import email


def _admin_mail(monkeypatch, **overrides):
    sent = []
    monkeypatch.setattr(email, "smtp_configured", lambda: True)
    monkeypatch.setattr(email, "_send_email", sent.append)
    monkeypatch.setattr(email.settings, "frontend_url", "https://candour.example")
    monkeypatch.setattr(email.settings, "admin_secret_path", "s3cret")
    for key, value in overrides.items():
        monkeypatch.setattr(email.settings, key, value)
    email.send_model_request_admin_email(
        to_email="a@example.com",
        user_email="u@example.com",
        requested_model="m",
        note="",
        purpose="rating",
    )
    return sent[0].get_body(("plain",)).get_content()


def test_admin_mail_links_to_the_admin_site(monkeypatch):
    body = _admin_mail(monkeypatch, admin_url="https://admin.candour.example/")
    assert "https://admin.candour.example\n" in body and "s3cret" not in body


def test_without_an_admin_site_the_old_link_is_kept(monkeypatch):
    body = _admin_mail(monkeypatch, admin_url="")
    assert "https://candour.example/s3cret" in body
