"""Тесты формул накопительной модели (app/services/calculation.py).

Проверяются пункты ТЗ:
  • пробег с начала месяца = odometer_end − odometer_start;
  • норматив с начала месяца = пробег × расход_на_100км ÷ 100;
  • получено за месяц = Σ received_fuel (нарастающим итогом);
  • расчётный показатель = норматив − получено_за_месяц − start_balance;
  • физический остаток = start_balance + получено_за_месяц − норматив;
  • инвариант: расчётный_показатель == −физический_остаток;
  • предупреждение при расчётном показателе > 0.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest

from app.exceptions import CalculationError
from app.models.domain import MonthBalance, MonthTotals, Trip, TripDraft
from app.services.calculation import (
    NEGATIVE_BALANCE_WARNING,
    OVERUSE_WARNING,
    aggregate_month,
    build_month_totals,
    calc_distance,
    calc_distance_from_month_start,
    calc_indicator,
    calc_norm_consumption,
    calc_norm_from_month_start,
    calc_physical_remaining,
    calc_received_month_total,
    calc_remaining_balance,
    draft_values,
    month_snapshots,
    month_warnings,
    overuse_warnings,
    project_month_totals,
    round2,
    round2d,
    round3,
    round3d,
    to_decimal,
)

# ------------------------------------------------------------------ базовые утилиты
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("120,5", Decimal("120.5")),
        ("120.5", Decimal("120.5")),
        (120, Decimal("120")),
        (0.1, Decimal("0.1")),  # без двоичной погрешности float
        (Decimal("7"), Decimal("7")),
    ],
)
def test_to_decimal_accepts_all_input_types(raw, expected) -> None:
    assert to_decimal(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", Decimal("1.00")),
        (2.345, Decimal("2.35")),  # ROUND_HALF_UP
        (2.344, Decimal("2.34")),
        (-1.005, Decimal("-1.01")),
    ],
)
def test_round2d_rounds_half_up_to_two_signs(raw, expected) -> None:
    assert round2d(raw) == expected


def test_round2_returns_float_for_db() -> None:
    assert round2("13.005") == pytest.approx(13.01)
    assert isinstance(round2("1"), float)


@pytest.mark.parametrize("raw", [None, "abc", object(), True])
def test_to_decimal_rejects_garbage(raw) -> None:
    with pytest.raises(CalculationError):
        to_decimal(raw)


# -------------------------------------------------- пробег с начала месяца (ТЗ)
def test_distance_from_month_start_is_end_minus_start() -> None:
    assert calc_distance_from_month_start(12400, 12530) == Decimal("130.00")
    assert calc_distance_from_month_start("12400,00", "12400,5") == Decimal("0.50")


def test_distance_from_month_start_zero_when_no_mileage() -> None:
    assert calc_distance_from_month_start(12400, 12400) == Decimal("0.00")


@pytest.mark.parametrize(("start", "end"), [(-1, 100), (100, -1), (100, 99.99)])
def test_distance_from_month_start_rejects_invalid_readings(start, end) -> None:
    with pytest.raises(CalculationError):
        calc_distance_from_month_start(start, end)


def test_distance_error_text_mentions_month_start_readings() -> None:
    with pytest.raises(CalculationError, match="начало месяца"):
        calc_distance_from_month_start(1000, 900)


# ------------------------------------- нормативный расход с начала месяца (ТЗ)
def test_norm_from_month_start_is_distance_times_rate_divided_by_100() -> None:
    assert calc_norm_from_month_start(130, 10) == Decimal("13.00")
    assert calc_norm_from_month_start(80, 14.5) == Decimal("11.60")


def test_norm_uses_current_trip_rate_over_whole_month_distance() -> None:
    """Расход берётся из текущей смены и применяется ко всему пробегу месяца."""
    assert calc_norm_from_month_start(1000, 7.5) == Decimal("75.00")


def test_norm_rounds_half_up() -> None:
    assert calc_norm_from_month_start(33, 3.33) == Decimal("1.099")  # 1.0989 -> 1.099


@pytest.mark.parametrize("rate", [0, -1, "-0.5"])
def test_norm_rejects_non_positive_rate(rate) -> None:
    with pytest.raises(CalculationError):
        calc_norm_from_month_start(100, rate)


def test_norm_rejects_negative_distance() -> None:
    with pytest.raises(CalculationError):
        calc_norm_from_month_start(-1, 10)


# --------------------------------------- получено за месяц (нарастающий итог)
def test_received_month_total_accumulates() -> None:
    assert calc_received_month_total(0, 5) == Decimal("5.00")
    assert calc_received_month_total("5", "3,25") == Decimal("8.25")
    assert calc_received_month_total(Decimal("8.25"), 0) == Decimal("8.25")


# --------------------------------------------------- расчётный показатель (ТЗ)
def test_calc_indicator_follows_spec_formula() -> None:
    """норматив_с_начала_месяца − получено_за_месяц − остаток_на_начало_месяца."""
    assert calc_indicator(13, 8, 20) == Decimal("-15.00")
    assert calc_indicator(13, 5, 5) == Decimal("3.00")
    assert calc_indicator(0, 0, 0) == Decimal("0.00")


def test_positive_indicator_means_overuse() -> None:
    indicator = calc_indicator(norm_from_month_start=50, received_month_total=10, start_balance=20)
    assert indicator == Decimal("20.00")
    assert overuse_warnings(indicator) == [OVERUSE_WARNING]


def test_negative_indicator_means_fuel_left_in_tank() -> None:
    indicator = calc_indicator(10, 30, 100)
    assert indicator < 0
    assert overuse_warnings(indicator) == []


# ------------------------------------------------ физический остаток в баке (ТЗ)
def test_physical_remaining_follows_spec_formula() -> None:
    assert calc_physical_remaining(20, 8, 13) == Decimal("15.00")
    assert calc_physical_remaining(5, 5, 13) == Decimal("-3.00")


@pytest.mark.parametrize(
    ("norm", "received", "balance"),
    [
        (13, 8, 20),
        (13, 5, 5),
        (0, 0, 0),
        (100.55, 33.33, 12.5),
        (7.77, 0, "0.01"),
    ],
)
def test_invariant_indicator_equals_negative_physical(norm, received, balance) -> None:
    """Инвариант ТЗ: расчётный_показатель == −физический_остаток_в_баке."""
    indicator = calc_indicator(norm, received, balance)
    physical = calc_physical_remaining(balance, received, norm)
    assert indicator == -physical


# ------------------------------------------------------------------ предупреждения
def test_overuse_warning_text_matches_spec() -> None:
    assert OVERUSE_WARNING == "Возможен перерасход или ошибка в данных"


@pytest.mark.parametrize(("value", "expected"), [("0.01", True), ("0", False), ("-0.01", False)])
def test_overuse_warning_only_for_positive_indicator(value, expected) -> None:
    assert bool(overuse_warnings(value)) is expected


def test_month_warnings_follow_calc_indicator() -> None:
    month = MonthBalance(user_id=1, year_month="2026-05", start_balance=10, odometer_start=0)
    assert month_warnings(month, MonthTotals(calc_indicator=5)) == [OVERUSE_WARNING]
    assert month_warnings(month, MonthTotals(calc_indicator=-5)) == []
    assert month_warnings(month, MonthTotals(calc_indicator=0)) == []
    # константа старой модели оставлена для совместимости текстов
    assert NEGATIVE_BALANCE_WARNING


# ---------------------------------------------------------------- черновик смены
def _draft(**overrides) -> TripDraft:
    payload = {
        "year_month": "2026-05",
        "odometer_start": Decimal("12400"),
        "start_balance": Decimal("20"),
        "odometer_end": Decimal("12530"),
        "fuel_per_100km": Decimal("10"),
        "received_fuel": Decimal("5"),
    }
    payload.update(overrides)
    return TripDraft(**payload)


def test_draft_values_returns_month_distance_and_norm() -> None:
    distance, norm = draft_values(_draft())
    assert distance == Decimal("130.00")
    assert norm == Decimal("13.00")


def test_draft_properties_match_functions() -> None:
    draft = _draft()
    assert draft.distance_from_month_start == Decimal("130")
    assert draft.norm_from_month_start == Decimal("13.0")


def test_draft_values_rejects_end_below_month_start() -> None:
    with pytest.raises(CalculationError):
        draft_values(_draft(odometer_end=Decimal("12300")))


# ------------------------------------------------------------- итоги месяца
def test_build_month_totals_without_trips_uses_month_data() -> None:
    month = MonthBalance(user_id=1, year_month="2026-05", start_balance=20, odometer_start=12400)
    totals = build_month_totals([], month)
    assert totals.trips == 0
    assert totals.odometer_start == pytest.approx(12400)
    assert totals.odometer_end == pytest.approx(12400)
    assert totals.distance_from_month_start == pytest.approx(0)
    assert totals.received_month_total == pytest.approx(0)
    # 0 - 0 - 20 = -20, физический остаток = +20
    assert totals.calc_indicator == pytest.approx(-20)
    assert totals.physical_remaining == pytest.approx(20)
    assert totals.calc_indicator == pytest.approx(-totals.physical_remaining)


def _trip(trip_id: int, **overrides) -> Trip:
    payload = {
        "id": trip_id,
        "user_id": 1,
        "created_at": datetime(2026, 5, trip_id, 8, 0),
        "year_month": "2026-05",
        "odometer_end": 12530.0,
        "distance_from_month_start": 130.0,
        "fuel_per_100km": 10.0,
        "norm_consumption_from_month_start": 13.0,
        "received_fuel": 5.0,
        "received_fuel_month_total": 8.0,
        "calc_indicator": -15.0,
        "physical_remaining": 15.0,
    }
    payload.update(overrides)
    return Trip(**payload)


def test_build_month_totals_take_last_trip_cumulative_fields() -> None:
    month = MonthBalance(user_id=1, year_month="2026-05", start_balance=20, odometer_start=12400)
    trips = [_trip(1), _trip(2, odometer_end=12600, distance_from_month_start=200.0,
                   norm_consumption_from_month_start=20.0, received_fuel_month_total=13.0,
                   calc_indicator=-7.0, physical_remaining=7.0)]
    totals = build_month_totals(trips, month)
    assert totals.trips == 2
    assert totals.odometer_end == pytest.approx(12600)
    assert totals.distance_from_month_start == pytest.approx(200)
    assert totals.norm_from_month_start == pytest.approx(20)
    assert totals.received_month_total == pytest.approx(13)
    assert totals.start_balance == pytest.approx(20)
    assert totals.calc_indicator == pytest.approx(-7)
    assert totals.is_overused is False


def test_build_month_totals_marks_overuse() -> None:
    month = MonthBalance(user_id=1, year_month="2026-05", start_balance=5, odometer_start=12400)
    totals = build_month_totals([_trip(1, calc_indicator=3.0, physical_remaining=-3.0)], month)
    assert totals.is_overused is True


def test_build_month_totals_without_month_data_is_zeroed() -> None:
    totals = build_month_totals([])
    assert totals.trips == 0
    assert totals.start_balance == pytest.approx(0)
    assert totals.calc_indicator == pytest.approx(0)


# ------------------------------------- projected итоги на экране подтверждения
def test_project_month_totals_adds_unsaved_draft() -> None:
    totals = project_month_totals([_trip(1)], _draft())
    # пробег 130 км * 10 / 100 = 13; получено 8 + 5 = 13; 13 - 13 - 20 = -20
    assert totals.trips == 2
    assert totals.distance_from_month_start == pytest.approx(130)
    assert totals.norm_from_month_start == pytest.approx(13)
    assert totals.received_month_total == pytest.approx(13)
    assert totals.calc_indicator == pytest.approx(-20)
    assert totals.physical_remaining == pytest.approx(20)


def test_project_month_totals_marks_overuse_for_draft() -> None:
    totals = project_month_totals([], _draft(start_balance=Decimal("0"), received_fuel=Decimal("1")))
    # 13 - 1 - 0 = 12 > 0
    assert totals.calc_indicator == pytest.approx(12)
    assert totals.is_overused is True
    assert totals.physical_remaining == pytest.approx(-12)


# ------------------------------------------------------------------ снимок месяца
def test_month_snapshots_accumulates_by_chronology() -> None:
    rows = [
        {"id": 1, "odometer_end": 12450, "fuel_per_100km": 10, "received_fuel": 5},
        {"id": 2, "odometer_end": 12530, "fuel_per_100km": 10, "received_fuel": 3},
    ]
    snapshots = month_snapshots(rows, 12400, 20)
    assert [snap[0] for snap in snapshots] == [1, 2]
    # смена 1: 50 км -> 5 л, получено 5, 5 - 5 - 20 = -20
    assert snapshots[0][1:4] == (50.0, 5.0, 5.0)
    assert snapshots[0][4] == pytest.approx(-20)
    assert snapshots[0][5] == pytest.approx(20)
    # смена 2: 130 км -> 13 л, получено 8, 13 - 8 - 20 = -15
    assert snapshots[1][1:4] == (130.0, 13.0, 8.0)
    assert snapshots[1][4] == pytest.approx(-15)
    assert snapshots[1][5] == pytest.approx(15)


def test_month_snapshots_invariant_holds_for_every_row() -> None:
    rows = [
        {"id": 1, "odometer_end": 12450, "fuel_per_100km": 14.5, "received_fuel": 5},
        {"id": 2, "odometer_end": 12700, "fuel_per_100km": 9, "received_fuel": 0},
    ]
    for _id, _distance, _norm, _total, indicator, physical in month_snapshots(rows, 12400, 3.33):
        assert indicator == pytest.approx(-physical)


def test_month_snapshots_survives_inconsistent_history() -> None:
    rows = [
        {"id": 1, "end_odometer": 12000, "fuel_per_100km": 0, "received_fuel": None},
    ]
    snapshots = month_snapshots(rows, 12400, 10)
    # показания меньше начала месяца и расход 0 -> пробег/норматив 0, без исключения
    assert snapshots[0][1] == pytest.approx(0)
    assert snapshots[0][2] == pytest.approx(0)
    assert snapshots[0][4] == pytest.approx(-10)


# ------------------------------------------------------------ старые имена (deprecated)
def test_deprecated_helpers_still_work() -> None:
    assert calc_distance(1000, 1100) == Decimal("100.00")
    assert calc_norm_consumption(100, 10) == Decimal("10.00")
    assert calc_remaining_balance(20, 8, 13) == Decimal("15.00")


def test_aggregate_month_falls_back_to_build_month_totals() -> None:
    totals = aggregate_month([_trip(1)], month_start_balance=20)
    assert totals.trips == 1
    assert totals.start_balance == pytest.approx(20)
# -------------------------------------------------- точность: литры — 3 знака, км — 2
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", Decimal("1.000")),
        ("1.2345", Decimal("1.235")),   # ROUND_HALF_UP — вверх на границе
        ("1.2344", Decimal("1.234")),   # и вниз
        ("-1.2345", Decimal("-1.235")),
        (0.004, Decimal("0.004")),
    ],
)
def test_round3d_rounds_half_up_to_three_signs(raw, expected) -> None:
    assert round3d(raw) == expected


def test_round3_returns_float_for_db() -> None:
    assert round3("13.0045") == pytest.approx(13.005)
    assert isinstance(round3("1"), float)


def test_round2_helpers_still_two_signs() -> None:
    """Пробег и расход на 100 км округляются по-старому — до 2 знаков."""
    assert round2d("1.2345") == Decimal("1.23")
    assert round2("1.235") == pytest.approx(1.24)


def test_norm_keeps_three_signs() -> None:
    assert calc_norm_from_month_start(133, 7.5) == Decimal("9.975")
    assert calc_norm_from_month_start(333, 8.33) == Decimal("27.739")


def test_distance_stays_two_signs() -> None:
    distance = calc_distance_from_month_start("12400", "12533.3335")
    assert distance == Decimal("133.33")
    assert distance.as_tuple().exponent == -2


@pytest.mark.parametrize(
    ("norm", "received", "balance"),
    [
        (Decimal("27.739"), Decimal("33.339"), Decimal("12.5")),
        ("9.975", "3.333", "6.642"),
        (100.555, 33.333, 12.222),
    ],
)
def test_invariant_holds_with_three_signs(norm, received, balance) -> None:
    """Инвариант на «некрасивых» литрах: оба показателя округлены до 3 знаков."""
    indicator = calc_indicator(norm, received, balance)
    physical = calc_physical_remaining(balance, received, norm)
    assert indicator == -physical
    assert indicator.as_tuple().exponent == -3
    assert physical.as_tuple().exponent == -3


def test_small_positive_indicator_still_warns() -> None:
    """0,004 л: при 2 знаках это было бы 0,00 и предупреждения не появилось бы."""
    indicator = calc_indicator(Decimal("0.004"), 0, 0)
    assert indicator == Decimal("0.004")
    assert round2d(indicator) == Decimal("0.00")  # как было до перехода на 3 знака
    assert overuse_warnings(indicator) == [OVERUSE_WARNING]


def test_build_month_totals_without_trips_keeps_three_signs() -> None:
    month = MonthBalance(
        user_id=1, year_month="2026-05", start_balance=20.125, odometer_start=12400
    )
    totals = build_month_totals([], month)
    assert totals.calc_indicator == pytest.approx(-20.125)
    assert totals.physical_remaining == pytest.approx(20.125)


def test_month_snapshots_keeps_three_signs_for_litres() -> None:
    rows = [{"id": 1, "odometer_end": 12733, "fuel_per_100km": 8.33, "received_fuel": 25.555}]
    snapshot = month_snapshots(rows, 12400, 2.235)[0]
    assert snapshot[1] == pytest.approx(333.0)      # км — без лишних знаков
    assert snapshot[2] == pytest.approx(27.739)     # норматив, л
    assert snapshot[3] == pytest.approx(25.555)     # получено, л
    assert snapshot[4] == pytest.approx(-0.051)     # 27.739 - 25.555 - 2.235
    assert snapshot[5] == pytest.approx(0.051)
    assert snapshot[4] == pytest.approx(-snapshot[5])




