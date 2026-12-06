"""Тесты TripService: накопительный расчёт месяца, сохранение, изоляция водителей.

Числа примера ТЗ: показания на начало месяца 12400 км, остаток в баке 20 л,
расход 10 л/100 км. Смена 1: конец 12450 (пробег 50 км, норматив 5 л), получено 5 л.
Смена 2: конец 12530 (пробег 130 км, норматив 13 л), получено 3 л.
Расчётный показатель смены 2 = 13 − 8 − 20 = −15 л (топливо ещё есть).
"""

from __future__ import annotations

import logging
from decimal import Decimal

import pytest

from app.exceptions import CalculationError, ValidationError
from app.models.domain import TripDraft
from app.services.calculation import OVERUSE_WARNING, round2

ODOMETER_START = "12400"
START_BALANCE = "20"
RATE = "10"


def draft(services, *, end: str, rate: str = RATE, received: str = "0",
          balance: str = START_BALANCE, start: str = ODOMETER_START) -> TripDraft:
    return TripDraft(
        year_month=services.clock.month_key(),
        odometer_start=Decimal(start),
        start_balance=Decimal(balance),
        odometer_end=Decimal(end),
        fuel_per_100km=Decimal(rate),
        received_fuel=Decimal(received),
    )


# ------------------------------------------------------------------- подготовка
async def test_begin_asks_month_data_for_new_month(services, driver_account) -> None:
    flow = await services.trip_service.begin(driver_account)
    assert flow.needs_month_data
    assert flow.month_data is None


async def test_begin_skips_month_data_when_it_exists(services, driver_account) -> None:
    year_month = services.clock.month_key()
    await services.month_data.upsert(driver_account.id, year_month, 12400, 120)
    flow = await services.trip_service.begin(driver_account)
    assert not flow.needs_month_data
    assert flow.start_balance == Decimal("120.00")
    assert flow.odometer_start == Decimal("12400.00")

    previous = services.clock.shift_month(year_month, 1)
    fresh = await services.trip_service.begin(driver_account, year_month=previous)
    assert fresh.needs_month_data


async def test_build_draft_from_string_state(services) -> None:
    data = {
        "year_month": "2026-05",
        "odometer_start": "12400",
        "start_balance": "150,5",
        "odometer_end": "12530",
        "fuel_per_100km": "14,5",
        "received_fuel": "40",
    }
    made = services.trip_service.build_draft(data, year_month="2026-05")
    assert made.year_month == "2026-05"
    assert made.start_balance == Decimal("150.5")
    assert made.distance_from_month_start == Decimal("130")
    assert made.norm_from_month_start == Decimal("18.85")


async def test_build_draft_requires_fields(services) -> None:
    with pytest.raises(ValidationError):
        services.trip_service.build_draft({"year_month": "2026-05"}, year_month="2026-05")


# ------------------------------------------------------------------- сохранение
async def test_save_first_trip_writes_month_data_and_report(services, driver_account) -> None:
    year_month = services.clock.month_key()
    report = await services.trip_service.save(
        driver_account, draft(services, end="12450", received="5")
    )
    trip = report.trip
    assert trip.distance_from_month_start == pytest.approx(50)
    assert trip.norm_consumption_from_month_start == pytest.approx(5)
    assert trip.received_fuel == pytest.approx(5)
    assert trip.received_fuel_month_total == pytest.approx(5)
    # 5 - 5 - 20 = -20 (топливо ещё есть, физический остаток +20)
    assert trip.calc_indicator == pytest.approx(-20)
    assert trip.physical_remaining == pytest.approx(20)
    assert report.month_totals.trips == 1
    assert report.month_totals.odometer_start == pytest.approx(12400)
    assert report.month_data.start_balance == pytest.approx(20)
    assert report.warnings == []

    stored = await services.month_data.get(driver_account.id, year_month)
    assert stored.odometer_start == pytest.approx(12400)
    assert stored.start_balance == pytest.approx(20)


async def test_save_is_cumulative_over_month(services, driver_account) -> None:
    await services.month_data.upsert(driver_account.id, services.clock.month_key(), 12400, 20)
    first = await services.trip_service.save(
        driver_account, draft(services, end="12450", received="5")
    )
    second = await services.trip_service.save(
        driver_account, draft(services, end="12530", received="3")
    )
    assert first.trip.calc_indicator == pytest.approx(-20)
    assert second.trip.distance_from_month_start == pytest.approx(130)
    assert second.trip.norm_consumption_from_month_start == pytest.approx(13)
    assert second.trip.received_fuel_month_total == pytest.approx(8)
    assert second.trip.calc_indicator == pytest.approx(-15)  # 13 - 8 - 20
    assert second.month_totals.trips == 2
    assert second.month_totals.distance_from_month_start == pytest.approx(130)
    assert second.month_totals.norm_from_month_start == pytest.approx(13)
    assert second.month_totals.received_month_total == pytest.approx(8)
    assert second.month_totals.calc_indicator == pytest.approx(-15)


async def test_saved_trip_keeps_spec_invariant(services, driver_account) -> None:
    await services.trip_service.save(driver_account, draft(services, end="12450", received="5"))
    second = await services.trip_service.save(
        driver_account, draft(services, end="12900", received="3")
    )
    assert second.trip.calc_indicator == pytest.approx(-second.trip.physical_remaining)
    assert second.month_totals.calc_indicator == pytest.approx(
        -second.month_totals.physical_remaining
    )


async def test_overuse_warns_but_saves(services, driver_account, caplog) -> None:
    """Расчётный показатель > 0: смена сохраняется, в лог пишется WARNING."""
    with caplog.at_level(logging.WARNING, logger="app.services.trip_service"):
        report = await services.trip_service.save(
            driver_account, draft(services, end="12530", received="1", balance="0")
        )
    trip = report.trip
    assert trip.calc_indicator == pytest.approx(12)  # 13 - 1 - 0
    assert trip.physical_remaining == pytest.approx(-12)
    assert report.is_overused
    assert report.warnings == [OVERUSE_WARNING]
    assert await services.trips.count_user(driver_account.id) == 1  # не заблокировано
    assert any(
        OVERUSE_WARNING in record.message and record.levelno >= logging.WARNING
        for record in caplog.records
    )


async def test_zero_indicator_is_not_overuse(services, driver_account) -> None:
    """Норматив ровно равен получено + остатку — предупреждения нет."""
    report = await services.trip_service.save(
        driver_account, draft(services, end="12450", received="5", balance="0")
    )
    assert report.trip.calc_indicator == pytest.approx(0)
    assert report.trip.physical_remaining == pytest.approx(0)
    assert report.warnings == []
    assert not report.is_overused


async def test_save_uses_month_data_from_db_not_stale_draft(services, driver_account) -> None:
    """Если данные месяца уже записаны (например, поправил админ) — берётся БД."""
    year_month = services.clock.month_key()
    await services.month_data.upsert(driver_account.id, year_month, 12400, 77)
    report = await services.trip_service.save(
        driver_account, draft(services, start="12000", end="12500", balance="999", received="0")
    )
    # пробег считается от 12400 из БД, а не от 12000 из черновика
    assert report.trip.distance_from_month_start == pytest.approx(100)
    assert report.month_data.start_balance == pytest.approx(77)
    assert report.trip.calc_indicator == pytest.approx(10 - 0 - 77)
    assert await services.month_data.get_value(driver_account.id, year_month) == pytest.approx(77)


async def test_save_rejects_end_below_month_odometer_start(services, driver_account) -> None:
    with pytest.raises(CalculationError):
        await services.trip_service.save(driver_account, draft(services, end="12300"))


async def test_drivers_do_not_see_each_other(services, driver_account, second_driver_account) -> None:
    year_month = services.clock.month_key()
    for account in (driver_account, second_driver_account):
        await services.month_data.upsert(account.id, year_month, 12400, 50)
    await services.trip_service.save(
        driver_account, draft(services, end="12500", received="0")
    )

    assert await services.trip_service.list_my(second_driver_account) == []
    other_row, other_totals, other_last = await services.trip_service.month_state(
        second_driver_account
    )
    assert other_totals.trips == 0
    assert other_last is None
    # чужие цифры не просачиваются: только свой остаток на начало месяца
    assert other_totals.start_balance == pytest.approx(50)
    assert other_totals.calc_indicator == pytest.approx(-50)

    mine = await services.trip_service.list_my(driver_account)
    assert len(mine) == 1
    assert mine[0].user_id == driver_account.id


async def test_month_state_without_data(services, driver_account) -> None:
    month_row, totals, last_trip = await services.trip_service.month_state(driver_account)
    assert month_row is None
    assert last_trip is None
    assert totals.trips == 0
    assert totals.calc_indicator == pytest.approx(0)

    # совместимость старого API
    legacy_row, legacy_totals = await services.trip_service.month_info(driver_account)
    assert legacy_row is None and legacy_totals.trips == 0


async def test_preview_projects_unsaved_trip(services, driver_account) -> None:
    year_month = services.clock.month_key()
    await services.month_data.upsert(driver_account.id, year_month, 12400, 100)
    await services.trip_service.save(
        driver_account, draft(services, end="12500", received="10", balance="100")
    )
    projected = await services.trip_service.preview(
        driver_account, draft(services, end="12700", received="5", balance="100")
    )
    assert projected.trips == 2
    assert projected.distance_from_month_start == pytest.approx(300)
    assert projected.norm_from_month_start == pytest.approx(30)
    assert projected.received_month_total == pytest.approx(15)
    assert projected.calc_indicator == pytest.approx(-85)  # 30 - 15 - 100
    assert projected.physical_remaining == pytest.approx(85)
    # несохранённая смена не появилась в БД
    assert await services.trips.count_user(driver_account.id) == 1


async def test_preview_uses_actual_month_data_after_admin_edit(services, driver_account) -> None:
    year_month = services.clock.month_key()
    await services.month_data.upsert(driver_account.id, year_month, 12400, 20)
    projected = await services.trip_service.preview(
        driver_account, draft(services, end="12450", received="5", balance="999")
    )
    assert projected.start_balance == pytest.approx(20)
    assert projected.calc_indicator == pytest.approx(-20)


# ------------------------------------------------------- точность: литры — 3 знака
async def test_save_keeps_three_signs_for_litres(services, driver_account) -> None:
    """«Некрасивые» литры доживают до БД в 3 знаках, километры остаются 2-значными."""
    report = await services.trip_service.save(
        driver_account,
        draft(services, end="12733", rate="8.33", received="3.333", balance="12.222"),
    )
    trip = report.trip
    assert trip.distance_from_month_start == pytest.approx(333.0)          # км
    assert trip.norm_consumption_from_month_start == pytest.approx(27.739)  # 333 × 8,33 / 100
    assert trip.received_fuel == pytest.approx(3.333)
    assert trip.received_fuel_month_total == pytest.approx(3.333)
    assert trip.calc_indicator == pytest.approx(12.184)      # 27,739 − 3,333 − 12,222
    assert trip.physical_remaining == pytest.approx(-12.184)
    assert trip.calc_indicator == pytest.approx(-trip.physical_remaining)

    stored = await services.month_data.get(driver_account.id, services.clock.month_key())
    assert stored.start_balance == pytest.approx(12.222)   # литры в БД — 3 знака
    assert stored.odometer_start == pytest.approx(12400)   # км — как введены


async def test_boundary_indicator_004_warns(services, driver_account) -> None:
    """0,004 л: при 2 знаках было бы 0,00 и предупреждения о перерасходе не появилось бы."""
    report = await services.trip_service.save(
        driver_account,
        draft(services, end="12733", rate="8.33", received="25.5", balance="2.235"),
    )
    trip = report.trip
    assert trip.norm_consumption_from_month_start == pytest.approx(27.739)
    assert trip.calc_indicator == pytest.approx(0.004)
    assert round2(trip.calc_indicator) == 0.0          # как было до перехода на 3 знака
    assert trip.physical_remaining == pytest.approx(-0.004)
    assert report.is_overused
    assert report.warnings == [OVERUSE_WARNING]




