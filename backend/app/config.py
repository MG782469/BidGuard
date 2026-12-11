"""Runtime settings, read once from environment variables."""

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    return default if raw is None else raw.strip().lower() in ("1", "true", "yes", "on")


def _list(name: str, default: str) -> list[str]:
    return [s.strip() for s in os.getenv(name, default).split(",") if s.strip()]


@dataclass
class Settings:
    env: str = field(default_factory=lambda: os.getenv("BIDGUARD_ENV", "development"))
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", "sqlite:///./bidguard.db"))
    redis_url: str | None = field(default_factory=lambda: os.getenv("REDIS_URL") or None)
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("BIDGUARD_DATA_DIR", "./data")))

    # Object storage: "local" (data_dir/objects) or "s3" (MinIO / S3). Files are encrypted app-side either way.
    storage: str = field(default_factory=lambda: os.getenv("BIDGUARD_STORAGE", "local"))
    s3_endpoint: str = field(default_factory=lambda: os.getenv("S3_ENDPOINT", "minio:9000"))
    s3_access_key: str = field(default_factory=lambda: os.getenv("S3_ACCESS_KEY", ""))
    s3_secret_key: str = field(default_factory=lambda: os.getenv("S3_SECRET_KEY", ""))
    s3_bucket: str = field(default_factory=lambda: os.getenv("S3_BUCKET", "bidguard"))
    s3_secure: bool = field(default_factory=lambda: _bool("S3_SECURE", False))

    # Identity. The API is its own OIDC issuer in development; set OIDC_ISSUER to trust an external provider too.
    public_url: str = field(default_factory=lambda: os.getenv("BIDGUARD_PUBLIC_URL", "http://localhost:8080"))
    jwt_audience: str = field(default_factory=lambda: os.getenv("JWT_AUDIENCE", "bidguard-api"))
    access_token_minutes: int = field(default_factory=lambda: int(os.getenv("ACCESS_TOKEN_MINUTES", "15")))
    refresh_token_days: int = field(default_factory=lambda: int(os.getenv("REFRESH_TOKEN_DAYS", "7")))
    external_oidc_issuer: str | None = field(default_factory=lambda: os.getenv("OIDC_ISSUER") or None)
    external_oidc_audience: str | None = field(default_factory=lambda: os.getenv("OIDC_AUDIENCE") or None)
    external_oidc_role_claim: str = field(default_factory=lambda: os.getenv("OIDC_ROLE_CLAIM", "bidguard_role"))

    # Secrets for field-level encryption (Fernet key) and identifier hashing. Generated for development if unset.
    field_key: str | None = field(default_factory=lambda: os.getenv("BIDGUARD_FIELD_KEY") or None)
    hash_key: str = field(default_factory=lambda: os.getenv("BIDGUARD_HASH_KEY") or "dev-only-hash-key")

    # LLM gateway. Without a model name the deterministic heuristics are used, so everything works offline.
    llm_model: str = field(default_factory=lambda: os.getenv("BIDGUARD_LLM_MODEL", ""))
    llm_effort: str = field(default_factory=lambda: os.getenv("BIDGUARD_LLM_EFFORT", "medium"))

    # Verification policy.
    ocr_min_confidence: float = field(default_factory=lambda: float(os.getenv("OCR_MIN_CONFIDENCE", "0.6")))
    name_match_accept: float = field(default_factory=lambda: float(os.getenv("NAME_MATCH_ACCEPT", "0.9")))
    name_match_reject: float = field(default_factory=lambda: float(os.getenv("NAME_MATCH_REJECT", "0.6")))
    source_latency_ms: int = field(default_factory=lambda: int(os.getenv("MOCK_SOURCE_LATENCY_MS", "0")))

    # Upload controls.
    max_upload_mb: int = field(default_factory=lambda: int(os.getenv("MAX_UPLOAD_MB", "15")))
    clamav_host: str | None = field(default_factory=lambda: os.getenv("CLAMAV_HOST") or None)
    clamav_port: int = field(default_factory=lambda: int(os.getenv("CLAMAV_PORT", "3310")))

    cors_origins: list[str] = field(default_factory=lambda: _list(
        "CORS_ORIGINS", "http://localhost:5173,http://localhost:3000"))
    seed_demo: bool = field(default_factory=lambda: _bool("SEED_DEMO", True))
    rate_limit_enabled: bool = field(default_factory=lambda: _bool("RATE_LIMIT_ENABLED", True))

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def queue_enabled(self) -> bool:
        """With Redis, jobs go to Celery queues; without it they run in-process (tests, quick local runs)."""
        return self.redis_url is not None and not _bool("BIDGUARD_INLINE_JOBS", False)


settings = Settings()
