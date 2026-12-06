"""Слой подключения к базе данных.

MVP работает на SQLite (aiosqlite). Интерфейс ``Database`` минимален
(fetch_one / fetch_all / execute), поэтому при переходе на PostgreSQL
достаточно включить ``PostgresDatabase`` и поменять DB_BACKEND в .env.

Репозитории пишут SQL только с плейсхолдерами '?' и читают колонки
по имени (``row['id']``) — одинаково работает и для aiosqlite.Row,
и для asyncpg.Record.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from app.db.schema import POSTGRES, SQLITE, build_schema, translate_placeholders
from app.exceptions import DatabaseError

logger = logging.getLogger(__name__)

Row = Mapping[str, Any]


@runtime_checkable
class Database(Protocol):
    """Минимальный интерфейс доступа к БД."""

    backend: str

    async def connect(self) -> None: ...

    async def close(self) -> None: ...

    async def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> Row | None: ...

    async def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[Row]: ...

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> int: ...


class SqliteDatabase:
    """Одно соединение aiosqlite на процесс бота."""

    backend = SQLITE

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._conn: Any | None = None

    @property
    def connection(self) -> Any:
        if self._conn is None:
            raise DatabaseError("База данных не подключена (сначала вызовите connect())")
        return self._conn

    async def connect(self) -> None:
        import aiosqlite

        if self._conn is not None:  # pragma: no cover - повторный connect
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA foreign_keys = ON")
        await self._conn.execute("PRAGMA journal_mode = WAL")
        await self._conn.execute("PRAGMA busy_timeout = 5000")
        await self._conn.commit()
        logger.info("SQLite подключён: %s", self.path)

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
            logger.info("SQLite закрыт")

    async def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        import aiosqlite

        try:
            cursor = await self.connection.execute(sql, tuple(params))
            try:
                rows = await cursor.fetchall()
            finally:
                await cursor.close()
        except aiosqlite.Error as exc:
            raise DatabaseError(f"Ошибка запроса: {exc}") from exc
        return [dict(row) for row in rows]

    async def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> Row | None:
        rows = await self.fetch_all(sql, params)
        return rows[0] if rows else None

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        """Выполняет INSERT/UPDATE/DELETE и возвращает число затронутых строк."""
        import aiosqlite

        try:
            cursor = await self.connection.execute(sql, tuple(params))
            await self.connection.commit()
            affected = cursor.rowcount
            await cursor.close()
        except aiosqlite.Error as exc:
            raise DatabaseError(f"Ошибка запроса: {exc}") from exc
        return int(affected)

    async def init_schema(self) -> None:
        statements = build_schema(self.backend)
        for statement in statements:
            await self.execute(statement)
        logger.info("Схема БД готова (sqlite, %d запросов)", len(statements))


class PostgresDatabase:
    """PostgreSQL через asyncpg (опциональный путь, см. README)."""

    backend = POSTGRES

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._pool: Any | None = None

    async def connect(self) -> None:
        try:
            import asyncpg
        except ImportError as exc:  # pragma: no cover
            raise DatabaseError(
                "Для DB_BACKEND=postgres установите пакет: pip install asyncpg"
            ) from exc
        self._pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=5)
        logger.info("PostgreSQL: пул соединений создан")

    @property
    def pool(self) -> Any:
        if self._pool is None:
            raise DatabaseError("База данных не подключена (сначала вызовите connect())")
        return self._pool

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(translate_placeholders(sql), *params)
        return [dict(row) for row in rows]

    async def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> Row | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(translate_placeholders(sql), *params)
        return dict(row) if row else None

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        async with self.pool.acquire() as conn:
            status = await conn.execute(translate_placeholders(sql), *params)
        try:
            return int(str(status).split()[-1])
        except (ValueError, IndexError):  # pragma: no cover
            return 0

    async def init_schema(self) -> None:
        statements = build_schema(self.backend)
        async with self.pool.acquire() as conn:
            for statement in statements:
                await conn.execute(statement)
        logger.info("Схема БД готова (postgres, %d запросов)", len(statements))


def create_database(
    *,
    backend: str = SQLITE,
    path: str | Path = "data/putevka.db",
    database_url: str = "",
) -> Database:
    """Фабрика подключений по конфигурации."""
    if backend == POSTGRES:
        if not database_url:
            raise DatabaseError("DB_BACKEND=postgres требует DATABASE_URL")
        return PostgresDatabase(database_url)
    if backend != SQLITE:
        raise DatabaseError(f"Неизвестный DB_BACKEND: {backend!r}")
    return SqliteDatabase(path)


async def init_schema(db: Database) -> None:
    """Создаёт таблицы/индексы и применяет недостающие миграции (идемпотентно)."""
    await db.init_schema()
    from migrations.runner import run_migrations  # ленивый импорт: нет цикла db<-migrations

    await run_migrations(db)


__all__ = [
    "Database",
    "POSTGRES",
    "SQLITE",
    "PostgresDatabase",
    "SqliteDatabase",
    "create_database",
    "init_schema",
]
