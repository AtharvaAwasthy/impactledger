import pytest

from app.config import get_database_url, load_settings


def clear_config(monkeypatch):
    for key in (
        "APP_ENV",
        "DATABASE_URL",
        "JWT_SECRET_KEY",
        "CORS_ALLOWED_ORIGINS",
    ):
        monkeypatch.delenv(key, raising=False)


def test_development_uses_sqlite_and_local_frontend_defaults(monkeypatch):
    clear_config(monkeypatch)
    monkeypatch.setenv("JWT_SECRET_KEY", "development-test-key-with-32-bytes")

    settings = load_settings()

    assert settings.app_env == "development"
    assert settings.database_url == "sqlite:///./impactledger.db"
    assert settings.cors_allowed_origins == ("http://localhost:5173",)


def test_production_requires_database_url(monkeypatch):
    clear_config(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")

    with pytest.raises(RuntimeError, match="DATABASE_URL is required"):
        get_database_url()


def test_production_rejects_sqlite_database(monkeypatch):
    clear_config(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///production.db")

    with pytest.raises(RuntimeError, match="requires a PostgreSQL"):
        get_database_url()


def test_production_requires_jwt_secret(monkeypatch):
    clear_config(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://localhost/impactledger",
    )
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://app.example.test")

    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        load_settings()


def test_short_jwt_secret_is_rejected(monkeypatch):
    clear_config(monkeypatch)
    monkeypatch.setenv("JWT_SECRET_KEY", "too-short")

    with pytest.raises(RuntimeError, match="at least 32 bytes"):
        load_settings()


@pytest.mark.parametrize(
    "origins",
    ["*", "https://app.example.test/path", "https://user:pass@app.example.test"],
)
def test_invalid_cors_origins_are_rejected(monkeypatch, origins):
    clear_config(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://localhost/impactledger",
    )
    monkeypatch.setenv("JWT_SECRET_KEY", "production-test-key-with-at-least-32-bytes")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", origins)

    with pytest.raises(RuntimeError, match="CORS_ALLOWED_ORIGINS"):
        load_settings()


def test_production_cors_origins_must_use_https(monkeypatch):
    clear_config(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://localhost/impactledger",
    )
    monkeypatch.setenv("JWT_SECRET_KEY", "production-test-key-with-at-least-32-bytes")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "http://app.example.test")

    with pytest.raises(RuntimeError, match="must use HTTPS"):
        load_settings()


def test_production_cors_defaults_to_no_browser_origins(monkeypatch):
    clear_config(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://localhost/impactledger",
    )
    monkeypatch.setenv("JWT_SECRET_KEY", "production-test-key-with-at-least-32-bytes")

    assert load_settings().cors_allowed_origins == ()
