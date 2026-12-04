from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for RecallGrid backend."""

    model_config = SettingsConfigDict(env_prefix="RECALLGRID_", env_file=".env", extra="ignore")

    app_name: str = "RecallGrid"
    app_version: str = "1.0.0"
    db_path: Path = Path(__file__).resolve().parent.parent / "recallgrid.db"

    # Worker & Queue tuning
    worker_concurrency: int = 3
    worker_poll_interval_sec: float = 0.25
    job_lease_timeout_sec: float = 30.0
    default_max_attempts: int = 3
    base_retry_delay_sec: float = 1.5
    max_retry_delay_sec: float = 30.0

    # Resilience tuning
    rate_limit_capacity: float = 4.0
    rate_limit_refill_per_sec: float = 1.5
    circuit_failure_threshold: int = 3
    circuit_reset_timeout_sec: float = 15.0

    # HTTP Fetcher tuning
    fetch_timeout_sec: float = 8.0
    max_fetch_bytes: int = 2_500_000
    allow_private_network_fetch: bool = False

    # Optional OpenAI-compatible synthesis endpoint (runs 100% locally without it)
    llm_api_key: str | None = None
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"


settings = Settings()
