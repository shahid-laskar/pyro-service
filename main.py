"""
FRC Pyro Recharge Service
Run: uvicorn main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips '*'
"""

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from app.auth.token_manager import token_manager
from app.callback import router as callback_router
from app.config import settings
from app.db.oracle import close_oracle_pool, init_oracle_pool, is_oracle_pool_ready
from app.db.postgres import close_pg_pool, init_pg_pool, is_pg_pool_ready
from app.scheduler import start_scheduler, stop_scheduler
from app.security import require_admin_api_key

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    scheduler_started = False
    logger.info("FRC Pyro Recharge Service -- starting up")
    logger.info("  Pyro URL      : %s", settings.pyro_base_url)
    logger.info("  Callback URL  : %s/callback/recharge", settings.callback_base_url)
    logger.info("  Scheduler     : %s", "enabled" if settings.enable_scheduler else "disabled")
    if not settings.admin_api_key:
        logger.critical("ADMIN_API_KEY is not configured; admin endpoints will reject requests")

    init_pg_pool()
    init_oracle_pool()

    # ── FRC auth ──────────────────────────────────────────────────────────────
    try:
        ok = await token_manager.authenticate()
        if not ok:
            logger.warning("Pyro FRC auth failed on startup -- service will start anyway; "
                           "scheduler daily-auth or manual /admin trigger will retry")
    except Exception as exc:
        logger.warning("Pyro FRC auth exception on startup (%s: %s) -- service will start anyway",
                       type(exc).__name__, exc)

    # Debit service auth (non-fatal; creds may not yet be set in dev)
    from app.debit.services.registry import SERVICE_REGISTRY
    from app.debit.token_managers import ALL_DEBIT_TOKEN_MANAGERS

    enabled_unimplemented = [
        svc_type for svc_type, adapter in SERVICE_REGISTRY.items()
        if adapter.enabled and not getattr(adapter, "implemented", True)
    ]
    if enabled_unimplemented:
        raise RuntimeError(
            "Enabled debit service adapter(s) are not implemented: "
            + ", ".join(enabled_unimplemented)
        )

    enabled_labels = {
        adapter.token_manager.label
        for adapter in SERVICE_REGISTRY.values()
        if adapter.enabled
    }
    debit_token_managers = [
        tm for tm in ALL_DEBIT_TOKEN_MANAGERS
        if settings.validate_disabled_debit_credentials or tm.label in enabled_labels
    ]
    for tm in debit_token_managers:
        try:
            ok = await tm.authenticate()
            level = logging.INFO if ok else logging.WARNING
            logger.log(level, "  Debit auth [%s]: %s", tm.label, "OK" if ok else "FAILED")
        except Exception as exc:
            logger.warning("  Debit auth [%s] exception (non-fatal): %s: %s",
                           tm.label, type(exc).__name__, exc)

    if settings.enable_scheduler:
        start_scheduler()
        scheduler_started = True
    else:
        logger.info("Scheduler disabled by ENABLE_SCHEDULER=false")

    logger.info("FRC Pyro Recharge Service -- ready")
    yield

    logger.info("FRC Pyro Recharge Service -- shutting down")
    if scheduler_started:
        stop_scheduler()
    close_oracle_pool()
    close_pg_pool()
    logger.info("Shutdown complete")


app = FastAPI(
    title="FRC Pyro Recharge Service",
    version="1.0.0",
    root_path=settings.root_path,
    lifespan=lifespan,
)

app.include_router(callback_router)

# ── Debit router (FancySale / SimSwap / ESIM admin endpoints) ─────────────────
from app.debit.router import router as debit_router
app.include_router(debit_router)


# ── Ops endpoints ──────────────────────────────────────────────────────────────

@app.get("/health", tags=["Ops"])
async def health():
    return {"status": "ok"}


@app.get("/ready", tags=["Ops"])
async def ready():
    pg_ready = is_pg_pool_ready()
    oracle_ready = is_oracle_pool_ready()
    return {
        "status": "ready" if pg_ready and oracle_ready else "not_ready",
        "postgres_pool": pg_ready,
        "oracle_pool": oracle_ready,
        "scheduler_enabled": settings.enable_scheduler,
    }


@app.get("/token-status", tags=["Ops"])
async def token_status():
    from datetime import datetime, timezone
    tm  = token_manager
    exp = tm._access_token_exp
    now = datetime.now(timezone.utc).timestamp()
    return {
        "session_token_present": tm.session_token is not None,
        "access_token_present":  tm.access_token  is not None,
        "access_expires_in_s":   max(0, round(exp - now)) if exp else None,
    }


# ── FRC admin endpoints ────────────────────────────────────────────────────────

@app.post(
    "/admin/trigger-batch-population",
    tags=["Admin"],
    dependencies=[Depends(require_admin_api_key)],
)
async def trigger_batch_population():
    """Manually run Oracle BCD -> Postgres population."""
    import asyncio
    from app.batch.populator import run_batch_population
    summary = await asyncio.to_thread(run_batch_population)
    return {"triggered": True, "summary": summary}


@app.post(
    "/admin/trigger-recharge",
    tags=["Admin"],
    dependencies=[Depends(require_admin_api_key)],
)
async def trigger_recharge():
    """Manually trigger FRC recharge dispatch."""
    from app.processor import process_pending_recharges
    summary = await process_pending_recharges(batch_size=settings.recharge_batch_size)
    return {"triggered": True, "summary": summary}


@app.post(
    "/admin/trigger-status-check",
    tags=["Admin"],
    dependencies=[Depends(require_admin_api_key)],
)
async def trigger_status_check():
    """Manually trigger FRC status check fallback."""
    from app.status_checker import run_status_checks
    summary = await run_status_checks()
    return {"triggered": True, "summary": summary}
