import pytest

from app.config import Settings

SECRET = "x" * 40


def test_production_refuses_sqlite():
    with pytest.raises(RuntimeError):
        Settings(_env_file=None, jwt_secret=SECRET, app_env="production", database_url="sqlite:///./w.db").assert_safe_for_environment()


def test_production_accepts_postgres_and_development_accepts_sqlite():
    Settings(_env_file=None, jwt_secret=SECRET, app_env="production", database_url="postgresql+psycopg://u:p@db/w").assert_safe_for_environment()
    Settings(_env_file=None, jwt_secret=SECRET, database_url="sqlite:///./w.db").assert_safe_for_environment()


def test_short_jwt_secret_is_refused():
    with pytest.raises(ValueError):
        Settings(_env_file=None, jwt_secret="short")
