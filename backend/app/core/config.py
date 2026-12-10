"""Application configuration, read from environment variables (and an optional .env file)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    database_url: str = Field(
        default="postgresql+psycopg://firstaid:firstaid@localhost:5432/firstaid",
        description="SQLAlchemy URL of the PostgreSQL database.",
    )

    # ML integration
    # Default: the real ML service (person 2's model and decision engine). "mock" is an explicit fallback whose
    # results are marked SIMULATED (Docker: .\start.ps1 -MockML).
    ml_client: Literal["mock", "http"] = "http"
    ml_service_url: str | None = "http://localhost:8001"
    ml_timeout_seconds: float = 30.0
    # Contract version sent to the ML component (2.0 since 10.12.2026; 1.0 is kept for the older ML service).
    ml_schema_version: Literal["1.0", "2.0"] = "2.0"
    # "same" uses ML_CLIENT for both forecasts and optimization. "mock" is a fallback: real forecasts over HTTP,
    # optimization simulated (its recommendations marked SIMULATED), for an ML service without /ml/optimize.
    ml_optimize_client: Literal["same", "mock"] = "same"
    # Mock ML output is never acceptable as real output in production unless explicitly allowed.
    allow_mock_ml_in_production: bool = False

    # Business rules
    expiry_warning_days: int = 30
    currency: str = "RSD"

    # Daily "refresh all recommendations" job (forecast + optimize for every active resource x location).
    daily_refresh_enabled: bool = True
    daily_refresh_time: str = Field(default="06:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    app_timezone: str = "Europe/Belgrade"

    # Login sessions: a signed JWT in an httpOnly, SameSite=Strict cookie.
    jwt_secret: SecretStr | None = Field(
        default=None, description="Long random string. Required in production; in development a random one is made "
        "at startup (logins then do not survive a restart).",
    )
    session_hours: int = Field(default=8, ge=1, le=72)
    cookie_secure: bool = Field(default=False, description="true when the app is served over HTTPS")
    # Failed logins: after this many in a row for one email, each further attempt must wait (doubling, max 15 min).
    login_free_attempts: int = 5

    cors_origins: str = "http://localhost:5173,http://localhost:3000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def daily_refresh_hour_minute(self) -> tuple[int, int]:
        h, m = self.daily_refresh_time.split(":")
        return int(h), int(m)

    @model_validator(mode="after")
    def _check_ml(self) -> "Settings":
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(self.app_timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"APP_TIMEZONE '{self.app_timezone}' is not a known time zone") from exc
        if self.ml_client == "http" and not self.ml_service_url:
            raise ValueError("ML_SERVICE_URL must be set when ML_CLIENT=http")
        if self.app_env == "production" and (self.jwt_secret is None or len(self.jwt_secret.get_secret_value()) < 32):
            raise ValueError("JWT_SECRET (at least 32 characters) must be set when APP_ENV=production")
        if self.app_env == "production" and self.ml_client == "mock" and not self.allow_mock_ml_in_production:
            raise ValueError("ML_CLIENT=mock is not allowed when APP_ENV=production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
