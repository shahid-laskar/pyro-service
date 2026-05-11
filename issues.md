# Codebase Issues and Production-Readiness Resolutions

This file lists issues found by reviewing the current codebase. Each item includes impact and a practical resolution.

## Implementation Status

Implemented in the current pass:

- Admin endpoints now require `X-Admin-API-Key`.
- Callback endpoint supports optional `X-Callback-Secret`.
- Callback payload is validated against stored `clientTxnId`, `gsmno`, and `frcamt` before state changes.
- `CLEANUP` is allowed in `frc_txn_log` via updated schema and migration.
- Status checker no longer double-increments `901` attempts.
- Unknown status-check results no longer mark Oracle failed while PostgreSQL is retrying/waiting.
- Scheduler startup execution is configurable.
- Batch population interval is configurable with `BATCH_POPULATION_INTERVAL_MINUTES`.
- `.env.example` now includes current settings and removed unused `PYRO_MPIN`.
- SimSwap/ESIM enabled stubs fail startup instead of repeatedly failing in scheduler.
- Disabled debit credentials are skipped by default.
- FRC pending rows are atomically claimed with `FOR UPDATE SKIP LOCKED` and claim timeout fields.
- FRC MPIN at-rest encryption can use `MPIN_ENCRYPTION_KEY` separate from `PYRO_SECRET_KEY`.
- FRC Pyro response parsing now tries plain JSON first, then encrypted fallback.
- A lightweight `/ready` endpoint was added.
- Oracle writeback failures are recorded in `oracle_writeback_outbox`.
- Initial pytest tests were added for encryption and Pyro response parsing.

Still requiring follow-up:

- Implement full SimSwap and ESIM adapters when table mappings are confirmed.
- Add a retry/replay worker for `oracle_writeback_outbox`; current implementation records failures durably.
- Add complete tests for DB-heavy paths using mocks.
- Add metrics/alerts.
- Clean mojibake comments and remove/mark legacy duplicate modules.
## Severity Levels

| Severity | Meaning |
|---|---|
| Critical | Can cause duplicate money movement, public abuse, data loss, or failed production deployment. |
| High | Can cause incorrect processing, stuck records, or serious operational risk. |
| Medium | Can cause confusion, maintenance burden, incomplete observability, or environment-specific failures. |
| Low | Cleanup, consistency, documentation, or quality improvement. |

## 1. Admin endpoints are unauthenticated

Severity: Critical

Affected files:

- `main.py`
- `app/debit/router.py`

Problem:

The service exposes powerful admin endpoints without any authentication in application code:

- `/admin/trigger-batch-population`
- `/admin/trigger-recharge`
- `/admin/trigger-status-check`
- `/admin/trigger-frc-stuck-cleanup`
- `/admin/trigger-debit/{service_type}`
- `/admin/reset-stuck-debit/{service_type}`

Anyone who can reach these endpoints can trigger financial processing or reset processing states.

Impact:

- Duplicate or unauthorized recharge/debit attempts.
- Operational disruption.
- Unauthorized stuck-row reset.
- Possible financial exposure.

Resolution:

Implement one or more controls:

1. Add API-key authentication for all admin endpoints.
2. Restrict admin endpoints at reverse proxy/firewall level to trusted internal IPs.
3. Keep callback endpoint public only if Pyro needs to reach it.
4. Add request logging with caller IP and endpoint path.

Suggested implementation:

- Add `ADMIN_API_KEY` to settings.
- Create a FastAPI dependency that validates `X-Admin-API-Key`.
- Apply that dependency to all admin routes.

## 2. Cleanup job writes `CLEANUP` to `frc_txn_log`, but SQL check constraint does not allow it

Severity: High

Affected files:

- `app/cleanup/frc_cleanup.py`
- `sql/create_tables.sql`

Problem:

`cleanup_stuck_frc_rows()` calls `insert_txn_log()` with:

```text
api_stage = "CLEANUP"
```

But `frc_txn_log_stage_chk` in `sql/create_tables.sql` allows only:

```text
AUTH, REFRESH_TOKEN, ACTION_TOKEN, RECHARGE, STATUS_CHECK, CALLBACK_RECV
```

Impact:

- Cleanup audit insert fails.
- The service logs the failure as non-fatal, so the cleanup may still mark rows failed, but audit history is missing.
- Operators may not see why a row was automatically failed.

Resolution:

Update the SQL constraint to include `CLEANUP`.

Suggested migration:

```sql
ALTER TABLE public.frc_txn_log
DROP CONSTRAINT IF EXISTS frc_txn_log_stage_chk;

ALTER TABLE public.frc_txn_log
ADD CONSTRAINT frc_txn_log_stage_chk
CHECK (api_stage IN (
    'AUTH', 'REFRESH_TOKEN', 'ACTION_TOKEN',
    'RECHARGE', 'STATUS_CHECK', 'CALLBACK_RECV', 'CLEANUP'
));
```

Also update `sql/create_tables.sql` so new environments are correct.

## 3. Scheduler ignores configured FRC batch hour/minute

Severity: High

Affected files:

- `app/config.py`
- `app/scheduler.py`
- `.env.example`

Problem:

Settings exist:

```text
BATCH_POPULATION_HOUR
BATCH_POPULATION_MINUTE
```

But `app/scheduler.py` schedules batch population with:

```python
IntervalTrigger(hours=1)
```

and runs immediately on startup.

Impact:

- Operators may expect a daily 07:00 batch but code runs hourly.
- Startup can trigger batch processing unexpectedly.
- Operational documentation and runtime behavior can diverge.

Resolution:

Choose the intended behavior and make code/config/docs consistent.

If hourly is intended:

- Remove `BATCH_POPULATION_HOUR` and `BATCH_POPULATION_MINUTE` from config and `.env.example`.
- Add `BATCH_POPULATION_INTERVAL_MINUTES` instead.

If daily is intended:

- Replace `IntervalTrigger(hours=1)` with `CronTrigger(hour=settings.batch_population_hour, minute=settings.batch_population_minute)`.
- Decide whether startup immediate run should remain configurable.

Suggested production-ready option:

- Add `BATCH_POPULATION_RUN_ON_STARTUP=false`.
- Use cron schedule for production.
- Keep manual admin trigger for emergency runs.

## 4. Scheduler runs financial jobs immediately on startup

Severity: High

Affected file:

- `app/scheduler.py`

Problem:

The following jobs use `next_run_time=now`:

- FRC batch population
- FRC recharge dispatch
- enabled debit services
- stuck cleanup

Impact:

- Restarting the service can trigger processing immediately.
- During deployment, jobs may run before operators are ready.
- If a bad config is deployed, the service may process before being stopped.

Resolution:

Make startup execution explicit and configurable.

Suggested settings:

```env
RUN_BATCH_ON_STARTUP=false
RUN_RECHARGE_ON_STARTUP=false
RUN_DEBIT_ON_STARTUP=false
RUN_CLEANUP_ON_STARTUP=true
```

Use those settings when setting `next_run_time`.

## 5. SimSwap and ESIM adapters are registered but not implemented

Severity: High

Affected files:

- `app/debit/services/simswap.py`
- `app/debit/services/esim.py`
- `app/debit/services/registry.py`
- `app/scheduler.py`

Problem:

SimSwap and ESIM adapters raise `NotImplementedError` when enabled.

Impact:

- Setting `SIMSWAP_ENABLED=true` or `ESIM_ENABLED=true` creates runtime failures.
- Scheduler catches and logs exceptions, but jobs will keep failing repeatedly.

Resolution:

Before enabling either service:

1. Confirm Oracle table names and columns.
2. Implement `fetch_and_claim()`.
3. Implement `map_to_pyro_params()`.
4. Implement `mark_success()` and `mark_failed()`.
5. Implement `reset_stuck_processing()`.
6. Add tests.
7. Add deployment documentation.

Short-term safety improvement:

- Fail startup if an unimplemented adapter is enabled, instead of only logging a warning.

## 6. `.env.example` is incomplete and contains unused variable

Severity: High

Affected files:

- `.env.example`
- `app/config.py`

Problem:

`.env.example` does not include all settings used by `app/config.py`, including debit credentials and cleanup thresholds.

It includes `PYRO_MPIN`, which is not used by `Settings`.

Impact:

- New deployments may miss required/important variables.
- Operators may set `PYRO_MPIN` expecting it to be used.
- Debit configuration is easy to miss.

Resolution:

Update `.env.example` to include:

```env
FANCYSALE_API_KEY=
FANCYSALE_LOGIN_ID=
FANCYSALE_PASSWORD=
FANCYSALE_SECRET_KEY=
FANCYSALE_ENABLED=true
FANCYSALE_BATCH_SIZE=200
FANCYSALE_INTERVAL_MINUTES=30
FANCYSALE_STUCK_MINUTES=10

SIMSWAP_API_KEY=
SIMSWAP_LOGIN_ID=
SIMSWAP_PASSWORD=
SIMSWAP_SECRET_KEY=
SIMSWAP_ENABLED=false

ESIM_API_KEY=
ESIM_LOGIN_ID=
ESIM_PASSWORD=
ESIM_SECRET_KEY=
ESIM_ENABLED=false

FRC_STUCK_MINUTES=75
```

Remove `PYRO_MPIN` unless it is intentionally added to config and used.

## 7. Current `.env` appears to exist in the repository workspace

Severity: Critical if committed or shared

Affected files:

- `.env`
- `.gitignore`

Problem:

A real `.env` file exists in the working directory. It may contain secrets.

Impact:

- Credentials may be leaked if committed, copied, or shared.
- Pyro, Oracle, and PostgreSQL credentials are high-value secrets.

Resolution:

1. Confirm `.env` is ignored by Git.
2. Confirm it was never committed in history.
3. If it was committed, rotate all exposed credentials.
4. Keep only `.env.example` in the repository.

Useful commands:

```bash
git status --short
git ls-files .env
git log --all -- .env
```

## 8. No automated test suite for core money-moving behavior

Severity: High

Affected area:

- Entire service

Problem:

The repository has manual scripts such as `test_token.py`, `test_fetch.py`, and `test_single_recharge.py`, but no structured automated tests.

Impact:

- Refactors can break recharge/debit behavior unnoticed.
- Retry, idempotency, and callback behavior are hard to verify safely.
- Production readiness is weak for financial processing.

Resolution:

Add a real test suite with `pytest`.

Minimum tests:

- Encryption round trip.
- Token response parsing.
- FRC permanent vs retryable status handling.
- Callback idempotency.
- Status-check outcomes.
- Batch population skip/insert behavior.
- FancySale MPIN validation.
- FancySale success/failure writeback.
- Stuck cleanup behavior.

Use mocks for Oracle, PostgreSQL, and Pyro HTTP calls.

## 9. FRC transaction log comments/schema mention auth stages, but auth calls are not logged

Severity: Medium

Affected files:

- `sql/create_tables.sql`
- `app/auth/token_manager.py`

Problem:

The SQL comments and check constraint include `AUTH`, `REFRESH_TOKEN`, and `ACTION_TOKEN`, but `PyroAuthService` does not insert those calls into `frc_txn_log`.

Impact:

- Operators may expect token API audit records that do not exist.
- Authentication failures are only visible in application logs, not database audit trail.

Resolution:

Either:

1. Implement auth audit logging, or
2. Remove auth stages from comments and constraints if DB audit is intentionally limited to transaction flows.

Production recommendation:

- Log auth attempts to a separate operational audit table or structured logs.
- Do not store token values.

## 10. FRC status checker increments `status_check_count` twice for Pyro code `901`

Severity: Medium

Affected file:

- `app/status_checker.py`

Problem:

At the start of each row, code calls:

```python
await async_update_status_check_attempt(reqid)
```

Inside the `status_code == 901` branch, it calls the same function again.

Impact:

- `status_check_count` becomes inaccurate for `901` responses.
- Operators may think more status checks happened than actually did.
- Any future max-status-check logic would behave incorrectly.

Resolution:

Remove the second increment inside the `901` branch.

## 11. FRC status checker marks unknown status as retry but updates Oracle BCD to failed

Severity: High

Affected file:

- `app/status_checker.py`

Problem:

For unknown status codes, code does:

```python
await async_mark_as_failed(reqid, FLAG_RETRY, ...)
await update_bcd_status(..., BCD_STATUS_F, ...)
```

PostgreSQL says retryable (`E`) while Oracle says failed (`F`).

Impact:

- Cross-database state inconsistency.
- Operators may see Oracle final failure while Postgres still retries.
- Later success could conflict with previous Oracle failed state.

Resolution:

Use consistent state transitions.

Options:

1. If retryable, keep Oracle as `NR` or `W`.
2. If final failure, mark PostgreSQL `F`.
3. Add max status-check attempts before final failure.

Production recommendation:

- Add `max_status_check_attempts` setting.
- Mark unknown statuses retryable until max attempts are reached.
- Only then mark both PostgreSQL and Oracle final failed.

## 12. `mark_as_failed()` retry count behavior is confusing

Severity: Medium

Affected file:

- `app/db/postgres.py`

Problem:

`mark_as_failed()` increments `retry_count` only when the new flag is not final failure.

```sql
retry_count = CASE WHEN is_permanent THEN retry_count ELSE retry_count + 1 END
```

This means the final failed attempt may not be reflected in `retry_count`.

Impact:

- Retry metrics can be misleading.
- Operational reporting may undercount attempts.

Resolution:

Separate concepts:

- `attempt_count`: every attempt.
- `retry_count`: retry attempts only, if needed.
- `final_status`: final outcome.

At minimum, document current behavior or increment before deciding final state.

## 13. `fetch_pending_rows()` can select rows where `retry_count == max_retries`

Severity: Medium

Affected file:

- `app/db/postgres.py`

Problem:

Query condition is:

```sql
retry_count <= max_retries
```

Then processor computes:

```python
attempt = retry_count + 1
```

A row with `retry_count = max_retries` still gets another attempt.

Impact:

- More attempts than expected.
- Retry semantics are unclear.

Resolution:

Decide intended semantics.

If `max_retries = 3` means maximum total attempts after initial try, document it.

If it means maximum attempts total, use:

```sql
retry_count < max_retries
```

and adjust processor naming.

## 14. Missing application-level locking for FRC pending row claims

Severity: High if multiple instances ever run

Affected files:

- `app/db/postgres.py`
- `app/processor.py`
- `docker-compose.yml`

Problem:

`fetch_pending_rows()` selects rows but does not atomically claim them before processing. This is safe only if exactly one scheduler/processor instance runs.

Impact:

- If two service instances run, both can process the same `N` or `E` row.
- Duplicate recharge requests are possible.

Resolution:

For production robustness, atomically claim rows before processing.

PostgreSQL pattern:

```sql
WITH picked AS (
  SELECT reqid
  FROM public.frc_pyro_request_data
  WHERE in_status = 'C'
    AND push_flag IN ('N', 'E')
    AND retry_count < max_retries
  ORDER BY created_at ASC
  FOR UPDATE SKIP LOCKED
  LIMIT %s
)
UPDATE public.frc_pyro_request_data t
SET push_flag = 'PICKED', updated_ts = CURRENT_TIMESTAMP
FROM picked
WHERE t.reqid = picked.reqid
RETURNING t.*;
```

This requires adding a new state or separate claim fields.

Short-term requirement:

- Run exactly one app instance and one Uvicorn worker.
- Document that horizontal scaling is unsafe until claiming is implemented.

## 15. Debit FancySale claim is safer than FRC but still depends on single service semantics for scheduler

Severity: Medium

Affected files:

- `app/debit/services/fancysale.py`
- `app/scheduler.py`

Problem:

FancySale uses row-by-row claim updates and checks `rowcount`, which reduces duplicate processing risk. However, multiple app schedulers can still create concurrency pressure and operational complexity.

Impact:

- Extra Oracle load.
- Harder debugging.
- Potential race conditions if adapter logic changes.

Resolution:

Keep one scheduler instance or move scheduled jobs to a dedicated worker process with a distributed lock.

## 16. Pyro response parsing in FRC client tries decrypt before JSON despite comments saying otherwise

Severity: Low

Affected file:

- `app/pyro_client.py`

Problem:

`_parse_pyro_response()` doc says it tries decrypt first. Some comments elsewhere say responses are plain JSON first. The error message says both plain JSON and decrypt failed before JSON parse is attempted.

Impact:

- Confusing logs.
- Harder debugging when Pyro response format changes.

Resolution:

Make response parsing consistent with `app/debit/pyro_client.py` and `PyroAuthService`:

1. Try `resp.json()` first.
2. If that fails, try decrypt and `json.loads()`.
3. Log accurate error messages.

## 17. Encoding corruption in source comments and old README

Severity: Low

Affected files:

- Many `.py` files
- Old `README.md` before rewrite
- SQL comments

Problem:

Several comments contain mojibake artifacts from broken UTF-8 decoding.

Impact:

- Reduced readability.
- Risk of copy/paste confusion.
- Makes documentation look unmaintained.

Resolution:

Normalize files to UTF-8 and replace decorative box-drawing comments with plain ASCII comments.

Do not change runtime strings blindly if logs or external consumers depend on them, but comments are safe to clean.

## 18. Root path and port assumptions need deployment clarity

Severity: Medium

Affected files:

- `main.py`
- `docker-compose.yml`
- `frc.conf`

Problem:

FastAPI is configured with:

```python
root_path="/smpyro"
```

Docker Compose exposes host port `8010:8000` without an included reverse proxy service. If deployed directly without a proxy, URL behavior and docs paths may confuse operators.

Impact:

- Callback URL may be registered incorrectly.
- Swagger docs may show paths with `/smpyro` while direct local calls use no prefix.

Resolution:

Document one supported deployment pattern clearly.

Options:

1. Keep `root_path=/smpyro` only for reverse proxy deployments.
2. Make root path configurable with `ROOT_PATH` setting.
3. Include reverse proxy config in compose or remove root path for direct deployments.

Recommended:

```env
ROOT_PATH=/smpyro
```

and pass `root_path=settings.root_path`.

## 19. No callback authenticity verification

Severity: Critical

Affected file:

- `app/callback.py`

Problem:

The callback endpoint accepts JSON and trusts `transactionId` and `statusCode`. There is no signature, source IP allowlist, shared secret, or token verification in application code.

Impact:

- Anyone who can reach the callback endpoint could forge success/failure callbacks.
- Financial records could be incorrectly marked successful or failed.

Resolution:

Use one or more verification mechanisms supported by Pyro:

1. Validate a Pyro-provided signature/header if available.
2. Require a shared callback secret header.
3. Restrict callback endpoint to Pyro IP ranges at firewall/reverse proxy.
4. Cross-check callback fields against stored transaction details before final update.

At minimum, validate:

- `clientTxnId` equals stored `client_txn_id`.
- `destMsisdn` equals stored `gsmno`.
- `amount` equals stored `frcamt`.

## 20. Callback does not fully validate transaction payload against stored row

Severity: High

Affected file:

- `app/callback.py`

Problem:

The callback finds row by `pyro_trans_id`, but does not enforce that callback `clientTxnId`, `destMsisdn`, and `amount` match the stored request.

Impact:

- Incorrect callback payload may update the wrong or mismatched transaction.
- Forged or malformed callbacks are easier to exploit.

Resolution:

Fetch stored `client_txn_id`, `gsmno`, and `frcamt` in `find_row_by_pyro_trans_id()` and compare before marking success/failure.

Reject or log suspicious mismatch without final state transition.

## 21. Secrets and MPIN handling need stronger controls

Severity: High

Affected files:

- `app/processor.py`
- `app/pyro_client.py`
- `app/db/postgres.py`
- `app/debit/pyro_client.py`

Problem:

MPIN is encrypted in the database for FRC and masked in API logs, which is good. However:

- It is decrypted into memory for processing.
- `msg2pyro` stores dealer/destination/amount in plain text.
- The same Pyro secret key is used for API encryption and FRC MPIN at-rest encryption.

Impact:

- Secret-key compromise exposes stored MPINs and API traffic encryption.
- Memory/log handling must be treated as sensitive.

Resolution:

1. Use a dedicated at-rest encryption key for MPIN storage, separate from Pyro API secret.
2. Store secrets in a proper secret manager where possible.
3. Keep MPIN masked in every log and audit table.
4. Consider database-level encryption or KMS envelope encryption.

## 22. No structured metrics or alerts

Severity: Medium

Affected area:

- Operations

Problem:

The service logs events but does not expose metrics.

Impact:

Operators may not know quickly when:

- Batch inserted zero rows unexpectedly.
- Recharge failures spike.
- Pyro auth fails.
- Callback stops arriving.
- Rows are stuck in `P`.

Resolution:

Add metrics and alerts.

Minimum metrics:

- FRC rows inserted per batch.
- FRC success/failure/retry counts.
- Callback count.
- Status-check count and outcomes.
- Debit success/failure counts.
- Pyro latency and timeout count.
- Rows stuck in `P` by age bucket.

Possible implementation:

- Prometheus `/metrics` endpoint.
- Structured JSON logs consumed by log pipeline.
- Scheduled DB health queries with alerts.

## 23. No request rate limiting or timeout policy at API boundary

Severity: Medium

Affected files:

- `main.py`
- `app/callback.py`
- `app/debit/router.py`

Problem:

HTTP endpoints do not implement rate limiting. Admin and callback endpoints may be abused if exposed.

Impact:

- Callback spam can create DB load.
- Admin trigger spam can repeatedly run jobs.

Resolution:

Apply rate limiting at reverse proxy level and/or app level.

Recommended:

- Strict rate limit admin endpoints.
- Callback endpoint should allow Pyro traffic but block abnormal bursts.
- Add body-size limits in reverse proxy.

## 24. PostgreSQL schema comments are out of date for DKYC

Severity: Low

Affected file:

- `sql/create_tables.sql`

Problem:

Schema comments mention `kyc_mode: EKYC only currently`, but code supports `EKYC` and `DKYC` via union query.

Impact:

- Confusing documentation for DB maintainers.

Resolution:

Update comments in SQL to match current code.

## 25. Duplicate/legacy top-level packages can confuse maintainers

Severity: Low

Affected directories:

- `batch/`
- `recharge/`

Problem:

There are top-level packages outside `app/`. The active service imports from `app.batch`, `app.processor`, and other `app.*` modules.

Impact:

- Beginners may edit the wrong file.
- Dead code can become stale or misleading.

Resolution:

Confirm whether top-level packages are used.

If unused:

1. Remove them.
2. Or move them to `legacy/` with a clear note.
3. Or add comments explaining their purpose.

## 26. Docker Compose does not include PostgreSQL, Oracle, or reverse proxy

Severity: Low

Affected file:

- `docker-compose.yml`

Problem:

Compose starts only the service container. This is acceptable for production where DBs are external, but beginners may expect a complete local stack.

Impact:

- Local setup confusion.
- Health may fail if external DBs are unavailable.

Resolution:

Document external dependency requirement clearly.

Optional improvement:

- Add `docker-compose.dev.yml` with local PostgreSQL only for tests/dev.
- Keep Oracle and Pyro mocked for local development.

## 27. No database migration framework

Severity: Medium

Affected directory:

- `sql/`

Problem:

SQL scripts are plain files. There is no migration version tracking.

Impact:

- Production schema drift is hard to manage.
- Operators may not know which scripts have been applied.
- Constraint fixes can be missed.

Resolution:

Introduce migration tooling such as Alembic or a simple numbered SQL migration system.

Minimum improvement:

- Rename scripts with ordered versions.
- Maintain a `schema_migrations` table.
- Add one migration per production change.

## 28. Error handling often logs and continues for Oracle writeback failures

Severity: Medium

Affected files:

- `app/db/oracle.py`
- `app/debit/services/fancysale.py`

Problem:

Oracle writeback failures are treated as non-fatal.

Impact:

- PostgreSQL and Oracle may diverge.
- FRC may be completed in Postgres but BCD not updated.
- FancySale may be debited in Pyro but Oracle not marked success.

Resolution:

Keep non-fatal behavior only if there is a reconciliation process.

Add reconciliation jobs/reports:

- FRC rows where Postgres final state differs from Oracle BCD.
- FancySale Pyro success logs where Oracle row is not `Y`.
- Retry Oracle writebacks from a durable outbox table.

Production recommendation:

- Implement an outbox table for failed Oracle writebacks.
- Retry until written or manually resolved.

## 29. Service startup authenticates all debit token managers even if disabled

Severity: Low

Affected files:

- `main.py`
- `app/debit/token_managers.py`

Problem:

Startup authenticates FancySale, SimSwap, and ESIM token managers even when services are disabled.

Impact:

- Disabled service credentials may still need to be valid.
- Logs may show expected failures for disabled services.
- Startup does unnecessary external calls.

Resolution:

Authenticate only enabled services, or make disabled-service auth validation configurable.

Suggested setting:

```env
VALIDATE_DISABLED_DEBIT_CREDENTIALS=false
```

## 30. Production readiness depends on single-instance deployment

Severity: Critical if scaling is attempted

Affected area:

- Scheduler design
- FRC row selection
- Uvicorn worker count

Problem:

The scheduler runs inside the FastAPI app process. The code assumes one process/worker/instance.

Impact:

- Multiple instances can run duplicate scheduled jobs.
- FRC pending rows are not atomically claimed.
- Duplicate financial calls are possible.

Resolution:

Choose one production model:

Option A: single instance

- Keep `--workers 1`.
- Run only one container replica.
- Document this as a hard requirement.
- Add startup guard if possible.

Option B: scalable production design

- Move scheduler into a separate worker service.
- Add distributed lock or DB advisory lock per job.
- Atomically claim rows with `FOR UPDATE SKIP LOCKED`.
- Make all operations idempotent with stable external transaction IDs.

## Recommended Implementation Order

1. Protect admin endpoints and callback authenticity.
2. Fix `CLEANUP` SQL constraint mismatch.
3. Align scheduler behavior with config and disable surprise startup runs.
4. Add `.env.example` missing settings and remove unused variables.
5. Fix status checker double increment and Postgres/Oracle state mismatch.
6. Add automated tests for FRC and FancySale critical paths.
7. Add atomic FRC row claiming or enforce single-instance deployment with safeguards.
8. Add reconciliation/outbox for failed Oracle writebacks.
9. Add metrics, alerts, and migration tracking.
10. Clean encoding corruption and remove/mark legacy modules.

