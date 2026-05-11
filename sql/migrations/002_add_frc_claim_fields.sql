-- Add FRC row-claim fields for safe pickup under concurrent processors.

ALTER TABLE public.frc_pyro_request_data
ADD COLUMN IF NOT EXISTS claim_id VARCHAR(64),
ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ,
ADD COLUMN IF NOT EXISTS claim_expires_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_frc_pyro_claim
    ON public.frc_pyro_request_data (claim_expires_at)
    WHERE claim_id IS NOT NULL;
