"""Тесты HealthMonitor: heartbeat-файл, реакция на ошибки getMe, отмена задачи.

Сеть не используется: getMe подменяется маленьким «утиным» фейком, а в тесте с
RecordingSession из conftest — настоящим Bot без HTTP.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any

import pytest
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import GetMe
from aiogram.types import User

from app import main as main_module
from app.health import HealthMonitor
from tests.conftest import make_bot


class FakeBot:
    """Бот, у которого get_me делает ровно то, что нужно тесту."""

    def __init__(self, *, error: Exception | None = None, delay: float = 0.0) -> None:
        self.calls = 0
        self.error = error
        self.delay = delay

    async def get_me(self) -> Any:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return User(id=1, is_bot=True, first_name="bot")


def make_monitor(tmp_path: Path, bot: Any, **kwargs: Any) -> HealthMonitor:
    return HealthMonitor(bot, heartbeat_file=tmp_path / "data" / "health.heartbeat", **kwargs)


def plant_stale_heartbeat(monitor: HealthMonitor, *, age: int = 3600) -> int:
    """Создаёт «устаревший» heartbeat с заведомо старым содержимым и mtime."""
    stale = int(time.time()) - age
    monitor.heartbeat_file.parent.mkdir(parents=True, exist_ok=True)
    monitor.heartbeat_file.write_text(str(stale), encoding="utf-8")
    os.utime(monitor.heartbeat_file, (stale, stale))
    return stale


# ------------------------------------------------------------------ старт/стоп
async def test_start_writes_initial_heartbeat(tmp_path) -> None:
    """Первый heartbeat пишется сразу, до первого getMe — иначе таймер трогает бота."""
    bot = FakeBot()
    monitor = make_monitor(tmp_path, bot, interval=3600)
    monitor.start()
    try:
        payload = monitor.heartbeat_file.read_text(encoding="utf-8")
        assert int(payload) == pytest.approx(int(time.time()), abs=5)
        assert bot.calls == 0
        assert monitor.running is True
    finally:
        await monitor.stop()
    assert monitor.running is False
    assert monitor._task is None


# ------------------------------------------------------------------- успех check
async def test_successful_check_updates_heartbeat(tmp_path, caplog) -> None:
    caplog.set_level(logging.INFO, logger="app.health")
    monitor = make_monitor(tmp_path, FakeBot())
    stale = plant_stale_heartbeat(monitor)
    monitor._failures = 2

    await monitor._check()

    assert monitor.failures == 0
    assert int(monitor.heartbeat_file.read_text(encoding="utf-8")) > stale
    assert monitor.heartbeat_file.stat().st_mtime > stale
    assert "связь с Telegram восстановлена после 2 ошибок" in caplog.text


async def test_repeated_success_does_not_log_recovery(tmp_path, caplog) -> None:
    """INFO про восстановление — только после ошибок, а не каждый тик."""
    caplog.set_level(logging.INFO, logger="app.health")
    monitor = make_monitor(tmp_path, FakeBot())
    monitor._write_heartbeat()
    await monitor._check()
    await monitor._check()
    assert monitor.failures == 0
    assert "восстановлена" not in caplog.text


# ------------------------------------------------------------------ отказ check
async def test_failed_check_does_not_update_heartbeat(tmp_path, caplog) -> None:
    """На ошибках heartbeat намеренно устаревает; после успеха снова обновляется."""
    caplog.set_level(logging.INFO, logger="app.health")
    bot = FakeBot(error=TelegramNetworkError(GetMe(), "network is unreachable"))
    monitor = make_monitor(tmp_path, bot, max_failures=3)
    stale = plant_stale_heartbeat(monitor)

    await monitor._check()
    assert monitor.failures == 1
    assert bot.calls == 1
    assert int(monitor.heartbeat_file.read_text(encoding="utf-8")) == stale
    assert monitor.heartbeat_file.stat().st_mtime == stale
    assert "getMe не удался (1/3)" in caplog.text

    await monitor._check()
    await monitor._check()
    assert monitor.failures == 3
    assert monitor.heartbeat_file.stat().st_mtime == stale  # файл так и не тронут
    assert "heartbeat не обновляется 3 попыток подряд" in caplog.text

    bot.error = None
    await monitor._check()
    assert monitor.failures == 0
    assert monitor.heartbeat_file.stat().st_mtime > stale
    assert "связь с Telegram восстановлена после 3 ошибок" in caplog.text


async def test_timeout_handled_as_failure(tmp_path, caplog) -> None:
    """Зависший getMe превращается в ошибку, а не в исключение наружу."""
    caplog.set_level(logging.WARNING, logger="app.health")
    monitor = make_monitor(tmp_path, FakeBot(delay=0.5), call_timeout=0.1)

    await monitor._check()  # не бросает

    assert monitor.failures == 1
    assert "getMe не удался (1/3)" in caplog.text
    assert not monitor.heartbeat_file.exists()


# ----------------------------------------------------------- фоновый цикл и отмена
async def test_run_loop_stops_on_cancel(tmp_path) -> None:
    bot = FakeBot()
    monitor = make_monitor(tmp_path, bot, interval=1)
    monitor.start()
    task = monitor._task
    assert task is not None
    assert task.get_name() == "health-monitor"

    await asyncio.sleep(0.2)
    assert bot.calls == 0  # раньше interval ни одной проверки

    await asyncio.sleep(1.0)
    assert bot.calls >= 1  # цикл реально стучится

    await monitor.stop()
    assert monitor._task is None
    assert task.cancelled()
    await monitor.stop()  # повторный stop безопасен


async def test_double_start_is_idempotent(tmp_path) -> None:
    monitor = make_monitor(tmp_path, FakeBot(), interval=3600)
    monitor.start()
    task = monitor._task
    monitor.start()
    assert monitor._task is task
    await monitor.stop()


# ---------------------------------------------------------------- запись файла
def test_write_heartbeat_handles_unwritable_path(tmp_path, caplog) -> None:
    """Родительский путь — файл, а не каталог: запись невозможна, но бот живёт дальше."""
    caplog.set_level(logging.ERROR, logger="app.health")
    blocker = tmp_path / "blocker"
    blocker.write_text("this is a file", encoding="utf-8")
    monitor = HealthMonitor(FakeBot(), heartbeat_file=blocker / "health.heartbeat")

    monitor._write_heartbeat()  # не падает

    assert "не удалось записать heartbeat" in caplog.text
    assert not (blocker / "health.heartbeat").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX-специфичный недоступный путь")
def test_write_heartbeat_handles_unwritable_posix_path(caplog) -> None:
    caplog.set_level(logging.ERROR, logger="app.health")
    monitor = HealthMonitor(FakeBot(), heartbeat_file=Path("/nonexistent/readonly/x"))
    monitor._write_heartbeat()  # не падает
    assert "не удалось записать heartbeat" in caplog.text


# ------------------------------------------------- настоящий Bot с фейковой сессией
async def test_monitor_with_recording_session_bot(tmp_path) -> None:
    """HealthMonitor совместим с настоящим Bot: start/check/stop без обращения к сети."""
    bot = make_bot()
    monitor = HealthMonitor(
        bot, heartbeat_file=tmp_path / "data" / "health.heartbeat", interval=1
    )
    monitor.start()
    try:
        assert monitor.heartbeat_file.exists()
        await monitor._check()
        assert monitor.failures == 0
        assert "GetMe" in [type(call).__name__ for call in bot.session.calls]
    finally:
        await monitor.stop()
    assert monitor.running is False


async def test_run_starts_and_stops_monitor(monkeypatch, config, tmp_path) -> None:
    """run() поднимает монитор до polling и гасит его в finally даже при падении polling."""
    started: list[HealthMonitor] = []
    stopped: list[HealthMonitor] = []
    closed: list[bool] = []

    class Watcher(HealthMonitor):
        def __init__(self, bot: Any, **kwargs: Any) -> None:
            kwargs["heartbeat_file"] = tmp_path / "health.heartbeat"
            super().__init__(bot, **kwargs)

        def start(self) -> None:
            started.append(self)
            self._write_heartbeat()

        async def stop(self) -> None:
            stopped.append(self)

    class FakeDB:
        async def connect(self) -> None:
            return None

    class FakeServices:
        async def close(self) -> None:
            closed.append(True)

    class FakeDispatcher:
        def resolve_used_update_types(self) -> list[str]:
            return []

        async def start_polling(self, bot: Any, allowed_updates: Any = None) -> None:
            raise RuntimeError("polling stopped")

    async def fake_init_schema(db: Any) -> None:
        return None

    monkeypatch.setattr(main_module, "create_database", lambda **kwargs: FakeDB())
    monkeypatch.setattr(main_module, "init_schema", fake_init_schema)
    monkeypatch.setattr(
        main_module, "build", lambda cfg, db: (make_bot(), FakeDispatcher(), FakeServices())
    )
    monkeypatch.setattr(main_module, "HealthMonitor", Watcher)

    with pytest.raises(RuntimeError):
        await main_module.run(config)

    assert len(started) == 1
    assert started[0].heartbeat_file == tmp_path / "health.heartbeat"
    assert stopped == started  # stop вызван ровно один раз
    assert closed == [True]  # соединения всё равно закрыты



