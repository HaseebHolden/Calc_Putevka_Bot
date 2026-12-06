"""Репозиторий данных месяца (``month_data``).

Здесь хранятся вводимые один раз за календарный месяц значения:
``odometer_start`` (показания спидометра на начало месяца) и
``start_balance`` (остаток топлива в баке на начало месяца).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.db.database import Database
from app.db.schema import POSTGRES, SQLITE
from app.exceptions import DatabaseError
from app.models.domain import MonthBalance
from app.services.calculation import round2, round3

UPSERT_SQL = (
    "INSERT INTO month_data (user_id, year_month, odometer_start, start_balance, "
    "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
    "ON CONFLICT (user_id, year_month) DO UPDATE SET "
    "odometer_start = excluded.odometer_start, start_balance = excluded.start_balance, "
    "updated_at = excluded.updated_at"
)

# Обновление только остатка (частичная правка администратором)
UPSERT_BALANCE_SQL = (
    "INSERT INTO month_data (user_id, year_month, odometer_start, start_balance, "
    "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
    "ON CONFLICT (user_id, year_month) DO UPDATE SET "
    "start_balance = excluded.start_balance, updated_at = excluded.updated_at"
)

# Обновление только одометра
UPSERT_ODOMETER_SQL = (
    "INSERT INTO month_data (user_id, year_month, odometer_start, start_balance, "
    "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
    "ON CONFLICT (user_id, year_month) DO UPDATE SET "
    "odometer_start = excluded.odometer_start, updated_at = excluded.updated_at"
)

_COLUMNS = "user_id, year_month, odometer_start, start_balance, created_at, updated_at"


class MonthDataRepository:
    """Таблица ``month_data``: UNIQUE(user_id, year_month)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    def _now() -> str:
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def _source(self, tx: Any = None) -> Any:
        """Обычное соединение (``tx=None``) или соединение внутри транзакции записи."""
        return self._db if tx is None else tx

    def _for_update(self, *, for_update: bool) -> str:
        """FOR UPDATE имеет смысл только в PostgreSQL.

        В SQLite одно общее aiosqlite-соединение и сериализация делается
        ``BEGIN IMMEDIATE`` + ключевым lock в ``TripsRepository.month_write``;
        синтаксис ``SELECT … FOR UPDATE`` SQLite не понимает.
        """
        if for_update and getattr(self._db, "backend", SQLITE) == POSTGRES:
            return " FOR UPDATE"
        return ""

    async def get(
        self,
        user_id: int,
        year_month: str,
        *,
        tx: Any = None,
        for_update: bool = False,
    ) -> MonthBalance | None:
        row = await self._source(tx).fetch_one(
            f"SELECT {_COLUMNS} FROM month_data WHERE user_id = ? AND year_month = ?"
            + self._for_update(for_update=for_update),
            (int(user_id), year_month),
        )
        return MonthBalance.from_row(row) if row else None

    async def lock_for_write(self, user_id: int, year_month: str, *, tx: Any) -> tuple[MonthBalance, bool]:
        """Блокирует строку данных месяца внутри транзакции записи смены.

        Если строки ещё нет: ``INSERT … ON CONFLICT (user_id, year_month) DO
        NOTHING`` (placeholder 0/0 — ключ unique есть в ``MONTH_DATA_DDL``) и
        повторный выбор с ``FOR UPDATE``. Возвращает ``(строка, создана_ли_именно_сейчас)``:
        по второму флагу сервис понимает, что надо записать реальные введённые значения.

        Выглядит как «две лишние операции», но это способ занять блокировку ДО
        чтения SUM и вставки смены: параллельная смена того же месяца встанет на
        этой же строке, а не проскочит между SUM и INSERT.
        """
        row = await self.get(user_id, year_month, tx=tx, for_update=True)
        if row is not None:
            return row, False
        stamp = self._now()
        inserted = await tx.execute(
            "INSERT INTO month_data (user_id, year_month, odometer_start, start_balance, "
            "created_at, updated_at) VALUES (?, ?, 0, 0, ?, ?) "
            "ON CONFLICT (user_id, year_month) DO NOTHING",
            (int(user_id), year_month, stamp, stamp),
        )
        row = await self.get(user_id, year_month, tx=tx, for_update=True)
        if row is None:  # pragma: no cover - строка не может исчезнуть внутри транзакции
            raise DatabaseError("Не удалось создать или заблокировать данные месяца")
        return row, int(inserted) > 0

    async def exists(self, user_id: int, year_month: str) -> bool:
        return await self.get(user_id, year_month) is not None

    async def get_odometer_start(self, user_id: int, year_month: str) -> float | None:
        data = await self.get(user_id, year_month)
        return None if data is None else data.odometer_start

    async def get_value(self, user_id: int, year_month: str) -> float | None:
        """Совместимость со старым API: остаток топлива на начало месяца."""
        data = await self.get(user_id, year_month)
        return None if data is None else data.start_balance

    async def upsert(
        self,
        user_id: int,
        year_month: str,
        odometer_start: float,
        start_balance: float,
        *,
        tx: Any = None,
    ) -> MonthBalance:
        """Полная запись данных месяца (оба значения).

        ``tx`` — транзакция :meth:`TripsRepository.month_write`; вне её вызывается
        и админской правкой данных месяца (там атомарность обеспечена другим).
        """
        stamp = self._now()
        odometer = round2(odometer_start)
        balance = round3(start_balance)
        await self._source(tx).execute(
            UPSERT_SQL, (int(user_id), year_month, odometer, balance, stamp, stamp)
        )
        return MonthBalance(
            user_id=int(user_id),
            year_month=year_month,
            start_balance=balance,
            odometer_start=odometer,
            updated_at=datetime.now().astimezone(),
        )

    async def set_balance(self, user_id: int, year_month: str, start_balance: float) -> float:
        """Меняет только остаток; одометр остаётся (или становится 0 при новой строке)."""
        stamp = self._now()
        current = await self.get(user_id, year_month)
        odometer = current.odometer_start if current else 0.0
        value = round3(start_balance)
        await self._db.execute(
            UPSERT_BALANCE_SQL,
            (int(user_id), year_month, round2(odometer), value, stamp, stamp),
        )
        return value

    # Совместимость со старым API (MonthBalancesRepository.set)
    async def set(self, user_id: int, year_month: str, start_balance: float) -> float:
        return await self.set_balance(user_id, year_month, start_balance)

    async def set_odometer_start(self, user_id: int, year_month: str, odometer_start: float) -> float:
        stamp = self._now()
        current = await self.get(user_id, year_month)
        balance = current.start_balance if current else 0.0
        value = round2(odometer_start)
        await self._db.execute(
            UPSERT_ODOMETER_SQL,
            (int(user_id), year_month, value, round3(balance), stamp, stamp),
        )
        return value

    async def list_for_user(self, user_id: int) -> list[MonthBalance]:
        rows = await self._db.fetch_all(
            f"SELECT {_COLUMNS} FROM month_data WHERE user_id = ? ORDER BY year_month DESC",
            (int(user_id),),
        )
        return [MonthBalance.from_row(row) for row in rows]

    async def months_with_data(self, user_id: int) -> list[str]:
        rows = await self._db.fetch_all(
            "SELECT year_month FROM month_data WHERE user_id = ? ORDER BY year_month DESC",
            (int(user_id),),
        )
        return [str(row["year_month"]) for row in rows]

    # Совместимость со старым названием метода
    months_with_balance = months_with_data


__all__ = [
    "MonthDataRepository",
    "UPSERT_BALANCE_SQL",
    "UPSERT_ODOMETER_SQL",
    "UPSERT_SQL",
]
