"""Environment driven application configuration."""

from dataclasses import dataclass
import os
from urllib.parse import urlsplit


DEFAULT_DEVELOPMENT_DATABASE_URL = "sqlite:///./impactledger.db"
DEFAULT_DEVELOPMENT_CORS_ORIGINS = ("http://localhost:5173",)
VALID_APP_ENVIRONMENTS = frozenset({"development", "test", "production"})
MINIMUM_JWT_SECRET_BYTES = 32


def normalize_database_url(database_url: str) -> str:
    """Normalize PostgreSQL URLs to the project's psycopg 3 driver."""
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgres://")
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url.removeprefix(
            "postgresql://"
        )
    if database_url.startswith("postgresql+psycopg2://"):
        return "postgresql+psycopg://" + database_url.removeprefix(
            "postgresql+psycopg2://"
        )
    return database_url


def get_app_environment() -> str:
    environment = os.getenv("APP_ENV", "development").strip().lower()
    if environment not in VALID_APP_ENVIRONMENTS:
        raise RuntimeError("APP_ENV must be development, test, or production")
    return environment


def get_database_url() -> str:
    environment = get_app_environment()
    configured_url = os.getenv("DATABASE_URL")

    if not configured_url:
        if environment == "production":
            raise RuntimeError("DATABASE_URL is required when APP_ENV=production")
        configured_url = DEFAULT_DEVELOPMENT_DATABASE_URL

    database_url = normalize_database_url(configured_url)
    if environment == "production" and not database_url.startswith(
        "postgresql+psycopg://"
    ):
        raise RuntimeError("Production requires a PostgreSQL DATABASE_URL")
    return database_url


def get_jwt_secret_key() -> str:
    secret_key = os.getenv("JWT_SECRET_KEY")
    if not secret_key or not secret_key.strip():
        raise RuntimeError("JWT_SECRET_KEY environment variable is required")
    if len(secret_key.encode("utf-8")) < MINIMUM_JWT_SECRET_BYTES:
        raise RuntimeError("JWT_SECRET_KEY must contain at least 32 bytes")
    return secret_key


def _configured_cors_origins(environment: str) -> tuple[str, ...]:
    raw_origins = os.getenv("CORS_ALLOWED_ORIGINS")
    if raw_origins is None:
        origins = (
            DEFAULT_DEVELOPMENT_CORS_ORIGINS
            if environment == "development"
            else ()
        )
    else:
        origins = tuple(
            origin.strip()
            for origin in raw_origins.split(",")
            if origin.strip()
        )

    for origin in origins:
        if origin == "*":
            raise RuntimeError("CORS_ALLOWED_ORIGINS cannot contain '*'")
        parsed = urlsplit(origin)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
        ):
            raise RuntimeError(
                "CORS_ALLOWED_ORIGINS must contain origin URLs without paths"
            )
        if environment == "production" and parsed.scheme != "https":
            raise RuntimeError("Production CORS origins must use HTTPS")
    return origins


@dataclass(frozen=True)
class Settings:
    app_env: str
    database_url: str
    jwt_secret_key: str
    cors_allowed_origins: tuple[str, ...]


def load_settings() -> Settings:
    """Load and validate settings needed to serve the API."""
    environment = get_app_environment()
    return Settings(
        app_env=environment,
        database_url=get_database_url(),
        jwt_secret_key=get_jwt_secret_key(),
        cors_allowed_origins=_configured_cors_origins(environment),
    )
