"""Фикстуры тестов: временная SQLite, сервисы, фейковая Telegram-сессия."""

from __future__ import annotations

import time
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path
from typing import Any

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import SendMessage, TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import CallbackQuery, Message, Update

from app.config import Config
from app.constants import Role
from app.db.database import SqliteDatabase, init_schema
from app.models.domain import UserAccount
from app.services.container import Services, build_services

ADMIN_ID = 777
DRIVER_ID = 100
BOT_TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"


# ---------------------------------------------------------------------------
# Конфигурация и БД
# ---------------------------------------------------------------------------
@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(
        bot_token=BOT_TOKEN,
        admin_telegram_id=ADMIN_ID,
        db_backend="sqlite",
        db_path=tmp_path / "test.db",
        timezone="UTC",
        log_level="WARNING",
        throttle_limit=0,
        throttle_period=1.0,
    )


@pytest.fixture
async def db(config: Config) -> AsyncGenerator[Any, None]:
    database = SqliteDatabase(config.db_path)
    await database.connect()
    await init_schema(database)
    yield database
    await database.close()


@pytest.fixture
async def services(db: Any, config: Config) -> Services:
    return build_services(db, config)


@pytest.fixture
async def driver_account(services: Services) -> UserAccount:
    return await services.users.get_or_create(
        DRIVER_ID, first_name="Иван", username="ivan_driver", role=Role.DRIVER
    )


@pytest.fixture
async def second_driver_account(services: Services) -> UserAccount:
    return await services.users.get_or_create(
        DRIVER_ID + 1, first_name="Павел", username="pavel", role=Role.DRIVER
    )


@pytest.fixture
async def admin_account(services: Services) -> UserAccount:
    return await services.users.get_or_create(
        ADMIN_ID, first_name="Пётр", username="petr_admin", role=Role.ADMIN
    )


# ---------------------------------------------------------------------------
# Фейковая сессия: пишет вызовы Bot API вместо сети
# ---------------------------------------------------------------------------
class RecordingSession(BaseSession):
    """Сохраняет исходящие методы в ``self.calls`` и возвращает заглушки."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod[Any]] = []

    async def close(self) -> None:  # pragma: no cover - ресурсов нет
        return None

    async def stream_content(  # pragma: no cover - не используется в тестах
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes, None]:
        yield b""

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[TelegramType],
        timeout: int | None = None,
        **kwargs: Any,
    ) -> TelegramType:
        self.calls.append(method)
        return self._stub_result(bot, method)

    @staticmethod
    def _stub_result(bot: Bot, method: TelegramMethod[Any]) -> Any:
        if isinstance(method, (SendMessage,)) or type(method).__name__ in {
            "SendDocument",
            "SendPhoto",
        }:
            payload = {
                "message_id": len(bot.session.calls),  # type: ignore[attr-defined]
                "date": int(time.time()),
                "chat": {"id": getattr(method, "chat_id", 1) or 1, "type": "private"},
            }
            return Message.model_validate(payload, context={"bot": bot})
        return True

    # -- удобства для ассертов ---------------------------------------------
    @property
    def texts(self) -> list[str]:
        return [str(getattr(call, "text", "") or "") for call in self.calls]

    def last_text(self) -> str:
        return self.texts[-1] if self.texts else ""

    def contains(self, needle: str) -> bool:
        return any(needle in text for text in self.texts)


def make_bot() -> Bot:
    return Bot(token=BOT_TOKEN, session=RecordingSession())


@pytest.fixture
def bot() -> Iterator[Bot]:
    yield make_bot()


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Гарантия герметичности: настоящий HTTP-запрос к Telegram из тестов невозможен."""
    from aiogram.client.session.aiohttp import AiohttpSession

    async def _forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(
            "Тест попытался обратиться к Telegram API — используйте tests.conftest.make_bot()"
        )

    monkeypatch.setattr(AiohttpSession, "make_request", _forbidden)
    monkeypatch.setattr(AiohttpSession, "close", lambda self: _noop())


async def _noop() -> None:
    return None


# ---------------------------------------------------------------------------
# Фабрики событий Telegram
# ---------------------------------------------------------------------------
def user_payload(
    telegram_id: int = DRIVER_ID,
    first_name: str = "Иван",
    username: str | None = "ivan",
) -> dict[str, Any]:
    return {
        "id": telegram_id,
        "is_bot": False,
        "first_name": first_name,
        "username": username,
    }


def message_payload(
    text: str,
    telegram_id: int = DRIVER_ID,
    message_id: int = 1,
) -> dict[str, Any]:
    return {
        "message_id": message_id,
        "date": int(time.time()),
        "chat": {"id": telegram_id, "type": "private", "first_name": "Иван"},
        "from": user_payload(telegram_id),
        "text": text,
    }


def callback_payload(data: str, telegram_id: int = DRIVER_ID) -> dict[str, Any]:
    return {
        "id": f"cb-{data}-{telegram_id}",
        "from": user_payload(telegram_id),
        "chat_instance": "1",
        "message": message_payload("📝 Сводка", telegram_id),
        "data": data,
    }


@pytest.fixture
def make_message(bot: Bot):
    """Возвращает фабрику Message, привязанную к фейковому боту."""

    def _make(text: str, telegram_id: int = DRIVER_ID) -> Message:
        return Message.model_validate(message_payload(text, telegram_id), context={"bot": bot})

    return _make


@pytest.fixture
def make_callback(bot: Bot):
    """Возвращает фабрику CallbackQuery, привязанную к фейковому боту."""

    def _make(data: str, telegram_id: int = DRIVER_ID) -> CallbackQuery:
        return CallbackQuery.model_validate(
            callback_payload(data, telegram_id), context={"bot": bot}
        )

    return _make


@pytest.fixture
def make_update():
    """Фабрика Update — для прогонов через Dispatcher.feed_update."""

    def _message(text: str, telegram_id: int = DRIVER_ID, update_id: int = 1) -> Update:
        return Update(update_id=update_id, message=message_payload(text, telegram_id, update_id))

    def _callback(data: str, telegram_id: int = DRIVER_ID, update_id: int = 1) -> Update:
        return Update(update_id=update_id, callback_query=callback_payload(data, telegram_id))

    return type(
        "UpdateFactory",
        (),
        {"message": staticmethod(_message), "callback": staticmethod(_callback)},
    )


# ---------------------------------------------------------------------------
# Наполнение БД
# ---------------------------------------------------------------------------
async def seed_month(
    services: Services,
    user: UserAccount,
    year_month: str,
    odometer_start: float,
    balance: float,
    specs: list[tuple[float, float, float]],
) -> list:
    """Заполняет данные месяца и смены.

    :param odometer_start: показания спидометра на начало месяца, км;
    :param balance: остаток топлива в баке на начало месяца, л;
    :param specs: [(odometer_end, fuel_per_100km, received_fuel), ...] — смены месяца.
    """

    from decimal import Decimal

    from app.models.domain import TripDraft

    await services.month_data.upsert(user.id, year_month, odometer_start, balance)
    reports_list = []
    for end, rate, received in specs:
        draft = TripDraft(
            year_month=year_month,
            odometer_start=Decimal(str(odometer_start)),
            start_balance=Decimal(str(balance)),
            odometer_end=Decimal(str(end)),
            fuel_per_100km=Decimal(str(rate)),
            received_fuel=Decimal(str(received)),
            month_data_exists=True,
        )
        reports_list.append(await services.trip_service.save(user, draft))
    return reports_list


async def seed_current_month(services: Services, user: UserAccount, specs, balance: float = 150.0,
                             odometer_start: float = 12400.0) -> list:
    """Шорткат: наполняет смены текущими месяцем (год/месяц берутся из Clock)."""
    return await seed_month(services, user, services.clock.month_key(), odometer_start, balance, specs)


__all__ = [
    "ADMIN_ID",
    "BOT_TOKEN",
    "DRIVER_ID",
    "RecordingSession",
    "admin_account",
    "bot",
    "callback_payload",
    "config",
    "db",
    "driver_account",
    "make_bot",
    "make_callback",
    "make_message",
    "make_update",
    "message_payload",
    "second_driver_account",
    "seed_month",
    "services",
    "user_payload",
]
