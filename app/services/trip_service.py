"""Сервис смены: накопительный расчёт за календарный месяц.

Данные месяца (``odometer_start``, ``start_balance``) вводятся один раз за месяц и
хранятся в ``month_data``; смена вводит только ``odometer_end``, ``fuel_per_100km``,
``received_fuel``. Показатели месяца кэшируются в строке смены.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from app.db.repositories.month_data import MonthDataRepository
from app.db.repositories.trips import TripsRepository
from app.db.repositories.users import UsersRepository
from app.exceptions import ValidationError
from app.models.domain import (
    MonthBalance,
    MonthTotals,
    Trip,
    TripDraft,
    TripReport,
    UserAccount,
)
from app.services.calculation import (
    OVERUSE_WARNING,
    build_month_totals,
    calc_indicator,
    calc_physical_remaining,
    calc_received_month_total,
    draft_values,
    month_warnings,
    project_month_totals,
    round2,
    round3,
    to_decimal,
)
from app.services.clock import Clock

logger = logging.getLogger(__name__)

DRAFT_FIELDS: tuple[str, ...] = (
    "year_month",
    "odometer_start",
    "start_balance",
    "odometer_end",
    "fuel_per_100km",
    "received_fuel",
)


@dataclass(frozen=True, slots=True)
class TripFlow:
    """Состояние «до ввода»: какие шаги нужно пройти водителю."""

    year_month: str
    month_data: MonthBalance | None
    last_odometer_end: float | None
    last_rate: float | None

    @property
    def needs_month_data(self) -> bool:
        return self.month_data is None

    # совместимость со старым кодом
    @property
    def needs_month_balance(self) -> bool:
        return self.needs_month_data

    @property
    def start_balance(self) -> Decimal | None:
        return None if self.month_data is None else to_decimal(self.month_data.start_balance)

    @property
    def odometer_start(self) -> Decimal | None:
        return None if self.month_data is None else to_decimal(self.month_data.odometer_start)

    @property
    def last_odometer(self) -> float | None:
        return self.last_odometer_end


class TripService:
    """Логика водителя: черновик смены, сохранение, просмотры."""

    def __init__(
        self,
        users: UsersRepository,
        trips: TripsRepository,
        month_data: MonthDataRepository,
        clock: Clock,
    ) -> None:
        self.users = users
        self.trips = trips
        self.month_data = month_data
        self.clock = clock

    # ------------------------------------------------------------- подготовка
    async def begin(self, account: UserAccount, *, year_month: str | None = None) -> TripFlow:
        ym = year_month or self.clock.month_key()
        return TripFlow(
            year_month=ym,
            month_data=await self.month_data.get(account.id, ym),
            last_odometer_end=await self.trips.latest_odometer(account.id),
            last_rate=await self.trips.latest_rate(account.id),
        )

    @staticmethod
    def build_draft(data: dict[str, Any], *, year_month: str) -> TripDraft:
        """Собирает TripDraft из FSM-данных (значения хранятся строками)."""
        required = [name for name in DRAFT_FIELDS if name not in data and name != "year_month"]
        if required:
            raise ValidationError(f"Не хватает данных смены: {', '.join(required)}")
        return TripDraft(
            year_month=str(data.get("year_month") or year_month),
            odometer_start=to_decimal(data["odometer_start"]),
            start_balance=to_decimal(data["start_balance"]),
            odometer_end=to_decimal(data["odometer_end"]),
            fuel_per_100km=to_decimal(data["fuel_per_100km"]),
            received_fuel=to_decimal(data["received_fuel"]),
            month_data_exists=bool(data.get("month_data_exists")),
        )

    async def preview(self, account: UserAccount, draft: TripDraft) -> MonthTotals:
        """Итоги месяца с учётом несохранённой смены — экран подтверждения.

        Нарастающий итог берётся из того же SUM(received_fuel), что и в
        :meth:`save`, — кэш смены в расчёте не участвует.
        """
        effective = await self._with_actual_month_data(account, draft)
        history = await self.trips.month_trips(account.id, effective.year_month)
        previous_total = await self.trips.received_month_total(account.id, effective.year_month)
        return project_month_totals(history, effective, previous_total=previous_total)

    async def _with_actual_month_data(
        self, account: UserAccount, draft: TripDraft
    ) -> TripDraft:
        """Подставляет актуальные данные месяца из БД, если они уже записаны."""
        stored = await self.month_data.get(account.id, draft.year_month)
        if stored is None:
            return draft
        return replace(
            draft,
            odometer_start=to_decimal(stored.odometer_start),
            start_balance=to_decimal(stored.start_balance),
            month_data_exists=True,
        )

    # ------------------------------------------------------------- сохранение
    async def save(self, account: UserAccount, draft: TripDraft) -> TripReport:
        """Сохраняет смену; расчётный показатель > 0 не блокирует запись.

        Публичная сигнатура не изменилась. Чтение SUM месяца, расчёт и INSERT
        выполняются атомарно внутри :meth:`TripsRepository.month_write`
        (блокировка по ключу ``(user_id, year_month)`` + транзакция БД), поэтому
        две параллельные смены одного месяца не теряют нарастающий итог.

        На SQLite секция ``BEGIN IMMEDIATE … COMMIT`` сериализуется процессным
        write-lock'ом: разные водители ждут друг друга на время самой записи
        (доли миллисекунды), но не на всё время ``save()``. На PostgreSQL
        процессный lock не используется — конфликтуят только одинаковые
        ``(user_id, year_month)`` (``SELECT … FOR UPDATE`` строки ``month_data``).

        Ошибка расчёта откатывает и строку данных месяца: раньше ``month_data``
        успевала закоммититься до падения ``draft_values``.
        """
        year_month = draft.year_month
        async with self.trips.month_write(account.id, year_month) as tx:
            stored, created = await self.month_data.lock_for_write(
                account.id, year_month, tx=tx
            )
            if created:
                odometer_start = round2(draft.odometer_start)
                start_balance = round3(draft.start_balance)
                await self.month_data.upsert(
                    account.id, year_month, odometer_start, start_balance, tx=tx
                )
                logger.info(
                    "Записаны данные месяца: user_id=%s %s odometer_start=%.2f км start_balance=%.2f л",
                    account.id,
                    year_month,
                    odometer_start,
                    start_balance,
                )
            else:
                # данные месяца в БД важнее черновика: их мог поправить администратор
                odometer_start = stored.odometer_start
                start_balance = stored.start_balance

            effective = replace(
                draft,
                odometer_start=to_decimal(odometer_start),
                start_balance=to_decimal(start_balance),
                month_data_exists=True,
            )
            distance, norm = draft_values(effective)

            history = await self.trips.month_trips(account.id, year_month, tx=tx)
            previous_total = await self.trips.received_month_total(
                account.id, year_month, tx=tx
            )
            received_total = calc_received_month_total(previous_total, effective.received_fuel)
            balance = to_decimal(start_balance)
            calc_ind = calc_indicator(norm, received_total, balance)
            physical = calc_physical_remaining(balance, received_total, norm)

            trip = await self.trips.add(
                user_id=account.id,
                year_month=year_month,
                created_at=self.clock.now(),
                odometer_end=round2(effective.odometer_end),
                distance_from_month_start=float(distance),
                fuel_per_100km=round2(effective.fuel_per_100km),
                norm_consumption_from_month_start=float(norm),
                received_fuel=round3(effective.received_fuel),
                received_fuel_month_total=float(received_total),
                calc_indicator=float(calc_ind),
                physical_remaining=float(physical),
                tx=tx,
            )

        month_row = MonthBalance(
            user_id=account.id,
            year_month=year_month,
            start_balance=start_balance,
            odometer_start=odometer_start,
        )
        totals = build_month_totals([*history, trip], month_row)

        warnings = month_warnings(month_row, totals)
        if trip.calc_indicator > 0:
            logger.warning(
                "%s: user_id=%s trip_id=%s %s расчётный_показатель=%.2f л "
                "(норматив=%.2f, получено=%.2f, остаток=%.2f)",
                OVERUSE_WARNING,
                account.id,
                trip.id,
                year_month,
                trip.calc_indicator,
                trip.norm_consumption_from_month_start,
                trip.received_fuel_month_total,
                start_balance,
            )
        logger.info(
            "Смена сохранена: user_id=%s trip_id=%s пробег_с_начала_месяца=%.2f км "
            "норматив=%.2f л получено_за_месяц=%.2f л расчётный_показатель=%.2f л",
            account.id,
            trip.id,
            trip.distance_from_month_start,
            trip.norm_consumption_from_month_start,
            trip.received_fuel_month_total,
            trip.calc_indicator,
        )
        return TripReport(
            trip=trip,
            month_totals=totals,
            month_data=month_row,
            driver=account,
            warnings=warnings,
        )

    # ------------------------------------------------------------- просмотр
    async def list_my(
        self,
        account: UserAccount,
        *,
        year_month: str | None = None,
        limit: int = 10,
    ) -> list[Trip]:
        return await self.trips.list_user(account.id, year_month=year_month, limit=limit)

    async def month_info(
        self, account: UserAccount, year_month: str | None = None
    ) -> tuple[MonthBalance | None, MonthTotals]:
        """Совместимость: (данные месяца, итоги месяца)."""
        month_row, totals, _ = await self.month_state(account, year_month)
        return month_row, totals

    async def month_state(
        self, account: UserAccount, year_month: str | None = None
    ) -> tuple[MonthBalance | None, MonthTotals, Trip | None]:
        """Текущее состояние месяца: данные месяца, итоги, последняя смена."""
        ym = year_month or self.clock.month_key()
        month_row = await self.month_data.get(account.id, ym)
        totals = await self.trips.month_totals(account.id, ym, month_row)
        last_trip = await self.trips.last_trip(account.id, ym)
        return month_row, totals, last_trip


__all__ = ["DRAFT_FIELDS", "TripFlow", "TripService"]
