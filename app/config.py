"""Загрузка конфигурации из переменных окружения.

Никаких секретов в коде: токен и идентификатор администратора читаются
только из окружения (файл ``.env`` подхватывается python-dotenv).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from app.exceptions import ConfigError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "putevka.db"
SUPPORTED_BACKENDS = ("sqlite", "postgres")


@dataclass(frozen=True, slots=True)
class Config:
    """Настройки приложения."""

    bot_token: str
    admin_telegram_id: int
    db_backend: str = "sqlite"
    db_path: Path = DEFAULT_DB_PATH
    database_url: str = ""
    timezone: str = "Europe/Moscow"
    log_level: str = "INFO"
    throttle_limit: int = 25
    throttle_period: float = 5.0

    # -- производные значения -------------------------------------------------
    @property
    def is_postgres(self) -> bool:
        return self.db_backend == "postgres"

    def validate(self) -> None:
        """Проверяет конфиг и бросает ConfigError с понятным текстом."""
        if not self.bot_token or self.bot_token.startswith("REPLACE"):
            raise ConfigError(
                "Не задан TELEGRAM_BOT_TOKEN. Скопируйте .env.example в .env "
                "и укажите токен от @BotFather."
            )
        if ":" not in self.bot_token:
            raise ConfigError(
                "TELEGRAM_BOT_TOKEN имеет неверный формат, ожидается '123456:ABC...'"
            )
        if self.admin_telegram_id <= 0:
            raise ConfigError(
                "Не задан корректный ADMIN_TELEGRAM_ID (должен быть положительным числом)."
            )
        if self.db_backend not in SUPPORTED_BACKENDS:
            raise ConfigError(
                f"DB_BACKEND должен быть одним из {SUPPORTED_BACKENDS}, "
                f"получено: {self.db_backend!r}"
            )
        if self.db_backend == "postgres" and not self.database_url:
            raise ConfigError(
                "DB_BACKEND=postgres, но не задан DATABASE_URL "
                "(пример: postgresql://user:pass@localhost:5432/putevka)."
            )


def _as_int(raw: str | None, *, name: str, default: int = 0) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:  # pragma: no cover - защитный branch
        raise ConfigError(f"Переменная {name} должна быть целым числом") from exc


def _as_float(raw: str | None, *, name: str, default: float = 0.0) -> float:
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw.strip().replace(",", "."))
    except ValueError as exc:  # pragma: no cover
        raise ConfigError(f"Переменная {name} должна быть числом") from exc


def load_config(
    env: Mapping[str, str] | None = None,
    *,
    dotenv_path: str | os.PathLike[str] | None = None,
    override_dotenv: bool = False,
) -> Config:
    """Собирает конфигурацию.

    :param env: источник переменных (по умолчанию ``os.environ``).
    :param dotenv_path: путь к .env; если ``None`` — ищется в корне проекта.
    :param override_dotenv: перезаписывать ли уже установленные переменные из .env.
    """
    if env is None:
        candidates = [
            Path(dotenv_path) if dotenv_path else PROJECT_ROOT / ".env",
            Path.cwd() / ".env",
        ]
        for candidate in candidates:
            if candidate.is_file():
                load_dotenv(candidate, override=override_dotenv)
                break
        env = os.environ

    db_path_raw = (env.get("DB_PATH") or "").strip()
    db_path = Path(db_path_raw) if db_path_raw else DEFAULT_DB_PATH
    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / db_path

    config = Config(
        bot_token=(env.get("TELEGRAM_BOT_TOKEN") or "").strip(),
        admin_telegram_id=_as_int(env.get("ADMIN_TELEGRAM_ID"), name="ADMIN_TELEGRAM_ID"),
        db_backend=(env.get("DB_BACKEND") or "sqlite").strip().lower(),
        db_path=db_path,
        database_url=(env.get("DATABASE_URL") or "").strip(),
        timezone=(env.get("TIMEZONE") or "Europe/Moscow").strip() or "Europe/Moscow",
        log_level=(env.get("LOG_LEVEL") or "INFO").strip().upper() or "INFO",
        throttle_limit=_as_int(env.get("THROTTLE_LIMIT"), name="THROTTLE_LIMIT", default=25),
        throttle_period=_as_float(env.get("THROTTLE_PERIOD"), name="THROTTLE_PERIOD", default=5.0),
    )
    config.validate()
    return config
