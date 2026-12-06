"""Тесты валидации ввода: числовые форматы и правила полей."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.validation import (
    ERR_NOT_A_NUMBER,
    normalize,
    parse_decimal,
    parse_month,
    validate_end_odometer,
    validate_fuel_per_100km,
    validate_month_start_balance,
    validate_received_fuel,
    validate_start_balance,
    validate_start_odometer,
)


# ------------------------------------------------------------------ форматы чисел
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("120", Decimal("120")),
        ("120.5", Decimal("120.5")),
        ("120,5", Decimal("120.5")),
        (" 120,50 ", Decimal("120.50")),
        ("120\u00a0500", Decimal("120500")),  # неразрывный пробел как разделитель тысяч
        ("120.500", Decimal("120.5")),
        (".5", Decimal("0.5")),
        (",5", Decimal("0.5")),
        ("0", Decimal("0")),
        ("-3.5", Decimal("-3.5")),
        (40, Decimal("40")),
        (40.0, Decimal("40.0")),
    ],
)
def test_parse_decimal_accepts_dot_and_comma(raw, expected) -> None:
    result = parse_decimal(raw)
    assert result.ok, result.error
    assert result.value == expected


@pytest.mark.parametrize("raw", ["", None, "   ", "abc", "12,5,5", "1.2.3", "12px", "12px", "--5", "1e5", "10%"])
def test_parse_decimal_rejects_garbage(raw) -> None:
    result = parse_decimal(raw)
    assert not result.ok
    assert result.error == ERR_NOT_A_NUMBER.format(example="120.5")


def test_normalize_strips_spaces() -> None:
    assert normalize(" 12 \u00a034\t") == "1234"
    assert normalize(None) == ""


# ------------------------------------------------------------------- правила полей
@pytest.mark.parametrize("raw", ["0", "0,0", "150", "12,75"])
def test_month_start_balance_allows_zero(raw) -> None:
    assert validate_month_start_balance(raw).ok


@pytest.mark.parametrize("raw", ["-1", "-0,5"])
def test_month_start_balance_rejects_negative(raw) -> None:
    result = validate_month_start_balance(raw)
    assert not result.ok
    assert "отрицательным" in (result.error or "")


@pytest.mark.parametrize("raw", ["0", "12450,75", "999999"])
def test_start_odometer_allows_non_negative(raw) -> None:
    assert validate_start_odometer(raw).ok


def test_start_odometer_rejects_negative() -> None:
    assert not validate_start_odometer("-5").ok


def test_end_odometer_less_than_start_is_error() -> None:
    """Главная проверка ТЗ: конец < начало -> ошибка с просьбой ввести заново."""
    result = validate_end_odometer("12450", "12530")
    assert not result.ok
    assert "меньше" in (result.error or "")


def test_end_odometer_equal_to_start_is_ok() -> None:
    result = validate_end_odometer("12530", "12530")
    assert result.ok
    assert result.value == Decimal("12530.00")


def test_end_odometer_greater_than_start_is_ok() -> None:
    result = validate_end_odometer("12 530,5", "12450")
    assert result.ok
    assert result.value == Decimal("12530.50")


def test_end_odometer_error_message_contains_start_value() -> None:
    result = validate_end_odometer("100", "125")
    assert not result.ok
    assert "125" in (result.error or "")


@pytest.mark.parametrize("raw", ["0", "0,00", "-1"])
def test_fuel_per_100_must_be_positive(raw) -> None:
    result = validate_fuel_per_100km(raw)
    assert not result.ok
    assert "больше нуля" in (result.error or "")


def test_fuel_per_100_rejects_non_number() -> None:
    result = validate_fuel_per_100km("abc")
    assert not result.ok
    assert "распознать число" in (result.error or "")


@pytest.mark.parametrize("raw", ["14,5", "0.01", "20"])
def test_fuel_per_100_accepts_positive(raw) -> None:
    assert validate_fuel_per_100km(raw).ok


@pytest.mark.parametrize("raw", ["0", "40", "12,25"])
def test_received_fuel_allows_zero(raw) -> None:
    assert validate_received_fuel(raw).ok


def test_received_fuel_rejects_negative() -> None:
    assert not validate_received_fuel("-0.01").ok


def test_values_rounded_to_two_signs() -> None:
    assert validate_fuel_per_100km("14.567").value == Decimal("14.57")
    assert validate_start_odometer("12450.004").value == Decimal("12450.00")


# ------------------------------------------------------------------------- месяц
@pytest.mark.parametrize(
    ("raw", "expected"),
    [("05.2026", "2026-05"), ("5.2026", "2026-05"), ("05-2026", "2026-05"), ("2026-05", "2026-05")],
)
def test_parse_month(raw, expected) -> None:
    assert parse_month(raw).year_month == expected


@pytest.mark.parametrize("raw", ["13.2026", "0.2026", "2026-13", "abc", "202605", ""])
def test_parse_month_rejects_bad(raw) -> None:
    result = parse_month(raw)
    assert not result.ok
    assert result.year_month is None
    assert result.error is not None


# -------------------------------------------------- точность ввода: литры — 3 знака
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("40.125", Decimal("40.125")),
        ("40,125", Decimal("40.125")),
        ("40.1254", Decimal("40.125")),  # больше 3 знаков — не блокируем, округляем
        ("40.1255", Decimal("40.126")),  # ROUND_HALF_UP
        ("40", Decimal("40.000")),
    ],
)
def test_received_fuel_keeps_three_signs(raw, expected) -> None:
    result = validate_received_fuel(raw)
    assert result.ok, result.error
    assert result.value == expected


def test_start_balance_keeps_three_signs() -> None:
    assert validate_start_balance("120,567").value == Decimal("120.567")
    assert validate_month_start_balance("120.5674").value == Decimal("120.567")
    assert not validate_start_balance("-0,001").ok  # отрицательный остаток по-прежнему нельзя


def test_km_and_rate_stay_two_signs_on_input() -> None:
    assert validate_start_odometer("12450.005").value == Decimal("12450.01")
    assert validate_fuel_per_100km("14.567").value == Decimal("14.57")

