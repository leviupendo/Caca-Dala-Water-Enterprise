from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"  # development | production
    database_url: str = "sqlite:///./water.db"

    # --- auth ---
    jwt_secret: str = Field(min_length=32)
    jwt_expire_minutes: int = 480  # a working day, so the till does not sign out mid-shift
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    cors_origins: str = ""  # comma separated, empty = none
    rate_limit_enabled: bool = True
    scheduler_enabled: bool = True
    auto_migrate: bool = True  # upgrade the database to the latest schema on startup

    business_name: str = "Caca Dala Water Enterprise"

    # --- weekly backup (every Sunday 20:00 Kenya time) ---
    backup_dir: str = "./backups"  # a copy of every weekly backup is kept here
    backup_keep: int = 12  # how many weekly copies to keep on the machine
    backup_email_to: str = ""  # who receives it; comma separated. Empty = save on the machine only
    smtp_host: str = ""  # for Gmail: smtp.gmail.com
    smtp_port: int = 587  # 587 = STARTTLS, 465 = SSL
    smtp_user: str = ""
    smtp_password: str = ""  # for Gmail: an App Password, never the normal password
    smtp_from: str = ""  # defaults to smtp_user

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def backup_recipients(self) -> list[str]:
        return [e.strip() for e in self.backup_email_to.split(",") if e.strip()]

    @property
    def email_configured(self) -> bool:
        return bool(self.backup_recipients and self.smtp_host and self.smtp_user and self.smtp_password)

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def assert_safe_for_environment(self) -> None:
        """Refuse to start in production on SQLite."""
        if self.is_production and self.database_url.startswith("sqlite"):
            raise RuntimeError("Unsafe production configuration: DATABASE_URL must be PostgreSQL in production")


@lru_cache
def get_settings() -> Settings:
    return Settings()
