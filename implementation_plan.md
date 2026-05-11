# Implementation Plan for Production Readiness

This file converts the issues in `issues.md` into an implementation plan that can be reviewed before code changes begin.

## Goals

1. Make the service safer for production financial processing.
2. Fix known runtime bugs and state inconsistencies.
3. Make scheduler behavior explicit and predictable.
4. Improve configuration, testing, and operational recovery.
5. Keep implementation incremental so each phase can be reviewed and tested.

## Phase 1: Security and Access Control

Priority: Critical

### 1.1 Protect admin endpoints

Affected files:

- `main.py`
- `app/debit/router.py`
- `app/config.py`
- `.env.example`

Implementation:

1. Add `admin_api_key: str = ""` to `Settings`.
2. Create a FastAPI dependency that checks `X-Admin-API-Key`.
3. Apply it to all `/admin/*` endpoints.
4. If `ADMIN_API_KEY` is empty in production, fail startup or log a critical warning.
5. Update `.env.example` with `ADMIN_API_KEY=change_me`.

Acceptance criteria:

- Admin endpoints return `401` or `403` without a valid key.
- Admin endpoints still work with the correct key.
- `/health` remains public.
- `/callback/recharge` remains reachable by Pyro, but will be handled in the next item.

### 1.2 Verify callback authenticity and payload consistency

Affected files:

- `app/callback.py`
- `app/db/postgres.py`
- `app/config.py`
- `.env.example`

Implementation:

1. Add optional `callback_secret: str = ""` to settings.
2. If configured, require callback requests to include `X-Callback-Secret` matching the setting.
3. Extend `find_row_by_pyro_trans_id()` to return `client_txn_id`, `gsmno`, and `frcamt`.
4. In callback handler, validate callback values against stored row:
   - `clientTxnId` matches stored `client_txn_id` when present.
   - `destMsisdn` matches stored `gsmno` when present.
   - `amount` matches stored `frcamt` when present.
5. If validation fails, log warning, insert audit if safe, and do not mark row success/failure.

Acceptance criteria:

- Forged/mismatched callback cannot update final state.
- Valid callback still marks success/failure.
- Duplicate callback still remains idempotent.

## Phase 2: Immediate Runtime Bug Fixes

Priority: High

### 2.1 Fix `CLEANUP` audit-stage schema mismatch

Affected files:

- `sql/create_tables.sql`
- new migration file under `sql/migrations/`

Implementation:

1. Update `frc_txn_log_stage_chk` in `sql/create_tables.sql` to allow `CLEANUP`.
2. Create migration file, for example:
   - `sql/migrations/001_allow_cleanup_frc_txn_log_stage.sql`
3. Migration should drop and recreate the check constraint safely.

Acceptance criteria:

- `app/cleanup/frc_cleanup.py` can insert cleanup audit rows without constraint failure.
- New environments created from `sql/create_tables.sql` are correct.

### 2.2 Fix status checker double increment for `901`

Affected file:

- `app/status_checker.py`

Implementation:

1. Remove the second `async_update_status_check_attempt(reqid)` inside the `status_code == 901` branch.
2. Keep the initial increment at the start of the row processing.

Acceptance criteria:

- One status-check attempt increments count by exactly one.

### 2.3 Fix status checker PostgreSQL/Oracle state mismatch

Affected file:

- `app/status_checker.py`

Problem:

Unknown status currently marks PostgreSQL retry (`E`) but Oracle failed (`F`).

Implementation:

1. Add config setting `status_check_max_attempts: int = 5`.
2. For unknown status codes:
   - If attempts are below max, keep PostgreSQL retry/wait state and keep Oracle as `NR` or `W`.
   - If max attempts reached, mark PostgreSQL `F` and Oracle `F`.
3. Update logs to clearly state retry vs final failure.

Acceptance criteria:

- PostgreSQL and Oracle agree on whether a row is final failed.
- Unknown status does not prematurely mark Oracle failed while PostgreSQL retries.

## Phase 3: Scheduler and Configuration Alignment

Priority: High

### 3.1 Make startup job execution configurable

Affected files:

- `app/config.py`
- `app/scheduler.py`
- `.env.example`
- `README.md`

Implementation:

Add settings:

```env
RUN_BATCH_ON_STARTUP=false
RUN_RECHARGE_ON_STARTUP=false
RUN_DEBIT_ON_STARTUP=false
RUN_CLEANUP_ON_STARTUP=true
```

Use these settings to decide whether each job gets `next_run_time=now`.

Acceptance criteria:

- Restarting service does not trigger money-moving jobs unless explicitly configured.
- Cleanup can still run on startup if configured.

### 3.2 Align batch population schedule with config

Affected files:

- `app/config.py`
- `app/scheduler.py`
- `.env.example`
- `README.md`

Implementation option A: keep hourly schedule.

1. Replace unused `BATCH_POPULATION_HOUR` and `BATCH_POPULATION_MINUTE` with `BATCH_POPULATION_INTERVAL_MINUTES=60`.
2. Use `IntervalTrigger(minutes=settings.batch_population_interval_minutes)`.

Implementation option B: use daily cron schedule.

1. Use existing `BATCH_POPULATION_HOUR` and `BATCH_POPULATION_MINUTE`.
2. Replace interval trigger with `CronTrigger(hour=..., minute=...)`.

Recommended default:

- Use interval setting if current runtime expectation is hourly.
- Remove unused daily settings to avoid confusion.

Acceptance criteria:

- Scheduler behavior matches `.env.example` and README.

### 3.3 Complete `.env.example`

Affected files:

- `.env.example`
- `app/config.py`

Implementation:

1. Add missing settings for FancySale, SimSwap, ESIM, cleanup, admin auth, callback secret, and scheduler startup flags.
2. Remove unused `PYRO_MPIN` unless code is intentionally updated to use it.
3. Keep placeholders safe and explicit.

Acceptance criteria:

- A new developer can copy `.env.example` and see every configurable field used by `Settings`.

## Phase 4: Duplicate Processing Protection

Priority: Critical if more than one instance can run

### 4.1 Add FRC row claiming

Affected files:

- `app/db/postgres.py`
- `app/processor.py`
- `sql/create_tables.sql`
- migration file

Problem:

FRC rows are selected but not atomically claimed. Multiple processors can pick the same row.

Implementation approach:

1. Add claim fields to `frc_pyro_request_data`:
   - `claim_id VARCHAR(64)`
   - `claimed_at TIMESTAMPTZ`
   - `claim_expires_at TIMESTAMPTZ`
2. Replace `fetch_pending_rows()` with atomic claim function using a transaction and `FOR UPDATE SKIP LOCKED`.
3. Only process rows returned by the claim query.
4. Clear claim fields when row becomes terminal or retryable.
5. Add cleanup for expired claims.

Acceptance criteria:

- Two processors cannot claim the same row at the same time.
- Expired claims can be retried.
- Single-instance behavior remains unchanged from operator perspective.

### 4.2 Enforce single scheduler instance until claim is complete

Affected files:

- `README.md`
- deployment docs

Implementation:

1. Document `--workers 1` and one container replica as mandatory until row claiming is deployed.
2. Optionally add startup warning if multiple workers are detected.

Acceptance criteria:

- Production deployment guidance clearly warns against horizontal scaling before claims are implemented.

## Phase 5: Retry Semantics Cleanup

Priority: Medium/High

### 5.1 Clarify `retry_count` and `max_retries`

Affected files:

- `app/db/postgres.py`
- `app/processor.py`
- `README.md`

Implementation:

1. Decide whether `max_retries` means total attempts or additional retries.
2. Rename variables in code comments/logs to match behavior.
3. Change `fetch_pending_rows()` condition from `retry_count <= max_retries` to `retry_count < max_retries` if max means total retryable attempts.
4. Ensure final failed attempt is represented accurately.

Acceptance criteria:

- A row gets exactly the documented number of attempts.
- Logs and DB fields are not misleading.

### 5.2 Add status-check max attempts

Affected files:

- `app/status_checker.py`
- `app/config.py`
- `.env.example`

Implementation:

1. Add `STATUS_CHECK_MAX_ATTEMPTS=5`.
2. Stop checking indefinitely for unknown/not-found statuses after the max.
3. Mark both PostgreSQL and Oracle final failed only after max is reached.

Acceptance criteria:

- Rows cannot stay in repeated status-check loop forever.
- Final state is consistent in both databases.

## Phase 6: Oracle Writeback Reliability

Priority: Medium/High

### 6.1 Add writeback failure outbox

Affected files:

- new SQL migration
- new module, for example `app/db/writeback_outbox.py`
- `app/db/oracle.py`
- `app/debit/services/fancysale.py`
- `app/scheduler.py`

Problem:

Oracle writeback failures are logged as non-fatal. This can leave PostgreSQL/Pyro and Oracle inconsistent.

Implementation:

1. Create PostgreSQL table `oracle_writeback_outbox`.
2. When an Oracle writeback fails, insert a durable outbox row.
3. Add scheduled retry job to replay failed writebacks.
4. Mark outbox row success/failure with attempt count and last error.
5. Add admin endpoint to retry outbox manually.

Acceptance criteria:

- Failed Oracle writebacks are not lost.
- Operators can see and retry unresolved writebacks.

### 6.2 Add reconciliation queries/docs

Affected files:

- `README.md`
- maybe `sql/reconciliation.sql`

Implementation:

Add SQL queries to find:

- FRC final in PostgreSQL but not final in Oracle.
- FancySale Pyro success in audit log but Oracle row not `Y`.

Acceptance criteria:

- Operators have documented recovery visibility.

## Phase 7: Debit Service Safety

Priority: Medium

### 7.1 Fail startup if unimplemented adapters are enabled

Affected files:

- `app/debit/services/simswap.py`
- `app/debit/services/esim.py`
- `app/debit/services/registry.py`
- `main.py`

Implementation:

1. Add adapter property such as `implemented = False` for stubs.
2. During startup, if any enabled service has `implemented = False`, raise a clear startup error.

Acceptance criteria:

- `SIMSWAP_ENABLED=true` or `ESIM_ENABLED=true` cannot silently create recurring scheduler failures.

### 7.2 Authenticate only enabled debit services by default

Affected files:

- `main.py`
- `app/debit/token_managers.py`
- `app/config.py`

Implementation:

1. Add `VALIDATE_DISABLED_DEBIT_CREDENTIALS=false` setting.
2. On startup, authenticate enabled services only unless validation setting is true.

Acceptance criteria:

- Disabled service credentials are not required for normal startup.

## Phase 8: Pyro Client and Secret Hygiene

Priority: Medium

### 8.1 Standardize Pyro response parsing

Affected files:

- `app/pyro_client.py`
- possibly `app/auth/token_manager.py`
- `app/debit/pyro_client.py`

Implementation:

1. Try plain JSON first.
2. Fall back to decrypt and parse JSON.
3. Log accurate messages.
4. Keep raw response logs truncated.

Acceptance criteria:

- Response parsing behavior is consistent across FRC, auth, and debit clients.

### 8.2 Separate MPIN at-rest encryption key

Affected files:

- `app/config.py`
- `app/batch/populator.py`
- `app/processor.py`
- `.env.example`

Implementation:

1. Add optional `MPIN_ENCRYPTION_KEY`.
2. If absent, fall back to `PYRO_SECRET_KEY` for backward compatibility.
3. Use the MPIN key for encrypting/decrypting stored FRC MPINs.
4. Document rotation considerations.

Acceptance criteria:

- New deployments can use separate API and at-rest encryption secrets.
- Existing deployments do not break if the new key is absent.

## Phase 9: Tests

Priority: High

### 9.1 Add pytest foundation

Affected files:

- `requirements.txt`
- new `tests/` directory

Implementation:

1. Add `pytest` and `pytest-asyncio`.
2. Add test structure.
3. Mock external dependencies.

Minimum tests:

- Encryption round trip.
- Pyro response parsing plain JSON and encrypted fallback. first encrypted, then plain json fallback
- Callback validation and idempotency.
- Status checker success/failure/901/unknown behavior.
- Cleanup uses allowed audit stage.
- FancySale MPIN validation.
- Admin auth dependency.

Acceptance criteria:

- `pytest` runs locally without real Oracle, PostgreSQL, or Pyro.

## Phase 10: Migrations and Observability

Priority: Medium

### 10.1 Add migration folder and conventions

Affected files:

- `sql/migrations/`
- `README.md`

Implementation:

1. Create `sql/migrations/`.
2. Add numbered migration files for schema changes.
3. Optionally add `schema_migrations` table.
4. Document how to apply migrations.

Acceptance criteria:

- Future schema changes are versioned and reviewable.

### 10.2 Add readiness endpoint

Affected files:

- `main.py`
- DB modules

Implementation:

1. Keep `/health` lightweight.
2. Add `/ready` that checks DB pools and possibly token availability.
3. Do not expose secrets.

Acceptance criteria:

- Load balancer/container can use `/health` for process liveness.
- Operators can use `/ready` for dependency status.

### 10.3 Add metrics later

Implementation options:

- Prometheus endpoint.
- Structured JSON logs.
- Scheduled DB checks plus alerting.

Initial metrics to track:

- FRC rows inserted.
- FRC recharge success/failure/retry counts.
- Callback count.
- Status-check outcomes.
- Debit success/failure counts.
- Pyro timeout count.
- Rows stuck in `P`.

## Phase 11: Documentation and Cleanup

Priority: Low/Medium

### 11.1 Update docs after implementation

Affected files:

- `README.md`
- `issues.md`
- this file

Implementation:

1. Update README with actual implemented behavior.
2. Mark completed issues in `issues.md`.
3. Keep this plan updated if scope changes.

### 11.2 Clean encoding artifacts

Affected files:

- Python comments
- SQL comments

Implementation:

1. Replace mojibake/decorative comments with plain ASCII comments.
2. Avoid changing runtime strings unless necessary.

### 11.3 Remove or mark legacy duplicate modules

Affected directories:

- `batch/`
- `recharge/`

Implementation:

1. Confirm whether they are imported anywhere.
2. If unused, remove them or move to `legacy/`.
3. If retained, add a clear note.

## Proposed Execution Order

1. Phase 1: security and callback validation.
2. Phase 2: runtime bug fixes.
3. Phase 3: scheduler and config alignment.
4. Phase 4: duplicate-processing protection.
5. Phase 5: retry semantics.
6. Phase 7: debit service safety.
7. Phase 8: Pyro parsing and secret hygiene.
8. Phase 9: tests.
9. Phase 10: migrations and observability.
10. Phase 6: Oracle writeback outbox, if the team approves schema expansion.
11. Phase 11: documentation and cleanup.

## Review Questions Before Implementation

1. Should FRC batch population remain hourly, or should it run once daily at configured hour/minute? hourly
2. Should startup execution of recharge/debit jobs default to disabled in production? no, only for development
3. What callback verification method does Pyro support: shared secret header, signature, source IP allowlist, or none? source IP allowlist, do we require to add shared-secret-header?
4. Are multiple container replicas planned, or is single-instance deployment acceptable for now? Single
5. Should Oracle writeback outbox be implemented now, or after the immediate security/runtime fixes?
not required
## Implementation Progress

Implemented items from this plan have been applied in code:

- Admin API-key protection.
- Optional callback shared-secret validation.
- Callback payload consistency checks.
- Cleanup audit-stage migration.
- Scheduler startup toggles and batch interval config.
- Status checker attempt/state fixes.
- FRC row claiming with claim timeout fields.
- SimSwap/ESIM enabled-stub startup failure.
- Disabled debit credential auth skip.
- Separate optional FRC MPIN at-rest encryption key.
- Oracle writeback outbox recording.
- `/ready` endpoint.
- Initial pytest tests.

Remaining follow-up work is tracked in `issues.md` under "Still requiring follow-up".
