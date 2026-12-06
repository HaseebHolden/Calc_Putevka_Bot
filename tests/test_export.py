"""Тесты CSV-экспорта: колонки по ТЗ, разделитель «;», кодировка utf-8-sig."""

from __future__ import annotations

import csv
import io
from datetime import datetime
from decimal import Decimal

import pytest

from app.models.domain import StoredTripRow, Trip, TripDraft
from app.services.export import (
    CSV_HEADERS,
    REMOVED_CSV_HEADERS,
    build_csv,
    csv_filename,
    export_bytes,
    format_number,
    trip_to_row,
)


def _row(
    telegram_id: int = 100,
    username: str = "ivan",
    *,
    odometer_start: float = 12450.0,
    odometer_end: float = 12530.0,
    rate: float = 14.5,
    received: float = 40.0,
    balance: float = 150.0,
) -> StoredTripRow:
    """Смена месяца: пробег 80 км, норматив 11,60 л, расчётный показатель -178,40 л."""
    distance = round(odometer_end - odometer_start, 2)
    norm = round(distance * rate / 100, 2)
    trip = Trip(
        id=1,
        user_id=1,
        created_at=datetime(2026, 5, 10, 8, 30),
        year_month="2026-05",
        odometer_end=odometer_end,
        distance_from_month_start=distance,
        fuel_per_100km=rate,
        norm_consumption_from_month_start=norm,
        received_fuel=received,
        received_fuel_month_total=received,
        calc_indicator=round(norm - received - balance, 2),
        physical_remaining=round(balance + received - norm, 2),
    )
    return StoredTripRow(
        user_telegram_id=telegram_id, username=username, first_name="Иван", trip=trip
    )


# ------------------------------------------------------------------ колонки (ТЗ)
def test_csv_headers_match_spec() -> None:
    assert CSV_HEADERS == (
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


def test_csv_received_per_trip_follows_received_per_month() -> None:
    """Порядок колонок ТЗ: «получено за смену» идёт сразу после норматива месяца."""
    order = list(CSV_HEADERS)
    assert order.index("получено_за_смену_л") == order.index(
        "нормативный_расход_с_начала_месяца_л"
    ) + 1
    assert order.index("получено_за_месяц_нарастающим_итогом_л") == order.index(
        "получено_за_смену_л"
    ) + 1


def test_legacy_columns_are_removed() -> None:
    for legacy in REMOVED_CSV_HEADERS:
        assert legacy not in CSV_HEADERS


def test_format_number_two_signs_with_dot() -> None:
    assert format_number(12.5) == "12.50"
    assert format_number(None) == ""


def test_csv_row_values() -> None:
    assert trip_to_row(_row()) == [
        "100",
        "ivan",
        "10.05.2026 08:30",
        "12530.00",
        "80.00",
        "14.50",
        "11.600",
        "40.000",
        "40.000",
        "-178.400",
        "178.400",
    ]


def test_csv_row_invariant_indicator_negative_physical() -> None:
    values = {k: v for k, v in zip(CSV_HEADERS, trip_to_row(_row()))}
    assert float(values["расчётный_показатель_л"]) == pytest.approx(
        -float(values["физический_остаток_л"])
    )


def test_build_csv_roundtrip() -> None:
    text = build_csv([_row(), _row(telegram_id=200, username="petr", odometer_end=12500)])
    parsed = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert parsed[0] == list(CSV_HEADERS)
    assert [line[0] for line in parsed[1:]] == ["100", "200"]
    assert len(parsed[0]) == len(parsed[1]) == 11


def test_export_bytes_has_utf8_bom_and_semicolon() -> None:
    payload = export_bytes([_row()])
    assert payload.startswith(b"\xef\xbb\xbf")
    assert payload.decode("utf-8-sig").splitlines()[0].count(";") == len(CSV_HEADERS) - 1
    assert "user_id".encode() in payload


def test_csv_filename_scope() -> None:
    assert csv_filename("2026-05").startswith("putevye_listya_202605_")
    assert csv_filename().startswith("putevye_listya_all_")


async def test_export_rows_denied_for_driver(services, driver_account) -> None:
    from app.exceptions import AccessDeniedError

    with pytest.raises(AccessDeniedError):
        await services.admin_service.export_rows(driver_account)


async def test_export_rows_for_admin(services, admin_account, driver_account) -> None:
    year_month = services.clock.month_key()
    await services.trip_service.save(
        driver_account,
        TripDraft(
            year_month=year_month,
            odometer_start=Decimal("12450"),
            start_balance=Decimal("150"),
            odometer_end=Decimal("12530"),
            fuel_per_100km=Decimal("14.5"),
            received_fuel=Decimal("40"),
        ),
    )
    rows = await services.admin_service.export_rows(admin_account)
    assert len(rows) == 1
    text = build_csv(rows)
    assert "80.00" in text and "11.60" in text
    assert "-178.40" in text and "178.40" in text
    assert "12450" not in text  # показания на начало месяца в выгрузку не попадают


# ------------------------------------------------------- точность колонок CSV
def test_format_number_accepts_decimals() -> None:
    assert format_number(11.6, decimals=3) == "11.600"
    assert format_number(None, decimals=3) == ""
    assert format_number(12530.004) == "12530.00"  # км — 2 знака по умолчанию


def test_csv_km_columns_two_signs_litre_columns_three() -> None:
    values = dict(zip(CSV_HEADERS, trip_to_row(_row())))
    for column in ("показания_на_конец_смены_км", "пробег_с_начала_месяца_км", "расход_на_100км_л"):
        assert len(values[column].split(".")[1]) == 2, column
    for column in (
        "нормативный_расход_с_начала_месяца_л",
        "получено_за_смену_л",
        "получено_за_месяц_нарастающим_итогом_л",
        "расчётный_показатель_л",
        "физический_остаток_л",
    ):
        assert len(values[column].split(".")[1]) == 3, column


def test_csv_litre_values_keep_third_digit() -> None:
    """Норматив 27,739 л должен попадать в CSV, а не схлопываться в 27,74."""
    row = _row()
    trip = row.trip
    trip.norm_consumption_from_month_start = 27.739
    trip.received_fuel = 25.555
    trip.received_fuel_month_total = 25.555
    trip.calc_indicator = -0.051
    trip.physical_remaining = 0.051
    values = dict(zip(CSV_HEADERS, trip_to_row(row)))
    assert values["нормативный_расход_с_начала_месяца_л"] == "27.739"
    assert values["получено_за_смену_л"] == "25.555"
    assert values["расчётный_показатель_л"] == "-0.051"
    assert values["физический_остаток_л"] == "0.051"

