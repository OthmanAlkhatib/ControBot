from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv


class ConfigError(ValueError):
    """Raised when a required runtime setting is invalid."""


@dataclass(frozen=True, slots=True)
class Settings:
    bot_token: str
    super_admin_telegram_id: int
    database_path: Path
    log_path: Path
    timezone: ZoneInfo
    log_max_bytes: int = 5 * 1024 * 1024
    log_backup_count: int = 5
    telegram_connect_timeout: float = 10
    telegram_read_timeout: float = 30
    telegram_write_timeout: float = 30
    notification_max_retries: int = 3

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> Settings:
        load_dotenv(env_file)
        token = os.getenv("BOT_TOKEN", "").strip()
        if not token:
            raise ConfigError("BOT_TOKEN is required")
        try:
            admin_id = int(os.environ["SUPER_ADMIN_TELEGRAM_ID"])
        except (KeyError, ValueError) as exc:
            raise ConfigError("SUPER_ADMIN_TELEGRAM_ID must be an integer") from exc
        try:
            timezone = ZoneInfo(os.getenv("TIMEZONE", "Europe/Berlin"))
        except ZoneInfoNotFoundError as exc:
            raise ConfigError("TIMEZONE is not available") from exc

        database_path = Path(os.getenv("DATABASE_PATH", "./data/controbot.db")).expanduser()
        log_path = Path(os.getenv("LOG_PATH", "./output.log")).expanduser()
        return cls(
            bot_token=token,
            super_admin_telegram_id=admin_id,
            database_path=database_path,
            log_path=log_path,
            timezone=timezone,
            log_max_bytes=int(os.getenv("LOG_MAX_BYTES", str(5 * 1024 * 1024))),
            log_backup_count=int(os.getenv("LOG_BACKUP_COUNT", "5")),
            telegram_connect_timeout=float(os.getenv("TELEGRAM_CONNECT_TIMEOUT", "10")),
            telegram_read_timeout=float(os.getenv("TELEGRAM_READ_TIMEOUT", "30")),
            telegram_write_timeout=float(os.getenv("TELEGRAM_WRITE_TIMEOUT", "30")),
            notification_max_retries=int(os.getenv("NOTIFICATION_MAX_RETRIES", "3")),
        )

    def prepare_directories(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
