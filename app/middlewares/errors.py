"""Логирование ошибок и дружественное сообщение пользователю."""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from app.constants import MSG_INTERNAL_ERROR
from app.filters.roles import chat_id_of

logger = logging.getLogger(__name__)

NextType = Callable[[Any, dict[str, Any]], Awaitable[Any]]


class ErrorNotifyMiddleware(BaseMiddleware):
    """Логирует traceback и не даёт упасть обработчику на глазах у пользователя."""

    async def __call__(self, handler: NextType, event: TelegramObject, data: dict[str, Any]) -> Any:
        try:
            return await handler(event, data)
        except Exception:  # noqa: BLE001
            logger.exception("Ошибка при обработке %s", type(event).__name__)
            bot = data.get("bot")
            chat_id = chat_id_of(event)
            if bot is not None and chat_id is not None:
                try:
                    await bot.send_message(chat_id=chat_id, text=MSG_INTERNAL_ERROR)
                except Exception:  # noqa: BLE001
                    logger.exception("Не удалось отправить сообщение об ошибке")
            return None


__all__ = ["ErrorNotifyMiddleware"]
