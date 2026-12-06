"""CLI миграций.

    python -m migrations status             # какие миграции применены / ожидаются
    python -m migrations migrate            # применить недостающие
    python -m migrations rollback 000       # откатить всё (вернуть month_balances и trips «по сменам»)

Подключение берётся из .env (DB_BACKEND / DB_PATH / DATABASE_URL).
Перед откатом сделайте резервную копию файла БД.
"""

from __future__ import annotations

import asyncio
import sys

from app.config import load_config
from app.db.database import create_database
from app.db.schema import build_schema  # noqa: F401  (подсказка по актуальной схеме в выводе)
from migrations.runner import (
    applied_versions,
    discover_migrations,
    rollback_migrations,
    run_migrations,
)


async def _connect():
    config = load_config()
    db = create_database(
        backend=config.db_backend,
        path=config.db_path,
        database_url=config.database_url,
    )
    await db.connect()
    await db.init_schema()  # базовая схема без авто-миграций
    return db


async def _run(command: str, target: str) -> int:
    db = await _connect()
    try:
        if command == "status":
            done = set(await applied_versions(db))
            for migration in discover_migrations():
                mark = "✅ применена" if migration.version in done else "⏳ ожидает"
                print(f"{migration.version}  {mark:14} {migration.description}")
            if not done:
                print("(нет применённых миграций)")
            return 0
        if command == "migrate":
            applied = await run_migrations(db)
            print("Применено: " + (", ".join(applied) if applied else "ничего — схема актуальна"))
            return 0
        if command == "rollback":
            rolled = await rollback_migrations(db, to_version=target or "000")
            print("Откачено: " + (", ".join(rolled) if rolled else "нечего откатывать"))
            return 0
        print(f"Неизвестная команда: {command}")
        return 2
    finally:
        await db.close()


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    command = args[0] if args else "status"
    target = args[1] if len(args) > 1 else "000"
    try:
        return asyncio.run(_run(command, target))
    except Exception as exc:  # noqa: BLE001
        from app.exceptions import ConfigError

        if isinstance(exc, ConfigError):
            print(f"❌ {exc}", file=sys.stderr)
            return 2
        print(f"❌ Ошибка миграций: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
