"""Регистрация пользователя и внедрение его роли.

Это единственный источник прав для фильтров: ``IsAdmin`` читает
``is_admin``/``role`` из data, куда их положил этот middleware.
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from app.config import Config
from app.constants import Role
from app.filters.roles import actor_telegram_id
from app.services.container import Services

logger = logging.getLogger(__name__)

NextType = Callable[[Any, dict[str, Any]], Awaitable[Any]]


class RoleMiddleware(BaseMiddleware):
    """Создаёт запись в БД при первом сообщении и определяет роль."""

    def __init__(self, services: Services, config: Config) -> None:
        self._services = services
        self._config = config

    async def __call__(self, handler: NextType, event: TelegramObject, data: dict[str, Any]) -> Any:
        telegram_id = actor_telegram_id(event)
        if telegram_id is not None:
            user = getattr(event, "from_user", None)
            role = Role.ADMIN if telegram_id == self._config.admin_telegram_id else Role.DRIVER
            account = await self._services.users.get_or_create(
                telegram_id,
                first_name=getattr(user, "first_name", "") or "",
                username=getattr(user, "username", None),
                role=role,
            )
            data["account"] = account
            data["role"] = account.role
            data["is_admin"] = account.is_admin
            data["telegram_id"] = account.telegram_id
            data["is_new_user"] = False
        return await handler(event, data)


__all__ = ["RoleMiddleware"]
