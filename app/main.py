"""Точка входа.

Запуск:

    python -m venv venv
    venv\\Scripts\\activate  (Linux/macOS: source venv/bin/activate)
    pip install -r requirements.txt
    python -m app.main
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

from app.bot import build, setup_logging
from app.config import Config, load_config
from app.db.database import create_database, init_schema
from app.exceptions import AppError, ConfigError
from app.health import HealthMonitor

logger = logging.getLogger(__name__)


async def run(config: Config) -> None:
    """Поднимает БД, собирает бота, запускает heartbeat-монитор и long polling."""
    db = create_database(
        backend=config.db_backend,
        path=config.db_path,
        database_url=config.database_url,
    )
    await db.connect()
    await init_schema(db)
    logger.info("База данных готова (%s)", config.db_backend)

    bot, dp, services = build(config, db)
    monitor: HealthMonitor | None = None
    try:
        # Пульс пишется только при живом getMe — внешний systemd-таймер ловит зависание.
        monitor = HealthMonitor(bot, heartbeat_file=Path("data/health.heartbeat"))
        monitor.start()
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        if monitor is not None:
            await monitor.stop()
        await services.close()
        logger.info("Остановлено: соединения закрыты")


def main() -> int:
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"❌ Ошибка конфигурации: {exc}", file=sys.stderr)
        print("Скопируйте .env.example в .env и заполните значения.", file=sys.stderr)
        return 2

    setup_logging(config.log_level)
    try:
        asyncio.run(run(config))
    except KeyboardInterrupt:
        print("👋 Бот остановлен (Ctrl+C)")
        return 0
    except AppError as exc:
        logger.exception("Фатальная ошибка приложения")
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
