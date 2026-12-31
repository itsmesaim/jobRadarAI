"""Optional SMTP helpers for transactional email."""

from __future__ import annotations

import html
import smtplib
from email.message import EmailMessage
from email.utils import formataddr

from config import settings
from services.digest_email import Digest, DigestJob, render_html, render_text
from services.digest_email import subject as digest_subject


def smtp_configured() -> bool:
    return bool(
        settings.smtp_host
        and settings.smtp_from_email
        and (settings.smtp_user or settings.smtp_password)
    )


def smtp_missing_reason() -> str | None:
    """Human-readable reason SMTP is not ready (None if configured)."""
    if not settings.smtp_host:
        return "SMTP_HOST is empty"
    if not settings.smtp_from_email:
        return "SMTP_FROM_EMAIL is empty"
    if not (settings.smtp_user or settings.smtp_password):
        return "SMTP_USER and SMTP_PASSWORD are empty"
    return None


def _escape(text: str) -> str:
    return html.escape((text or "").strip())


def _apply_mail_headers(msg: EmailMessage, *, to_email: str) -> None:
    from_addr = (settings.smtp_from_email or "").strip()
    from_name = (settings.smtp_from_name or settings.app_name).strip()
    msg["From"] = formataddr((from_name, from_addr))
    msg["To"] = to_email
    reply_to = (settings.smtp_reply_to or settings.contact_email or "").strip()
    if reply_to:
        msg["Reply-To"] = reply_to


def gmail_from_mismatch() -> str | None:
    host = (settings.smtp_host or "").lower()
    user = (settings.smtp_user or "").strip().lower()
    from_addr = (settings.smtp_from_email or "").strip().lower()
    if "gmail" not in host or not user or not from_addr:
        return None
    if user != from_addr:
        return (
            f"SMTP_USER ({settings.smtp_user}) ≠ SMTP_FROM_EMAIL "
            f"({settings.smtp_from_email}). Gmail will usually show the Gmail "
            "address unless you add the custom address under Gmail → Settings → "
            "Accounts → Send mail as (with domain DNS verification)."
        )
    return None


def _email_shell(*, preheader: str, body_html: str) -> str:
    brand = _escape(settings.smtp_from_name or settings.app_name)
    year = "2026"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{brand}</title>
</head>
<body style="margin:0;padding:0;background:#eef2f7;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#18181b;line-height:1.5;">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;">{_escape(preheader)}</div>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eef2f7;padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border:1px solid #d2dae6;border-radius:14px;overflow:hidden;">
          <tr>
            <td style="padding:22px 24px 8px;border-bottom:1px solid #e8ecf3;">
              <div style="font-size:18px;font-weight:700;letter-spacing:-0.02em;color:#18181b;">{brand}</div>
              <div style="font-size:12px;color:#71717a;margin-top:2px;">AI job matching &amp; apply packs</div>
            </td>
          </tr>
          <tr>
            <td style="padding:24px;">{body_html}</td>
          </tr>
          <tr>
            <td style="padding:16px 24px 22px;border-top:1px solid #e8ecf3;font-size:12px;color:#71717a;">
              © {year} {brand}. You're receiving this because you have a {settings.app_name} account.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _button(href: str, label: str, *, secondary: bool = False) -> str:
    if secondary:
        bg, border, color = "#f3f5f9", "#d2dae6", "#3f3f46"
    else:
        bg, border, color = "#2563eb", "#2563eb", "#ffffff"
    return (
        f'<a href="{_escape(href)}" style="display:inline-block;padding:12px 20px;'
        f"background:{bg};border:1px solid {border};border-radius:10px;"
        f'color:{color};font-size:14px;font-weight:600;text-decoration:none;">'
        f"{_escape(label)}</a>"
    )


def _send_email(msg: EmailMessage) -> None:
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as server:
        if settings.smtp_use_tls:
            server.starttls()
        if settings.smtp_user and settings.smtp_password:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)


def send_password_reset_email(*, to_email: str, reset_url: str) -> None:
    if not smtp_configured():
        raise RuntimeError("SMTP is not configured")

    minutes = settings.password_reset_expire_minutes
    text = f"""Hi,

You requested a password reset for {settings.app_name}.

Open this link to choose a new password (valid for {minutes} minutes):
{reset_url}

If you did not request this, you can ignore this email.

- {settings.app_name}
"""
    body = f"""
<p style="margin:0 0 12px;font-size:15px;">Hi,</p>
<p style="margin:0 0 18px;font-size:15px;color:#3f3f46;">
  You requested a password reset. Tap the button below to choose a new password.
  This link expires in <strong>{minutes} minutes</strong>.
</p>
<p style="margin:0 0 22px;">{_button(reset_url, "Reset password")}</p>
<p style="margin:0;font-size:13px;color:#71717a;">
  If the button doesn't work, copy this link:<br />
  <a href="{_escape(reset_url)}" style="color:#2563eb;word-break:break-all;">{_escape(reset_url)}</a>
</p>
<p style="margin:18px 0 0;font-size:13px;color:#71717a;">
  If you didn't request this, ignore this email - your password won't change.
</p>
"""
    html_doc = _email_shell(
        preheader=f"Reset your {settings.app_name} password - link expires in {minutes} minutes",
        body_html=body,
    )

    msg = EmailMessage()
    msg["Subject"] = f"Reset your {settings.app_name} password"
    _apply_mail_headers(msg, to_email=to_email)
    msg.set_content(text)
    msg.add_alternative(html_doc, subtype="html")
    _send_email(msg)


def send_model_request_admin_email(
    *,
    to_email: str,
    user_email: str,
    requested_model: str,
    note: str,
    purpose: str = "rating",
) -> None:
    """Notify the admin a user asked for a model outside the self-service catalog."""
    if not smtp_configured():
        raise RuntimeError("SMTP is not configured")

    purpose_label = {
        "rating": "rating",
        "apply_pack": "apply pack / tailored CV",
        "cv_parsing": "CV-parsing",
    }.get(purpose, purpose)
    admin_url = settings.admin_url.rstrip("/") or (
        f"{settings.frontend_url.rstrip('/')}/{(settings.admin_secret_path or '').strip('/')}"
    )
    note_line = f"\nNote: {note}" if note else ""
    text = f"""Hi,

{user_email} requested a {purpose_label} model that isn't in the Settings list:

Requested model: {requested_model}{note_line}

Grant it (or decline) from the admin panel:
{admin_url}

- {settings.app_name}
"""
    note_html = (
        f'<p style="margin:10px 0 0;font-size:14px;color:#3f3f46;"><strong>Note:</strong> {_escape(note)}</p>'
        if note
        else ""
    )
    body = f"""
<p style="margin:0 0 12px;font-size:15px;">Hi,</p>
<p style="margin:0 0 18px;font-size:15px;color:#3f3f46;">
  <strong>{_escape(user_email)}</strong> requested a {_escape(purpose_label)} model that isn't in the
  Settings list.
</p>
<p style="margin:0;font-size:15px;"><strong>Requested model:</strong> {_escape(requested_model)}</p>
{note_html}
<p style="margin:22px 0 0;">{_button(admin_url, "Open admin panel")}</p>
"""
    html_doc = _email_shell(
        preheader=f"{user_email} requested {purpose_label} model: {requested_model}",
        body_html=body,
    )

    msg = EmailMessage()
    msg["Subject"] = f"{settings.app_name} - model request: {requested_model}"
    _apply_mail_headers(msg, to_email=to_email)
    msg.set_content(text)
    msg.add_alternative(html_doc, subtype="html")
    _send_email(msg)


def send_model_granted_email(
    *, to_email: str, user_name: str, provider: str, model: str, purpose: str = "rating"
) -> None:
    """Tell a user their requested model is now active on their account."""
    if not smtp_configured():
        raise RuntimeError("SMTP is not configured")

    use_line = {
        "rating": "Your jobs will be rated with this model from now on.",
        "apply_pack": "Your tailored CV and cover letters will be built with this model from now on.",
        "cv_parsing": "Your CV will be parsed with this model from now on.",
    }.get(purpose, "This model is now active on your account.")
    text = f"""Hi {user_name},

Good news - the AI model you requested is now active on your {settings.app_name} account:

Provider: {provider}
Model: {model}

{use_line}

- {settings.app_name}
"""
    body = f"""
<p style="margin:0 0 12px;font-size:16px;font-weight:600;">Hi {_escape(user_name)},</p>
<p style="margin:0 0 18px;font-size:15px;color:#3f3f46;">
  Good news - the AI model you requested is now active on your account.
</p>
<p style="margin:0;font-size:15px;"><strong>Provider:</strong> {_escape(provider)}</p>
<p style="margin:4px 0 0;font-size:15px;"><strong>Model:</strong> {_escape(model)}</p>
<p style="margin:18px 0 0;font-size:13px;color:#71717a;">
  {_escape(use_line)}
</p>
"""
    html_doc = _email_shell(
        preheader=f"Your requested model ({model}) is now live",
        body_html=body,
    )

    msg = EmailMessage()
    msg["Subject"] = "Your requested AI model is live"
    _apply_mail_headers(msg, to_email=to_email)
    msg.set_content(text)
    msg.add_alternative(html_doc, subtype="html")
    _send_email(msg)


def send_apply_reminder_email(
    *,
    to_email: str,
    user_name: str,
    jobs: list[dict],
    total_count: int,
    min_score: int,
    dashboard_url: str,
    new_today: int = 0,
    applied_this_week: int = 0,
    slot: str = "",
    unsubscribe_url: str = "",
) -> None:
    """Email the 'Apply soon' digest (layout in services/digest_email.py)."""
    if not smtp_configured():
        raise RuntimeError("SMTP is not configured")

    digest = Digest(
        user_name=user_name,
        jobs=[
            DigestJob(
                id=j.get("id") or "",
                title=j.get("title") or "",
                company=j.get("company") or "",
                location=j.get("location") or "",
                score=j.get("score"),
                url=j.get("url") or "",
                reason=j.get("top_strength") or j.get("verdict") or "",
                posted_days=j.get("posted_days"),
            )
            for j in jobs
        ],
        total_count=total_count,
        min_score=min_score,
        new_today=new_today,
        applied_this_week=applied_this_week,
        slot=slot,
        app_url=dashboard_url,
        unsubscribe_url=unsubscribe_url,
    )

    msg = EmailMessage()
    msg["Subject"] = digest_subject(digest)
    _apply_mail_headers(msg, to_email=to_email)
    msg.set_content(render_text(digest))
    msg.add_alternative(render_html(digest), subtype="html")
    _send_email(msg)


def send_source_alert_admin_email(*, to_email: str, source: str, kind: str) -> None:
    """Tell the admin a job source is out of quota or rejecting our key."""
    if not smtp_configured():
        raise RuntimeError("SMTP is not configured")
    what = {
        "quota": "has run out of quota",
        "auth": "is rejecting our API key",
        "monthly_cap": "has used its monthly call budget",
        "usage_warn": "has used most of its free requests this month",
    }.get(kind, kind)
    msg = EmailMessage()
    msg["Subject"] = f"{settings.app_name}: {source} {what}"
    _apply_mail_headers(msg, to_email=to_email)
    if kind == "usage_warn":
        body = (
            f"The {source} job source {what}.\n\n"
            "At this pace the free requests run out before the month ends. Look at the usage "
            "page in the admin app; you can raise the cap or allow paid requests there. "
            f"You get at most one of these a month.\n\n- {settings.app_name}\n"
        )
    elif kind == "monthly_cap":
        body = (
            f"The {source} job source {what}.\n\n"
            "Searches carry on from saved results and users see no error, but new locations "
            "and roles are not fetched until the month changes or you raise the cap in the "
            f"server settings. You get at most one of these per source per day.\n\n- {settings.app_name}\n"
        )
    else:
        body = (
            f"The {source} job source {what}.\n\n"
            "Searches that need it are skipping it and users are told it is at its limit. "
            f"Check the plan or key. You get at most one of these per source per day.\n\n- {settings.app_name}\n"
        )
    msg.set_content(body)
    _send_email(msg)


def send_billing_alert_admin_email(
    *, to_email: str, provider: str, remaining_usd: float, status: str
) -> None:
    """Remind the admin to recharge an AI provider."""
    if not smtp_configured():
        raise RuntimeError("SMTP is not configured")
    msg = EmailMessage()
    state = "is empty" if status == "empty" else "is running low"
    msg["Subject"] = f"{settings.app_name}: {provider} balance {state}"
    _apply_mail_headers(msg, to_email=to_email)
    msg.set_content(
        f"Your {provider} AI balance {state}: about ${remaining_usd:.2f} left.\n\n"
        "Recharge it, then record the payment in the admin app under AI billing. "
        f"You get at most one of these per provider per day.\n\n- {settings.app_name}\n"
    )
    _send_email(msg)


def send_subscription_reminder_email(
    *, to_email: str, label: str, renews_on: str, days_left: int
) -> None:
    """Remind the admin to pay for a job-source plan."""
    if not smtp_configured():
        raise RuntimeError("SMTP is not configured")
    msg = EmailMessage()
    when = (
        f"is past its renewal date ({renews_on})"
        if days_left < 0
        else f"renews on {renews_on} ({days_left} day{'' if days_left == 1 else 's'} left)"
    )
    msg["Subject"] = (
        f"{settings.app_name}: {label} plan {'is overdue' if days_left < 0 else 'renews soon'}"
    )
    _apply_mail_headers(msg, to_email=to_email)
    msg.set_content(
        f"Your {label} job-source plan {when}.\n\n"
        "Pay it so searches keep working, then set the next renewal date in the admin app "
        f"under AI billing. You get at most one of these per plan per day.\n\n- {settings.app_name}\n"
    )
    _send_email(msg)


def send_admin_message_email(*, to_email: str, subject: str, body: str) -> None:
    """Plain message from the admin to a user. Replies go to the admin."""
    if not smtp_configured():
        raise RuntimeError("SMTP is not configured")
    msg = EmailMessage()
    msg["Subject"] = subject
    _apply_mail_headers(msg, to_email=to_email)
    msg.set_content(f"{body}\n\n- {settings.app_name}\n")
    _send_email(msg)
