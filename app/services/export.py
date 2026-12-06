"""Экспорт смен в CSV.

Формат: разделитель «;», кодировка utf-8-sig (чтобы Excel сразу открыл кириллицу),
десятичный разделитель — точка (machine-readable).
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from datetime import datetime

from app.constants import CSV_MAX_ROWS
from app.models.domain import StoredTripRow

# Порядок колонок — строго по ТЗ (пункт «CSV»).
CSV_HEADERS: tuple[str, ...] = (
    "user_id",
    "username",
    "дата",
    "показания_на_конец_смены_км",
    "пробег_с_начала_месяца_км",
    "расход_на_100км_л",
    "нормативный_расход_с_начала_месяца_л",
    "получено_за_смену_л",
    "получено_за_месяц_нарастающим_итогом_л",
    "расчётный_показатель_л",
    "физический_остаток_л",
)

# Убраны из выгрузки (старая модель «всё за смену»):
REMOVED_CSV_HEADERS: tuple[str, ...] = (
    "пробег_км",
    "нормативный_расход_л",
    "остаток_на_конец_л",
    "получено_л",  # было 4-й колонкой; теперь «получено_за_смену_л» на позиции ТЗ
)


def format_number(value: float | int | None, *, decimals: int = 2) -> str:
    """Число для CSV: литры — 3 знака (decimals=3), км и расход — 2."""
    return "" if value is None else f"{float(value):.{decimals}f}"


def trip_to_row(item: StoredTripRow) -> list[str]:
    trip = item.trip
    created = trip.created_at if isinstance(trip.created_at, datetime) else datetime.min
    return [
        str(item.user_telegram_id),
        item.username or "",
        created.strftime("%d.%m.%Y %H:%M"),
        format_number(trip.odometer_end),
        format_number(trip.distance_from_month_start),
        format_number(trip.fuel_per_100km),
        format_number(trip.norm_consumption_from_month_start, decimals=3),
        format_number(trip.received_fuel, decimals=3),
        format_number(trip.received_fuel_month_total, decimals=3),
        format_number(trip.calc_indicator, decimals=3),
        format_number(trip.physical_remaining, decimals=3),
    ]


def build_csv(items: Iterable[StoredTripRow], *, headers: tuple[str, ...] = CSV_HEADERS) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(headers)
    for index, item in enumerate(items):
        if index >= CSV_MAX_ROWS:  # защитный предел раздутого экспорта
            break
        writer.writerow(trip_to_row(item))
    return buffer.getvalue()


def export_bytes(items: Iterable[StoredTripRow]) -> bytes:
    """CSV в байтах с BOM (utf-8-sig)."""
    return build_csv(items).encode("utf-8-sig")


def csv_filename(year_month: str | None = None, *, moment: datetime | None = None) -> str:
    stamp = (moment or datetime.now()).strftime("%Y%m%d_%H%M")
    scope = year_month.replace("-", "") if year_month else "all"
    return f"putevye_listya_{scope}_{stamp}.csv"


__all__ = [
    "CSV_HEADERS",
    "REMOVED_CSV_HEADERS",
    "build_csv",
    "csv_filename",
    "export_bytes",
    "format_number",
    "trip_to_row",
]
