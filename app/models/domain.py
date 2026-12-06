"""Доменные модели (dataclass-ы), используемые сервисами и репозиториями.

Накопительная модель учёта (миграция 001):
  ``month_data``    — данные месяца: odometer_start + start_balance (вводятся один раз за месяц);
  ``trip``          — смена: только odometer_end, fuel_per_100km, received_fuel +
                     кэшированные накопительные показатели на момент смены.
Старые поля (``distance``/``norm_consumption``/``remaining_fuel_end``/``month_start_balance``)
доступны как deprecated-алиасы, чтобы старый код не падал.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from html import escape
from typing import Any

from app.constants import Role


def _parse_dt(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, str):
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None
    return None


def _row_float(row: Any, name: str, default: float = 0.0) -> float:
    """Чтение колонки с защитой: после миграции поля есть всегда, но DB может быть старой."""
    try:
        raw = row[name]
    except (KeyError, IndexError, TypeError):
        return default
    return default if raw is None else float(raw)


def _row_dt(row: Any, name: str) -> datetime:
    return _parse_dt(row[name]) or datetime.min


@dataclass(slots=True)
class UserAccount:
    """Пользователь бота (водитель или администратор)."""

    id: int
    telegram_id: int
    first_name: str = ""
    username: str | None = None
    role: str = Role.DRIVER
    created_at: datetime | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == Role.ADMIN

    @property
    def display_name(self) -> str:
        if self.username:
            return f"@{self.username}"
        return self.first_name or f"id{self.telegram_id}"

    @property
    def display_name_html(self) -> str:
        return escape(self.display_name)

    @classmethod
    def from_row(cls, row: Any) -> UserAccount:
        return cls(
            id=int(row["id"]),
            telegram_id=int(row["telegram_id"]),
            first_name=row["first_name"] or "",
            username=row["username"],
            role=str(row["role"]),
            created_at=_parse_dt(row["created_at"]),
        )


@dataclass(slots=True)
class MonthBalance:
    """Данные месяца: показания на начало месяца и остаток топлива в баке."""

    user_id: int
    year_month: str
    start_balance: float = 0.0
    odometer_start: float = 0.0
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @classmethod
    def from_row(cls, row: Any) -> MonthBalance:
        return cls(
            user_id=int(row["user_id"]),
            year_month=str(row["year_month"]),
            start_balance=_row_float(row, "start_balance"),
            odometer_start=_row_float(row, "odometer_start"),
            created_at=_parse_dt(row["created_at"]) if "created_at" in row.keys() else None,
            updated_at=_parse_dt(row["updated_at"]) if "updated_at" in row.keys() else None,
        )


# Новое имя модели данных месяца (MonthBalance оставлено как совместимое)
MonthData = MonthBalance


@dataclass(slots=True)
class Trip:
    """Сохранённая смена с накопительными показателями на момент смены."""

    id: int
    user_id: int
    created_at: datetime
    year_month: str
    odometer_end: float
    distance_from_month_start: float
    fuel_per_100km: float
    norm_consumption_from_month_start: float
    received_fuel: float
    received_fuel_month_total: float
    calc_indicator: float
    physical_remaining: float

    # -- DEPRECATED алиасы старой модели «всё за смену» ---------------------
    @property
    def end_odometer(self) -> float:  # deprecated
        return self.odometer_end

    @property
    def distance(self) -> float:  # deprecated: пробег с начала месяца
        return self.distance_from_month_start

    @property
    def norm_consumption(self) -> float:  # deprecated: норматив с начала месяца
        return self.norm_consumption_from_month_start

    @property
    def remaining_fuel_end(self) -> float:  # deprecated: физический остаток
        return self.physical_remaining

    @property
    def is_overused(self) -> bool:
        """Новый критерий тревоги: расчётный показатель > 0."""
        return self.calc_indicator > 0

    @property
    def is_negative_balance(self) -> bool:
        return self.physical_remaining < 0

    @classmethod
    def from_row(cls, row: Any) -> Trip:
        return cls(
            id=int(row["id"]),
            user_id=int(row["user_id"]),
            created_at=_row_dt(row, "created_at"),
            year_month=str(row["year_month"]),
            odometer_end=_row_float(row, "odometer_end", _row_float(row, "end_odometer")),
            distance_from_month_start=_row_float(row, "distance_from_month_start", _row_float(row, "distance")),
            fuel_per_100km=_row_float(row, "fuel_per_100km"),
            norm_consumption_from_month_start=_row_float(
                row, "norm_consumption_from_month_start", _row_float(row, "norm_consumption")
            ),
            received_fuel=_row_float(row, "received_fuel"),
            received_fuel_month_total=_row_float(row, "received_fuel_month_total"),
            calc_indicator=_row_float(row, "calc_indicator"),
            physical_remaining=_row_float(row, "physical_remaining", _row_float(row, "remaining_fuel_end")),
        )


@dataclass(slots=True)
class StoredTripRow:
    """Смена вместе с данными водителя (для выгрузки и админ-экранов)."""

    user_telegram_id: int
    username: str | None
    first_name: str
    trip: Trip

    @property
    def display_name(self) -> str:
        if self.username:
            return f"@{self.username}"
        return self.first_name or f"id{self.user_telegram_id}"


@dataclass(slots=True)
class MonthTotals:
    """Накопительные итоги месяца (по последней смене) + данные месяца."""

    trips: int = 0
    odometer_start: float = 0.0
    odometer_end: float = 0.0
    distance_from_month_start: float = 0.0
    norm_from_month_start: float = 0.0
    received_month_total: float = 0.0
    start_balance: float = 0.0
    calc_indicator: float = 0.0
    physical_remaining: float = 0.0

    @property
    def is_overused(self) -> bool:
        return self.calc_indicator > 0

    # -- DEPRECATED алиасы --------------------------------------------------
    @property
    def distance(self) -> float:
        return self.distance_from_month_start

    @property
    def norm_consumption(self) -> float:
        return self.norm_from_month_start

    @property
    def received_fuel(self) -> float:
        return self.received_month_total

    @property
    def remaining_fuel(self) -> float:
        return self.physical_remaining

    @property
    def is_negative(self) -> bool:
        return self.physical_remaining < 0


@dataclass(slots=True)
class TripDraft:
    """Черновик смены, собранный FSM-диалогом до сохранения.

    ``odometer_start``/``start_balance`` — данные месяца: либо введены водителем
    (``month_data_exists`` False), либо подтянуты из БД.
    """

    year_month: str
    odometer_start: Decimal
    start_balance: Decimal
    odometer_end: Decimal
    fuel_per_100km: Decimal
    received_fuel: Decimal
    month_data_exists: bool = False

    @property
    def distance_from_month_start(self) -> Decimal:
        return self.odometer_end - self.odometer_start

    @property
    def norm_from_month_start(self) -> Decimal:
        return self.distance_from_month_start * self.fuel_per_100km / Decimal(100)

    # -- DEPRECATED алиасы --------------------------------------------------
    @property
    def start_odometer(self) -> Decimal:
        return self.odometer_start

    @property
    def end_odometer(self) -> Decimal:
        return self.odometer_end

    @property
    def month_start_balance(self) -> Decimal:
        return self.start_balance

    @property
    def distance(self) -> Decimal:
        return self.distance_from_month_start

    @property
    def norm_consumption(self) -> Decimal:
        return self.norm_from_month_start


@dataclass(slots=True)
class TripReport:
    """Расчёт, показываемый после сохранения смены."""

    trip: Trip
    month_totals: MonthTotals
    month_data: MonthBalance | None = None
    driver: UserAccount | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def is_overused(self) -> bool:
        return self.trip.calc_indicator > 0 or self.month_totals.calc_indicator > 0

    @property
    def is_negative_balance(self) -> bool:
        return self.trip.physical_remaining < 0 or self.month_totals.physical_remaining < 0


@dataclass(slots=True)
class DriverStatsRow:
    """Строка «Список водителей» для админ-панели."""

    telegram_id: int
    username: str | None
    first_name: str
    trips_count: int

    @property
    def display_name(self) -> str:
        if self.username:
            return f"@{self.username}"
        return self.first_name or f"id{self.telegram_id}"

    @property
    def display_name_html(self) -> str:
        return escape(self.display_name)


@dataclass(slots=True)
class AdminStats:
    """Сводная статистика по всем водителям за месяц."""

    year_month: str
    drivers_total: int
    drivers_active: int
    trips_count: int
    total_distance: float
    total_norm_consumption: float
    total_received_fuel: float
    total_calc_indicator: float = 0.0


@dataclass(slots=True)
class BalanceUpdateResult:
    """Результат корректировки данных месяца администратором."""

    user: UserAccount
    year_month: str
    old_balance: float | None
    new_balance: float
    recalculated_trips: int
    last_trip: Trip | None
    old_odometer_start: float | None = None
    new_odometer_start: float | None = None

    @property
    def new_remaining(self) -> float | None:
        return None if self.last_trip is None else self.last_trip.physical_remaining

    @property
    def new_calc_indicator(self) -> float | None:
        return None if self.last_trip is None else self.last_trip.calc_indicator


# Новое имя результата (BalanceUpdateResult оставлено как совместимое)
MonthDataUpdateResult = BalanceUpdateResult


__all__ = [
    "AdminStats",
    "BalanceUpdateResult",
    "DriverStatsRow",
    "MonthBalance",
    "MonthData",
    "MonthDataUpdateResult",
    "MonthTotals",
    "StoredTripRow",
    "Trip",
    "TripDraft",
    "TripReport",
    "UserAccount",
]

