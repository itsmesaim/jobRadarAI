"""'Apply soon' digest e-mail: HTML + plain text from the existing digest data.

Pure rendering, no I/O: job selection and scores come from job_reminders.
Email-client rules followed here: table layout, inline CSS (the one <style>
block only adds the <480px stacking, which Gmail/Apple Mail honour and Outlook
ignores), max width 600px with an MSO ghost table, bulletproof table-cell
buttons, system font stack, no images, no JS.

Preview: `uv run python -m scripts.preview_digest`
Snapshot: tests/test_digest_email.py
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from config import settings
from services.places import in_english

FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
# Tokens. One bold element (the navy banner with a big headline); everything
# else stays quiet. Score badge green/blue are fixed by the brief.
INK = "#0f172a"  # body text
MUTED = "#5b6b80"  # secondary text, footer (4.9:1 on white)
LINE = "#dfe5ee"  # card borders, dividers
PAGE = "#eef2f6"  # outer background
NAVY = "#0b2545"  # banner + primary button
SIGNAL = "#7dd3c0"  # brand name on the banner, the "radar" accent
BRAND = NAVY


@dataclass(frozen=True)
class DigestJob:
    id: str
    title: str
    company: str
    location: str
    score: float | None
    url: str  # listing URL from the job board (untrusted)
    reason: str  # one-line "why it fits"
    posted_days: int | None  # None = unknown, line omitted


@dataclass(frozen=True)
class Digest:
    user_name: str
    jobs: list[DigestJob]  # already selected and sorted by job_reminders
    total_count: int  # all unapplied jobs scoring >= min_score
    min_score: int
    new_today: int
    applied_this_week: int
    slot: str  # "Morning" / "Afternoon" / "Evening"
    app_url: str  # frontend root, e.g. https://candourai.saimjs.com
    unsubscribe_url: str = ""  # one click, no sign-in

    @property
    def more(self) -> int:
        return max(0, self.total_count - len(self.jobs))


# ── small helpers ───────────────────────────────────────────────────────────


def _e(text) -> str:
    return html.escape(str(text or "").strip(), quote=True)


def _safe_href(url: str) -> str:
    """Scraped URLs: only http(s), never javascript:/data: links in a mail."""
    url = (url or "").strip()
    return url if url.lower().startswith(("https://", "http://")) else ""


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _score_text(score: float | None) -> str:
    return "-" if score is None else f"{float(score):g}/10"


def score_color(score: float | None) -> str:
    """Green 8.5+, blue 7 to 8.4, slate otherwise (only if min_score < 7)."""
    if score is not None and score >= 8.5:
        return "#15803d"
    if score is not None and score >= 7:
        return "#2563eb"
    return "#64748b"


def work_mode(location: str) -> str:
    loc = in_english(location or "").lower()
    if "hybrid" in loc:
        return "Hybrid"
    if "remote" in loc:
        return "Remote"
    return ""


def _place(location: str) -> str:
    """Location without the remote/hybrid words the tag already shows."""
    loc = re.sub(r"\(?\b(remote|hybrid)\b\)?", "", location or "", flags=re.I)
    return re.sub(r"\s{2,}", " ", loc).strip(" ,-/")


def posted_label(days: int | None) -> str:
    if days is None or days < 0:
        return ""
    if days == 0:
        return "Posted today"
    if days == 1:
        return "Posted yesterday"
    return f"Posted {days} days ago"


def slot_for_hour(hour: int) -> str:
    return "Morning" if hour < 12 else "Afternoon" if hour < 17 else "Evening"


def _urls(d: Digest) -> dict[str, str]:
    root = d.app_url.rstrip("/")
    settings_url = f"{root}/settings?section=notifications"
    return {
        "pipeline": f"{root}/",
        "settings": settings_url,
        "unsubscribe": d.unsubscribe_url or settings_url,
    }


def apply_pack_url(d: Digest, job: DigestJob) -> str:
    return f"{d.app_url.rstrip('/')}/jobs/{job.id}"


def subject(d: Digest) -> str:
    if d.more:
        return f"Apply soon: {len(d.jobs)} top matches (+{d.more} more) scoring {d.min_score}+/10"
    return f"Apply soon: {_plural(d.total_count, 'high-scoring job')} waiting"


def _headline(d: Digest) -> str:
    n = len(d.jobs)
    return f"{n} strong match{'' if n == 1 else 'es'} today"


def _subline(d: Digest) -> str:
    line = (
        f"{_plural(d.total_count, 'role')} scoring {d.min_score}+/10 in your pipeline."
    )
    return f"{line} {d.slot} digest." if d.slot else line


# ── HTML ────────────────────────────────────────────────────────────────────


def _button(href: str, label: str, *, primary: bool) -> str:
    bg, fg, border = (
        (BRAND, "#ffffff", BRAND) if primary else ("#ffffff", NAVY, "#b8c4d6")
    )
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'style="border-collapse:separate;"><tr>'
        f'<td align="center" bgcolor="{bg}" style="border-radius:8px;border:1px solid {border};'
        f'background:{bg};">'
        f'<a href="{_e(href)}" target="_blank" style="display:inline-block;padding:11px 18px;'
        f"font-family:{FONT};font-size:14px;font-weight:600;line-height:18px;color:{fg};"
        f'text-decoration:none;border-radius:8px;">{_e(label)}</a>'
        "</td></tr></table>"
    )


def _stat(value: int, label: str) -> str:
    return (
        '<td class="stat" width="33%" valign="top" style="padding:0 4px;">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="background:#f8fafc;border:1px solid {LINE};border-radius:10px;">'
        f'<tr><td align="center" style="padding:12px 8px;font-family:{FONT};">'
        f'<div style="font-size:22px;font-weight:700;color:{INK};line-height:26px;">{value}</div>'
        f'<div style="font-size:12px;color:{MUTED};line-height:16px;">{_e(label)}</div>'
        "</td></tr></table></td>"
    )


def _card(d: Digest, job: DigestJob) -> str:
    mode = work_mode(job.location)
    tag = (
        f'&nbsp;<span style="display:inline-block;padding:1px 8px;border-radius:999px;'
        f"background:{'#ecfdf5' if mode == 'Remote' else '#fef3c7'};"
        f"color:{'#047857' if mode == 'Remote' else '#92400e'};font-size:11px;"
        f'font-weight:600;">{mode}</span>'
        if mode
        else ""
    )
    meta = ", ".join(
        _e(x) for x in (job.company or "Company not listed", _place(job.location)) if x
    )
    posted = posted_label(job.posted_days)
    reason = (job.reason or "").strip()[:160]
    view = _safe_href(job.url)
    buttons = (
        f'<td class="btn-cell" style="padding:0 8px 0 0;">'
        f"{_button(apply_pack_url(d, job), 'Open apply pack', primary=True)}</td>"
    )
    if view:
        buttons += (
            f'<td class="btn-cell">{_button(view, "View job", primary=False)}</td>'
        )

    return f"""
<tr><td class="px" style="padding:0 24px 14px;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid {LINE};border-radius:12px;background:#ffffff;">
    <tr><td style="padding:16px 16px 14px;font-family:{FONT};">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
        <tr>
          <td valign="top" style="font-family:{FONT};">
            <div style="font-size:16px;font-weight:700;color:{INK};line-height:22px;">{_e(job.title or "Untitled role")}</div>
            <div style="font-size:13px;color:#334155;line-height:20px;margin-top:2px;">{meta}{tag}</div>
            {f'<div style="font-size:12px;color:{MUTED};line-height:18px;">{posted}</div>' if posted else ""}
          </td>
          <td valign="top" align="right" width="72" style="padding-left:8px;">
            <table role="presentation" cellpadding="0" cellspacing="0"><tr>
              <td bgcolor="{score_color(job.score)}" style="border-radius:999px;padding:5px 10px;font-family:{FONT};font-size:13px;font-weight:700;color:#ffffff;white-space:nowrap;">{_score_text(job.score)}</td>
            </tr></table>
          </td>
        </tr>
      </table>
      {f'<div style="font-size:13px;color:#334155;line-height:20px;margin-top:10px;"><strong>Why it fits:</strong> {_e(reason)}</div>' if reason else ""}
      <table class="btns" role="presentation" cellpadding="0" cellspacing="0" style="margin-top:14px;"><tr>{buttons}</tr></table>
    </td></tr>
  </table>
</td></tr>"""


def render_html(d: Digest) -> str:
    urls = _urls(d)
    cards = "".join(_card(d, j) for j in d.jobs)
    more = (
        f"""
<tr><td class="px" align="center" style="padding:6px 24px 22px;font-family:{FONT};">
  <div style="font-size:15px;font-weight:700;color:{INK};">+{d.more} more</div>
  <div style="font-size:13px;color:{MUTED};margin:2px 0 12px;">{_plural(d.more, "other role")} scoring {d.min_score}+/10 in your pipeline</div>
  <table class="btns" role="presentation" cellpadding="0" cellspacing="0" align="center"><tr><td class="btn-cell">{_button(urls["pipeline"], "Open full pipeline", primary=False)}</td></tr></table>
</td></tr>"""
        if d.more
        else f"""
<tr><td class="px" align="center" style="padding:6px 24px 22px;">
  <table class="btns" role="presentation" cellpadding="0" cellspacing="0" align="center"><tr><td class="btn-cell">{_button(urls["pipeline"], "Open full pipeline", primary=False)}</td></tr></table>
</td></tr>"""
    )
    top = d.jobs[0].title if d.jobs else "roles"
    preheader = f"{_plural(d.total_count, 'role')} scoring {d.min_score}+/10 - {top}"

    return f"""<!DOCTYPE html>
<html lang="en" xmlns="http://www.w3.org/1999/xhtml">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light">
<title>{_e(subject(d))}</title>
<style>
@media only screen and (max-width:480px) {{
  .btns {{ width:100% !important; }}
  .btn-cell {{ display:block !important; width:100% !important; padding:0 0 8px !important; }}
  .btn-cell table {{ width:100% !important; }}
  .btn-cell a {{ display:block !important; }}
  .px {{ padding-left:14px !important; padding-right:14px !important; }}
  .h1 {{ font-size:24px !important; line-height:30px !important; }}
}}
</style>
<!--[if mso]><style>* {{ font-family:Arial,sans-serif !important; }}</style><![endif]-->
</head>
<body style="margin:0;padding:0;background:{PAGE};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:{PAGE};">{_e(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="{PAGE}" style="background:{PAGE};">
<tr><td align="center" style="padding:24px 10px;">
<!--[if mso]><table role="presentation" width="600" cellpadding="0" cellspacing="0"><tr><td><![endif]-->
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;background:#ffffff;border:1px solid #d5dde8;border-radius:14px;">
  <tr><td class="px" bgcolor="{BRAND}" style="background:{BRAND};border-radius:14px 14px 0 0;padding:22px 24px 24px;font-family:{FONT};">
    <div style="font-size:14px;font-weight:700;letter-spacing:0.02em;color:{SIGNAL};">{settings.app_name}</div>
    <div class="h1" style="font-size:30px;font-weight:800;line-height:36px;letter-spacing:-0.02em;color:#ffffff;margin-top:12px;">{_e(_headline(d))}</div>
    <div style="font-size:14px;color:#c9d6e8;line-height:20px;margin-top:6px;">{_e(_subline(d))}</div>
  </td></tr>
  <tr><td class="px" style="padding:18px 20px 6px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      {_stat(d.new_today, "New matches")}{_stat(d.total_count, f"{d.min_score}+ score")}{_stat(d.applied_this_week, "Applied this week")}
    </tr></table>
  </td></tr>
  <tr><td class="px" style="padding:14px 24px 10px;font-family:{FONT};font-size:15px;color:#334155;">Hi {_e(d.user_name or "there")}, these are still marked <em>New</em>. Best first:</td></tr>
  {cards}
  {more}
  <tr><td class="px" style="padding:16px 24px 22px;border-top:1px solid {LINE};font-family:{FONT};font-size:12px;line-height:18px;color:{MUTED};">
    <a href="{_e(urls["settings"])}" style="color:{MUTED};text-decoration:underline;">Change send times</a>
    &nbsp;&nbsp;&nbsp;
    <a href="{_e(urls["unsubscribe"])}" style="color:{MUTED};text-decoration:underline;">Unsubscribe</a><br>
    You get this because e-mail reminders are on in your {settings.app_name} settings.
  </td></tr>
</table>
<!--[if mso]></td></tr></table><![endif]-->
</td></tr>
</table>
</body>
</html>"""


# ── plain text ──────────────────────────────────────────────────────────────


def render_text(d: Digest) -> str:
    urls = _urls(d)
    out = [
        f"{settings.app_name} - Apply soon",
        _headline(d),
        _subline(d),
        "",
        f"New matches: {d.new_today}",
        f"{d.min_score}+ score: {d.total_count}",
        f"Applied this week: {d.applied_this_week}",
        "",
        f"Hi {d.user_name or 'there'}, these are still marked New. Best first:",
        "",
    ]
    for i, j in enumerate(d.jobs, start=1):
        mode = work_mode(j.location)
        meta = ", ".join(
            x for x in (j.company or "Company not listed", _place(j.location)) if x
        )
        meta += f" [{mode}]" if mode else ""
        posted = posted_label(j.posted_days)
        out.append(f"{i}. {j.title or 'Untitled role'}  ({_score_text(j.score)})")
        out.append(f"   {meta}" + (f". {posted}" if posted else ""))
        if (j.reason or "").strip():
            out.append(f"   Why it fits: {j.reason.strip()[:160]}")
        out.append(f"   Open apply pack: {apply_pack_url(d, j)}")
        if _safe_href(j.url):
            out.append(f"   View job: {j.url.strip()}")
        out.append("")
    if d.more:
        out.append(f"+{d.more} more scoring {d.min_score}+/10: {urls['pipeline']}")
    else:
        out.append(f"Open full pipeline: {urls['pipeline']}")
    out += [
        "",
        "--",
        f"Change send times: {urls['settings']}",
        f"Unsubscribe: {urls['unsubscribe']}",
        f"You get this because e-mail reminders are on in your {settings.app_name} settings.",
    ]
    return "\n".join(out) + "\n"


# ── sample data for the preview script and snapshot test ───────────────────


def sample_digest() -> Digest:
    jobs = [
        DigestJob(
            "6750a1f0c0ffee0000000001",
            "Senior Backend Engineer (Python)",
            "Northwind Labs",
            "Berlin, Germany (Hybrid)",
            9.2,
            "https://boards.greenhouse.io/northwind/jobs/1",
            "5 years of FastAPI and MongoDB match their core stack.",
            1,
        ),
        DigestJob(
            "6750a1f0c0ffee0000000002",
            "Platform Engineer",
            "Acme GmbH",
            "Remote",
            8.5,
            "https://jobs.lever.co/acme/2",
            "Kubernetes + AWS work lines up with the role.",
            0,
        ),
        DigestJob(
            "6750a1f0c0ffee0000000003",
            "Data Engineer",
            "Globex",
            "Dublin, Ireland",
            8.0,
            "https://de.indeed.com/viewjob?jk=3",
            "Airflow pipelines you built are the main ask.",
            4,
        ),
        DigestJob(
            "6750a1f0c0ffee0000000004",
            "ML Engineer <Applied AI>",
            "Initech & Co",
            "",
            7.1,
            "javascript:alert(1)",
            "",
            None,
        ),
    ]
    return Digest(
        user_name="Riley",
        jobs=jobs,
        total_count=263,
        min_score=7,
        new_today=12,
        applied_this_week=3,
        slot="Morning",
        app_url="https://jobradar.example.com",
    )
