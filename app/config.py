from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Pyro API (FRC) ────────────────────────────────────────────────────────
    pyro_base_url: str
    pyro_api_key: str
    pyro_login_id: str
    pyro_password: str
    pyro_secret_key: str
    mpin_encryption_key: str = ""

    # ── Oracle DB (BCD + VANITYSALE tables) ──────────────────────────────────
    oracle_user: str
    oracle_password: str
    oracle_dsn: str              # host:port/service_name

    # ── Postgres DB (all other tables) ────────────────────────────────────────
    pg_host: str
    pg_port: int = 5432
    pg_database: str
    pg_user: str
    pg_password: str
    pg_min_conn: int = 2
    pg_max_conn: int = 10

    # ── Deployment ────────────────────────────────────────────────────────────
    callback_base_url: str
    root_path: str = "/smpyro"
    admin_api_key: str = ""
    callback_secret: str = ""
    recharge_max_retries: int = 3
    # ── Scheduler ─────────────────────────────────────────────────────────────
    enable_scheduler: bool = True
    batch_population_interval_minutes: int = 60
    scheduler_auth_hour: int = 0
    scheduler_auth_minute: int = 5
    scheduler_batch_population_interval_minutes: int = 30
    scheduler_recharge_interval_minutes: int = 15
    scheduler_status_check_interval_minutes: int = 5
    scheduler_batch_population_grace_seconds: int = 120
    scheduler_recharge_grace_seconds: int = 60
    scheduler_status_check_grace_seconds: int = 30
    run_batch_on_startup: bool = False
    run_recharge_on_startup: bool = False
    run_debit_on_startup: bool = False
    run_cleanup_on_startup: bool = True
    oracle_batch_fetch_size: int = 500

    # ── FRC recharge processing ───────────────────────────────────────────────
    recharge_batch_size: int = 500
    status_check_max_attempts: int = 5
    frc_claim_timeout_minutes: int = 15

    # ── FancySale debit credentials ───────────────────────────────────────────
    fancysale_api_key: str = ""
    fancysale_login_id: str = ""
    fancysale_password: str = ""
    fancysale_secret_key: str = ""
    fancysale_enabled: bool = True
    fancysale_batch_size: int = 200
    fancysale_interval_minutes: int = 30

    # ── SimSwap debit credentials (creds present; feature off by default) ─────
    simswap_api_key: str = ""
    simswap_login_id: str = ""
    simswap_password: str = ""
    simswap_secret_key: str = ""
    simswap_enabled: bool = False

    # ── ESIM debit credentials (creds present; feature off by default) ────────
    esim_api_key: str = ""
    esim_login_id: str = ""
    esim_password: str = ""
    esim_secret_key: str = ""
    esim_enabled: bool = False

    # ── Stuck-record cleanup thresholds ───────────────────────────────────────
    # FancySale: reset Oracle CAF_ENTRY_DONE P→N after this many minutes
    fancysale_stuck_minutes: int = 10

    # FRC: mark Postgres push_flag P→F after this many minutes
    # Must be > 60 (status_checker window is 2–60 min)
    frc_stuck_minutes: int = 75
    validate_disabled_debit_credentials: bool = False


settings = Settings()
