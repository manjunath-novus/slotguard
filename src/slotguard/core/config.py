"""Application settings and environment configuration."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated application settings loaded from the environment."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="SLOTGUARD_",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = Field(
        default="SlotGuard",
        min_length=1,
        max_length=100,
    )

    environment: Literal[
        "development",
        "testing",
        "production",
    ] = "development"

    debug: bool = False

    db_host: str = "127.0.0.1"
    db_port: int = Field(default=55432, ge=1, le=65535)
    db_name: str = "slotguard"
    db_user: str = "slotguard"
    db_password: SecretStr | None = None
    db_connect_timeout_seconds: float = Field(default=10, gt=0, le=60)
    db_pool_timeout_seconds: float = Field(default=5, gt=0, le=30)
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=5, ge=0)
    redis_host: str = "127.0.0.1"
    redis_port: int = Field(default=56379, ge=1, le=65535)
    redis_password: SecretStr | None = None
    hold_rate_limit: int = Field(default=30, ge=0, le=10000)
    hold_rate_window_seconds: int = Field(default=60, ge=1, le=3600)
    availability_ttl_seconds: int = Field(default=3, ge=0, le=30)
    redis_operation_timeout_ms: int = Field(default=150, ge=10, le=1000)
    probe_timeout: float = Field(default=2.0, gt=0, le=10)
    session_ttl_seconds: int = Field(default=1800, ge=60, le=86400)
    hold_ttl_seconds: int = Field(default=300, ge=1, le=3600)
    idempotency_ttl_seconds: int = Field(default=86400, ge=60, le=604800)
    expiration_batch_size: int = Field(default=100, ge=1, le=1000)
    expiration_poll_seconds: float = Field(default=1.0, gt=0, le=60)

    log_level: Literal[
        "DEBUG",
        "INFO",
        "WARNING",
        "ERROR",
        "CRITICAL",
    ] = "INFO"

    api_v1_prefix: str = Field(
        default="/api/v1",
        pattern=r"^/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*$",
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached application settings."""

    return Settings()
