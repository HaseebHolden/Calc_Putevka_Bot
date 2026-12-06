"""Атомарность сохранения смен и единый источник нарастающего итога.

Закрытые дефекты (отчёт §3.7):
  • п.4 — гонка «SUM месяца -> INSERT смены»: две параллельные смены одного
    водителя теряли нарастающий итог (обе читали одно и то же значение SUM).
    Теперь критическая секция спрятана в ``TripsRepository.month_write``.
  • п.1 — два источника истины: ``preview`` читал кэш ``trips.received_fuel_month_total``
    последней смены, ``save`` — ``SUM(received_fuel)``. Теперь оба читают SUM;
    кэш остаётся снимком для истории и CSV и в расчёт не входит.

Про блокировки — честно, чтобы не выглядело магией:
  • логический lock всегда по ключу ``(user_id, year_month)``: именно он защищает
    нарастающий итог конкретного месяца, разные водители и разные месяцы между
    собой не конфликтуют (см. test_month_lock_is_per_key_not_global и
    test_other_driver_is_not_blocked_by_held_key_lock);
  • на SQLite секция ``BEGIN IMMEDIATE … COMMIT`` дополнительно сериализуется
    ЕЩЁ и процессным write-lock'ом репозитория. Причина не в логике учёта, а в
    транспорте: ``SqliteDatabase`` держит ОДНО aiosqlite-соединение на процесс,
    а вторая одновременная транзакция на нём = ``OperationalError: cannot start a
    transaction within a transaction``. Практически это значит: на время самой
    короткой записи (несколько запросов, доли миллисекунды) разные водители ждут
    друг друга; на всё время ``save()`` — нет, поэтому тест с другим водителем
    проходит мгновенно;
  • на PostgreSQL процессный lock не используется вовсе: там ``SELECT … FOR UPDATE``
    строки ``month_data`` внутри ``conn.transaction()``.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from app.exceptions import CalculationError
from app.models.domain import TripDraft

ODOMETER_START = "12400"
START_BALANCE = "20"
RATE = "10"


def _draft(services, *, end: str, received: str, start: str = ODOMETER_START,
           balance: str = START_BALANCE, rate: str = RATE) -> TripDraft:
    return TripDraft(
        year_month=services.clock.month_key(),
        odometer_start=Decimal(start),
        start_balance=Decimal(balance),
        odometer_end=Decimal(end),
        fuel_per_100km=Decimal(rate),
        received_fuel=Decimal(received),
    )


async def _trips_by_id(services, user_id: int, year_month: str) -> list:
    trips = await services.trips.month_trips(user_id, year_month)
    return sorted(trips, key=lambda trip: trip.id)


# ------------------------------------------------------------------- структура lock'ей
def test_month_lock_is_per_key_not_global() -> None:
    """Тест синхронный: проверяется структура ключей, а не гонка.

    Репозиторий создаётся без подключения к БД — ``month_lock`` не трогает соединение.
    """
    from app.db.database import SqliteDatabase
    from app.db.repositories.trips import TripsRepository

    trips = TripsRepository(SqliteDatabase(":memory:"))
    assert trips.month_lock(1, "2026-01") is trips.month_lock(1, "2026-01")  # один ключ = один lock
    assert trips.month_lock(1, "2026-01") is not trips.month_lock(2, "2026-01")  # другой водитель
    assert trips.month_lock(1, "2026-01") is not trips.month_lock(1, "2026-02")  # другой месяц


async def test_other_driver_is_not_blocked_by_held_key_lock(
    services, driver_account, second_driver_account
) -> None:
    """Занятый ключ первого водителя не мешает сохраниться второму.

    Если бы блокировка была одна на всю БД (а не на (user_id, year_month)),
    здесь был бы TimeoutError. На SQLite это проходит ещё и потому, что
    ``_sqlite_write_lock`` удерживается только на время транзакции, а не на всё
    время ``save()`` — см. docstring модуля.
    """
    year_month = services.clock.month_key()
    held = services.trips.month_lock(driver_account.id, year_month)
    await held.acquire()
    try:
        report = await asyncio.wait_for(
            services.trip_service.save(
                second_driver_account, _draft(services, end="12530", received="3")
            ),
            timeout=5,
        )
        assert report.trip.received_fuel_month_total == pytest.approx(3)
        assert report.trip.calc_indicator == pytest.approx(-report.trip.physical_remaining)

        # а смена того же водителя, у которого ключ занят, ждут — блокировка реальная
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(
                services.trip_service.save(
                    driver_account, _draft(services, end="12450", received="5")
                ),
                timeout=0.2,
            )
    finally:
        held.release()

    # после освобождения ключа та же смена сохраняется нормально
    report = await services.trip_service.save(
        driver_account, _draft(services, end="12450", received="5")
    )
    assert report.trip.received_fuel_month_total == pytest.approx(5)


# ---------------------------------------------------------- дефект п.1 (один источник)
async def test_preview_and_save_use_single_source_of_truth(services, driver_account) -> None:
    """Кэш последней смены испорчен — preview и save всё равно считают по SUM."""
    year_month = services.clock.month_key()
    await services.month_data.upsert(driver_account.id, year_month, 12400, 20)
    await services.trip_service.save(
        driver_account, _draft(services, end="12450", received="5")
    )
    await services.trip_service.save(
        driver_account, _draft(services, end="12530", received="3")
    )

    # намеренно портим исторический кэш нарастающего итога у обеих смен
    await services.db.execute(
        "UPDATE trips SET received_fuel_month_total = -999 WHERE user_id = ?",
        (driver_account.id,),
    )

    next_draft = _draft(services, end="12600", received="2")
    projected = await services.trip_service.preview(driver_account, next_draft)
    report = await services.trip_service.save(driver_account, next_draft)

    # SUM месяца = 5 + 3 = 8, плюс 2 из новой смены = 10 (не -999 + 2)
    assert projected.received_month_total == pytest.approx(10)
    assert report.trip.received_fuel_month_total == pytest.approx(10)
    assert projected.received_month_total == pytest.approx(report.trip.received_fuel_month_total)
    # и производные показатели на одних данных совпадают
    assert projected.calc_indicator == pytest.approx(report.trip.calc_indicator)
    assert projected.physical_remaining == pytest.approx(report.trip.physical_remaining)

    # испорченная строка осталась историческим снимком: save её не «починил» и не читал
    trips = await _trips_by_id(services, driver_account.id, year_month)
    assert trips[0].received_fuel_month_total == pytest.approx(-999)


async def test_failed_save_rolls_back_month_data(services, driver_account) -> None:
    """Ошибка расчёта не оставляет висящую строку данных месяца.

    Раньше ``month_data`` успевала закоммититься до падения ``draft_values``;
    теперь откатывается вместе со сменой (одна транзакция на SUM + INSERT +
    данные месяца).
    """
    year_month = services.clock.month_key()
    with pytest.raises(CalculationError):
        await services.trip_service.save(
            driver_account, _draft(services, end="12300", received="5")  # меньше начала месяца
        )

    assert await services.month_data.get(driver_account.id, year_month) is None
    assert await services.trips.count_user(driver_account.id) == 0


# ---------------------------------------------------------------- дефект п.4
async def test_two_parallel_trips_keep_cumulative_total(services, driver_account) -> None:
    """Две смены одного месяца через asyncio.gather не теряют нарастающий итог."""
    year_month = services.clock.month_key()
    first, second = await asyncio.gather(
        services.trip_service.save(driver_account, _draft(services, end="12450", received="5")),
        services.trip_service.save(driver_account, _draft(services, end="12530", received="3")),
    )
    assert first.trip.id != second.trip.id

    trips = await _trips_by_id(services, driver_account.id, year_month)
    assert len(trips) == 2
    assert {trip.id for trip in trips} == {first.trip.id, second.trip.id}

    # нет потерянной суммы: для порядка вставки итог = бегущая сумма received_fuel
    running = 0.0
    for trip in trips:
        running = round(running + trip.received_fuel, 2)
        assert trip.received_fuel_month_total == pytest.approx(running)
    assert trips[-1].received_fuel_month_total == pytest.approx(8)

    # инвариант ТЗ выполняется для обеих параллельных смен
    for trip in trips:
        assert trip.calc_indicator == pytest.approx(-trip.physical_remaining)

    # данные месяца записаны ровно один раз (кто первый — тот и создал)
    stored = await services.month_data.get(driver_account.id, year_month)
    assert stored.odometer_start == pytest.approx(12400)
    assert stored.start_balance == pytest.approx(20)


async def test_ten_parallel_trips_converge(services, driver_account) -> None:
    """10 параллельных смен по 1 л -> итоги 1..10, SUM месяца = 10 л."""
    year_month = services.clock.month_key()
    drafts = [_draft(services, end=str(12410 + index), received="1") for index in range(10)]
    reports = await asyncio.gather(
        *(services.trip_service.save(driver_account, draft) for draft in drafts)
    )

    trips = await _trips_by_id(services, driver_account.id, year_month)
    assert len({trip.id for trip in trips}) == 10
    assert len(reports) == 10
    assert [trip.received_fuel_month_total for trip in trips] == pytest.approx(
        [float(step) for step in range(1, 11)]
    )
    assert await services.trips.received_month_total(driver_account.id, year_month) == pytest.approx(10)
    for trip in trips:
        assert trip.calc_indicator == pytest.approx(-trip.physical_remaining)
