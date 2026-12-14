"""Application configuration via Pydantic Settings."""
from typing import List, Literal, Union
# pyrefly: ignore [missing-import]
from pydantic import field_validator
# pyrefly: ignore [missing-import]
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # App Info
    APP_NAME: str = "Nomad_new"
    ENVIRONMENT: str = "development"
    # Debug mode is OFF by default. It must be explicitly enabled (e.g. via
    # .env or an environment variable) for local development, since it also
    # controls exposure of /docs, /redoc, and permissive CORS behavior.
    DEBUG: bool = False
    SECRET_KEY: str = "default-insecure-secret-key-change-in-production"

    # Server Settings
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # CORS: explicit allow-list of origins permitted to make credentialed
    # cross-origin requests. Never use a wildcard together with
    # allow_credentials=True (Starlette will reflect the request origin,
    # effectively allowing ANY origin to make authenticated requests).
    CORS_ALLOWED_ORIGINS: Union[List[str], str] = ["http://localhost:8000"]

    @field_validator("CORS_ALLOWED_ORIGINS", mode="before")
    @classmethod
    def _split_cors_origins(cls, v):
        """Allow CORS_ALLOWED_ORIGINS to be set as a comma-separated string via env."""
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    # Database Settings
    DATABASE_URL: str = "mysql+aiomysql://nomad_user:nomad_password@localhost:3306/nomad_db"
    SYNC_DATABASE_URL: str = "mysql+pymysql://nomad_user:nomad_password@localhost:3306/nomad_db"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_PRE_PING: bool = True

    # Redis Settings
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_FAIL_MODE: Literal["open", "closed"] = "open"
    # Socket timeouts in seconds.  1.0s is the default; lower only in tests.
    REDIS_SOCKET_TIMEOUT: float = 1.0
    REDIS_CONNECT_TIMEOUT: float = 1.0
    # Number of consecutive Redis errors before marking the service offline.
    REDIS_MAX_CONSECUTIVE_FAILURES: int = 3
    # How long (seconds) to keep Redis marked offline after consecutive failures.
    REDIS_OFFLINE_COOLDOWN: float = 15.0

    # Login rate limiting (counted per email; counters reset on success)
    LOGIN_RATE_LIMIT_ATTEMPTS: int = 5      # failures before 429
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 900  # 15 minutes

    # Only trust the client-supplied X-Forwarded-For header when the app is
    # actually deployed behind a reverse proxy / load balancer that sets (and
    # strips any inbound copy of) this header itself. If this is False, the
    # header is ignored and request.client.host is used instead — otherwise
    # any client could forge X-Forwarded-For to bypass per-IP login lockout.
    TRUST_PROXY_HEADERS: bool = False

    # Security & Tokens
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440  # 24 hours

    # Per-Tier Rate Limits (requests per minute)
    RATE_LIMIT_FREE_PER_MIN: int = 60
    RATE_LIMIT_PRO_PER_MIN: int = 600

    # Per-Tier Monthly Quotas (requests per calendar month UTC)
    QUOTA_FREE_PER_MONTH: int = 10000
    QUOTA_PRO_PER_MONTH: int = 500000

    # Soft-delete purge policy
    # Items soft-deleted longer than PURGE_AFTER_DAYS days are permanently
    # hard-deleted by the background purge loop.
    PURGE_AFTER_DAYS: int = 30
    # How often (in hours) the purge loop wakes up to check for expired items.
    PURGE_INTERVAL_HOURS: int = 24

    def get_rate_limit_for_tier(self, tier: str) -> int:
        """Return rate limit per minute based on tenant tier."""
        tier_normalized = (tier or "free").lower()
        if tier_normalized == "pro":
            return self.RATE_LIMIT_PRO_PER_MIN
        return self.RATE_LIMIT_FREE_PER_MIN

    def get_quota_for_tier(self, tier: str) -> int:
        """Return monthly quota based on tenant tier."""
        tier_normalized = (tier or "free").lower()
        if tier_normalized == "pro":
            return self.QUOTA_PRO_PER_MONTH
        return self.QUOTA_FREE_PER_MONTH


settings = Settings()

# Guard against the default insecure secret key reaching production.
_INSECURE_DEFAULT = "default-insecure-secret-key-change-in-production"
if settings.SECRET_KEY == _INSECURE_DEFAULT:
    import warnings
    if settings.ENVIRONMENT.lower() not in ("development", "dev", "test", "testing"):
        raise RuntimeError(
            "SECRET_KEY is set to the default insecure value. "
            "Set a strong SECRET_KEY in your .env or environment variables before deploying."
        )
    warnings.warn(
        "SECRET_KEY is set to the default insecure value. "
        "This is only acceptable in local development.",
        stacklevel=1,
    )
