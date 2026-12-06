"""Guard-роутер: отказы при попытке вызвать админ-функции и запасные ответы.

Регистрируется последним, поэтому ловает всё, что не разрешили
фильтры предыдущих роутеров: админ-команды от водителей, «мёртвые»
inline-кнопки и произвольный текст.
"""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app.config import Config
from app.constants import (
    ADMIN_COMMANDS,
    BTN_ADMIN_PANEL,
    CB_ADMIN_PREFIX,
    MSG_DENIED,
    MSG_UNKNOWN,
)
from app.filters.roles import IsAdmin
from app.models.domain import UserAccount
from app.services import reports

logger = logging.getLogger(__name__)

# Дополнительные названия «запрещённых» команд, кроме канонических.
EXTRA_ADMIN_COMMANDS: tuple[str, ...] = ("settings", "panel", "export_csv", "all_trips")


def create_guard_router(config: Config) -> Router:
    router = Router(name="guards")
    not_admin = ~IsAdmin(config.admin_telegram_id)

    @router.message(Command(*ADMIN_COMMANDS, *EXTRA_ADMIN_COMMANDS), not_admin)
    async def deny_admin_command(
        message: Message, account: UserAccount | None = None
    ) -> None:
        """Водитель попросил админ-команду → «Недостаточно прав» + запись в лог."""
        command = (message.text or "").split()[0] if message.text else "?"
        logger.warning(
            "ACCESS DENIED: пользователь %s (роль %s) вызвал админ-команду %s",
            account.telegram_id if account else "?",
            account.role if account else "?",
            command,
        )
        await message.answer(reports.denied_text(command))

    @router.message(F.text == BTN_ADMIN_PANEL, not_admin)
    async def deny_admin_button(
        message: Message, account: UserAccount | None = None
    ) -> None:
        logger.warning(
            "ACCESS DENIED: пользователь %s нажал «%s»",
            account.telegram_id if account else "?",
            BTN_ADMIN_PANEL,
        )
        await message.answer(reports.denied_text(BTN_ADMIN_PANEL))

    @router.callback_query(F.data.startswith(CB_ADMIN_PREFIX), not_admin)
    async def deny_admin_callback(callback: CallbackQuery) -> None:
        """Inline-кнопка админ-панели от водителя (например, осталась в истории чата)."""
        logger.warning(
            "ACCESS DENIED: пользователь %s нажал админ-кнопку %s",
            callback.from_user.id,
            callback.data,
        )
        await callback.answer(MSG_DENIED, show_alert=True)

    @router.callback_query(F.data == "noop")
    async def noop(callback: CallbackQuery) -> None:
        await callback.answer()

    @router.callback_query()
    async def stale_callback(callback: CallbackQuery) -> None:
        """Любая незнакомая inline-кнопка: снимаем «часы» в клиенте и подсказываем."""
        await callback.answer("Эта кнопка больше не активна", show_alert=True)

    @router.message(~F.text)
    async def unsupported(message: Message) -> None:
        await message.answer("🤖 Я принимаю только текст и кнопки меню.")

    @router.message(F.text)
    async def unknown(message: Message) -> None:
        await message.answer(MSG_UNKNOWN)

    return router


__all__ = ["EXTRA_ADMIN_COMMANDS", "create_guard_router"]
