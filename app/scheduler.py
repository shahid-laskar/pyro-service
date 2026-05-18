"""
app/scheduler.py
----------------
APScheduler jobs for FRC (existing) and FancySale/SimSwap/ESIM debit (new).

Jobs added in this version
──────────────────────────
  debit_<svc_type>      — one IntervalTrigger per service in SERVICE_REGISTRY
  stuck_cleanup         — every 15 min; handles stuck FRC + stuck FancySale rows
  debit_daily_auth      — 00:10 daily; re-authenticates all debit token managers

Existing FRC jobs are unchanged.
"""

import asyncio
import logging
from datetime import datetime, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.auth.token_manager import token_manager
from app.config import settings

logger = logging.getLogger(__name__)
scheduler = AsyncIOScheduler()


# ── Existing FRC jobs ──────────────────────────────────────────────────────────

async def _daily_auth_job():
    logger.info("Scheduler: FRC daily re-auth")
    try:
        ok = await token_manager.authenticate()
        logger.info("Scheduler: FRC daily re-auth %s", "OK" if ok else "FAILED")
    except Exception as exc:
        logger.error("Scheduler: FRC daily re-auth exception: %s", exc)


async def _batch_population_job():
    logger.info("Scheduler: batch population starting")
    try:
        from app.batch.populator import run_batch_population
        summary = await asyncio.to_thread(run_batch_population)
        logger.info("Scheduler: batch population done -- %s", summary)
    except Exception as exc:
        logger.error("Scheduler: batch population exception: %s", exc)


async def _recharge_job():
    logger.info("Scheduler: FRC recharge batch starting")
    try:
        from app.processor import process_pending_recharges
        summary = await process_pending_recharges(
            batch_size=settings.recharge_batch_size
        )
        logger.info("Scheduler: FRC recharge done -- %s", summary)
    except Exception as exc:
        logger.error("Scheduler: FRC recharge exception: %s", exc_info=True)


async def _status_check_job():
    try:
        from app.status_checker import run_status_checks
        summary = await run_status_checks()
        logger.info("Scheduler: status check done -- %s", summary)
    except Exception as exc:
        logger.error("Scheduler: status check exception: %s", exc)


# ── New debit jobs ─────────────────────────────────────────────────────────────

async def _debit_job(service_type: str):
    """Generic debit job — delegates entirely to the adapter for service_type."""
    try:
        from app.debit.services.registry import SERVICE_REGISTRY
        from app.debit.processor import run_debit_batch

        adapter = SERVICE_REGISTRY.get(service_type)
        if adapter is None:
            logger.error("Scheduler: unknown debit service_type %s", service_type)
            return

        if not adapter.enabled:
            logger.info("Scheduler: [%s] debit service disabled — skipping", service_type)
            return

        summary = await run_debit_batch(adapter)
        logger.info("Scheduler: [%s] debit done -- %s", service_type, summary)
    except Exception as exc:
        logger.error("Scheduler: [%s] debit exception: %s", service_type, exc)


async def _stuck_cleanup_job():
    """
    Reset stuck-P records for both FRC (Postgres) and enabled debit services (Oracle).
    Runs every 15 minutes; fires immediately on startup.
    """
    # ── FRC stuck rows ──────────────────────────────────────────────────────
    try:
        from app.cleanup.frc_cleanup import cleanup_stuck_frc_rows
        frc_summary = await cleanup_stuck_frc_rows(settings.frc_stuck_minutes)
        if frc_summary["frc_stuck_resolved"]:
            logger.info("Scheduler: FRC stuck cleanup — %s", frc_summary)
    except Exception as exc:
        logger.error("Scheduler: FRC stuck cleanup exception: %s", exc)

    # ── Debit service stuck rows ────────────────────────────────────────────
    try:
        from app.debit.services.registry import get_enabled_services
        for adapter in get_enabled_services():
            count = await asyncio.to_thread(
                adapter.reset_stuck_processing, settings.fancysale_stuck_minutes
            )
            if count:
                logger.info(
                    "Scheduler: [%s] reset %d stuck-P row(s)", adapter.service_type, count
                )
    except Exception as exc:
        logger.error("Scheduler: debit stuck cleanup exception: %s", exc)


async def _debit_daily_auth_job():
    """Re-authenticate all debit token managers. Fires at 00:10 (5 min after FRC)."""
    from app.debit.token_managers import ALL_DEBIT_TOKEN_MANAGERS
    for tm in ALL_DEBIT_TOKEN_MANAGERS:
        try:
            ok = await tm.authenticate()
            level = logging.INFO if ok else logging.WARNING
            logger.log(level, "Scheduler: debit daily re-auth [%s] %s",
                       tm.label, "OK" if ok else "FAILED")
        except Exception as exc:
            logger.error("Scheduler: debit daily re-auth [%s] exception: %s",
                         tm.label, exc)


# ── Lifecycle ──────────────────────────────────────────────────────────────────

def start_scheduler():
    now = datetime.now(timezone.utc)

    # ── FRC: daily re-auth (00:05) ─────────────────────────────────────────────
    scheduler.add_job(
        _daily_auth_job,
        CronTrigger(hour=settings.scheduler_auth_hour,
                    minute=settings.scheduler_auth_minute),
        id="daily_auth",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _batch_population_job,
        IntervalTrigger(minutes=settings.scheduler_batch_population_interval_hours),
        id="batch_population",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=settings.scheduler_batch_population_grace_seconds,
        next_run_time=now if settings.run_batch_on_startup else None,
    )

    scheduler.add_job(
        _recharge_job,
        IntervalTrigger(minutes=settings.scheduler_recharge_interval_minutes),
        id="recharge_batch",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=settings.scheduler_recharge_grace_seconds,
        next_run_time=now if settings.run_recharge_on_startup else None,
    )

    scheduler.add_job(
        _status_check_job,
        IntervalTrigger(minutes=settings.scheduler_status_check_interval_minutes),
        id="status_check",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=settings.scheduler_status_check_grace_seconds,
    )
   

    # ── Debit: one job per service in registry ─────────────────────────────────
    from app.debit.services.registry import SERVICE_REGISTRY
    for svc_type, adapter in SERVICE_REGISTRY.items():
        scheduler.add_job(
            _debit_job,
            IntervalTrigger(minutes=settings.fancysale_interval_minutes),
            args=[svc_type],
            id=f"debit_{svc_type.lower()}",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=60,
            next_run_time=now
            if adapter.enabled and settings.run_debit_on_startup
            else None,
        )

    # ── Stuck-record cleanup (FRC + all debit services, every 15 min) ─────────
    scheduler.add_job(
        _stuck_cleanup_job,
        IntervalTrigger(minutes=15),
        id="stuck_cleanup",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=60,
        next_run_time=now if settings.run_cleanup_on_startup else None,
    )

    # ── Debit: daily re-auth (00:10 — 5 min after FRC to stagger DB load) ─────
    scheduler.add_job(
        _debit_daily_auth_job,
        CronTrigger(hour=0, minute=10),
        id="debit_daily_auth",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )

    scheduler.start()
    logger.info(
        "Scheduler started -- "
        "batch_pop: every %dmin (startup=%s) | "
        "recharge: every 30min (startup=%s) | "
        "status_check: every 5min | "
        "daily_auth: 00:05 | "
        "debit_fancysale: every %dmin (startup=%s if enabled) | "
        "stuck_cleanup: every 15min (startup=%s) | "
        "debit_daily_auth: 00:10",
        settings.batch_population_interval_minutes,
        settings.run_batch_on_startup,
        settings.run_recharge_on_startup,
        settings.fancysale_interval_minutes,
        settings.run_debit_on_startup,
        settings.run_cleanup_on_startup,
    )


def stop_scheduler():
    scheduler.shutdown()
    logger.info("Scheduler stopped")
