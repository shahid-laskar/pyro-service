-- Allow the FRC stuck-cleanup job to write audit rows to frc_txn_log.

ALTER TABLE public.frc_txn_log
DROP CONSTRAINT IF EXISTS frc_txn_log_stage_chk;

ALTER TABLE public.frc_txn_log
ADD CONSTRAINT frc_txn_log_stage_chk
CHECK (api_stage IN (
    'AUTH', 'REFRESH_TOKEN', 'ACTION_TOKEN',
    'RECHARGE', 'STATUS_CHECK', 'CALLBACK_RECV', 'CLEANUP'
));
