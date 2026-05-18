# Debit Services Test Plan Without AutoFRC

This plan tests only the debit services from this repository:

- `FANCYSALE`
- `SIMSWAP`
- `ESIM`

AutoFRC is assumed to be already running from a separate service. During this test window, do not run FRC batch population, FRC recharge dispatch, FRC status check, or FRC cleanup from this repository.

## Current Code Status

`FANCYSALE` is implemented.

`SIMSWAP` and `ESIM` are registered in the debit service registry, but their adapters are currently stubs:

- `app/debit/services/simswap.py`
- `app/debit/services/esim.py`

Do not set `SIMSWAP_ENABLED=true` or `ESIM_ENABLED=true` until their real fetch, claim, mapping, success writeback, failure writeback, and stuck reset logic is implemented. With the current stub code, enabling either service is expected to fail.

## Isolation Rule

For debit-only testing, run this app with the scheduler disabled and trigger debit jobs manually through the admin API.

Reason: `ENABLE_SCHEDULER=true` starts both FRC scheduler jobs and debit scheduler jobs from `app/scheduler.py`. There is no current config flag that enables only debit schedules while disabling all FRC schedules.

Use this for the debit-only test instance:

```env
ENABLE_SCHEDULER=false
RUN_BATCH_ON_STARTUP=false
RUN_RECHARGE_ON_STARTUP=false
RUN_DEBIT_ON_STARTUP=false
RUN_CLEANUP_ON_STARTUP=false
```

This keeps AutoFRC out of this repository while still allowing manual debit testing through:

```text
POST /admin/trigger-debit/{service_type}
GET  /debit/status
POST /admin/reset-stuck-debit/{service_type}
```

## Pre-Test Checklist

1. Confirm the separate AutoFRC service is healthy and processing FRC normally.
2. Confirm this repository is not the active AutoFRC runner.
3. Back up the current `.env` values before changing flags.
4. Confirm the PostgreSQL debit audit table exists:

```bash
psql -h <pg_host> -U <pg_user> -d <pg_database> -f sql/debit_txn_log_table.sql
```

5. Confirm `ADMIN_API_KEY` is set in `.env`.
6. Confirm `PYRO_BASE_URL` points to the intended Pyro environment.
7. Confirm Oracle and PostgreSQL connectivity from this service.
8. Confirm only controlled test rows are eligible for debit pickup.

## Environment For Debit-Only Test

Use these scheduler flags:

```env
ENABLE_SCHEDULER=false
RUN_BATCH_ON_STARTUP=false
RUN_RECHARGE_ON_STARTUP=false
RUN_DEBIT_ON_STARTUP=false
RUN_CLEANUP_ON_STARTUP=false
```

Use these service flags for the first test pass:

```env
FANCYSALE_ENABLED=true
SIMSWAP_ENABLED=false
ESIM_ENABLED=false
VALIDATE_DISABLED_DEBIT_CREDENTIALS=false
```

Keep FancySale credentials populated:

```env
FANCYSALE_API_KEY=...
FANCYSALE_LOGIN_ID=...
FANCYSALE_PASSWORD=...
FANCYSALE_SECRET_KEY=...
FANCYSALE_BATCH_SIZE=1
```

Use `FANCYSALE_BATCH_SIZE=1` for the first live test so only one Oracle row is claimed and debited. Increase it only after the single-row test passes.

## Start Debit-Only Instance

Local:

```powershell
.\.venv\Scripts\Activate.ps1
uvicorn main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips "*"
```

Docker:

```bash
docker compose build
docker compose up -d
docker compose logs -f frc-recharge
```

Health check:

```bash
curl http://localhost:8000/health
```

If Docker maps the app to another host port in your deployment, use that host port instead.

## Confirm AutoFRC Is Not Running Here

Check logs after startup. Expected:

- No scheduler startup message, because `ENABLE_SCHEDULER=false`.
- No FRC batch population job.
- No FRC recharge dispatch job.
- No FRC status check job.
- No FRC stuck cleanup job.

Check the API:

```bash
curl http://localhost:8000/debit/status
```

Expected:

- `FANCYSALE` shows `enabled: true`.
- `SIMSWAP` shows `enabled: false`.
- `ESIM` shows `enabled: false`.
- FancySale token should be present after startup auth if credentials are valid.

## FancySale Test

### 1. Prepare One Oracle Test Row

Prepare or identify exactly one controlled row in:

```text
CAF_ADMIN.VANITYSALE_FRANCH_DATA
```

The row should have:

- `CAF_ENTRY_DONE` in `N`, `QM`, or `QB`
- valid `CTOPUPNO`
- valid `FANCY_NO`
- valid `AMOUNT`
- valid encrypted `MPIN`
- correct `MPIN_LENGTH`
- unique `SS_REQUEST_ID`

Pre-check:

```sql
SELECT REFID, CTOPUPNO, FANCY_NO, AMOUNT, MPIN_LENGTH, SS_REQUEST_ID,
       CAF_ENTRY_DONE, PYRO_REMARKS, TRANSACTION_ID, PROCESSED_SM
FROM CAF_ADMIN.VANITYSALE_FRANCH_DATA
WHERE REFID = :refid;
```

### 2. Trigger FancySale Manually

```bash
curl -X POST http://localhost:8000/admin/trigger-debit/FANCYSALE \
  -H "X-Admin-API-Key: <admin_api_key>"
```

Expected API response:

```json
{
  "triggered": true,
  "summary": {
    "service_type": "FANCYSALE",
    "processed": 1,
    "success": 1,
    "failed": 0
  }
}
```

If the test row is expected to fail, `failed` should be `1` and Oracle should move the row to `R`.

### 3. Verify Oracle Writeback

For success:

```sql
SELECT REFID, CAF_ENTRY_DONE, TRANSACTION_ID, PYRO_REMARKS, PROCESSED_SM
FROM CAF_ADMIN.VANITYSALE_FRANCH_DATA
WHERE REFID = :refid;
```

Expected:

- `CAF_ENTRY_DONE = 'Y'`
- `TRANSACTION_ID` contains the Pyro transaction id
- `PYRO_REMARKS` contains success details
- `PROCESSED_SM = 'Y'`

For failure:

```sql
SELECT REFID, CAF_ENTRY_DONE, PYRO_REMARKS
FROM CAF_ADMIN.VANITYSALE_FRANCH_DATA
WHERE REFID = :refid;
```

Expected:

- `CAF_ENTRY_DONE = 'R'`
- `PYRO_REMARKS` contains the Pyro or validation failure reason

### 4. Verify PostgreSQL Audit Log

```sql
SELECT service_type, oracle_ref_id, client_id, source_msisdn, dest_msisdn,
       amount, api_stage, response_http_code, pyro_status_code,
       pyro_status_text, pyro_txn_id, is_success, is_perm_failure,
       error_class, created_at
FROM public.debit_txn_log
WHERE service_type = 'FANCYSALE'
  AND oracle_ref_id = '<refid>'
ORDER BY created_at DESC;
```

Expected for success:

- one `DEBIT` audit row
- `is_success = 'Y'`
- Pyro transaction id is recorded

Expected for failure:

- one `DEBIT` audit row
- `is_success = 'N'`
- failure reason is visible in response or error fields

### 5. Repeat With Controlled Negative Cases

Run one case at a time with `FANCYSALE_BATCH_SIZE=1`.

Recommended cases:

- valid row: should become `Y`
- invalid or missing MPIN: should become `R`
- MPIN length mismatch: should become `R`
- insufficient wallet balance: should become `R` or the expected Pyro failure state
- no eligible rows: API summary should show `processed: 0`

### 6. Stuck Row Reset Test

Only run this on a controlled test row.

Create or identify a row stuck in `P` with `CAF_ENTRY_DATE` older than the threshold, then run:

```bash
curl -X POST "http://localhost:8000/admin/reset-stuck-debit/FANCYSALE?stuck_minutes=10" \
  -H "X-Admin-API-Key: <admin_api_key>"
```

Expected:

- API returns `rows_reset >= 1`
- Oracle row moves from `P` back to `N`
- `PYRO_REMARKS = 'Reset: stuck in processing state'`

Do not use `stuck_minutes=0` except during controlled recovery, because it resets all processing rows for that service.

## SimSwap Test Plan

Do not enable this in the current code until `SimswapAdapter` is implemented.

Before enabling:

1. Confirm the Oracle source table and primary key/reference column.
2. Confirm eligible source statuses.
3. Confirm processing, success, and failure status writeback values.
4. Confirm source MSISDN, destination MSISDN, amount, MPIN, client id, and remarks mappings.
5. Implement:
   - `fetch_and_claim`
   - `map_to_pyro_params`
   - `get_record_ref`
   - `mark_success`
   - `mark_failed`
   - `reset_stuck_processing`
6. Add or update tests for claim, mapping, success writeback, failure writeback, and stuck reset.

After implementation, test with:

```env
ENABLE_SCHEDULER=false
SIMSWAP_ENABLED=true
FANCYSALE_ENABLED=false
ESIM_ENABLED=false
VALIDATE_DISABLED_DEBIT_CREDENTIALS=false
```

Trigger manually:

```bash
curl -X POST http://localhost:8000/admin/trigger-debit/SIMSWAP \
  -H "X-Admin-API-Key: <admin_api_key>"
```

Validate:

- API summary counts
- Oracle claim and final writeback
- PostgreSQL `public.debit_txn_log` rows with `service_type = 'SIMSWAP'`
- no FRC logs or FRC table changes from this repository

## ESIM Test Plan

Do not enable this in the current code until `EsimAdapter` is implemented.

Before enabling:

1. Confirm the Oracle source table and primary key/reference column.
2. Confirm eligible source statuses.
3. Confirm processing, success, and failure status writeback values.
4. Confirm source MSISDN, destination MSISDN, amount, MPIN, client id, and remarks mappings.
5. Implement:
   - `fetch_and_claim`
   - `map_to_pyro_params`
   - `get_record_ref`
   - `mark_success`
   - `mark_failed`
   - `reset_stuck_processing`
6. Add or update tests for claim, mapping, success writeback, failure writeback, and stuck reset.

After implementation, test with:

```env
ENABLE_SCHEDULER=false
ESIM_ENABLED=true
FANCYSALE_ENABLED=false
SIMSWAP_ENABLED=false
VALIDATE_DISABLED_DEBIT_CREDENTIALS=false
```

Trigger manually:

```bash
curl -X POST http://localhost:8000/admin/trigger-debit/ESIM \
  -H "X-Admin-API-Key: <admin_api_key>"
```

Validate:

- API summary counts
- Oracle claim and final writeback
- PostgreSQL `public.debit_txn_log` rows with `service_type = 'ESIM'`
- no FRC logs or FRC table changes from this repository

## Regression Checks Before Re-Enabling AutoFRC Here

Before turning FRC scheduler behavior back on in this repository, confirm:

1. No unexpected rows were created or updated in `public.frc_pyro_request_data`.
2. No unexpected rows were created in `public.frc_txn_log`.
3. No unexpected Oracle BCD rows were claimed or updated by this repository.
4. All debit test rows reached expected terminal states.
5. `public.debit_txn_log` has complete audit records for each debit test.
6. Logs show no repeated debit exceptions.
7. SimSwap and ESIM remain disabled unless their adapters are fully implemented and tested.

Useful FRC no-change checks:

```sql
SELECT push_flag, COUNT(*)
FROM public.frc_pyro_request_data
WHERE updated_ts >= NOW() - INTERVAL '1 day'
GROUP BY push_flag
ORDER BY push_flag;
```

```sql
SELECT api_stage, COUNT(*)
FROM public.frc_txn_log
WHERE logged_at >= NOW() - INTERVAL '1 day'
GROUP BY api_stage
ORDER BY api_stage;
```

## Re-Enable AutoFRC From This Repository

Only after debit testing is complete, restore the intended scheduler flags.

Example:

```env
ENABLE_SCHEDULER=true
RUN_BATCH_ON_STARTUP=false
RUN_RECHARGE_ON_STARTUP=false
RUN_DEBIT_ON_STARTUP=false
RUN_CLEANUP_ON_STARTUP=true
```

Keep startup money-moving jobs disabled unless there is a specific operational reason to run them immediately on boot.

Restart the service, then verify:

```bash
curl http://localhost:8000/health
curl http://localhost:8000/debit/status
```

Monitor logs after restart to confirm only the intended scheduled jobs are active.

## Go/No-Go Criteria

Go:

- FancySale single-row success test passes.
- FancySale negative cases write expected failure states.
- FancySale audit logs are complete.
- No FRC activity occurs from this repository during debit-only testing.
- SimSwap and ESIM remain disabled, or their adapters are implemented and pass the same debit test pattern.

No-go:

- Any unexpected FRC row changes are seen from this repository.
- Debit rows remain stuck in `P` without a known reason.
- Pyro success occurs but Oracle writeback fails.
- Audit log is missing for any Pyro debit attempt.
- SimSwap or ESIM is enabled while still using stub adapter code.
