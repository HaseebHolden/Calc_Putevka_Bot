"""Миграция 001: накопительный расчёт за календарный месяц.

Что делает (идемпотентно):
  1. ``month_balances`` -> ``month_data``: добавляются ``odometer_start`` и ``created_at``,
     данные переносятся, старая таблица удаляется (её содержимое целиком сохраняется
     в ``month_data``). Для уже существующих месяцев ``odometer_start`` восстанавливается
     из первой смены месяца (MIN показаний спидометра), если запись есть.
  2. ``trips`` пересобирается на накопительные поля:
     ``odometer_end``, ``distance_from_month_start``, ``fuel_per_100km``,
     ``norm_consumption_from_month_start``, ``received_fuel``,
     ``received_fuel_month_total``, ``calc_indicator``, ``physical_remaining``.
     Устаревшие колонки (``start_odometer``, ``end_odometer``, ``distance``,
     ``norm_consumption``, ``month_start_balance``, ``remaining_fuel_end``) удаляются.

Формулы (ТЗ, раздел «Новые формулы»):
    пробег_с_начала_месяца        = odometer_end - odometer_start
    норматив_с_начала_месяца      = пробег_с_начала_месяца * fuel_per_100km / 100
    получено_за_месяц             = Σ received_fuel
    расчётный_показатель          = норматив_с_начала_месяца - получено_за_месяц - start_balance
    физический_остаток_в_баке     = start_balance + получено_за_месяц - норматив_с_начала_месяца
    инвариант: расчётный_показатель == -физический_остаток

Откат: ``downgrade()`` возвращает старую схему (см. README, «Миграции»).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app.db.schema import (
    FLOAT_TYPE,
    INDEXES_DDL,
    LEGACY_INDEXES_DDL,
    LEGACY_MONTH_BALANCES_DDL,
    LEGACY_TRIPS_DDL,
    MONTH_DATA_DDL,
    PK_TYPE,
    POSTGRES,
    TRIPS_DDL,
)
from app.services.calculation import month_snapshots, round2
from migrations._utils import columns, has_column, has_table, now_iso

logger = logging.getLogger(__name__)

VERSION = "001"
DESCRIPTION = "month_data (odometer_start) + накопительные поля в trips"

NEW_TRIP_COLUMNS: dict[str, str] = {
    "odometer_end": "{float} NOT NULL DEFAULT 0",
    "distance_from_month_start": "{float} NOT NULL DEFAULT 0",
    "norm_consumption_from_month_start": "{float} NOT NULL DEFAULT 0",
    "received_fuel_month_total": "{float} NOT NULL DEFAULT 0",
    "calc_indicator": "{float} NOT NULL DEFAULT 0",
    "physical_remaining": "{float} NOT NULL DEFAULT 0",
}

LEGACY_TRIP_COLUMNS: tuple[str, ...] = (
    "start_odometer",
    "end_odometer",
    "distance",
    "norm_consumption",
    "month_start_balance",
    "remaining_fuel_end",
)


def _ddl(template: str, backend: str) -> str:
    return template.format(pk=PK_TYPE[backend], float=FLOAT_TYPE[backend]).strip()


def _backend(db: Any) -> str:
    return getattr(db, "backend", "sqlite")


async def _month_defaults(db: Any, user_id: int, year_month: str) -> tuple[float, float]:
    """Одометр на начало месяца и остаток в баке; при отсутствии записи — восстановление из смен."""
    row = await db.fetch_one(
        "SELECT odometer_start, start_balance FROM month_data "
        "WHERE user_id = ? AND year_month = ?",
        (user_id, year_month),
    )
    if row is not None:
        return float(row["odometer_start"] or 0), float(row["start_balance"] or 0)

    trip_cols = await columns(db, "trips")
    source = "start_odometer" if "start_odometer" in trip_cols else "odometer_end"
    if source not in trip_cols:
        return 0.0, 0.0
    first = await db.fetch_one(
        f"SELECT COALESCE(MIN({source}), 0) AS value FROM trips "
        "WHERE user_id = ? AND year_month = ?",
        (user_id, year_month),
    )
    return float(first["value"] or 0) if first else 0.0, 0.0


async def _ensure_month_data(db: Any) -> None:
    """Создаёт month_data, переносит строки из month_balances и удаляет старую таблицу."""
    backend = _backend(db)
    if not await has_table(db, "month_data"):
        await db.execute(_ddl(MONTH_DATA_DDL, backend))
        logger.info("Создана таблица month_data")

    if not await has_table(db, "month_balances"):
        return

    rows = await db.fetch_all(
        "SELECT user_id, year_month, start_balance, updated_at FROM month_balances"
    )
    stamp = now_iso()
    moved = 0
    for row in rows:
        exists = await db.fetch_one(
            "SELECT id FROM month_data WHERE user_id = ? AND year_month = ?",
            (int(row["user_id"]), str(row["year_month"])),
        )
        if exists is not None:
            continue
        odometer_start, _ = await _month_defaults(db, int(row["user_id"]), str(row["year_month"]))
        await db.execute(
            "INSERT INTO month_data (user_id, year_month, odometer_start, start_balance, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(row["user_id"]),
                str(row["year_month"]),
                round2(odometer_start),
                round2(float(row["start_balance"] or 0)),
                str(row["updated_at"] or stamp),
                stamp,
            ),
        )
        moved += 1
    await db.execute("DROP TABLE month_balances")
    logger.info("Перенесено строк month_balances -> month_data: %d, таблица удалена", moved)


async def _group_keys(db: Any) -> list[tuple[int, str]]:
    rows = await db.fetch_all(
        "SELECT DISTINCT user_id, year_month FROM trips ORDER BY user_id ASC, year_month ASC"
    )
    return [(int(row["user_id"]), str(row["year_month"])) for row in rows]


# Единый источник формул — app.services.calculation (иначе миграция и сервисы
# могли бы разойтись в округлении/порядке накопления).
snapshot_rows = month_snapshots


async def _ensure_trips_table(db: Any) -> None:
    if not await has_table(db, "trips"):
        await db.execute(_ddl(TRIPS_DDL, _backend(db)))
        logger.info("Создана таблица trips (накопительная схема)")


async def _ensure_month_row(
    db: Any, user_id: int, year_month: str, defaults: tuple[float, float]
) -> None:
    """Создаёт строку month_data для месяца, где её нет (значения восстановлены из смен)."""
    exists = await db.fetch_one(
        "SELECT id FROM month_data WHERE user_id = ? AND year_month = ?", (user_id, year_month)
    )
    if exists is not None:
        return
    stamp = now_iso()
    await db.execute(
        "INSERT INTO month_data (user_id, year_month, odometer_start, start_balance, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, year_month, round2(defaults[0]), round2(defaults[1]), stamp, stamp),
    )
    logger.info(
        "Создана строка month_data: user_id=%s %s odometer_start=%.2f start_balance=%.2f",
        user_id,
        year_month,
        defaults[0],
        defaults[1],
    )


async def _reset_sequence(db: Any) -> None:
    if _backend(db) != POSTGRES:
        return
    try:  # pragma: no cover - проверяется на живой PostgreSQL
        await db.execute(
            "SELECT setval(pg_get_serial_sequence('trips', 'id'), "
            "(SELECT COALESCE(MAX(id), 1) FROM trips))"
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Не удалось сбросить последовательность trips: %s", exc)


async def _rebuild_trips_from_legacy(db: Any) -> int:
    """Пересборка trips из старой формы (показания за смену) в накопительную."""
    source = await db.fetch_all(
        "SELECT id, user_id, created_at, year_month, start_odometer, end_odometer, "
        "fuel_per_100km, received_fuel FROM trips "
        "ORDER BY user_id ASC, year_month ASC, created_at ASC, id ASC"
    )

    prepared: list[tuple[Any, ...]] = []
    current_key: tuple[int, str] | None = None
    group: list[dict[str, Any]] = []
    defaults: tuple[float, float] = (0.0, 0.0)

    async def flush() -> None:
        if current_key is None or not group:
            return
        by_id = {int(row["id"]): row for row in group}
        for trip_id, distance, norm, total, calc_ind, physical in snapshot_rows(
            group, defaults[0], defaults[1]
        ):
            original = by_id[trip_id]
            prepared.append(
                (
                    trip_id,
                    original["user_id"],
                    original["created_at"],
                    original["year_month"],
                    float(original["end_odometer"] or 0),
                    distance,
                    float(original["fuel_per_100km"] or 0),
                    norm,
                    float(original["received_fuel"] or 0),
                    total,
                    calc_ind,
                    physical,
                )
            )

    for row in source:
        key = (int(row["user_id"]), str(row["year_month"]))
        if key != current_key:
            await flush()
            current_key = key
            group = []
            defaults = await _month_defaults(db, key[0], key[1])
            await _ensure_month_row(db, key[0], key[1], defaults)
        group.append(dict(row))
    await flush()

    new_ddl = re.sub(r"EXISTS\s+trips\b", "EXISTS trips_new", _ddl(TRIPS_DDL, _backend(db)), count=1)
    await db.execute("DROP TABLE IF EXISTS trips_new")
    await db.execute(new_ddl)
    for values in prepared:
        await db.execute(
            "INSERT INTO trips_new (id, user_id, created_at, year_month, odometer_end, "
            "distance_from_month_start, fuel_per_100km, norm_consumption_from_month_start, "
            "received_fuel, received_fuel_month_total, calc_indicator, physical_remaining) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            values,
        )
    await db.execute("DROP TABLE trips")
    await db.execute("ALTER TABLE trips_new RENAME TO trips")
    await _reset_sequence(db)
    logger.info("Таблица trips пересобрана в накопительную форму (%d строк)", len(prepared))
    return len(prepared)


async def _add_missing_trip_columns(db: Any) -> None:
    float_type = FLOAT_TYPE[_backend(db)]
    existing = set(await columns(db, "trips"))
    for name, template in NEW_TRIP_COLUMNS.items():
        if name in existing:
            continue
        await db.execute(f"ALTER TABLE trips ADD COLUMN {name} {template.format(float=float_type)}")
        logger.info("Добавлена колонка trips.%s", name)


async def _recalculate_snapshots(db: Any) -> int:
    """Пересчёт кэшированных накопительных полей всех строк (идемпотентно)."""
    updated = 0
    for user_id, year_month in await _group_keys(db):
        odometer_start, start_balance = await _month_defaults(db, user_id, year_month)
        await _ensure_month_row(db, user_id, year_month, (odometer_start, start_balance))
        rows = await db.fetch_all(
            "SELECT id, odometer_end, fuel_per_100km, received_fuel FROM trips "
            "WHERE user_id = ? AND year_month = ? ORDER BY created_at ASC, id ASC",
            (user_id, year_month),
        )
        for trip_id, distance, norm, total, calc_ind, physical in snapshot_rows(
            rows, odometer_start, start_balance
        ):
            await db.execute(
                "UPDATE trips SET distance_from_month_start = ?, "
                "norm_consumption_from_month_start = ?, received_fuel_month_total = ?, "
                "calc_indicator = ?, physical_remaining = ? WHERE id = ?",
                (distance, norm, total, calc_ind, physical, trip_id),
            )
            updated += 1
    return updated


async def upgrade(db: Any) -> None:
    """Основной путь: month_data + накопительная trips. Повторный запуск безопасен."""
    await _ensure_month_data(db)
    await _ensure_trips_table(db)
    if await has_column(db, "trips", "start_odometer"):
        await _rebuild_trips_from_legacy(db)
    else:
        await _add_missing_trip_columns(db)
        await _recalculate_snapshots(db)
    for ddl in INDEXES_DDL:
        await db.execute(ddl.strip())


# --------------------------------------------------------------------------- откат
async def downgrade(db: Any) -> None:
    """Возврат к month_balances + trips «по сменам». Идемпотентно."""
    backend = _backend(db)
    if await has_table(db, "trips") and await has_column(db, "trips", "odometer_end"):
        await _trips_to_legacy(db, backend)
    if await has_table(db, "month_data"):
        await _month_data_to_balances(db, backend)
    logger.warning("Миграция 001 откачена: схема возвращена к month_balances + trips (по сменам)")


async def _trips_to_legacy(db: Any, backend: str) -> None:
    months = {
        (int(row["user_id"]), str(row["year_month"])): (
            float(row["odometer_start"] or 0),
            float(row["start_balance"] or 0),
        )
        for row in await db.fetch_all(
            "SELECT user_id, year_month, odometer_start, start_balance FROM month_data"
        )
    }
    rows = await db.fetch_all(
        "SELECT id, user_id, created_at, year_month, odometer_end, fuel_per_100km, "
        "received_fuel, physical_remaining FROM trips "
        "ORDER BY user_id ASC, year_month ASC, created_at ASC, id ASC"
    )
    legacy_ddl = re.sub(
        r"EXISTS\s+trips_legacy\b", "EXISTS trips_old", _ddl(LEGACY_TRIPS_DDL, backend), count=1
    )
    await db.execute("DROP TABLE IF EXISTS trips_old")
    await db.execute(legacy_ddl)
    previous: dict[tuple[int, str], float] = {}
    for row in rows:
        key = (int(row["user_id"]), str(row["year_month"]))
        odometer_start, start_balance = months.get(key, (0.0, 0.0))
        start_odometer = previous.get(key, odometer_start)
        end = float(row["odometer_end"] or 0)
        distance = round2(max(end - start_odometer, 0.0))
        rate = float(row["fuel_per_100km"] or 0)
        norm = round2(distance * rate / 100)
        remaining = row.get("physical_remaining")
        await db.execute(
            "INSERT INTO trips_old (id, user_id, created_at, year_month, start_odometer, "
            "end_odometer, distance, fuel_per_100km, norm_consumption, received_fuel, "
            "month_start_balance, remaining_fuel_end) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(row["id"]),
                row["user_id"],
                row["created_at"],
                row["year_month"],
                round2(start_odometer),
                end,
                distance,
                rate,
                norm,
                float(row["received_fuel"] or 0),
                round2(start_balance),
                round2(start_balance + float(row["received_fuel"] or 0) - norm)
                if remaining is None
                else round2(remaining),
            ),
        )
        previous[key] = end
    await db.execute("DROP TABLE trips")
    await db.execute("ALTER TABLE trips_old RENAME TO trips")
    await _reset_sequence(db)


async def _month_data_to_balances(db: Any, backend: str) -> None:
    await db.execute(_ddl(LEGACY_MONTH_BALANCES_DDL, backend))
    rows = await db.fetch_all(
        "SELECT user_id, year_month, start_balance, updated_at FROM month_data"
    )
    for row in rows:
        await db.execute(
            "INSERT INTO month_balances (user_id, year_month, start_balance, updated_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT (user_id, year_month) DO NOTHING",
            (
                int(row["user_id"]),
                str(row["year_month"]),
                float(row["start_balance"] or 0),
                row["updated_at"],
            ),
        )
    await db.execute("DROP TABLE month_data")
    for ddl in LEGACY_INDEXES_DDL:
        await db.execute(ddl.strip())


__all__ = ["DESCRIPTION", "NEW_TRIP_COLUMNS", "VERSION", "downgrade", "snapshot_rows", "upgrade"]
