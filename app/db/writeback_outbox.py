import json
import logging
from typing import Any

from app.db.postgres import get_pg_conn

logger = logging.getLogger(__name__)


def record_oracle_writeback_failure(
    *,
    flow_type: str,
    operation: str,
    reference_id: str,
    target_status: str | None,
    payload: dict[str, Any],
    error_detail: str,
) -> None:
    """Persist an Oracle writeback failure for later reconciliation/retry."""
    sql = """
        INSERT INTO public.oracle_writeback_outbox (
            flow_type, operation, reference_id, target_status,
            payload, error_detail
        ) VALUES (%s, %s, %s, %s, %s, %s)
    """
    try:
        with get_pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (
                    flow_type,
                    operation,
                    reference_id,
                    target_status,
                    json.dumps(payload, default=str),
                    error_detail[:4000],
                ))
    except Exception as exc:
        logger.error(
            "oracle_writeback_outbox insert failed flow=%s ref=%s: %s",
            flow_type, reference_id, exc,
        )
