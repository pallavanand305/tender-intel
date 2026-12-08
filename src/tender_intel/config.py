from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TI_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/tender_intel"
    redis_url: str = "redis://localhost:6379/0"

    crawler_user_agent: str = "TenderIntelBot/0.1 (+contact: ops@example.com)"
    crawler_requests_per_minute: int = 12
    crawler_robots_allow: bool = True

    llm_model: str = "gpt-4.1-mini"
    llm_api_key: str | None = None
    llm_base_url: str | None = None  # any OpenAI-compatible endpoint
    prompt_version: str = "it_hardware.v1"
    schema_version: str = "it_hardware.v1"
    min_confidence: float = 0.7

    s3_bucket: str = "tender-intel-dev"
    s3_endpoint_url: str | None = None
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_local_root: str | None = None  # when set, storage writes here instead of S3

    ocr_provider: str = "none"  # none | tesseract
    ocr_min_chars: int = 100

    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str = "alerts@tender-intel.local"
    digest_outbox_dir: str | None = None  # when set, digests are written here, not mailed

    qdrant_url: str | None = None
    qdrant_collection: str = "tender_text"

    web_secret_key: str = "dev-only-change-me"
    web_debug: bool = False
    web_allowed_hosts: list[str] = ["localhost", "127.0.0.1", "testserver"]
    web_media_root: str = "media"

    razorpay_key_id: str | None = None
    razorpay_key_secret: str | None = None
    razorpay_plan_id: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
