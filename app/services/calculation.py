"""Чистые функции расчёта (накопительная модель за календарный месяц).

Здесь нет обращений к БД и к Telegram — только арифметика на Decimal,
чтобы расчёты было легко тестировать и они не зависели от точности float.
Литровые величины округляются до 3 знаков, пробег и расход на 100 км — до 2
(ROUND_HALF_UP).

Формулы заказчика:
    пробег_с_начала_месяца    = odometer_end - odometer_start
    норматив_с_начала_месяца  = пробег_с_начала_месяца * fuel_per_100km / 100
    получено_за_месяц         = Σ received_fuel
    расчётный_показатель      = норматив_с_начала_месяца - получено_за_месяц - start_balance
    физический_остаток_в_баке = start_balance + получено_за_месяц - норматив_с_начала_месяца
    инвариант:                расчётный_показатель == -физический_остаток

ВАЖНО: fuel_per_100km берётся из ТЕКУЩЕЙ смены и применяется ко всему пробегу
с начала месяца (осознанное решение заказчика, расход не усредняется).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from app.exceptions import CalculationError
from app.models.domain import MonthBalance, MonthTotals, Trip, TripDraft

QUANT = Decimal("0.01")
QUANT3 = Decimal("0.001")
ZERO = Decimal("0")
HUNDRED = Decimal("100")

# Тексты предупреждений (используются и в отчётах, и в логах)
OVERUSE_WARNING = "Возможен перерасход или ошибка в данных"
NEGATIVE_BALANCE_WARNING = "Расчётный остаток отрицательный. Проверьте данные."


def to_decimal(value: Any) -> Decimal:
    """Приводит значение к Decimal без двоичной погрешности float."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):  # pragma: no cover
        raise CalculationError(f"Некорректное числовое значение: {value!r}")
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, str):
        text = value.strip().replace(",", ".")
        try:
            return Decimal(text)
        except InvalidOperation as exc:
            raise CalculationError(f"Не удалось распознать число: {value!r}") from exc
    if value is None:
        raise CalculationError("Отсутствует числовое значение")
    raise CalculationError(f"Неподдерживаемый тип значения: {type(value).__name__}")


def round2d(value: Any) -> Decimal:
    """Округляет до 2 знаков и возвращает Decimal (для промежуточных расчётов)."""
    return to_decimal(value).quantize(QUANT, rounding=ROUND_HALF_UP)


def round2(value: Any) -> float:
    """Округляет до 2 знаков и возвращает float (для хранения в БД)."""
    return float(round2d(value))


def round3d(value: Any) -> Decimal:
    """Округляет до 3 знаков и возвращает Decimal (литры, промежуточные расчёты)."""
    return to_decimal(value).quantize(QUANT3, rounding=ROUND_HALF_UP)


def round3(value: Any) -> float:
    """Округляет до 3 знаков и возвращает float (литры, для хранения в БД)."""
    return float(round3d(value))


# --------------------------------------------------------------------------- новые формулы
def calc_distance_from_month_start(odometer_start: Any, odometer_end: Any) -> Decimal:
    """Пробег с начала месяца = odometer_end − odometer_start, км."""
    start = to_decimal(odometer_start)
    end = to_decimal(odometer_end)
    if start < ZERO:
        raise CalculationError(
            "Показания спидометра на начало месяца не могут быть отрицательными"
        )
    if end < ZERO:
        raise CalculationError(
            "Показания спидометра на конец смены не могут быть отрицательными"
        )
    if end < start:
        raise CalculationError(
            f"Показания на конец смены ({end}) меньше показаний на начало месяца ({start})"
        )
    return round2d(end - start)


def calc_norm_from_month_start(distance_from_month_start: Any, fuel_per_100km: Any) -> Decimal:
    """Норматив с начала месяца = пробег_с_начала_месяца × расход_на_100км ÷ 100, л."""
    distance = to_decimal(distance_from_month_start)
    rate = to_decimal(fuel_per_100km)
    if distance < ZERO:
        raise CalculationError("Пробег с начала месяца не может быть отрицательным")
    if rate <= ZERO:
        raise CalculationError("Расход топлива на 100 км должен быть больше нуля")
    return round3d(distance * rate / HUNDRED)


def calc_received_month_total(previous_total: Any, received_fuel: Any) -> Decimal:
    """Получено за месяц нарастающим итогом = предыдущий итог + полученное за смену."""
    return round3d(to_decimal(previous_total) + to_decimal(received_fuel))


def calc_indicator(
    norm_from_month_start: Any,
    received_month_total: Any,
    start_balance: Any,
) -> Decimal:
    """Расчётный показатель = норматив_с_начала_месяца − получено_за_месяц − start_balance."""
    return round3d(
        to_decimal(norm_from_month_start)
        - to_decimal(received_month_total)
        - to_decimal(start_balance)
    )


def calc_physical_remaining(
    start_balance: Any,
    received_month_total: Any,
    norm_from_month_start: Any,
) -> Decimal:
    """Физический остаток в баке (справочно) = start_balance + получено − норматив."""
    return round3d(
        to_decimal(start_balance)
        + to_decimal(received_month_total)
        - to_decimal(norm_from_month_start)
    )


# ----------------------------------------------------------------------------- черновик
def draft_values(draft: TripDraft) -> tuple[Decimal, Decimal]:
    """(пробег_с_начала_месяца, норматив_с_начала_месяца) черновика с проверками."""
    distance = calc_distance_from_month_start(draft.odometer_start, draft.odometer_end)
    norm = calc_norm_from_month_start(distance, draft.fuel_per_100km)
    return distance, norm


def build_month_totals(
    trips: Iterable[Trip],
    month_data: MonthBalance | None = None,
) -> MonthTotals:
    """Итоги месяца по последней смене (поля смены уже накопительные)."""
    balance = float(to_decimal(month_data.start_balance)) if month_data else 0.0
    odometer_start = float(to_decimal(month_data.odometer_start)) if month_data else 0.0
    ordered = sorted(trips, key=lambda trip: (trip.created_at, trip.id))
    if not ordered:
        return MonthTotals(
            trips=0,
            odometer_start=odometer_start,
            odometer_end=odometer_start,
            distance_from_month_start=0.0,
            norm_from_month_start=0.0,
            received_month_total=0.0,
            start_balance=balance,
            calc_indicator=round3(-balance),
            physical_remaining=round3(balance),
        )
    last = ordered[-1]
    return MonthTotals(
        trips=len(ordered),
        odometer_start=odometer_start,
        odometer_end=last.odometer_end,
        distance_from_month_start=last.distance_from_month_start,
        norm_from_month_start=last.norm_consumption_from_month_start,
        received_month_total=last.received_fuel_month_total,
        start_balance=balance,
        calc_indicator=last.calc_indicator,
        physical_remaining=last.physical_remaining,
    )


def project_month_totals(
    history: Iterable[Trip],
    draft: TripDraft,
    *,
    previous_total: Any = None,
) -> MonthTotals:
    """Итоги месяца «как если бы» черновик уже был сохранён (экран подтверждения).

    ``previous_total`` — Σ received_fuel по сменам месяца из БД
    (``TripsRepository.received_month_total``): тот же источник истины, что и в
    :meth:`TripService.save`. Кэш ``trips.received_fuel_month_total`` — снимок для
    истории и CSV, в расчёт он не входит.

    Deprecated: путь ``previous_total=None`` (итог берётся из кэша последней смены)
    оставлен только для обратной совместимости существующих вызовов и тестов;
    новый код обязан передавать ``previous_total`` из SUM.
    """
    distance, norm = draft_values(draft)
    trips = list(history)
    base_total = (
        to_decimal(previous_total) if previous_total is not None else _month_history_total(trips)
    )
    received_total = calc_received_month_total(base_total, draft.received_fuel)
    balance = to_decimal(draft.start_balance)
    return MonthTotals(
        trips=len(trips) + 1,
        odometer_start=float(round2d(draft.odometer_start)),
        odometer_end=float(round2d(draft.odometer_end)),
        distance_from_month_start=float(distance),
        norm_from_month_start=float(norm),
        received_month_total=float(received_total),
        start_balance=float(balance),
        calc_indicator=float(calc_indicator(norm, received_total, balance)),
        physical_remaining=float(calc_physical_remaining(balance, received_total, norm)),
    )


def _month_history_total(trips: Sequence[Trip]) -> Decimal:
    """ДЕПРЕКЕЙТ: нарастающий итог из кэша последней смены.

    Используется только когда :func:`project_month_totals` вызвали без
    ``previous_total``; настоящий источник истины — SUM(received_fuel) в БД.
    """
    if not trips:
        return ZERO
    return to_decimal(max(trips, key=lambda trip: (trip.created_at, trip.id)).received_fuel_month_total)


# ------------------------------------------------------------------ снимок для БД/миграции
def month_snapshots(
    rows: Sequence[Mapping[str, Any]],
    odometer_start: Any,
    start_balance: Any,
) -> list[tuple[int, float, float, float, float, float]]:
    """Накопительные показатели по хронологически упорядоченным строкам месяца.

    Принимает и dict-строки из БД (миграция), и объекты Trip (пересчёт админом).
    Возвращает [(trip_id, distance_from_month_start, norm_from_month_start,
                 received_fuel_month_total, calc_indicator, physical_remaining), ...].
    Неконсистентные исторические данные (odometer_end < odometer_start, расход <= 0)
    не роняют расчёт: пробег/норматив берутся 0.
    """
    balance = to_decimal(start_balance)
    received_total = ZERO
    result: list[tuple[int, float, float, float, float, float]] = []
    for row in rows:
        received_total += to_decimal(_field(row, "received_fuel") or 0)
        end = _field(row, "odometer_end")
        if end is None:
            end = _field(row, "end_odometer") or 0
        try:
            distance = calc_distance_from_month_start(odometer_start, end)
        except CalculationError:
            distance = ZERO.quantize(QUANT)
        rate = _field(row, "fuel_per_100km") or 0
        try:
            norm = calc_norm_from_month_start(distance, rate)
        except CalculationError:
            norm = ZERO.quantize(QUANT3)
        total = round3d(received_total)
        result.append(
            (
                int(_field(row, "id")),
                float(distance),
                float(norm),
                float(total),
                float(calc_indicator(norm, total, balance)),
                float(calc_physical_remaining(balance, total, norm)),
            )
        )
    return result


def _field(row: Any, name: str) -> Any:
    """Чтение поля из dict или из dataclass-объекта (Trip)."""
    if isinstance(row, Mapping):
        return row.get(name)
    return getattr(row, name, None)


# ------------------------------------------------------------------------- предупреждения
def overuse_warnings(calc_indicator_value: Any) -> list[str]:
    """Предупреждение по расчётному показателю (> 0 — возможен перерасход)."""
    if to_decimal(calc_indicator_value) > ZERO:
        return [OVERUSE_WARNING]
    return []


def month_warnings(month_data: MonthBalance | None, totals: MonthTotals) -> list[str]:
    """Предупреждения по итогам месяца (расчётный показатель > 0)."""
    return overuse_warnings(totals.calc_indicator)


# ---------------------------------------------------------------------------- DEPRECATED
def calc_distance(start_odometer: Any, end_odometer: Any) -> Decimal:
    """ДЕПРЕКЕЙТ (старая модель): пробег за смену.

    Новый код использует :func:`calc_distance_from_month_start`.
    """
    start = to_decimal(start_odometer)
    end = to_decimal(end_odometer)
    if start < ZERO or end < ZERO:
        raise CalculationError("Показания спидометра не могут быть отрицательными")
    if end < start:
        raise CalculationError(
            f"Показания на конец смены ({end}) меньше показаний на начало смены ({start})"
        )
    return round2d(end - start)


def calc_norm_consumption(distance: Any, fuel_per_100km: Any) -> Decimal:
    """ДЕПРЕКЕЙТ (старая модель): норматив за смену → :func:`calc_norm_from_month_start`."""
    return calc_norm_from_month_start(distance, fuel_per_100km)


def calc_remaining_balance(
    month_start_balance: Any,
    total_received_fuel: Any,
    total_norm_consumption: Any,
) -> Decimal:
    """ДЕПРЕКЕЙТ (старая модель): физический остаток → :func:`calc_physical_remaining`."""
    return calc_physical_remaining(
        month_start_balance, total_received_fuel, total_norm_consumption
    )


def aggregate_month(
    trips: Iterable[Trip],
    *,
    month_start_balance: Any = ZERO,
) -> MonthTotals:
    """ДЕПРЕКЕЙТ: в накопительной модели используйте :func:`build_month_totals`."""
    fallback = MonthBalance(
        user_id=0,
        year_month="",
        start_balance=float(to_decimal(month_start_balance)),
    )
    return build_month_totals(trips, fallback)


__all__ = [
    "HUNDRED",
    "NEGATIVE_BALANCE_WARNING",
    "OVERUSE_WARNING",
    "QUANT",
    "QUANT3",
    "ZERO",
    "aggregate_month",
    "build_month_totals",
    "calc_distance",
    "calc_distance_from_month_start",
    "calc_indicator",
    "calc_norm_consumption",
    "calc_norm_from_month_start",
    "calc_physical_remaining",
    "calc_received_month_total",
    "calc_remaining_balance",
    "draft_values",
    "month_snapshots",
    "month_warnings",
    "overuse_warnings",
    "project_month_totals",
    "round2",
    "round2d",
    "round3",
    "round3d",
    "to_decimal",
]
