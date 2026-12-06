"""Сборка бота и диспетчера: регистрация роутеров, middleware и команд меню."""

from __future__ import annotations

import logging

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType, ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault
from aiogram.utils.token import TokenValidationError

from app.config import Config
from app.constants import (
    CMD_CANCEL,
    CMD_CURRENT,
    CMD_HELP,
    CMD_MY_TRIPS,
    CMD_NEW_TRIP,
    CMD_START,
)
from app.db.database import Database
from app.exceptions import ConfigError
from app.handlers import (
    create_admin_router,
    create_common_router,
    create_driver_router,
    create_guard_router,
)
from app.middlewares import setup as setup_middlewares
from app.services.container import Services, build_services  # noqa: F401  (реэкспорт для типов)

logger = logging.getLogger(__name__)

DRIVER_COMMANDS: tuple[tuple[str, str], ...] = (
    (CMD_START, "Начать работу"),
    (CMD_NEW_TRIP, "Новая смена"),
    (CMD_MY_TRIPS, "Мои смены"),
    (CMD_CURRENT, "Текущий расчёт за месяц"),
    (CMD_HELP, "Справка"),
    (CMD_CANCEL, "Отменить ввод"),
)


def setup_logging(level: str = "INFO") -> None:
    """Логи в stdout: ошибки, действия админа и отказы в доступе."""
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)


def create_bot(config: Config) -> Bot:
    """Bot с HTML по умолчанию (токен только из окружения)."""
    try:
        return Bot(
            token=config.bot_token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
    except TokenValidationError as exc:
        raise ConfigError(f"Некорректный TELEGRAM_BOT_TOKEN: {exc}") from exc


def create_dispatcher(config: Config, services: Services) -> Dispatcher:
    """Dispatcher с middleware и роутерами (common → driver → admin → guards)."""
    dp = Dispatcher(storage=MemoryStorage())
    # Бот работает только в личных сообщениях: групповые/канальные апдейты игнорируются.
    dp.message.filter(F.chat.type == ChatType.PRIVATE)
    setup_middlewares(dp, services, config)

    dp.include_router(create_common_router())
    dp.include_router(create_driver_router())
    dp.include_router(create_admin_router(config))
    dp.include_router(create_guard_router(config))  # последний — отказы и fallback

    async def _on_startup(bot: Bot) -> None:
        await bot.delete_webhook(drop_pending_updates=True)
        await sync_commands(bot, config)
        logger.info("Бот запущен. Администратор: %s", config.admin_telegram_id)

    dp.startup.register(_on_startup)
    return dp


async def sync_commands(bot: Bot, config: Config) -> None:
    """Команды в меню Telegram: общие для всех, админские — только админу."""
    await bot.set_my_commands(
        [BotCommand(command=name, description=help_text) for name, help_text in DRIVER_COMMANDS],
        scope=BotCommandScopeDefault(),
    )
    admin_only = [
        BotCommand(command="admin", description="Админ-панель"),
        BotCommand(command="stats", description="Статистика за месяц"),
        BotCommand(command="drivers", description="Список водителей"),
        BotCommand(command="export", description="Экспорт CSV"),
        BotCommand(command="set_balance", description="Изменить данные месяца"),
    ]
    try:
        await bot.set_my_commands(
            admin_only,
            scope=BotCommandScopeChat(chat_id=config.admin_telegram_id),
        )
    except Exception as exc:  # noqa: BLE001 - пользователь мог заблокировать бота
        logger.warning("Не удалось задать админские команды: %s", exc)


def build(config: Config, db: Database) -> tuple[Bot, Dispatcher, Services]:
    """Полная сборка: сервисы → бот → диспетчер."""
    services = build_services(db, config)
    return create_bot(config), create_dispatcher(config, services), services


__all__ = [
    "DRIVER_COMMANDS",
    "build",
    "create_bot",
    "create_dispatcher",
    "setup_logging",
    "sync_commands",
]
