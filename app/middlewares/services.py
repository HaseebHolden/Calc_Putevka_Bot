"""Внедрение контейнера сервисов (репозитории + сервисы) в хэндлеры."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from app.services.container import Services

NextType = Callable[[Any, dict[str, Any]], Awaitable[Any]]


@dataclass(slots=True)
class ServicesMiddleware(BaseMiddleware):
    """Кладёт ``services`` в data хэндлера — точки доступа к БД больше нет в хэндлерах."""

    services: Services

    async def __call__(self, handler: NextType, event: TelegramObject, data: dict[str, Any]) -> Any:
        data["services"] = self.services
        return await handler(event, data)


__all__ = ["ServicesMiddleware"]
