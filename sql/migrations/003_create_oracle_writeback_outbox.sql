-- Durable outbox for Oracle writeback failures.

CREATE TABLE IF NOT EXISTS public.oracle_writeback_outbox (
    id              BIGSERIAL PRIMARY KEY,
    flow_type       VARCHAR(30) NOT NULL,
    operation       VARCHAR(80) NOT NULL,
    reference_id    VARCHAR(100) NOT NULL,
    target_status   VARCHAR(30),
    payload         JSONB NOT NULL,
    error_detail    TEXT,
    attempt_count   INTEGER NOT NULL DEFAULT 0,
    resolved        CHAR(1) NOT NULL DEFAULT 'N' CHECK (resolved IN ('Y', 'N')),
    last_attempt_at TIMESTAMPTZ,
    resolved_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_oracle_writeback_outbox_open
    ON public.oracle_writeback_outbox (resolved, flow_type, created_at)
    WHERE resolved = 'N';
