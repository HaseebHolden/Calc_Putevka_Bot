"""Общие команды: /start, /help, /cancel."""

from __future__ import annotations

import logging

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.constants import CMD_CANCEL, CMD_HELP
from app.keyboards.reply import main_menu
from app.models.domain import UserAccount
from app.services import reports
from app.services.container import Services

logger = logging.getLogger(__name__)


def create_common_router() -> Router:
    """Роутер базовых команд, доступных всем."""
    router = Router(name="common")

    @router.message(CommandStart())
    async def cmd_start(
        message: Message,
        state: FSMContext,
        account: UserAccount,
        services: Services,
    ) -> None:
        """Приветствие и главное меню (пользователь уже создан RoleMiddleware)."""
        await state.clear()
        month_row, _ = await services.trip_service.month_info(account)
        await message.answer(
            reports.welcome_text(account, services.clock.month_key(), month_row),
            reply_markup=main_menu(account.is_admin),
        )
        logger.info("Старт: пользователь %s, роль %s", account.telegram_id, account.role)

    @router.message(Command(CMD_HELP))
    async def cmd_help(message: Message, account: UserAccount) -> None:
        await message.answer(
            reports.help_text(account.is_admin),
            reply_markup=main_menu(account.is_admin),
        )

    @router.message(Command(CMD_CANCEL))
    async def cmd_cancel(message: Message, state: FSMContext, account: UserAccount) -> None:
        """Отменяет любой пошаговый ввод (FSM-диалог)."""
        data = await state.get_data()
        await state.clear()
        logger.info("Отмена FSM: пользователь %s (поля: %s)", account.telegram_id, sorted(data))
        await message.answer(
            "✅ Ввод отменён. Возвращаюсь в главное меню.",
            reply_markup=main_menu(account.is_admin),
        )

    return router


__all__ = ["create_common_router"]
