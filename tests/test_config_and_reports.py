"""Тесты конфигурации, часов и текстов отчётов."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.config import load_config
from app.exceptions import ConfigError
from app.models.domain import (
    AdminStats,
    MonthBalance,
    MonthTotals,
    Trip,
    TripDraft,
    TripReport,
)
from app.services import reports
from app.services.clock import Clock, resolve_timezone


# ------------------------------------------------------------------- конфигурация
def test_load_config_from_env() -> None:
    config = load_config(
        {
            "TELEGRAM_BOT_TOKEN": "123:ABCdef",
            "ADMIN_TELEGRAM_ID": "42",
            "DB_BACKEND": "sqlite",
            "TIMEZONE": "Europe/Moscow",
            "THROTTLE_LIMIT": "10",
            "THROTTLE_PERIOD": "3,5",
        }
    )
    assert config.admin_telegram_id == 42
    assert config.db_backend == "sqlite"
    assert config.throttle_limit == 10
    assert config.throttle_period == pytest.approx(3.5)


@pytest.mark.parametrize(
    "env",
    [
        {"TELEGRAM_BOT_TOKEN": "", "ADMIN_TELEGRAM_ID": "1"},
        {"TELEGRAM_BOT_TOKEN": "nocolon", "ADMIN_TELEGRAM_ID": "1"},
        {"TELEGRAM_BOT_TOKEN": "123:ABC", "ADMIN_TELEGRAM_ID": "0"},
        {"TELEGRAM_BOT_TOKEN": "123:ABC", "ADMIN_TELEGRAM_ID": ""},
        {"TELEGRAM_BOT_TOKEN": "123:ABC", "ADMIN_TELEGRAM_ID": "abc"},
        {"TELEGRAM_BOT_TOKEN": "123:ABC", "ADMIN_TELEGRAM_ID": "1", "DB_BACKEND": "mysql"},
    ],
)
def test_load_config_errors(env: dict) -> None:
    with pytest.raises(ConfigError):
        load_config(env)


def test_config_is_read_from_dotenv_not_code(tmp_path, monkeypatch) -> None:
    """Секреты берутся только из окружения/.env."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "TELEGRAM_BOT_TOKEN=999:TOKENfromdotenv\nADMIN_TELEGRAM_ID=12345\n", encoding="utf-8"
    )
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("ADMIN_TELEGRAM_ID", raising=False)
    config = load_config(dotenv_path=env_file)
    assert config.bot_token == "999:TOKENfromdotenv"
    assert config.admin_telegram_id == 12345


# ------------------------------------------------------------------------- часы
def test_clock_month_key_and_titles() -> None:
    clock = Clock("UTC", fixed=datetime(2026, 5, 31, 23, 59, tzinfo=timezone.utc))
    assert clock.month_key() == "2026-05"
    assert clock.shift_month("2026-01", 1) == "2025-12"
    assert clock.shift_month("2026-12", -1) == "2027-01"
    assert clock.recent_months(3) == ["2026-05", "2026-04", "2026-03"]
    assert Clock.month_title("2026-05") == "май 2026"
    assert Clock.month_title("плохо") == "плохо"


def test_resolve_timezone() -> None:
    from zoneinfo import ZoneInfo

    assert resolve_timezone("UTC") is timezone.utc
    assert isinstance(resolve_timezone("Europe/Moscow"), ZoneInfo)
    assert resolve_timezone("Mars/Olympus") is timezone.utc


# ------------------------------------------------------------------------ тексты
def test_number_formatting() -> None:
    assert reports.num(1234.5, unit="км") == "1 234,50 км"
    assert reports.num(0) == "0,00"
    assert reports.num(None) == "—"


def _draft(**overrides) -> TripDraft:
    payload = {
        "year_month": "2026-05",
        "odometer_start": Decimal("12400"),
        "start_balance": Decimal("150"),
        "odometer_end": Decimal("12530"),
        "fuel_per_100km": Decimal("10"),
        "received_fuel": Decimal("5"),
    }
    payload.update(overrides)
    return TripDraft(**payload)


def _totals(**overrides) -> MonthTotals:
    payload = {
        "trips": 2,
        "odometer_start": 12400,
        "odometer_end": 12530,
        "distance_from_month_start": 130,
        "norm_from_month_start": 13,
        "received_month_total": 8,
        "start_balance": 150,
        "calc_indicator": -165,
        "physical_remaining": 165,
    }
    payload.update(overrides)
    return MonthTotals(**payload)


def _trip(**overrides) -> Trip:
    payload = {
        "id": 1,
        "user_id": 1,
        "created_at": datetime(2026, 5, 10, 8, 30),
        "year_month": "2026-05",
        "odometer_end": 12530,
        "distance_from_month_start": 130,
        "fuel_per_100km": 10,
        "norm_consumption_from_month_start": 13,
        "received_fuel": 3,
        "received_fuel_month_total": 8,
        "calc_indicator": -165,
        "physical_remaining": 165,
    }
    payload.update(overrides)
    return Trip(**payload)


def test_summary_text_fields() -> None:
    totals = _totals(trips=1, received_month_total=5, calc_indicator=-162, physical_remaining=162)
    summary = reports.summary_text(_draft(), totals)
    assert "Проверьте данные смены" in summary
    # показатели месяца, а не «за смену»
    assert "пробег с начала месяца" in summary and "130,00 км" in summary
    assert "нормативный расход с начала месяца" in summary and "13,000 л" in summary
    assert "получено за месяц (нарастающим итогом): 5,000 л" in summary
    assert "Расчётный показатель" in summary and "-162,000 л" in summary
    assert "Физический остаток в баке (справочно)" in summary and "162,000 л" in summary


def test_summary_text_warns_on_overuse() -> None:
    totals = _totals(calc_indicator=12, physical_remaining=-12)
    summary = reports.summary_text(_draft(), totals)
    assert "⚠️ Возможен перерасход или ошибка в данных" in summary


# ------------------------------------------------- отчёт по смене (ТЗ, пункт B)
REPORT_LINES = (
    "Показания на конец смены",
    "Пробег с начала месяца",
    "Расход на 100 км (из текущей смены)",
    "Нормативный расход с начала месяца",
    "Получено топлива за смену",
    "Получено топлива за месяц (нарастающим итогом)",
    "Остаток на начало месяца",
    "Расчётный показатель",
    "Физический остаток в баке (справочно)",
)


def test_trip_report_text_shows_all_required_lines() -> None:
    month = MonthBalance(user_id=1, year_month="2026-05", start_balance=150, odometer_start=12400)
    text = reports.trip_report_text(
        TripReport(trip=_trip(), month_totals=_totals(), month_data=month)
    )
    for line in REPORT_LINES:
        assert line in text, line
    assert "Смена сохранена" in text and "Дата и время" in text
    assert "12 530,00 км" in text  # показания на конец смены
    assert "130,00 км" in text and "13,000 л" in text
    assert "-165,000 л" in text and "165,000 л" in text
    assert "Возможен перерасход" not in text


def test_trip_report_text_warns_on_positive_indicator() -> None:
    """Пункт C: расчётный показатель > 0 — отдельная строка предупреждения."""
    month = MonthBalance(user_id=1, year_month="2026-05", start_balance=0, odometer_start=12400)
    text = reports.trip_report_text(
        TripReport(
            trip=_trip(calc_indicator=12, physical_remaining=-12),
            month_totals=_totals(calc_indicator=12, physical_remaining=-12),
            month_data=month,
        )
    )
    assert "⚠️ Возможен перерасход или ошибка в данных" in text
    assert "Расчётный показатель" in text


# ------------------------------------------------------------- /current и алиасы
def test_current_text_shows_cumulative_lines() -> None:
    month = MonthBalance(user_id=1, year_month="2026-05", start_balance=150, odometer_start=12400)
    text = reports.current_text("2026-05", month, _totals(), _trip())
    assert "Текущий расчёт за май 2026" in text
    for line in (
        "Пробег с начала месяца",
        "Нормативный расход с начала месяца",
        "Получено топлива за месяц",
        "Остаток на начало месяца",
        "Расчётный показатель",
        "Физический остаток в баке (справочно)",
    ):
        assert line in text, line
    assert "Расход на 100 км (последняя смена)" in text


def test_current_text_warns_on_overuse() -> None:
    text = reports.current_text(
        "2026-05",
        MonthBalance(user_id=1, year_month="2026-05", start_balance=0, odometer_start=12400),
        _totals(calc_indicator=12, physical_remaining=-12),
        _trip(calc_indicator=12, physical_remaining=-12),
    )
    assert "⚠️ Возможен перерасход или ошибка в данных" in text


def test_current_text_without_trips_explains_month_data() -> None:
    month = MonthBalance(user_id=1, year_month="2026-05", start_balance=150, odometer_start=12400)
    text = reports.current_text("2026-05", month, _totals(trips=0), None)
    assert "Нет смен за текущий месяц" in text
    assert "остаток в баке 150,000 л" in text
    assert "Новая смена" in text


def test_balance_text_is_alias_of_current() -> None:
    month = MonthBalance(user_id=1, year_month="2026-05", start_balance=150, odometer_start=12400)
    assert reports.balance_text("2026-05", month, _totals(), _trip()) == reports.current_text(
        "2026-05", month, _totals(), _trip()
    )


def test_balance_deprecated_notice_mentions_current() -> None:
    notice = reports.balance_deprecated_notice()
    assert "/balance" in notice and "устарела" in notice and "/current" in notice


def test_trips_list_and_denied_texts() -> None:
    month = MonthBalance(user_id=1, year_month="2026-05", start_balance=100, odometer_start=12400)
    assert "нет смен" in reports.trips_list_text([], _totals(), "2026-05", month)
    listed = reports.trips_list_text([_trip()], _totals(), "2026-05", month)
    assert "Последние смены" in listed
    assert "расчётный показатель" in listed
    assert "Остаток на начало месяца: 100,000 л" in listed
    assert "Недостаточно прав" in reports.denied_text("/admin")


def test_help_text_documents_new_formulas_and_commands() -> None:
    text = reports.help_text()
    assert "/current" in text
    assert "/balance" in text and "устаревш" in text
    assert (
        "расчётный показатель = норматив − получено за месяц − остаток на начало месяца" in text
    )
    assert "физический остаток в баке = −расчётный показатель" in text


def test_prompts_say_month_start_not_now() -> None:
    """Пункт F: при первом вводе за месяц бот говорит «на начало месяца»."""
    balance_prompt = reports.prompt_start_balance("2026-05")
    assert "на начало месяца" in balance_prompt
    assert "на сейчас" not in balance_prompt
    assert "на начало месяца" in reports.prompt_odometer_start(12400)
    assert "на конец смены" in reports.prompt_end_odometer(12400)


def test_month_data_update_text_lists_cumulative_fields() -> None:
    from app.models.domain import BalanceUpdateResult, UserAccount

    result = BalanceUpdateResult(
        user=UserAccount(id=1, telegram_id=100, first_name="Иван", role="driver"),
        year_month="2026-05",
        old_balance=100,
        new_balance=150.5,
        recalculated_trips=1,
        last_trip=_trip(calc_indicator=12, physical_remaining=-12),
        old_odometer_start=12400,
        new_odometer_start=12450,
    )
    text = reports.month_data_update_text(result)
    assert "Данные месяца обновлены" in text
    assert "Пересчитано смен: 1" in text
    assert "пробег с начала месяца" in text
    assert "расчётный показатель" in text
    assert "Возможен перерасход" in text


# ------------------------------------------------- точность: литры 3 знака, км 2 знака
def test_num_decimals_param() -> None:
    assert reports.num(15, unit="л", decimals=3) == "15,000 л"
    assert reports.num(1234.5, unit="л", decimals=3) == "1 234,500 л"
    assert reports.num(130, unit="км") == "130,00 км"
    assert reports.num(10, unit="л") == "10,00 л"  # расход на 100 км остаётся 2-значным


def test_trip_report_litres_three_signs_km_two() -> None:
    month = MonthBalance(
        user_id=1, year_month="2026-05", start_balance=150.125, odometer_start=12400
    )
    text = reports.trip_report_text(
        TripReport(
            trip=_trip(
                norm_consumption_from_month_start=27.739,
                received_fuel=8.333,
                received_fuel_month_total=33.339,
                calc_indicator=-18.1,
                physical_remaining=18.1,
            ),
            month_totals=_totals(),
            month_data=month,
        )
    )
    assert "27,739 л" in text and "8,333 л" in text and "33,339 л" in text
    assert "-18,100 л" in text and "18,100 л" in text
    assert "150,125 л" in text          # остаток на начало месяца — литры
    assert "130,00 км" in text          # пробег — по-прежнему 2 знака
    assert "12 530,00 км" in text       # показания спидометра — 2 знака
    assert "10,00 л" in text            # расход на 100 км — 2 знака


def test_current_text_litres_three_signs() -> None:
    month = MonthBalance(
        user_id=1, year_month="2026-05", start_balance=150.125, odometer_start=12400
    )
    totals = _totals(
        norm_from_month_start=27.739,
        received_month_total=33.339,
        calc_indicator=-18.1,
        physical_remaining=18.1,
    )
    text = reports.current_text("2026-05", month, totals, _trip(fuel_per_100km=8.33))
    assert "27,739 л" in text and "33,339 л" in text
    assert "-18,100 л" in text and "18,100 л" in text
    assert "8,33 л" in text             # расход на 100 км — 2 знака
    assert "130,00 км" in text          # пробег — 2 знака


def test_summary_and_list_texts_litres_three_signs() -> None:
    totals = _totals(
        trips=1,
        norm_from_month_start=27.739,
        received_month_total=33.339,
        calc_indicator=-18.1,
        physical_remaining=18.1,
    )
    summary = reports.summary_text(
        _draft(fuel_per_100km=Decimal("7.5"), odometer_end=Decimal("12533")), totals
    )
    assert "9,975 л" in summary         # 133 км × 7,5 / 100 = 9,975
    assert "133,00 км" in summary
    assert "-18,100 л" in summary
    assert "7,50 л" in summary          # расход на 100 км — 2 знака

    listed = reports.trips_list_text(
        [_trip(norm_consumption_from_month_start=27.739, calc_indicator=-18.1)],
        totals,
        "2026-05",
        MonthBalance(
            user_id=1, year_month="2026-05", start_balance=100.125, odometer_start=12400
        ),
    )
    assert "27,739 л" in listed and "-18,100 л" in listed
    assert "Остаток на начало месяца: 100,125 л" in listed


def test_admin_texts_litres_three_signs() -> None:
    stats = AdminStats(
        year_month="2026-05",
        drivers_total=1,
        drivers_active=1,
        trips_count=1,
        total_distance=130.0,
        total_norm_consumption=27.739,
        total_received_fuel=33.339,
        total_calc_indicator=-18.1,
    )
    text = reports.stats_text(stats)
    assert "27,739 л" in text and "33,339 л" in text and "-18,100 л" in text
    assert "130,00 км" in text

    from app.models.domain import BalanceUpdateResult, UserAccount

    update = reports.month_data_update_text(
        BalanceUpdateResult(
            user=UserAccount(id=1, telegram_id=100, first_name="Иван", role="driver"),
            year_month="2026-05",
            old_balance=100.0,
            new_balance=150.125,
            recalculated_trips=1,
            last_trip=_trip(calc_indicator=-18.1, physical_remaining=18.1),
            old_odometer_start=12400,
            new_odometer_start=12450.5,
        )
    )
    assert "150,125 л" in update and "100,000 л" in update
    assert "12 450,50 км" in update


def test_help_text_documents_new_precision() -> None:
    text = reports.help_text()
    assert "до 3 знаков" in text and "до 2" in text
    assert "все значения округляются до 2 знаков" not in text

