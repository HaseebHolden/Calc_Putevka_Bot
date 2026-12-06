"""Фоновый монитор живости бота (только стандартная библиотека).

Раз в ``interval`` секунд делает реальный ``bot.get_me()`` и при успехе обновляет
файл-«пульс» (unix-время в секундах). Внешний наблюдатель — systemd-таймер, который
читает возраст файла и перезапускает сервис, если пульс пропал.

Зачем: ``Restart=always`` ловит падения процесса, но не ловит зависание —
заблокированный event loop, не отвечающий getMe или пропавшую сеть до Telegram.
Монитор сам ничего не перезапускает и наружу не бросает: он лишь перестаёт
обновлять файл, и сигнал «бот жив» гаснет сам.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_INTERVAL_SECONDS = 60
DEFAULT_MAX_FAILURES = 3
DEFAULT_CALL_TIMEOUT_SECONDS = 15.0


class HealthMonitor:
    """Пишет heartbeat-файл, пока Telegram отвечает на getMe."""

    def __init__(
        self,
        bot: Any,
        *,
        heartbeat_file: Path,
        interval: int = DEFAULT_INTERVAL_SECONDS,
        max_failures: int = DEFAULT_MAX_FAILURES,
        call_timeout: float = DEFAULT_CALL_TIMEOUT_SECONDS,
    ) -> None:
        self._bot = bot
        self._heartbeat_file = Path(heartbeat_file)
        self._interval = max(int(interval), 1)
        self._max_failures = max(int(max_failures), 1)
        self._call_timeout = float(call_timeout)
        self._failures = 0
        self._task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------ свойства
    @property
    def failures(self) -> int:
        """Подряд идущие неудачные проверки (0 — связь с Telegram есть)."""
        return self._failures

    @property
    def heartbeat_file(self) -> Path:
        return self._heartbeat_file

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    # ------------------------------------------------------------------- запуск
    def start(self) -> None:
        """Пишет первый heartbeat сразу и поднимает фоновую задачу.

        Первый heartbeat до первого getMe нужен, чтобы внешний таймер не успел
        перезапустить сервис, пока бот только поднимается.
        """
        if self._task is not None:  # повторный start идемпотентен
            return
        self._write_heartbeat()
        self._task = asyncio.create_task(self._run(), name="health-monitor")
        logger.info(
            "health-monitor запущен: interval=%d с, timeout=%.1f с, max_failures=%d, файл=%s",
            self._interval,
            self._call_timeout,
            self._max_failures,
            self._heartbeat_file,
        )

    async def stop(self) -> None:
        """Отменяет фоновую задачу; повторный вызов безопасен."""
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001 - монитор не должен мешать корректной остановке
            logger.exception("health: ошибка при остановке мониторинга")
        logger.info("health-monitor остановлен")

    # ---------------------------------------------------------------------- цикл
    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self._interval)
            await self._check()

    async def _check(self) -> None:
        """Одна проверка: успех — обновить heartbeat, ошибка — дать файлу устареть."""
        try:
            await asyncio.wait_for(self._bot.get_me(), timeout=self._call_timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - сеть, таймаут, разбор ответа
            self._failures += 1
            logger.warning(
                "health: getMe не удался (%d/%d): %s",
                self._failures,
                self._max_failures,
                exc,
            )
            if self._failures >= self._max_failures:
                logger.warning(
                    "health: heartbeat не обновляется %d попыток подряд — "
                    "внешний наблюдатель перезапустит сервис",
                    self._failures,
                )
            return
        if self._failures:
            logger.info(
                "health: связь с Telegram восстановлена после %d ошибок", self._failures
            )
            self._failures = 0
        self._write_heartbeat()

    # ------------------------------------------------------------------ heartbeat
    def _write_heartbeat(self) -> None:
        try:
            self._heartbeat_file.parent.mkdir(parents=True, exist_ok=True)
            self._heartbeat_file.write_text(str(int(time.time())), encoding="utf-8")
        except Exception:  # noqa: BLE001 - недоступный диск не роняет бота
            logger.exception("health: не удалось записать heartbeat %s", self._heartbeat_file)


__all__ = [
    "DEFAULT_CALL_TIMEOUT_SECONDS",
    "DEFAULT_INTERVAL_SECONDS",
    "DEFAULT_MAX_FAILURES",
    "HealthMonitor",
]
