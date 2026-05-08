"""
app/cleanup/frc_cleanup.py
--------------------------
Handles FRC rows that fall outside the status-checker window.

The status checker (app/status_checker.py) only examines rows whose push_date
is between 2 and 60 minutes ago.  Once push_date > 60 minutes the row is
unreachable by any existing code path and stays stuck at push_flag='P'.

This job runs every 15 minutes.  The default stuck threshold (frc_stuck_minutes=75)
gives a 15-minute buffer beyond the 60-minute status-checker window.

For each stuck row we:
  1. Mark Postgres push_flag → F (permanent failure).
  2. Write BCD → F (general failure) in Oracle.
  3. Insert a CLEANUP row into frc_txn_log for audit.
"""

import asyncio
import logging
from datetime import datetime, timezone

from app.db.oracle import BCD_STATUS_F, update_bcd_status
from app.db.postgres import (
    FLAG_FAILED,
    get_pg_conn,
    insert_txn_log,
    mark_as_failed,
)

logger = logging.getLogger(__name__)


def _fetch_stuck_frc_rows(stuck_minutes: int) -> list[dict]:
    """Return FRC rows that have been at push_flag='P' longer than stuck_minutes."""
    sql = """
        SELECT reqid, caf_serial_no, gsmno, batch_date, pyro_trans_id
        FROM   public.frc_pyro_request_data
        WHERE  push_flag = 'P'
          AND  in_status = 'C'
          AND  push_date < CURRENT_TIMESTAMP - (%(stuck_minutes)s * INTERVAL '1 minute')
    """
    with get_pg_conn() as conn:
        import psycopg2.extras
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, {"stuck_minutes": stuck_minutes})
            return [dict(r) for r in cur.fetchall()]


async def cleanup_stuck_frc_rows(stuck_minutes: int = 75) -> dict:
    """
    Resolve FRC rows stuck at push_flag='P' beyond the status-checker window.
    Returns a summary dict.
    """
    rows = await asyncio.to_thread(_fetch_stuck_frc_rows, stuck_minutes)
    if not rows:
        logger.debug("FRC cleanup: no stuck rows (threshold=%d min)", stuck_minutes)
        return {"frc_stuck_resolved": 0}

    logger.warning(
        "FRC cleanup: found %d stuck row(s) with push_flag=P older than %d min",
        len(rows), stuck_minutes
    )
    resolved = 0
    now = datetime.now(timezone.utc)

    for row in rows:
        reqid  = row["reqid"]
        caf    = row["caf_serial_no"]
        gsmno  = row["gsmno"]
        bd     = row["batch_date"]
        ptxn   = row["pyro_trans_id"]

        remarks = (
            f"Stuck: no callback or status-check result after {stuck_minutes} min. "
            f"pyroTxnId={ptxn}"
        )

        # Postgres: push_flag → F
        await asyncio.to_thread(
            mark_as_failed, reqid, FLAG_FAILED, remarks, None, None
        )

        # Oracle BCD → F
        await asyncio.to_thread(
            update_bcd_status, caf, reqid, BCD_STATUS_F, remarks
        )

        # Audit log
        await asyncio.to_thread(
            insert_txn_log,
            reqid, caf, gsmno, bd, None,
            "CLEANUP", None, None, 1,
            None, None, None, None,
            None, None, ptxn,
            now, now, 0,
            "N", "Y", "StuckRecord", remarks,
        )

        logger.warning(
            "FRC cleanup: reqid=%s caf=%s pyroTxnId=%s — marked F (stuck>%d min)",
            reqid, caf, ptxn, stuck_minutes
        )
        resolved += 1

    summary = {"frc_stuck_resolved": resolved}
    logger.info("FRC cleanup complete — %s", summary)
    return summary