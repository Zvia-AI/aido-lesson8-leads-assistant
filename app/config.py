"""Configuration: everything comes from environment variables.

Locally they are loaded from `.env`; on Railway they live in the service's
Variables tab. The code reads the same names in both places (architecture.md,
"Secrets").
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


_INLINE_COMMENT = re.compile(r"(?:^|\s)#")


def _dotenv_value(raw: str) -> str:
    """The value part of KEY=VALUE. A quoted value is taken as written, '#' included;
    an unquoted one ends where an inline comment starts (a '#' at the start or after a space)."""
    value = raw.strip()
    if value[:1] in ('"', "'"):
        end = value.find(value[0], 1)
        if end != -1:
            return value[1:end]
    return _INLINE_COMMENT.split(value, maxsplit=1)[0].strip().strip('"').strip("'")


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, inline comments dropped, never overrides real env."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), _dotenv_value(value))


_load_dotenv(ROOT / ".env")


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


DEFAULT_MODEL = "claude-sonnet-5-6"

# Prices per million tokens, USD, for the model we run. The daily cap counts money,
# so a model must have an exact entry here or the server does not start
# (architecture.md, "The model"). Add a row when MODEL changes.
PRICES_PER_MTOK: dict[str, dict[str, float]] = {
    "claude-sonnet-5-6": {"input": 2.00, "output": 10.00, "cache_read": 0.10, "cache_write": 2.50},
}


@dataclass(frozen=True)
class Settings:
    app_password: str
    app_secret: str
    database_url: str
    anthropic_api_key: str | None
    model: str
    model_effort: str
    max_tokens: int
    history_limit: int
    rate_limit_per_hour: int
    daily_cap_usd: float
    timezone: str
    model_provider: str  # "anthropic" | "fake"
    session_hours: int
    environment: str  # "local" | "staging" | "production"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


def load_settings() -> Settings:
    provider = _env("MODEL_PROVIDER", "anthropic")
    api_key = _env("ANTHROPIC_API_KEY")
    environment = _env("APP_ENV", "local")
    app_password = _env("APP_PASSWORD")
    app_secret = _env("APP_SECRET")

    # No default password and no generated secret, in any environment (architecture.md, "Secrets").
    missing = [n for n, v in (("APP_PASSWORD", app_password), ("APP_SECRET", app_secret)) if not v]
    if environment == "production" and provider == "anthropic" and not api_key:
        missing.append("ANTHROPIC_API_KEY")
    if missing:
        raise RuntimeError(f"Missing required variables: {', '.join(missing)}. Set them in .env or the environment.")

    model = _env("MODEL", DEFAULT_MODEL)
    if provider == "anthropic" and model not in PRICES_PER_MTOK:
        raise RuntimeError(f"MODEL {model!r} has no exact price in PRICES_PER_MTOK (app/config.py), so the daily cap "
                           f"cannot count it. Known: {', '.join(PRICES_PER_MTOK)}.")

    database_url = _env("DATABASE_URL", "sqlite:///./local.db")
    # Railway's Postgres plugin hands out postgresql:// URLs; SQLAlchemy needs the driver name.
    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)

    return Settings(
        app_password=app_password,
        app_secret=app_secret,
        database_url=database_url,
        anthropic_api_key=api_key,
        model=model,
        model_effort=_env("MODEL_EFFORT", "medium"),
        max_tokens=int(_env("MAX_TOKENS", "2048")),
        history_limit=int(_env("HISTORY_LIMIT", "20")),
        rate_limit_per_hour=int(_env("RATE_LIMIT_PER_HOUR", "30")),
        daily_cap_usd=float(_env("DAILY_CAP_USD", "1.00")),
        timezone=_env("TIMEZONE", "Asia/Jerusalem"),
        model_provider=provider,
        session_hours=int(_env("SESSION_HOURS", "72")),
        environment=environment,
    )


settings = load_settings()
