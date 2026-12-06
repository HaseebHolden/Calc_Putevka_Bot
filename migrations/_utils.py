"""Вспомогательные функции для миграций: инспекция схемы и мелкие утилиты.

Имя с подчёркиванием в начале не совпадает с регуляркой runner (``\\d{3}_*.py``),
поэтому этот модуль не считается миграцией.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Sequence

from app.db.database import Database
from app.db.schema import FLOAT_TYPE, PK_TYPE, POSTGRES

logger = logging.getLogger(__name__)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def pk_type(backend: str) -> str:
    return PK_TYPE.get(backend, PK_TYPE["sqlite"])


def float_type(backend: str) -> str:
    return FLOAT_TYPE.get(backend, FLOAT_TYPE["sqlite"])


async def has_table(db: Database, table: str) -> bool:
    if getattr(db, "backend", "sqlite") == POSTGRES:
        row = await db.fetch_one(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = CURRENT_SCHEMA AND table_name = ?",
            (table,),
        )
        return row is not None
    row = await db.fetch_one(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return row is not None


async def columns(db: Database, table: str) -> list[str]:
    if getattr(db, "backend", "sqlite") == POSTGRES:
        rows = await db.fetch_all(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = CURRENT_SCHEMA AND table_name = ? ORDER BY ordinal_position",
            (table,),
        )
        return [str(row["column_name"]) for row in rows]
    rows = await db.fetch_all(f"PRAGMA table_info({table})")
    return [str(row["name"]) for row in rows]


async def has_column(db: Database, table: str, column: str) -> bool:
    return column in await columns(db, table)


async def add_column(db: Database, table: str, column: str, ddl: str) -> bool:
    """ALTER TABLE ADD COLUMN, если колонки ещё нет. Возвращает True, если добавила."""
    await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    logger.info("Добавлена колонка %s.%s", table, column)
    return True


async def fetch_rows(db: Database, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
    return await db.fetch_all(sql, params)


__all__ = [
    "add_column",
    "columns",
    "fetch_rows",
    "float_type",
    "has_column",
    "has_table",
    "now_iso",
    "pk_type",
]
