"""Антифлуд: ограничивает частоту событий от одного пользователя."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

logger = logging.getLogger(__name__)

NextType = Callable[[Any, dict[str, Any]], Awaitable[Any]]


class ThrottlingMiddleware(BaseMiddleware):
    """Скользящее окно: не больше ``limit`` событий за ``period`` секунд.

    ``limit <= 0`` отключает middleware.
    """

    def __init__(self, *, limit: int = 25, period: float = 5.0) -> None:
        self.limit = int(limit)
        self.period = float(period)
        self._hits: dict[int, deque[float]] = defaultdict(deque)

    async def __call__(self, handler: NextType, event: TelegramObject, data: dict[str, Any]) -> Any:
        if self.limit <= 0 or self.period <= 0:
            return await handler(event, data)
        telegram_id = getattr(getattr(event, "from_user", None), "id", None)
        if telegram_id is None:
            return await handler(event, data)

        now = time.monotonic()
        hits = self._hits[int(telegram_id)]
        while hits and now - hits[0] > self.period:
            hits.popleft()
        if len(hits) >= self.limit:
            logger.warning("Троттлинг: пользователь %s слишком активен", telegram_id)
            await self._reject(event)
            return None
        hits.append(now)
        return await handler(event, data)

    @staticmethod
    async def _reject(event: TelegramObject) -> None:
        """Message.answer(text) и CallbackQuery.answer(text) совместимы — используем duck typing."""
        answer = getattr(event, "answer", None)
        if answer is None:
            return
        try:
            await answer("⏳ Слишком много сообщений сразу — подождите пару секунд.")
        except Exception:  # noqa: BLE001 - отказ ответа не должен ронять бота
            logger.debug("Не удалось ответить на throttled событие", exc_info=True)


__all__ = ["ThrottlingMiddleware"]
