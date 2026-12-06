"""Тесты AdminService: статистика, постраничный список, правка остатка с пересчётом."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.constants import Role
from app.exceptions import UserNotFoundError, ValidationError
from app.models.domain import TripDraft
from app.services.calculation import round2


async def _save(services, account, year_month: str, balance: float, odometer_start: float,
                end: float, rate: float = 20, received: float = 0) -> None:
    """Заводит данные месяца и смену (накопительная модель)."""
    await services.month_data.upsert(account.id, year_month, odometer_start, balance)
    await services.trip_service.save(
        account,
        TripDraft(
            year_month=year_month,
            odometer_start=Decimal(str(odometer_start)),
            start_balance=Decimal(str(balance)),
            odometer_end=Decimal(str(end)),
            fuel_per_100km=Decimal(str(rate)),
            received_fuel=Decimal(str(received)),
            month_data_exists=True,
        ),
    )


async def test_stats_aggregates_all_drivers(
    services, admin_account, driver_account, second_driver_account
) -> None:
    year_month = services.clock.month_key()
    for account, balance in ((driver_account, 100), (second_driver_account, 200)):
        await _save(services, account, year_month, balance, 1000, 1100, rate=10, received=25)

    stats = await services.admin_service.stats(admin_account)
    assert stats.drivers_total == 2
    assert stats.drivers_active == 2
    assert stats.trips_count == 2
    # пробег/норматив — по последней смене каждого водителя (1000 -> 1100 = 100 км, 10 л)
    assert stats.total_distance == pytest.approx(200)
    assert stats.total_norm_consumption == pytest.approx(20)
    assert stats.total_received_fuel == pytest.approx(50)
    # (-115) + (-215)
    assert stats.total_calc_indicator == pytest.approx(-330)


async def test_drivers_paging(services, admin_account) -> None:
    for index in range(5):
        await services.users.get_or_create(9000 + index, first_name=f"D{index}", role=Role.DRIVER)

    page0 = await services.admin_service.drivers(admin_account, per_page=2)
    page1 = await services.admin_service.drivers(admin_account, per_page=2, page=1)
    assert page0.pages == 3
    assert [row.telegram_id for row in page0.rows] == [9000, 9001]
    assert [row.telegram_id for row in page1.rows] == [9002, 9003]

    # выход за границы нормализуется к последней странице
    last = await services.admin_service.drivers(admin_account, per_page=2, page=99)
    assert last.page == 2
    assert [row.telegram_id for row in last.rows] == [9004]


async def test_set_start_balance_recalculates_last_trip(services, admin_account, driver_account) -> None:
    """Правка остатка: новая смена НЕ создаётся, обновляется последняя (ТЗ, пункт H)."""
    year_month = services.clock.month_key()
    await _save(services, driver_account, year_month, 100, 0, 100, received=50)
    await _save(services, driver_account, year_month, 100, 0, 200, received=0)
    await _save(services, driver_account, year_month, 100, 0, 300, received=10)

    before = await services.trips.month_trips(driver_account.id, year_month)
    # 20-50-100 = -130, 40-50-100 = -110, 60-60-100 = -100
    assert [trip.calc_indicator for trip in before] == pytest.approx([-130, -110, -100])
    assert [trip.physical_remaining for trip in before] == pytest.approx([130, 110, 100])

    result = await services.admin_service.set_start_balance(
        admin_account, driver_account.telegram_id, year_month, "150,5"
    )
    assert result.old_balance == pytest.approx(100)
    assert result.new_balance == pytest.approx(150.5)
    assert result.recalculated_trips == 1  # пересчитана только последняя смена

    after = await services.trips.month_trips(driver_account.id, year_month)
    assert len(after) == 3  # новая смена не создавалась
    assert [trip.id for trip in after] == [trip.id for trip in before]
    # исторические смены остаются с теми показателями, что были на момент ввода
    assert after[0].calc_indicator == pytest.approx(-130)
    assert after[1].calc_indicator == pytest.approx(-110)
    # последняя: 60 - 60 - 150.5 = -150.5
    assert after[2].calc_indicator == pytest.approx(-150.5)
    assert after[2].physical_remaining == pytest.approx(150.5)
    assert result.last_trip.calc_indicator == pytest.approx(-150.5)
    assert result.new_remaining == pytest.approx(150.5)
    assert result.new_calc_indicator == pytest.approx(-150.5)

    stored = await services.month_data.get(driver_account.id, year_month)
    assert stored.start_balance == pytest.approx(150.5)
    totals = await services.trips.month_totals(driver_account.id, year_month, stored)
    assert totals.calc_indicator == pytest.approx(-150.5)


async def test_set_month_data_recalculates_distance_on_odometer_change(
    services, admin_account, driver_account
) -> None:
    year_month = services.clock.month_key()
    await _save(services, driver_account, year_month, 100, 0, 300, rate=20, received=60)
    before = await services.trips.last_trip(driver_account.id, year_month)
    assert before.distance_from_month_start == pytest.approx(300)

    result = await services.admin_service.set_month_data(
        admin_account, driver_account.telegram_id, year_month, odometer_start="100"
    )
    assert result.recalculated_trips == 1
    after = await services.trips.last_trip(driver_account.id, year_month)
    assert after.distance_from_month_start == pytest.approx(200)
    assert after.norm_consumption_from_month_start == pytest.approx(40)
    # 40 - 60 - 100 = -120
    assert after.calc_indicator == pytest.approx(-120)
    assert after.physical_remaining == pytest.approx(120)


async def test_admin_edit_updates_both_month_fields(services, admin_account, driver_account) -> None:
    year_month = services.clock.month_key()
    await _save(services, driver_account, year_month, 100, 0, 300, rate=20, received=60)
    result = await services.admin_service.set_month_data(
        admin_account, driver_account.telegram_id, year_month,
        odometer_start="100", start_balance="50",
    )
    assert result.new_odometer_start == pytest.approx(100)
    assert result.new_balance == pytest.approx(50)
    last = await services.trips.last_trip(driver_account.id, year_month)
    # норматив 40, получено 60, остаток 50 -> 40 - 60 - 50 = -70
    assert last.calc_indicator == pytest.approx(-70)


async def test_set_start_balance_overuse_after_edit(services, admin_account, driver_account) -> None:
    """После правки остатка расчётный показатель может стать положительным."""
    year_month = services.clock.month_key()
    await _save(services, driver_account, year_month, 100, 0, 300, rate=20, received=10)
    result = await services.admin_service.set_start_balance(
        admin_account, driver_account.telegram_id, year_month, "5"
    )
    # 60 - 10 - 5 = 45 > 0
    assert result.last_trip.calc_indicator == pytest.approx(45)
    assert result.last_trip.is_overused


async def test_set_start_balance_without_trips(services, admin_account, driver_account) -> None:
    """Правка в месяце без смен — понятный ответ, без исключения (ТЗ, пункт G)."""
    result = await services.admin_service.set_start_balance(
        admin_account, driver_account.telegram_id, "2026-04", "10"
    )
    assert result.recalculated_trips == 0
    assert result.last_trip is None
    assert result.new_remaining is None
    assert result.new_calc_indicator is None
    assert await services.balances.get_value(driver_account.id, "2026-04") == pytest.approx(10)

    from app.services import reports

    text = reports.month_data_update_text(result)
    assert "Данные месяца обновлены" in text
    assert "Смен в этом месяце нет" in text


async def test_set_start_balance_validation(services, admin_account, driver_account) -> None:
    with pytest.raises(ValidationError):
        await services.admin_service.set_start_balance(
            admin_account, driver_account.telegram_id, "2026-04", "-5"
        )
    with pytest.raises(ValidationError):
        await services.admin_service.set_start_balance(
            admin_account, driver_account.telegram_id, "2026-04", "много"
        )
    assert await services.balances.get_value(driver_account.id, "2026-04") is None


async def test_set_start_balance_unknown_user(services, admin_account) -> None:
    with pytest.raises(UserNotFoundError):
        await services.admin_service.set_start_balance(admin_account, 424242, "2026-04", "10")


async def test_month_options_include_history(services, admin_account, driver_account) -> None:
    await services.balances.set(driver_account.id, "2025-11", 10)
    months = await services.admin_service.month_options(admin_account, driver_account.telegram_id)
    assert "2025-11" in months
    assert services.clock.month_key() in months
    assert months == sorted(months, reverse=True)


async def test_set_month_data_requires_at_least_one_value(
    services, admin_account, driver_account
) -> None:
    with pytest.raises(ValidationError):
        await services.admin_service.set_month_data(
            admin_account, driver_account.telegram_id, "2026-04"
        )


async def test_month_data_snapshot_returns_both_fields(
    services, admin_account, driver_account
) -> None:
    year_month = services.clock.month_key()
    assert await services.admin_service.month_data_snapshot(
        admin_account, driver_account.telegram_id, year_month
    ) is None
    await services.month_data.upsert(driver_account.id, year_month, 12400, 88)
    snapshot = await services.admin_service.month_data_snapshot(
        admin_account, driver_account.telegram_id, year_month
    )
    assert snapshot.odometer_start == pytest.approx(12400)
    assert snapshot.start_balance == pytest.approx(88)


# --------------------------------------- точность: правка литража администратором
async def test_set_month_data_keeps_three_signs_for_balance(
    services, admin_account, driver_account
) -> None:
    """start_balance сохраняется с 3 знаками и с 3 знаками уходит в пересчёт."""
    year_month = services.clock.month_key()
    await _save(services, driver_account, year_month, 100, 0, 300, rate=8.33, received=25.5)

    result = await services.admin_service.set_start_balance(
        admin_account, driver_account.telegram_id, year_month, "150,125"
    )
    assert result.new_balance == pytest.approx(150.125)
    stored = await services.month_data.get(driver_account.id, year_month)
    assert stored.start_balance == pytest.approx(150.125)

    last = await services.trips.last_trip(driver_account.id, year_month)
    assert last.norm_consumption_from_month_start == pytest.approx(24.99)  # 300 × 8,33 / 100
    assert last.calc_indicator == pytest.approx(-150.635)   # 24,99 − 25,5 − 150,125
    assert last.physical_remaining == pytest.approx(150.635)
    assert last.calc_indicator == pytest.approx(-last.physical_remaining)


async def test_set_month_data_three_sign_boundary_keeps_warning(
    services, admin_account, driver_account
) -> None:
    """После правки остатка расчётный показатель 0,004 л остаётся → есть предупреждение."""
    year_month = services.clock.month_key()
    await _save(services, driver_account, year_month, 100, 0, 300, rate=8.33, received=0)

    result = await services.admin_service.set_start_balance(
        admin_account, driver_account.telegram_id, year_month, "24,986"
    )
    assert result.new_balance == pytest.approx(24.986)
    last = result.last_trip
    # норматив 24,990 − получено 0 − остаток 24,986 = 0,004 л
    assert last.calc_indicator == pytest.approx(0.004)
    assert last.physical_remaining == pytest.approx(-0.004)
    assert last.is_overused
    assert round2(last.calc_indicator) == 0.0  # на 2 знаках предупреждения бы не было


