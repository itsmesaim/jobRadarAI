"""
Background scheduler for automatic job discovery + rating.

Runs crawl (Jooble + JobsAPI) + rate-all at 5am/5pm *in each user's own
timezone* (see CRAWL_HOURS below) for users who have uploaded a CV.
Auto-crawl does not consume manual search quota but caps new jobs stored
per cycle (see AUTO_CRAWL_MAX_STORED_PER_CYCLE).
"""

import asyncio
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from config import settings
from bson import ObjectId

from database import get_database
from services.job_reminders import send_job_apply_reminders
from services.limits import CRAWL_STALE_SECONDS, claim_task, release_task
from services.ats_boards_crawler import boards_for_user, crawl_jobs_for_user_ats_boards
from services.jooble_crawler import crawl_jobs_for_user_jooble
from services.jobsapi_indeed_crawler import crawl_jobs_for_user_jobsapi
from services.jsearch_crawler import crawl_jobs_for_user_jsearch
from services.rating import rate_all_jobs_for_user
from services import search_cache, source_errors as se
from services.user_time import user_local_time as _user_local_time

scheduler = AsyncIOScheduler()

# Don't burn LLM tokens auto-crawling/rating for accounts nobody's using.
# 24h was too aggressive: it required logging in daily just to keep the
# automation alive, which defeats the point of "auto". A week of silence
# is a better line for "actually abandoned".
DEAD_USER_INACTIVE_HOURS = 24 * 7

# Local hours (in the user's own timezone) to auto crawl+rate.
CRAWL_HOURS = (5, 17)

# How often the sweep tick runs. Every user's target hour falls inside some
# tick's [hour:00, hour:15) window, so a 15-min sweep hits it once a day
# without needing one cron job per timezone in use.
SWEEP_WINDOW_MINUTES = 15


async def _auto_crawl_and_rate():
    """Sweep tick: for every user whose local time is in a CRAWL_HOURS window,
    crawl new jobs then rate them."""
    db = get_database()

    # Only users who have uploaded a CV (otherwise nothing to match against),
    # aren't paused by an admin, and have been active recently.
    users = await db.users.find(
        {"cv": {"$exists": True}, "suspended": {"$ne": True}}
    ).to_list(length=None)

    now_utc = datetime.now(timezone.utc)
    min_gap = timedelta(hours=max(1, settings.auto_crawl_interval_hours - 1))

    due = [
        u
        for u in users
        if _user_local_time(u, now_utc).hour in CRAWL_HOURS
        and _user_local_time(u, now_utc).minute < SWEEP_WINDOW_MINUTES
    ]
    if not due:
        return

    print(f"[scheduler] === AUTO CYCLE START ({len(due)}/{len(users)} users due) ===")
    await db.system_state.update_one(
        {"_id": "auto_cycle"},
        {"$set": {"started_at": now_utc, "users_due": len(due)}},
        upsert=True,
    )

    for user in due:
        user_id = str(user["_id"])

        last_active = user.get("last_active_at")
        if isinstance(last_active, datetime) and last_active.tzinfo is None:
            last_active = last_active.replace(tzinfo=timezone.utc)
        if not isinstance(last_active, datetime) or (now_utc - last_active) > timedelta(
            hours=DEAD_USER_INACTIVE_HOURS
        ):
            idle_desc = (
                f"{int((now_utc - last_active).total_seconds() // 3600)}h"
                if isinstance(last_active, datetime)
                else "never"
            )
            print(
                f"[scheduler] [{user_id}] Skipped - inactive for {idle_desc} "
                f"(dead-user cutoff {DEAD_USER_INACTIVE_HOURS}h), not wasting tokens"
            )
            continue

        last_crawl = user.get("last_crawl_at")
        if last_crawl:
            if isinstance(last_crawl, datetime) and last_crawl.tzinfo is None:
                last_crawl = last_crawl.replace(tzinfo=timezone.utc)
            if isinstance(last_crawl, datetime) and (now_utc - last_crawl) < min_gap:
                print(
                    f"[scheduler] [{user_id}] Skipped - crawled {int((now_utc - last_crawl).total_seconds() // 3600)}h ago (min gap {int(min_gap.total_seconds() // 3600)}h)"
                )
                continue

        if not await claim_task(user_id, "crawl", CRAWL_STALE_SECONDS):
            print(f"[scheduler] [{user_id}] Skipped - a search is already running")
            continue
        try:
            max_stored = settings.auto_crawl_max_stored_per_cycle
            # Jooble + Indeed + company ATS boards (when user configured any).
            has_ats = bool(boards_for_user(user))  # own boards, or the built-in ones
            if has_ats:
                jooble_cap = max_stored // 3
                indeed_cap = max_stored // 3
                ats_cap = max_stored - jooble_cap - indeed_cap
            else:
                jooble_cap = max_stored // 2
                indeed_cap = max_stored - jooble_cap
                ats_cap = 0
            print(
                f"[scheduler] [{user_id}] → Starting crawl "
                f"(cap {max_stored}/cycle: jooble={jooble_cap}, indeed={indeed_cap}, "
                f"ats={ats_cap})..."
            )
            res_j, res_i, res_a, res_s = await asyncio.gather(
                crawl_jobs_for_user_jooble(user, max_stored=jooble_cap),
                crawl_jobs_for_user_jobsapi(user, max_stored=indeed_cap),
                crawl_jobs_for_user_ats_boards(user, max_stored=ats_cap or None),
                crawl_jobs_for_user_jsearch(user, max_stored=indeed_cap),
            )
            stored = sum(
                (r or {}).get("stored", 0) for r in (res_j, res_i, res_a, res_s)
            )
            print(f"[scheduler] [{user_id}] Crawl done: stored={stored} new jobs")
            summary = se.summarize(
                jooble=res_j,
                indeed=res_i,
                ats=res_a,
                jsearch=res_s if settings.openwebninja_api_key else None,
            )
            await se.record_crawl_status(
                user_id, summary["all_errors"], stored, summary["partial"]
            )
            await se.alert_admin(summary["all_errors"])
            if summary["all_errors"]:
                print(f"[scheduler] [{user_id}] Source errors: {summary['all_errors']}")

            await db.users.update_one(
                {"_id": ObjectId(user_id)},
                {"$set": {"last_crawl_at": datetime.now(timezone.utc)}},
            )

            print(
                f"[scheduler] [{user_id}] → Starting rating of new/pending jobs (the 'queue' for this user)..."
            )
            rate_res = await rate_all_jobs_for_user(
                user, top_n=settings.auto_score_top_n
            )
            print(f"[scheduler] [{user_id}] Rating done: {rate_res}")

            print(f"[scheduler] [{user_id}] ✓ FULL CYCLE OK")

        except Exception as e:
            import traceback

            print(f"[scheduler] [{user_id}] ✗ ERROR: {e}")
            traceback.print_exc()
        finally:
            await release_task(user_id, "crawl")

    await db.system_state.update_one(
        {"_id": "auto_cycle"}, {"$set": {"finished_at": datetime.now(timezone.utc)}}
    )
    print(
        f"[scheduler] === AUTO CYCLE FINISHED === (search cache since start: {search_cache.stats})"
    )


def start_scheduler():
    """Start APScheduler.

    Auto crawl+rate and reminders run on a 15-min sweep tick rather than a
    fixed-timezone cron trigger - each tick checks every user's *local* time
    (via their `timezone` preference) against the target hours, so each user
    gets their own 5am/5pm and 9am/2pm/7pm regardless of where they live,
    without needing one cron job per timezone in use. This also survives
    restarts cleanly: the decision is made from wall-clock time on each
    tick, not from elapsed time since boot (unlike an IntervalTrigger used
    to count down a full 12h window, which resets on every redeploy).
    """
    scheduler.add_job(
        _auto_crawl_and_rate,
        trigger=IntervalTrigger(minutes=SWEEP_WINDOW_MINUTES),
        id="auto_crawl_rate_sweep",
        replace_existing=True,
        max_instances=1,  # prevent overlapping runs
    )

    # Also run soon after boot so a redeploy near someone's window doesn't
    # make them wait for the next sweep tick.
    scheduler.add_job(
        _auto_crawl_and_rate,
        trigger="date",
        run_date=datetime.now(timezone.utc) + timedelta(minutes=2),
        id="first_auto_run",
        replace_existing=True,
    )

    from services.ai_billing import check_low_balances

    scheduler.add_job(
        check_low_balances,
        trigger=IntervalTrigger(hours=6),
        id="billing_low_balance_check",
        replace_existing=True,
        max_instances=1,
    )

    from services.subscriptions import check_renewals

    scheduler.add_job(
        check_renewals,
        trigger=IntervalTrigger(hours=6),
        id="subscription_renewal_check",
        replace_existing=True,
        max_instances=1,
    )

    if settings.job_reminder_enabled:
        scheduler.add_job(
            send_job_apply_reminders,
            trigger=IntervalTrigger(minutes=SWEEP_WINDOW_MINUTES),
            id="job_reminder_sweep",
            replace_existing=True,
            max_instances=1,
        )
        print(
            "[scheduler] Job apply reminders: local 09:00/14:00/19:00 per user timezone "
            f"(max {settings.job_reminder_max_per_day}/user/day, score ≥ "
            f"{settings.job_reminder_min_score})"
        )

    scheduler.start()
    print(
        "[scheduler] APScheduler started (auto crawl+rate: local 05:00/17:00 per user timezone)"
    )


def shutdown_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=False)
        print("[scheduler] APScheduler shut down.")
