import os
from dotenv import load_dotenv

# Load environment variables from the .env file
load_dotenv()


def parse_bool_env(name: str, default: bool = False) -> bool:
    """Parse a boolean environment variable safely."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean value for {name}: {raw!r}")


def parse_cors_origins(raw: str | None) -> list[str]:
    """Parse comma-separated CORS origins and reject unsafe wildcards."""
    if not raw or not raw.strip():
        return []
    origins = [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
    for origin in origins:
        if origin == "*":
            raise ValueError(
                "Wildcard '*' is not allowed in CORS_ALLOWED_ORIGINS."
            )
        if not (origin.startswith("http://") or origin.startswith("https://")):
            raise ValueError(
                f"Invalid CORS origin {origin!r}: must start with http:// or https://."
            )
    return origins


class Settings:
    TMS_BASE_URL = os.getenv(
        "TMS_BASE_URL",
        "https://d2fx6o52qv8n2b.cloudfront.net"
    )

    TMS_API_KEY = os.getenv("TMS_API_KEY", "")

    # Encryption key used to protect customer PII at rest.
    PII_ENCRYPTION_KEY = os.getenv("PII_ENCRYPTION_KEY", "")

    ENABLE_BACKGROUND_WORKER = parse_bool_env(
        "ENABLE_BACKGROUND_WORKER", default=False
    )

    ENABLE_EVAL_ENDPOINTS = parse_bool_env(
        "ENABLE_EVAL_ENDPOINTS", default=False
    )

    ENABLE_DEMO_CHAT = parse_bool_env(
        "ENABLE_DEMO_CHAT", default=False
    )

    ENABLE_PUBLIC_DEMO = parse_bool_env(
        "ENABLE_PUBLIC_DEMO", default=True
    )

    BRAND_POLICIES_JSON = os.getenv("BRAND_POLICIES_JSON", "").strip()
    CRON_SECRET = os.getenv("CRON_SECRET", "").strip()

    DATABASE_PATH = os.getenv("DATABASE_PATH", "").strip()
    TURSO_DATABASE_URL = os.getenv("TURSO_DATABASE_URL", "").strip()
    TURSO_AUTH_TOKEN = os.getenv("TURSO_AUTH_TOKEN", "").strip()

    CORS_ALLOWED_ORIGINS = parse_cors_origins(
        os.getenv("CORS_ALLOWED_ORIGINS", "")
    )

    # Operator authentication settings (authentication is always enabled on /api/ops/*)
    OPS_OPERATOR_USERNAME = os.getenv("OPS_OPERATOR_USERNAME", "operator").strip()
    OPS_OPERATOR_PASSWORD_HASH = os.getenv("OPS_OPERATOR_PASSWORD_HASH", "").strip()
    OPS_SESSION_SECRET = os.getenv("OPS_SESSION_SECRET", "").strip()
    OPS_SESSION_TTL_SECONDS = int(os.getenv("OPS_SESSION_TTL_SECONDS", "28800"))
    OPS_COOKIE_SECURE = parse_bool_env("OPS_COOKIE_SECURE", default=False)
    REQUIRE_PRODUCTION_CONFIG = parse_bool_env(
        "REQUIRE_PRODUCTION_CONFIG", default=False
    )


def validate_startup_config(cfg: Settings | None = None):
    """Validate required production secrets when REQUIRE_PRODUCTION_CONFIG=true."""
    target = cfg or settings
    if not target.REQUIRE_PRODUCTION_CONFIG:
        return

    missing = []
    if not target.PII_ENCRYPTION_KEY:
        missing.append("PII_ENCRYPTION_KEY")
    if not target.OPS_OPERATOR_USERNAME:
        missing.append("OPS_OPERATOR_USERNAME")
    if not target.OPS_OPERATOR_PASSWORD_HASH:
        missing.append("OPS_OPERATOR_PASSWORD_HASH")
    if not target.OPS_SESSION_SECRET or len(target.OPS_SESSION_SECRET) < 16:
        missing.append("OPS_SESSION_SECRET (min 16 chars)")
    if target.TURSO_DATABASE_URL and not target.TURSO_AUTH_TOKEN:
        missing.append("TURSO_AUTH_TOKEN (required when TURSO_DATABASE_URL is set)")

    if missing:
        raise RuntimeError(
            "Missing required production configuration: " + ", ".join(missing)
        )


settings = Settings()
