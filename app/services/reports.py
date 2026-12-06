"""Тексты отчётов и подсказок (весь UI — на русском, разметка HTML).

Накопительная модель: данные месяца (одометр и остаток в баке) вводятся один раз,
смена вводит только показания на конец, расход на 100 км и полученное топливо.
"""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Any

from app.constants import CMD_CANCEL, CMD_CURRENT, MAX_TRIPS_IN_LIST
from app.models.domain import (
    AdminStats,
    BalanceUpdateResult,
    DriverStatsRow,
    MonthBalance,
    MonthTotals,
    Trip,
    TripDraft,
    TripReport,
    UserAccount,
)
from app.services.calculation import OVERUSE_WARNING, draft_values, round2, round3
from app.services.clock import Clock

MSG_BALANCE_DEPRECATED = (
    "ℹ️ Команда <code>/balance</code> устарела, используйте "
    f"<code>/{CMD_CURRENT}</code>."
)
MONTH_FIELD_LABELS: dict[str, str] = {
    "odometer_start": "🔢 Показания спидометра на начало месяца",
    "start_balance": "⛽ Остаток топлива в баке на начало месяца",
}
TRIP_FIELD_LABELS: dict[str, str] = {
    "odometer_end": "🔢 Показания на конец смены",
    "fuel_per_100km": "⛽ Расход на 100 км",
    "received_fuel": "🛢 Получено топлива за смену",
}


def num(value: Any, *, unit: str = "", decimals: int = 2) -> str:
    """1234.5 -> '1 234,50 км'; для литров передают decimals=3 -> '20,000 л'."""
    if value is None:
        return "—"
    shown = round3(value) if decimals == 3 else round2(value)
    text = f"{shown:,.{decimals}f}".replace(",", " ").replace(".", ",")
    return f"{text} {unit}" if unit else text


def dt(moment: datetime) -> str:
    return moment.strftime("%d.%m.%Y %H:%M")


def month_title(year_month: str) -> str:
    return Clock.month_title(year_month)


def _cancel_hint() -> str:
    return f"<i>Отмена — /{CMD_CANCEL}</i>"


# ---------------------------------------------------------------------------
# Промпты пошагового ввода
# ---------------------------------------------------------------------------
def prompt_odometer_start(last: float | None = None) -> str:
    hint = ""
    if last is not None:
        hint = f"\n<i>Последние введённые показания: {num(last, unit='км')}</i>"
    return (
        "🔢 Показания спидометра на начало месяца, км:"
        f"{hint}\n{_cancel_hint()}"
    )


def prompt_start_balance(year_month: str) -> str:
    return (
        f"⛽ Остаток топлива в баке на начало месяца ({month_title(year_month)}), л:\n"
        f"<i>Например: 120,5. {_cancel_hint()}</i>"
    )


def prompt_end_odometer(odometer_start: Any) -> str:
    return (
        "🔢 Показания спидометра на конец смены, км\n"
        f"<i>Должно быть не меньше {num(odometer_start, unit='км')} (показания начала месяца). "
        f"{_cancel_hint()}</i>"
    )


def prompt_fuel_per_100(last: float | None = None) -> str:
    hint = ""
    if last is not None:
        hint = f"\n<i>В прошлый раз: {num(last, unit='л/100км')}</i>"
    return (
        "⛽ Расход топлива на 100 км, л:"
        f"{hint}\n<i>Больше нуля. Применяется ко всему пробегу месяца. {_cancel_hint()}</i>"
    )


def prompt_received_fuel() -> str:
    return (
        "🛢 Общее количество полученного топлива за смену, л:\n"
        f"<i>Если топливо не получали — введите 0. {_cancel_hint()}</i>"
    )


def prompt_choose_month(telegram_id: int) -> str:
    return (
        f"Выберите месяц для изменения данных водителя "
        f"<code>{telegram_id}</code> (или введите ММ.ГГГГ):"
    )


def prompt_month_field(
    user: UserAccount,
    year_month: str,
    field: str,
    current: float | None,
    *,
    odometer_start: float | None = None,
) -> str:
    """Запрос нового значения одного из данных месяца."""
    label = MONTH_FIELD_LABELS.get(field, field)
    unit = "км" if field == "odometer_start" else "л"
    cur = "не задан" if current is None else num(
        current, unit=unit, decimals=2 if field == "odometer_start" else 3
    )
    lines = [
        f"Водитель: <b>{user.display_name_html}</b> (<code>{user.telegram_id}</code>)",
        f"Месяц: <b>{month_title(year_month)}</b>",
    ]
    if odometer_start is not None:
        lines.append(f"Показания на начало месяца: {num(odometer_start, unit='км')}")
    lines.extend(
        [
            f"Текущее значение: {cur}",
            "",
            f"{label}, л" if field != "odometer_start" else f"{label}, км",
            f"Введите новое значение (отмена — /{CMD_CANCEL}):",
        ]
    )
    return "\n".join(lines)


# Совместимость со старым названием
def prompt_new_balance(
    user: UserAccount, year_month: str, current: float | None
) -> str:
    return prompt_month_field(user, year_month, "start_balance", current)


def prompt_month_balance(year_month: str) -> str:
    """ДЕПРЕКЕЙТ: старое имя :func:`prompt_start_balance`."""
    return prompt_start_balance(year_month)

# ---------------------------------------------------------------------------
# Сводка перед сохранением и отчёты
# ---------------------------------------------------------------------------
def summary_text(draft: TripDraft, projected: MonthTotals) -> str:
    distance, norm = draft_values(draft)
    lines = [
        "📝 <b>Проверьте данные смены</b>",
        f"Месяц: <b>{month_title(draft.year_month)}</b>",
        "",
        "<b>Данные месяца:</b>",
        f"  показания на начало месяца: {num(draft.odometer_start, unit='км')}",
        f"  остаток в баке: {num(draft.start_balance, unit='л', decimals=3)}",
        "",
        "<b>Данные смены:</b>",
        f"  показания на конец смены: {num(draft.odometer_end, unit='км')}",
        f"  пробег с начала месяца: <b>{num(distance, unit='км')}</b>",
        f"  расход на 100 км: {num(draft.fuel_per_100km, unit='л')} (берётся из этой смены)",
        f"  нормативный расход с начала месяца: <b>{num(norm, unit='л', decimals=3)}</b>",
        f"  получено топлива за смену: <b>{num(draft.received_fuel, unit='л', decimals=3)}</b>",
        "  получено за месяц (нарастающим итогом): "
        f"{num(projected.received_month_total, unit='л', decimals=3)}",
        "",
        f"📌 Расчётный показатель: <b>{num(projected.calc_indicator, unit='л', decimals=3)}</b>",
        "🧮 Физический остаток в баке (справочно): "
        f"<b>{num(projected.physical_remaining, unit='л', decimals=3)}</b>",
    ]
    if projected.calc_indicator > 0:
        lines.append(f"⚠️ {OVERUSE_WARNING}")
    lines.extend(["", "Всё верно?"])
    return "\n".join(lines)


def trip_month_start_balance(
    trip: Trip, month_data: MonthBalance | None, totals: MonthTotals | None = None
) -> float:
    """Остаток на начало месяца для отображения (источник — month_data/totals)."""
    if month_data is not None:
        return month_data.start_balance
    if totals is not None and totals.start_balance:
        return totals.start_balance
    return 0.0


def trip_report_text(report: TripReport) -> str:
    """Отчёт по смене — формат из ТЗ (10 строк + предупреждение)."""
    trip = report.trip
    start_balance = trip_month_start_balance(
        trip, report.month_data, report.month_totals
    )
    lines = [
        "✅ <b>Смена сохранена</b>",
        f"🗓 Дата и время: {dt(trip.created_at)}",
        f"🔢 Показания на конец смены: {num(trip.odometer_end, unit='км')}",
        f"🛣 Пробег с начала месяца: <b>{num(trip.distance_from_month_start, unit='км')}</b>",
        f"⛽ Расход на 100 км (из текущей смены): {num(trip.fuel_per_100km, unit='л')}",
        "📐 Нормативный расход с начала месяца: "
        f"<b>{num(trip.norm_consumption_from_month_start, unit='л', decimals=3)}</b>",
        f"🛢 Получено топлива за смену: {num(trip.received_fuel, unit='л', decimals=3)}",
        "🛢 Получено топлива за месяц (нарастающим итогом): "
        f"<b>{num(trip.received_fuel_month_total, unit='л', decimals=3)}</b>",
        f"⛽ Остаток на начало месяца: {num(start_balance, unit='л', decimals=3)}",
        f"📌 <b>Расчётный показатель</b>: <b>{num(trip.calc_indicator, unit='л', decimals=3)}</b>",
        f"🧮 Физический остаток в баке (справочно): "
        f"{num(trip.physical_remaining, unit='л', decimals=3)}",
    ]
    if report.is_overused:
        lines.extend(["", f"⚠️ {OVERUSE_WARNING}"])
    return "\n".join(lines)


def trips_list_text(
    trips: list[Trip],
    totals: MonthTotals,
    year_month: str,
    month_data: MonthBalance | None = None,
) -> str:
    if not trips:
        return (
            "📭 У вас пока нет смен.\n"
            "Нажмите «🚗 Новая смена», чтобы оформить первую."
        )
    lines = [f"📊 <b>Последние смены (показано {min(len(trips), MAX_TRIPS_IN_LIST)})</b>", ""]
    for index, trip in enumerate(trips, start=1):
        note = f"\n   ⚠️ {OVERUSE_WARNING}" if trip.calc_indicator > 0 else ""
        lines.append(
            f"<b>{index}.</b> {dt(trip.created_at)}\n"
            f"   на конец смены {num(trip.odometer_end, unit='км')} · "
            f"пробег с начала месяца {num(trip.distance_from_month_start, unit='км')}\n"
            f"   расход {num(trip.fuel_per_100km, unit='л/100км')} · "
            f"нормативно {num(trip.norm_consumption_from_month_start, unit='л', decimals=3)}\n"
            f"   получено за смену {num(trip.received_fuel, unit='л', decimals=3)} · "
            f"за месяц {num(trip.received_fuel_month_total, unit='л', decimals=3)}\n"
            f"   расчётный показатель {num(trip.calc_indicator, unit='л', decimals=3)}{note}"
        )
    lines.extend(
        [
            "",
            f"<b>Итоги месяца {month_title(year_month)}</b>:",
            f"Смен: {totals.trips} · пробег с начала месяца: "
            f"{num(totals.distance_from_month_start, unit='км')}",
            f"Норматив с начала месяца: {num(totals.norm_from_month_start, unit='л', decimals=3)}",
            f"Получено за месяц: {num(totals.received_month_total, unit='л', decimals=3)}",
            "Остаток на начало месяца: "
            f"{num(month_data.start_balance if month_data else totals.start_balance, unit='л', decimals=3)}",
        ]
    )
    return "\n".join(lines)


def current_text(
    year_month: str,
    month_data: MonthBalance | None,
    totals: MonthTotals,
    last_trip: Trip | None = None,
) -> str:
    """Текст /current — текущий расчёт за месяц по последней смене."""
    if last_trip is None or totals.trips == 0:
        lines = [
            f"📌 <b>Текущий расчёт за {month_title(year_month)}</b>",
            "",
            "Нет смен за текущий месяц.",
        ]
        if month_data is not None:
            lines.append(
                f"Данные месяца заданы: одометр {num(month_data.odometer_start, unit='км')}, "
                f"остаток в баке {num(month_data.start_balance, unit='л', decimals=3)}."
            )
        lines.append("Нажмите «🚗 Новая смена», чтобы оформить первую.")
        return "\n".join(lines)
    lines = [
        f"📌 <b>Текущий расчёт за {month_title(year_month)}</b>",
        f"Последняя смена: {dt(last_trip.created_at)}",
        f"Показания на конец смены: {num(totals.odometer_end, unit='км')}",
        f"Пробег с начала месяца: <b>{num(totals.distance_from_month_start, unit='км')}</b>",
        f"Расход на 100 км (последняя смена): {num(last_trip.fuel_per_100km, unit='л')}",
        "Нормативный расход с начала месяца: "
        f"<b>{num(totals.norm_from_month_start, unit='л', decimals=3)}</b>",
        f"Смен в месяце: {totals.trips}",
        f"Получено топлива за месяц: {num(totals.received_month_total, unit='л', decimals=3)}",
        f"Остаток на начало месяца: {num(totals.start_balance, unit='л', decimals=3)}",
        "—",
        f"📌 Расчётный показатель: <b>{num(totals.calc_indicator, unit='л', decimals=3)}</b>",
        f"🧮 Физический остаток в баке (справочно): "
        f"{num(totals.physical_remaining, unit='л', decimals=3)}",
    ]
    if totals.calc_indicator > 0:
        lines.append(f"⚠️ {OVERUSE_WARNING}")
    return "\n".join(lines)


def balance_text(
    year_month: str,
    month_data: MonthBalance | None,
    totals: MonthTotals,
    last_trip: Trip | None = None,
) -> str:
    """ДЕПРЕКЕЙТ: старый экран остатка → :func:`current_text`."""
    return current_text(year_month, month_data, totals, last_trip)


def balance_deprecated_notice() -> str:
    return MSG_BALANCE_DEPRECATED


def welcome_text(
    account: UserAccount, year_month: str, month_data: MonthBalance | None
) -> str:
    role_note = "Вы — администратор бота." if account.is_admin else "Ваша роль: водитель."
    if month_data is not None:
        data_note = (
            f"Данные месяца ({month_title(year_month)}): одометр "
            f"{num(month_data.odometer_start, unit='км')}, остаток в баке "
            f"{num(month_data.start_balance, unit='л', decimals=3)}"
        )
    else:
        data_note = (
            f"Данные месяца ({month_title(year_month)}) ещё не заданы — бот спросит их "
            "при оформлении первой смены."
        )
    return (
        f"👋 Привет, <b>{account.display_name_html}</b>!\n\n"
        "Я веду путевой лист: считаю пробег с начала месяца, нормативный расход "
        "топлива и расчётный показатель.\n\n"
        f"{role_note}\n{data_note}\n\n"
        "Меню ниже 👇 или команды:\n"
        "/new_trip — новая смена\n"
        "/my_trips — мои смены\n"
        f"/{CMD_CURRENT} — текущий расчёт за месяц\n"
        "/help — справка"
        + ("\n/admin — админ-панель" if account.is_admin else "")
    )


def help_text(is_admin: bool = False) -> str:
    lines = [
        "ℹ️ <b>Как пользоваться ботом</b>",
        "",
        "<b>Водителю:</b>",
        "🚗 <code>/new_trip</code> — оформить смену (бот спросит данные по шагам)",
        "📊 <code>/my_trips</code> — последние смены и итоги месяца",
        f"📌 <code>/{CMD_CURRENT}</code> — текущий расчёт за месяц",
        f"⛽ <code>/balance</code> — устаревший алиас <code>/{CMD_CURRENT}</code>",
        f"🚫 <code>/cancel</code> — отменить текущий ввод",
        "",
        "<b>Как считается (накопительно за месяц):</b>",
        "• пробег с начала месяца = показания на конец смены − показания на начало месяца",
        "• норматив с начала месяца = пробег × расход на 100 км ÷ 100",
        "• получено за месяц = Σ полученного топлива смен",
        "• расчётный показатель = норматив − получено за месяц − остаток на начало месяца",
        "• физический остаток в баке = −расчётный показатель",
        "• расход на 100 км берётся из текущей смены и применяется ко всему пробегу месяца",
        "• литры округляются до 3 знаков, пробег и расход на 100 км — до 2",
    ]
    if is_admin:
        lines.extend(
            [
                "",
                "<b>Администратору дополнительно:</b>",
                "⚙️ <code>/admin</code> — админ-панель: статистика, экспорт CSV, "
                "список водителей, «Изменить данные месяца»",
            ]
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Тексты админ-панели
# ---------------------------------------------------------------------------
def stats_text(stats: AdminStats) -> str:
    return "\n".join(
        [
            f"📈 <b>Статистика за {month_title(stats.year_month)}</b>",
            f"Водителей всего: {stats.drivers_total}",
            f"Водителей со сменами: {stats.drivers_active}",
            f"Смен за месяц: {stats.trips_count}",
            "Суммарный пробег (по последним сменам): "
            f"{num(stats.total_distance, unit='км')}",
            "Суммарный нормативный расход (по последним сменам): "
            f"{num(stats.total_norm_consumption, unit='л', decimals=3)}",
            f"Суммарно получено топлива: {num(stats.total_received_fuel, unit='л', decimals=3)}",
            f"Суммарный расчётный показатель: "
            f"{num(stats.total_calc_indicator, unit='л', decimals=3)}",
        ]
    )


def drivers_text(
    rows: list[DriverStatsRow],
    year_month: str,
    *,
    page: int,
    pages: int,
    total: int,
) -> str:
    if not rows:
        return "👥 Водителей пока нет — пусть кто-нибудь нажмёт /start."
    lines = [
        f"👥 <b>Водители · {month_title(year_month)}</b>",
        f"<i>лист {page + 1} из {max(pages, 1)}, всего записей: {total}</i>",
        "",
    ]
    for row in rows:
        lines.append(
            f"• <b>{row.display_name_html}</b>\n"
            f"  telegram_id: <code>{row.telegram_id}</code> · "
            f"смен за месяц: {row.trips_count}"
        )
    return "\n".join(lines)


def month_data_update_text(result: BalanceUpdateResult) -> str:
    """Итог правки данных месяца + новые показатели последней смены."""
    old_balance = "не был задан" if result.old_balance is None else num(
        result.old_balance, unit="л", decimals=3
    )
    old_odometer = (
        "не был задан" if result.old_odometer_start is None
        else num(result.old_odometer_start, unit="км")
    )
    lines = [
        "✅ <b>Данные месяца обновлены</b>",
        f"Водитель: <b>{result.user.display_name_html}</b> (<code>{result.user.telegram_id}</code>)",
        f"Месяц: {month_title(result.year_month)}",
        f"Показания на начало месяца: {old_odometer} → <b>{num(result.new_odometer_start, unit='км')}</b>",
        f"Остаток в баке: {old_balance} → "
        f"<b>{num(result.new_balance, unit='л', decimals=3)}</b>",
        f"Пересчитано смен: {result.recalculated_trips}",
    ]
    if result.last_trip is None:
        lines.append("Смен в этом месяце нет — пересчитывать нечего.")
    else:
        trip = result.last_trip
        note = f"\n⚠️ {OVERUSE_WARNING}" if trip.calc_indicator > 0 else ""
        lines.extend(
            [
                "",
                f"<b>Показатели последней смены</b> ({dt(trip.created_at)}):",
                f"  пробег с начала месяца: {num(trip.distance_from_month_start, unit='км')}",
                f"  нормативный расход с начала месяца: "
                f"{num(trip.norm_consumption_from_month_start, unit='л', decimals=3)}",
                f"  получено за месяц: {num(trip.received_fuel_month_total, unit='л', decimals=3)}",
                f"  расчётный показатель: "
                f"<b>{num(trip.calc_indicator, unit='л', decimals=3)}</b>",
                f"  физический остаток в баке: "
                f"{num(trip.physical_remaining, unit='л', decimals=3)}{note}",
            ]
        )
    return "\n".join(lines)


# Совместимость со старым названием
def balance_update_text(result: BalanceUpdateResult) -> str:
    return month_data_update_text(result)


def denied_text(command: str) -> str:
    return f"⛔ Недостаточно прав: <code>{escape(command)}</code> доступно только администратору."


__all__ = [
    "MONTH_FIELD_LABELS",
    "MSG_BALANCE_DEPRECATED",
    "TRIP_FIELD_LABELS",
    "balance_deprecated_notice",
    "balance_text",
    "balance_update_text",
    "current_text",
    "denied_text",
    "drivers_text",
    "dt",
    "help_text",
    "month_data_update_text",
    "month_title",
    "num",
    "prompt_choose_month",
    "prompt_end_odometer",
    "prompt_fuel_per_100",
    "prompt_month_balance",
    "prompt_month_field",
    "prompt_new_balance",
    "prompt_odometer_start",
    "prompt_received_fuel",
    "prompt_start_balance",
    "stats_text",
    "summary_text",
    "trip_month_start_balance",
    "trip_report_text",
    "trips_list_text",
    "welcome_text",
]

