"""Миграции схемы БД.

Файлы миграций называются ``NNN_короткое_имя.py`` (``001_month_data_and_trips.py``) и
загружаются ``migrations.runner`` через ``importlib`` — имена, начинающиеся с цифры,
обычным ``import`` не импортируются, поэтому порядок применения задаётся именем файла.

Каждая миграция обязана экспортировать:

    VERSION: str
    DESCRIPTION: str
    async def upgrade(db) -> None      # идемпотентно!
    async def downgrade(db) -> None    # откат (тоже идемпотентно)

Миграции применяются автоматически при старте бота (``app.db.database.init_schema``).
"""

from __future__ import annotations

from migrations.runner import (
    discover_migrations,
    migration_status,
    run_migrations,
    rollback_migrations,
)

__all__ = [
    "discover_migrations",
    "migration_status",
    "rollback_migrations",
    "run_migrations",
]
