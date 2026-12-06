"""Репозиторий смен (путевых листов) — накопительная модель.

В ``trips`` хранятся введённые значения смены (``odometer_end``, ``fuel_per_100km``,
``received_fuel``) и кэшированные показатели на момент смены:
``distance_from_month_start``, ``norm_consumption_from_month_start``,
``received_fuel_month_total``, ``calc_indicator``, ``physical_remaining``.

Кэш показателей — это именно снимок на момент смены (для истории и CSV).
Нарастающий итог считается по ``SUM(received_fuel)`` (:meth:`received_month_total`),
а вся цепочка «SUM месяца -> INSERT смены» выполняется атомарно в
:meth:`month_write` — иначе две параллельные смены одного месяца теряют итог.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from app.db.database import Database
from app.db.schema import POSTGRES, translate_placeholders
from app.models.domain import DriverStatsRow, MonthBalance, MonthTotals, StoredTripRow, Trip
from app.services.calculation import build_month_totals, round2, round3

_TRIP_COLUMNS = (
    "id, user_id, created_at, year_month, odometer_end, distance_from_month_start, "
    "fuel_per_100km, norm_consumption_from_month_start, received_fuel, "
    "received_fuel_month_total, calc_indicator, physical_remaining"
)

# Не копим больше этого числа ключевых блокировок: словарь чистится от свободных
# записей, чтобы долгоживущий процесс не раздувался на каждую пару (user, месяц).
_MAX_TRACKED_MONTH_LOCKS = 4096


class _SqliteTransaction:
    """Запросы внутри открытой SQLite-транзакции.

    Тот же мини-протокол, что ``Database`` (``fetch_one``/``fetch_all``/``execute``),
    но БЕЗ автокоммита: коммитит только владелец транзакции —
    :meth:`TripsRepository.month_write`.
    """

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    async def fetch_all(self, sql: str, params: Any = ()) -> list[dict[str, Any]]:
        cursor = await self._conn.execute(sql, tuple(params))
        try:
            rows = await cursor.fetchall()
        finally:
            await cursor.close()
        return [dict(row) for row in rows]

    async def fetch_one(self, sql: str, params: Any = ()) -> dict[str, Any] | None:
        rows = await self.fetch_all(sql, params)
        return rows[0] if rows else None

    async def execute(self, sql: str, params: Any = ()) -> int:
        cursor = await self._conn.execute(sql, tuple(params))
        affected = cursor.rowcount
        await cursor.close()
        return int(affected or 0)


class _PostgresTransaction:
    """Запросы внутри ``asyncpg``-транзакции одного соединения из пула."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    async def fetch_all(self, sql: str, params: Any = ()) -> list[dict[str, Any]]:
        rows = await self._conn.fetch(translate_placeholders(sql), *params)
        return [dict(row) for row in rows]

    async def fetch_one(self, sql: str, params: Any = ()) -> dict[str, Any] | None:
        row = await self._conn.fetchrow(translate_placeholders(sql), *params)
        return dict(row) if row else None

    async def execute(self, sql: str, params: Any = ()) -> int:
        status = await self._conn.execute(translate_placeholders(sql), *params)
        try:
            return int(str(status).split()[-1])
        except (ValueError, IndexError):  # pragma: no cover - формат статуса известен
            return 0



class TripsRepository:
    """Таблица ``trips`` + агрегаты по месяцам."""

    def __init__(self, db: Database) -> None:
        self._db = db
        # asyncio.Lock привязывается к event loop при первом acquire, поэтому
        # блокировки живут в экземпляре репозитория (Services в приложении один),
        # а не в модульных global-переменных.
        self._month_locks: dict[tuple[int, str], asyncio.Lock] = {}
        self._sqlite_write_lock = asyncio.Lock()

    # ------------------------------------------------------------- блокировки
    def month_lock(self, user_id: int, year_month: str) -> asyncio.Lock:
        """Логическая блокировка по ключу (user_id, year_month) — не на всю БД."""
        key = (int(user_id), str(year_month))
        lock = self._month_locks.get(key)
        if lock is None:
            if len(self._month_locks) > _MAX_TRACKED_MONTH_LOCKS:
                self._month_locks = {k: v for k, v in self._month_locks.items() if v.locked()}
            lock = self._month_locks[key] = asyncio.Lock()
        return lock

    @asynccontextmanager
    async def month_write(self, user_id: int, year_month: str) -> AsyncIterator[Any]:
        """Атомарная запись смены месяца: блокировка по ключу + транзакция БД.

        Всё, что должно увидеть незакоммиченное состояние и уйти в базу одним
        куском, получает внутри блока ``tx=``:

        * SQLite — ``BEGIN IMMEDIATE`` на общем соединении. Секция
          ``BEGIN IMMEDIATE … COMMIT`` дополнительно сериализуется
          ``self._sqlite_write_lock`` (процессным, не на всё время save()):
          ``aiosqlite``-соединение одно на процесс, вторая одновременная
          транзакция на нём дала бы «cannot start a transaction within a
          transaction».
        * PostgreSQL — соединение из пула + ``conn.transaction()``. Процессный
          lock не используется: конфликты решаются ``SELECT … FOR UPDATE`` строки
          ``month_data`` (``MonthDataRepository.lock_for_write``), разные
          (user_id, year_month) не блокируют друг друга.

        Любое исключение внутри блока -> ``ROLLBACK`` (ни смена, ни строка
        данных месяца не остаются незавершёнными).
        """
        async with self.month_lock(user_id, year_month):
            if self._db.backend == POSTGRES and hasattr(self._db, "pool"):
                async with self._db.pool.acquire() as conn:
                    async with conn.transaction():
                        yield _PostgresTransaction(conn)
                return
            conn = getattr(self._db, "connection", None)
            if conn is None:  # pragma: no cover - резервный путь для чужих адаптеров
                yield self._db
                return
            async with self._sqlite_write_lock:
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    yield _SqliteTransaction(conn)
                except BaseException:
                    await conn.rollback()
                    raise
                await conn.commit()

    def _source(self, tx: Any = None) -> Any:
        """Соединение/транзакция, в которой выполняется запрос (``tx=None`` — обычно)."""
        return self._db if tx is None else tx

    async def add(
        self,
        *,
        user_id: int,
        year_month: str,
        created_at: datetime,
        odometer_end: float,
        distance_from_month_start: float,
        fuel_per_100km: float,
        norm_consumption_from_month_start: float,
        received_fuel: float,
        received_fuel_month_total: float,
        calc_indicator: float,
        physical_remaining: float,
        tx: Any = None,
    ) -> Trip:
        created_iso = created_at.isoformat(timespec="seconds")
        await self._source(tx).execute(
            "INSERT INTO trips (user_id, created_at, year_month, odometer_end, "
            "distance_from_month_start, fuel_per_100km, norm_consumption_from_month_start, "
            "received_fuel, received_fuel_month_total, calc_indicator, physical_remaining) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(user_id),
                created_iso,
                year_month,
                round2(odometer_end),
                round2(distance_from_month_start),
                round2(fuel_per_100km),
                round3(norm_consumption_from_month_start),
                round3(received_fuel),
                round3(received_fuel_month_total),
                round3(calc_indicator),
                round3(physical_remaining),
            ),
        )
        row = await self._source(tx).fetch_one(
            f"SELECT {_TRIP_COLUMNS} FROM trips WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (int(user_id),),
        )
        if row is None:
            raise RuntimeError("Не удалось прочитать добавленную смену")
        return Trip.from_row(row)

    # ------------------------------------------------------------- чтение
    async def list_user(
        self,
        user_id: int,
        *,
        year_month: str | None = None,
        limit: int = 10,
        offset: int = 0,
    ) -> list[Trip]:
        sql = f"SELECT {_TRIP_COLUMNS} FROM trips WHERE user_id = ?"
        params: list[Any] = [int(user_id)]
        if year_month:
            sql += " AND year_month = ?"
            params.append(year_month)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
        params += [int(limit), int(offset)]
        rows = await self._db.fetch_all(sql, params)
        return [Trip.from_row(row) for row in rows]

    async def month_trips(self, user_id: int, year_month: str, *, tx: Any = None) -> list[Trip]:
        """Смены месяца в хронологическом порядке (накопительные значения)."""
        rows = await self._source(tx).fetch_all(
            f"SELECT {_TRIP_COLUMNS} FROM trips WHERE user_id = ? AND year_month = ? "
            "ORDER BY created_at ASC, id ASC",
            (int(user_id), year_month),
        )
        return [Trip.from_row(row) for row in rows]

    async def last_trip(self, user_id: int, year_month: str) -> Trip | None:
        row = await self._db.fetch_one(
            f"SELECT {_TRIP_COLUMNS} FROM trips WHERE user_id = ? AND year_month = ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (int(user_id), year_month),
        )
        return Trip.from_row(row) if row else None

    async def month_totals(
        self, user_id: int, year_month: str, month_data: MonthBalance | None = None
    ) -> MonthTotals:
        """Итоги месяца по последней смене + данные месяца."""
        trips = await self.month_trips(user_id, year_month)
        return build_month_totals(trips, month_data)

    async def received_month_total(self, user_id: int, year_month: str, *, tx: Any = None) -> float:
        """Σ received_fuel по сменам месяца — источник истины нарастающего итога.

        ``tx`` передаётся из :meth:`month_write`, чтобы чтение SUM и INSERT смены
        были в одной транзакции (иными словами — чтобы между ними не влезла
        параллельная смена того же месяца).
        """
        row = await self._source(tx).fetch_one(
            "SELECT COALESCE(SUM(received_fuel), 0) AS total FROM trips "
            "WHERE user_id = ? AND year_month = ?",
            (int(user_id), year_month),
        )
        return round3(row["total"]) if row else 0.0

    async def count_user(self, user_id: int, *, year_month: str | None = None) -> int:
        sql = "SELECT COUNT(*) AS cnt FROM trips WHERE user_id = ?"
        params: list[Any] = [int(user_id)]
        if year_month:
            sql += " AND year_month = ?"
            params.append(year_month)
        row = await self._db.fetch_one(sql, params)
        return int(row["cnt"]) if row else 0

    async def latest_odometer(self, user_id: int) -> float | None:
        """Последние введённые показания спидометра — подсказка при вводе смены."""
        row = await self._db.fetch_one(
            "SELECT odometer_end FROM trips WHERE user_id = ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (int(user_id),),
        )
        return None if row is None else float(row["odometer_end"])

    async def latest_rate(self, user_id: int) -> float | None:
        """Расход на 100 км из последней смены — подсказка при вводе."""
        row = await self._db.fetch_one(
            "SELECT fuel_per_100km FROM trips WHERE user_id = ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (int(user_id),),
        )
        return None if row is None else float(row["fuel_per_100km"])

    # -------------------------------------------------- нужды администратора
    async def stats(self, year_month: str) -> dict[str, float | int]:
        """Агрегаты месяца.

        Пробег и норматив суммируются по ПОСЛЕДНЕЙ смене каждого водителя:
        в накопительной модели эти поля уже содержат итог месяца, поэтому
        суммирование по всем сменам удвоило бы значения.
        """
        totals = await self._db.fetch_one(
            "SELECT COUNT(*) AS trips, COALESCE(SUM(received_fuel), 0) AS received, "
            "COUNT(DISTINCT user_id) AS active_drivers FROM trips WHERE year_month = ?",
            (year_month,),
        )
        last_rows = await self._db.fetch_all(
            "SELECT t.distance_from_month_start AS distance, "
            "t.norm_consumption_from_month_start AS norm, t.calc_indicator AS calc_indicator "
            "FROM trips t JOIN (SELECT MAX(id) AS max_id FROM trips WHERE year_month = ? "
            "GROUP BY user_id) lr ON t.id = lr.max_id",
            (year_month,),
        )
        return {
            "trips": int(totals["trips"]) if totals else 0,
            "received": round3(totals["received"]) if totals else 0.0,
            "active_drivers": int(totals["active_drivers"]) if totals else 0,
            "distance": round2(sum(float(row["distance"] or 0) for row in last_rows)),
            "norm": round3(sum(float(row["norm"] or 0) for row in last_rows)),
            "calc_indicator": round3(sum(float(row["calc_indicator"] or 0) for row in last_rows)),
        }

    async def drivers_with_counts(
        self,
        year_month: str,
        *,
        limit: int = 10,
        offset: int = 0,
        role: str | None = None,
    ) -> list[DriverStatsRow]:
        sql = (
            "SELECT u.telegram_id AS telegram_id, u.username AS username, "
            "u.first_name AS first_name, COUNT(t.id) AS trips_count "
            "FROM users u LEFT JOIN trips t ON t.user_id = u.id AND t.year_month = ?"
        )
        params: list[Any] = [year_month]
        if role:
            sql += " WHERE u.role = ?"
            params.append(role)
        sql += (
            " GROUP BY u.id, u.telegram_id, u.username, u.first_name "
            "ORDER BY u.telegram_id ASC LIMIT ? OFFSET ?"
        )
        params += [int(limit), int(offset)]
        rows = await self._db.fetch_all(sql, params)
        return [
            DriverStatsRow(
                telegram_id=int(row["telegram_id"]),
                username=row["username"],
                first_name=row["first_name"] or "",
                trips_count=int(row["trips_count"]),
            )
            for row in rows
        ]

    async def list_all_with_users(
        self,
        *,
        year_month: str | None = None,
        user_id: int | None = None,
        limit: int = 5000,
        offset: int = 0,
    ) -> list[StoredTripRow]:
        sql = (
            "SELECT t.id AS id, t.user_id AS user_id, t.created_at AS created_at, "
            "t.year_month AS year_month, t.odometer_end AS odometer_end, "
            "t.distance_from_month_start AS distance_from_month_start, "
            "t.fuel_per_100km AS fuel_per_100km, "
            "t.norm_consumption_from_month_start AS norm_consumption_from_month_start, "
            "t.received_fuel AS received_fuel, "
            "t.received_fuel_month_total AS received_fuel_month_total, "
            "t.calc_indicator AS calc_indicator, t.physical_remaining AS physical_remaining, "
            "u.telegram_id AS telegram_id, u.username AS username, u.first_name AS first_name "
            "FROM trips t JOIN users u ON u.id = t.user_id"
        )
        params: list[Any] = []
        clauses: list[str] = []
        if year_month:
            clauses.append("t.year_month = ?")
            params.append(year_month)
        if user_id:
            clauses.append("t.user_id = ?")
            params.append(int(user_id))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY t.created_at ASC, t.id ASC LIMIT ? OFFSET ?"
        params += [int(limit), int(offset)]
        rows = await self._db.fetch_all(sql, params)
        return [
            StoredTripRow(
                user_telegram_id=int(row["telegram_id"]),
                username=row["username"],
                first_name=row["first_name"] or "",
                trip=Trip.from_row(row),
            )
            for row in rows
        ]

    async def count_all(self, *, year_month: str | None = None) -> int:
        sql = "SELECT COUNT(*) AS cnt FROM trips"
        params: list[Any] = []
        if year_month:
            sql += " WHERE year_month = ?"
            params.append(year_month)
        row = await self._db.fetch_one(sql, params)
        return int(row["cnt"]) if row else 0

    # ------------------------------------------------------------- пересчёт
    async def update_month_snapshot(
        self,
        trip_id: int,
        *,
        distance_from_month_start: float,
        norm_consumption_from_month_start: float,
        received_fuel_month_total: float,
        calc_indicator: float,
        physical_remaining: float,
    ) -> int:
        """Обновляет кэшированные показатели смены (после правки данных месяца)."""
        return await self._db.execute(
            "UPDATE trips SET distance_from_month_start = ?, "
            "norm_consumption_from_month_start = ?, received_fuel_month_total = ?, "
            "calc_indicator = ?, physical_remaining = ? WHERE id = ?",
            (
                round2(distance_from_month_start),
                round3(norm_consumption_from_month_start),
                round3(received_fuel_month_total),
                round3(calc_indicator),
                round3(physical_remaining),
                int(trip_id),
            ),
        )


__all__ = ["TripsRepository"]
