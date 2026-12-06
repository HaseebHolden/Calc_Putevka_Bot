"""Реестр и раннер миграций (идемпотентный, без внешних зависимостей).

История версий хранится в таблице ``schema_migrations``. Повторный запуск уже
применённой миграции пропускается, но сами миграции тоже написаны идемпотентно
(``IF NOT EXISTS`` / проверка колонок), чтобы их можно было безопасно запускать
на частично мигрированной базе.
"""

from __future__ import annotations

import importlib.util
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from app.db.database import Database

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent
_FILE_RE = re.compile(r"^(?P<version>\d{3})_(?P<name>[a-z0-9_]+)\.py$")

STATUS_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL
)
"""


@dataclass(frozen=True, slots=True)
class Migration:
    """Одна миграция, загруженная из файла."""

    version: str
    name: str
    module: ModuleType

    @property
    def description(self) -> str:
        return str(getattr(self.module, "DESCRIPTION", self.name))

    async def upgrade(self, db: Database) -> None:
        await self.module.upgrade(db)

    async def downgrade(self, db: Database) -> None:
        downgrade = getattr(self.module, "downgrade", None)
        if downgrade is None:
            raise RuntimeError(f"Миграция {self.version}_{self.name} не поддерживает откат")
        await downgrade(db)


def discover_migrations(directory: Path | None = None) -> list[Migration]:
    """Находит и сортирует файлы миграций по номеру версии."""
    folder = directory or MIGRATIONS_DIR
    found: list[Migration] = []
    for path in sorted(folder.glob("*.py")):
        match = _FILE_RE.match(path.name)
        if not match:
            continue
        spec = importlib.util.spec_from_file_location(f"migrations.{path.stem}", path)
        if spec is None or spec.loader is None:  # pragma: no cover
            logger.warning("Не удалось загрузить миграцию %s", path)
            continue
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        found.append(
            Migration(
                version=match.group("version"),
                name=match.group("name"),
                module=module,
            )
        )
    return sorted(found, key=lambda item: item.version)


async def ensure_status_table(db: Database) -> None:
    await db.execute(STATUS_TABLE_DDL.strip())


async def applied_versions(db: Database) -> list[str]:
    await ensure_status_table(db)
    rows = await db.fetch_all("SELECT version FROM schema_migrations ORDER BY version ASC")
    return [str(row["version"]) for row in rows]


async def run_migrations(db: Database, *, dry_run: bool = False) -> list[str]:
    """Применяет все неприменённые миграции по порядку. Возвращает применённые версии."""
    done = set(await applied_versions(db))
    applied: list[str] = []
    for migration in discover_migrations():
        if migration.version in done:
            logger.debug("Миграция %s уже применена", migration.version)
            continue
        if dry_run:
            logger.info("dry-run: требуется миграция %s (%s)", migration.version, migration.description)
            applied.append(migration.version)
            continue
        logger.info("Применяю миграцию %s: %s", migration.version, migration.description)
        await migration.upgrade(db)
        await db.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?) "
            "ON CONFLICT (version) DO NOTHING",
            (
                migration.version,
                migration.name,
                datetime.now().astimezone().isoformat(timespec="seconds"),
            ),
        )
        applied.append(migration.version)
    if applied:
        logger.info("Миграции применены: %s", ", ".join(applied))
    return applied


async def rollback_migrations(db: Database, *, to_version: str = "000") -> list[str]:
    """Откатывает миграции в обратном порядке до ``to_version`` (не включительно).

    Используется вручную: python -m migrations.rollback 000
    """
    done = set(await applied_versions(db))
    rolled_back: list[str] = []
    for migration in reversed(discover_migrations()):
        if migration.version not in done or migration.version <= to_version:
            continue
        logger.warning("Откатываю миграцию %s: %s", migration.version, migration.description)
        await migration.downgrade(db)
        await db.execute("DELETE FROM schema_migrations WHERE version = ?", (migration.version,))
        rolled_back.append(migration.version)
    return rolled_back


async def migration_status(db: Database) -> dict[str, Any]:
    """Сводка для диагностики: какие миграции применены, какиеPending."""
    done = set(await applied_versions(db))
    all_migrations = discover_migrations()
    return {
        "applied": sorted(done),
        "pending": [m.version for m in all_migrations if m.version not in done],
        "available": {m.version: m.description for m in all_migrations},
    }


__all__ = [
    "Migration",
    "STATUS_TABLE_DDL",
    "applied_versions",
    "discover_migrations",
    "ensure_status_table",
    "migration_status",
    "rollback_migrations",
    "run_migrations",
]
