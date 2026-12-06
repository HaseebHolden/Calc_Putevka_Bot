"""Тесты репозитория смен: запись, агрегаты, JOIN-выгрузки, индексы.

Накопительная модель: в ``trips`` лежат введённые значения смены и кэш показателей
месяца (``distance_from_month_start``, ``norm_consumption_from_month_start``,
``received_fuel_month_total``, ``calc_indicator``, ``physical_remaining``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from app.constants import Role
from app.db.repositories.trips import TripsRepository
from app.db.repositories.users import UsersRepository
from app.models.domain import MonthBalance
from app.services.calculation import round2, round3

# Общие «данные месяца» для тестовых смен.
ODOMETER_START = 12400.0
RATE = 20.0
START_BALANCE = 10.0


async def _make_trips(
    trips: TripsRepository,
    user_id: int,
    specs: list[tuple[int, float, float]],
    *,
    year_month: str = "2026-05",
) -> None:
    """specs: [(день месяца, odometer_end, received_fuel), ...], расход 20 л/100км.

    Накопительные показатели считаются теми же функциями, что и в сервисе,
    поэтому тест проверяет слой хранения, а не формулы.
    """
    total = 0.0
    for day, end, received in specs:
        distance = round2(end - ODOMETER_START)
        norm = round3(distance * RATE / 100)
        total = round3(total + received)
        await trips.add(
            user_id=user_id,
            year_month=year_month,
            created_at=datetime(2026, 5, day, 8, 0),
            odometer_end=end,
            distance_from_month_start=distance,
            fuel_per_100km=RATE,
            norm_consumption_from_month_start=norm,
            received_fuel=received,
            received_fuel_month_total=total,
            calc_indicator=round3(norm - total - START_BALANCE),
            physical_remaining=round3(START_BALANCE + total - norm),
        )


def _month_data(user_id: int, year_month: str = "2026-05") -> MonthBalance:
    return MonthBalance(
        user_id=user_id,
        year_month=year_month,
        start_balance=START_BALANCE,
        odometer_start=ODOMETER_START,
    )


async def test_add_trip_returns_saved_values(db: Any) -> None:
    users = UsersRepository(db)
    trips = TripsRepository(db)
    user = await users.get_or_create(4001, first_name="Иван", role=Role.DRIVER)
    trip = await trips.add(
        user_id=user.id,
        year_month="2026-05",
        created_at=datetime(2026, 5, 1, 8, 0),
        odometer_end=12530.126,
        distance_from_month_start=130.13,
        fuel_per_100km=10,
        norm_consumption_from_month_start=13.01,
        received_fuel=5,
        received_fuel_month_total=8,
        calc_indicator=-7.01,
        physical_remaining=7.01,
    )
    assert trip.id > 0
    assert trip.odometer_end == pytest.approx(12530.13)  # округление до 2 знаков
    assert trip.distance_from_month_start == pytest.approx(130.13)
    assert trip.norm_consumption_from_month_start == pytest.approx(13.01)
    assert trip.received_fuel_month_total == pytest.approx(8.0)
    assert trip.calc_indicator == pytest.approx(-7.01)
    assert trip.physical_remaining == pytest.approx(7.01)
    assert trip.year_month == "2026-05"
    assert trip.created_at.year == 2026


async def test_month_totals_ignore_other_users(db: Any) -> None:
    users = UsersRepository(db)
    trips = TripsRepository(db)
    ivan = await users.get_or_create(4001, first_name="Иван", role=Role.DRIVER)
    petr = await users.get_or_create(4002, first_name="Пётр", role=Role.DRIVER)
    await _make_trips(trips, ivan.id, [(1, 12500, 30), (2, 12550, 30)])
    await _make_trips(trips, petr.id, [(1, 12600, 30)])

    totals = await trips.month_totals(ivan.id, "2026-05", _month_data(ivan.id))
    assert totals.trips == 2
    assert totals.odometer_end == pytest.approx(12550)
    assert totals.distance_from_month_start == pytest.approx(150)
    assert totals.norm_from_month_start == pytest.approx(30)
    assert totals.received_month_total == pytest.approx(60)
    assert totals.start_balance == pytest.approx(10)
    assert totals.physical_remaining == pytest.approx(40)  # 10 + 60 - 30
    assert totals.calc_indicator == pytest.approx(-40)

    last = await trips.last_trip(ivan.id, "2026-05")
    assert last.distance_from_month_start == pytest.approx(150)
    assert await trips.count_user(ivan.id) == 2
    assert await trips.count_user(ivan.id, year_month="2026-04") == 0
    assert await trips.latest_odometer(ivan.id) == pytest.approx(12550)
    assert await trips.latest_rate(ivan.id) == pytest.approx(RATE)


async def test_received_month_total_sums_trips_of_month(db: Any) -> None:
    users = UsersRepository(db)
    trips = TripsRepository(db)
    ivan = await users.get_or_create(4004, first_name="Иван", role=Role.DRIVER)
    await _make_trips(trips, ivan.id, [(1, 12450, 5), (2, 12530, 3)])
    assert await trips.received_month_total(ivan.id, "2026-05") == pytest.approx(8)
    assert await trips.received_month_total(ivan.id, "2026-04") == pytest.approx(0)


async def test_month_trips_are_chronological(db: Any) -> None:
    users = UsersRepository(db)
    trips = TripsRepository(db)
    ivan = await users.get_or_create(4003, first_name="Иван", role=Role.DRIVER)
    await _make_trips(trips, ivan.id, [(9, 12490, 10), (3, 12430, 10), (6, 12460, 10)])
    ordered = await trips.month_trips(ivan.id, "2026-05")
    assert [trip.created_at.day for trip in ordered] == [3, 6, 9]
    # нарастающий итог записан в порядке ввода смен (9, 3, 6), а не в порядке выборки
    assert [trip.received_fuel_month_total for trip in ordered] == pytest.approx([20, 30, 10])


async def test_stats_and_drivers_with_counts(db: Any) -> None:
    users = UsersRepository(db)
    trips = TripsRepository(db)
    ivan = await users.get_or_create(5001, first_name="Иван", username="ivan", role=Role.DRIVER)
    await users.get_or_create(5002, first_name="Пётр", username="petr", role=Role.DRIVER)
    await _make_trips(trips, ivan.id, [(1, 12500, 30), (2, 12600, 30)])

    stats = await trips.stats("2026-05")
    assert stats["trips"] == 2
    # пробег и норматив берутся из ПОСЛЕДНЕЙ смены водителя, а не суммой по всем
    assert stats["distance"] == pytest.approx(200)
    assert stats["norm"] == pytest.approx(40)
    assert stats["received"] == pytest.approx(60)
    assert stats["calc_indicator"] == pytest.approx(-30)  # 40 - 60 - 10
    assert stats["active_drivers"] == 1

    rows = await trips.drivers_with_counts("2026-05", role=Role.DRIVER)
    assert {row.telegram_id: row.trips_count for row in rows} == {5001: 2, 5002: 0}


async def test_list_all_with_users_join(db: Any) -> None:
    users = UsersRepository(db)
    trips = TripsRepository(db)
    ivan = await users.get_or_create(6001, first_name="Иван", username="ivan", role=Role.DRIVER)
    await _make_trips(trips, ivan.id, [(1, 12450, 30)])
    rows = await trips.list_all_with_users()
    assert len(rows) == 1
    assert rows[0].user_telegram_id == 6001
    assert rows[0].username == "ivan"
    assert rows[0].display_name == "@ivan"
    assert rows[0].trip.distance_from_month_start == pytest.approx(50)

    assert await trips.list_all_with_users(year_month="2026-04") == []
    assert await trips.count_all() == 1
    assert await trips.count_all(year_month="2026-05") == 1


async def test_update_month_snapshot_rewrites_cumulative_fields(db: Any) -> None:
    users = UsersRepository(db)
    trips = TripsRepository(db)
    ivan = await users.get_or_create(6002, first_name="Иван", role=Role.DRIVER)
    await _make_trips(trips, ivan.id, [(1, 12500, 30), (2, 12600, 30)])
    before = await trips.month_trips(ivan.id, "2026-05")
    assert len(before) == 2

    updated = await trips.update_month_snapshot(
        before[-1].id,
        distance_from_month_start=200,
        norm_consumption_from_month_start=40,
        received_fuel_month_total=60,
        calc_indicator=12.345,
        physical_remaining=-12.345,
    )
    assert updated == 1
    after = await trips.month_trips(ivan.id, "2026-05")
    assert after[-1].calc_indicator == pytest.approx(12.345)
    assert after[-1].physical_remaining == pytest.approx(-12.345)
    # предыдущая смена не тронута, новая не создана
    assert after[0].calc_indicator == pytest.approx(before[0].calc_indicator)
    assert len(after) == 2


async def test_indexes_by_user_and_year_month_exist(db: Any) -> None:
    rows = await db.fetch_all(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'trips'"
    )
    names = {row["name"] for row in rows}
    assert {"idx_trips_user_id", "idx_trips_year_month", "idx_trips_user_month"} <= names


async def test_add_trip_keeps_three_signs_for_litres(db: Any) -> None:
    """Литры хранятся с 3 знаками, километры и расход на 100 км — с 2."""
    users = UsersRepository(db)
    trips = TripsRepository(db)
    user = await users.get_or_create(6101, first_name="Иван", role=Role.DRIVER)
    trip = await trips.add(
        user_id=user.id,
        year_month="2026-05",
        created_at=datetime(2026, 5, 1, 8, 0),
        odometer_end=12733.3335,
        distance_from_month_start=333.3335,
        fuel_per_100km=8.3335,
        norm_consumption_from_month_start=27.7389,
        received_fuel=25.5555,
        received_fuel_month_total=25.5555,
        calc_indicator=-0.0514,
        physical_remaining=0.0514,
    )
    assert trip.odometer_end == pytest.approx(12733.33)   # км — 2 знака
    assert trip.distance_from_month_start == pytest.approx(333.33)
    assert trip.fuel_per_100km == pytest.approx(8.33)     # л/100км — 2 знака
    assert trip.norm_consumption_from_month_start == pytest.approx(27.739)
    assert trip.received_fuel == pytest.approx(25.556)
    assert trip.received_fuel_month_total == pytest.approx(25.556)
    assert trip.calc_indicator == pytest.approx(-0.051)
    assert trip.physical_remaining == pytest.approx(0.051)


async def test_received_month_total_keeps_three_signs(db: Any) -> None:
    """Σ received_fuel по сменам месяца тоже возвращается с 3 знаками."""
    users = UsersRepository(db)
    trips = TripsRepository(db)
    user = await users.get_or_create(6102, first_name="Пётр", role=Role.DRIVER)
    for day, end, received in ((1, 12500, 10.005), (2, 12600, 20.001)):
        await trips.add(
            user_id=user.id,
            year_month="2026-05",
            created_at=datetime(2026, 5, day, 8, 0),
            odometer_end=end,
            distance_from_month_start=end - 12400,
            fuel_per_100km=10,
            norm_consumption_from_month_start=(end - 12400) / 10,
            received_fuel=received,
            received_fuel_month_total=received,
            calc_indicator=0,
            physical_remaining=0,
        )
    assert await trips.received_month_total(user.id, "2026-05") == pytest.approx(30.006)



async def test_schema_is_idempotent(db: Any) -> None:
    from app.db.database import init_schema

    await init_schema(db)  # повторный запуск не должен падать
    assert await TripsRepository(db).count_all() == 0
