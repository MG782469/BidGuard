"""Runtime settings, read once from environment variables."""

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    return default if raw is None else raw.strip().lower() in ("1", "true", "yes", "on")


def _list(name: str, default: str) -> list[str]:
    return [s.strip() for s in os.getenv(name, default).split(",") if s.strip()]


def normalise_db_url(url: str) -> str:
    """Hosts such as Render and Heroku hand out postgres:// URLs; SQLAlchemy needs the psycopg driver named."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@dataclass
class Settings:
    env: str = field(default_factory=lambda: os.getenv("BIDGUARD_ENV", "development"))
    database_url: str = field(default_factory=lambda: normalise_db_url(os.getenv("DATABASE_URL", "sqlite:///./bidguard.db")))
    redis_url: str | None = field(default_factory=lambda: os.getenv("REDIS_URL") or None)
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("BIDGUARD_DATA_DIR", "./data")))

    # Object storage: "local" (data_dir/objects), "s3" (MinIO / S3) or "db" (a PostgreSQL table, for hosts without a
    # persistent disk such as Render's free tier). Files are encrypted app-side in every case.
    storage: str = field(default_factory=lambda: os.getenv("BIDGUARD_STORAGE", "local"))
    s3_endpoint: str = field(default_factory=lambda: os.getenv("S3_ENDPOINT", "minio:9000"))
    s3_access_key: str = field(default_factory=lambda: os.getenv("S3_ACCESS_KEY", ""))
    s3_secret_key: str = field(default_factory=lambda: os.getenv("S3_SECRET_KEY", ""))
    s3_bucket: str = field(default_factory=lambda: os.getenv("S3_BUCKET", "bidguard"))
    s3_secure: bool = field(default_factory=lambda: _bool("S3_SECURE", False))

    # Identity. The API is its own OIDC issuer in development; set OIDC_ISSUER to trust an external provider too.
    public_url: str = field(default_factory=lambda: os.getenv("BIDGUARD_PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL")
                            or "http://localhost:8080")
    # Built React app to serve from the API (single-service deployments). Unset: the API serves only the API.
    web_dir: Path | None = field(default_factory=lambda: Path(os.environ["BIDGUARD_WEB_DIR"])
                                 if os.getenv("BIDGUARD_WEB_DIR") else None)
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
    # A value read by OCR counts only if every word it came from has at least this Tesseract confidence (0-100);
    # otherwise its confidence drops below ocr_min_confidence and the requirement goes to manual review.
    ocr_word_min_confidence: float = field(default_factory=lambda: float(os.getenv("OCR_WORD_MIN_CONFIDENCE", "85")))
    name_match_accept: float = field(default_factory=lambda: float(os.getenv("NAME_MATCH_ACCEPT", "0.9")))
    name_match_reject: float = field(default_factory=lambda: float(os.getenv("NAME_MATCH_REJECT", "0.6")))
    source_latency_ms: int = field(default_factory=lambda: int(os.getenv("MOCK_SOURCE_LATENCY_MS", "0")))

    # Live GSTIN verification through an authorised provider (app/adapters/gst_provider.py). Both URL and key must
    # be set; otherwise the GST source uses the mock registry.
    gst_provider_url: str = field(default_factory=lambda: os.getenv("GST_PROVIDER_URL", ""))
    gst_provider_key: str = field(default_factory=lambda: os.getenv("GST_PROVIDER_KEY", ""))
    gst_provider_key_header: str = field(default_factory=lambda: os.getenv("GST_PROVIDER_KEY_HEADER", "x-api-key"))
    gst_provider_timeout_s: float = field(default_factory=lambda: float(os.getenv("GST_PROVIDER_TIMEOUT_S", "8")))
    # With a live provider, the seeded demo GSTINs (made up, so unknown to the real registry) still answer from the
    # mock, so the demo stories keep working while any real GSTIN goes to the provider. Set false in production.
    gst_demo_mocks: bool = field(default_factory=lambda: os.getenv("GST_DEMO_MOCKS", "true").lower() == "true")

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
