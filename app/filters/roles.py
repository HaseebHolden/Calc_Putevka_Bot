"""Фильтры ролей.

Именно фильтры (а не только скрытие кнопок) не дают водителю вызвать
админ-функцию: админ-хэндлеры регистрируются с ``IsAdmin``, а в
guard-роутере есть встречный хэндлер с ``~IsAdmin``, который отвечает
«Недостаточно прав» и логирует попытку.
"""

from __future__ import annotations

from typing import Any

from aiogram.filters import BaseFilter
from aiogram.types import TelegramObject

from app.constants import Role


def actor_telegram_id(event: TelegramObject | Any) -> int | None:
    """Достаёт telegram_id автора события (message / callback / любой с from_user)."""
    user = getattr(event, "from_user", None) or getattr(event, "user", None) or getattr(
        event, "sender", None
    )
    telegram_id = getattr(user, "id", None)
    return int(telegram_id) if telegram_id is not None else None


class IsAdmin(BaseFilter):
    """Пропускает событие только от администратора.

    Приоритет источника прав:
      1. ``is_admin`` / ``role`` из данных, внедрённых RoleMiddleware;
      2. сравнение telegram_id автора события с ``admin_telegram_id`` из конфига
         (работает даже если middleware не отработал — defense in depth).
    """

    def __init__(self, admin_telegram_id: int) -> None:
        self.admin_telegram_id = int(admin_telegram_id)

    async def __call__(
        self,
        event: TelegramObject,
        is_admin: bool | None = None,
        role: str | None = None,
    ) -> bool:
        if is_admin is not None:
            return bool(is_admin)
        if role is not None:
            return role == Role.ADMIN
        actor = actor_telegram_id(event)
        return actor is not None and actor == self.admin_telegram_id


class IsDriver(BaseFilter):
    """Пропускает событие от обычного водителя (не администратора)."""

    def __init__(self, admin_telegram_id: int) -> None:
        self.admin_telegram_id = int(admin_telegram_id)

    async def __call__(
        self,
        event: TelegramObject,
        is_admin: bool | None = None,
        role: str | None = None,
    ) -> bool:
        return not await IsAdmin(self.admin_telegram_id)(event, is_admin=is_admin, role=role)


class IsMember(BaseFilter):
    """Событие должно иметь автора (Message/CallbackQuery), иначе — мимо."""

    async def __call__(self, event: TelegramObject) -> bool:
        return actor_telegram_id(event) is not None


def chat_id_of(event: Any) -> int | None:
    """Chat id для Message и CallbackQuery (нужен middleware-ам ошибок/троттлинга)."""
    candidates = (
        getattr(event, "chat", None),
        getattr(getattr(event, "message", None), "chat", None),
    )
    for chat in candidates:
        chat_id = getattr(chat, "id", None)
        if chat_id is not None:
            return int(chat_id)
    return None


__all__ = ["IsAdmin", "IsDriver", "IsMember", "actor_telegram_id", "chat_id_of"]
