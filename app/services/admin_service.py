"""Админ-сервис. Каждый метод сам проверяет роль вызывающего.

Третий уровень защиты (после RoleMiddleware и фильтра IsAdmin): даже если
хэндлер ошибочно вызовет админ-метод от имени водителя — будет AccessDeniedError.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from math import ceil

from app.constants import MAX_DRIVERS_PER_PAGE, Role
from app.db.repositories.month_data import MonthDataRepository
from app.db.repositories.trips import TripsRepository
from app.db.repositories.users import UsersRepository
from app.exceptions import AccessDeniedError, UserNotFoundError, ValidationError
from app.models.domain import (
    AdminStats,
    BalanceUpdateResult,
    DriverStatsRow,
    MonthBalance,
    StoredTripRow,
    UserAccount,
)
from app.services.calculation import (
    calc_distance_from_month_start,
    calc_indicator,
    calc_norm_from_month_start,
    calc_physical_remaining,
    round2,
    round3,
    to_decimal,
)
from app.services.clock import Clock
from app.services.validation import parse_decimal

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DriversPage:
    """Страница списка водителей."""

    year_month: str
    page: int
    pages: int
    total: int
    rows: list[DriverStatsRow]


def require_admin(actor: UserAccount | None) -> None:
    """Бросает AccessDeniedError, если вызывающий не администратор."""
    if actor is None or not actor.is_admin or actor.role != Role.ADMIN:
        logger.warning(
            "Отказ в админ-функции: telegram_id=%s role=%s",
            getattr(actor, "telegram_id", None),
            getattr(actor, "role", None),
        )
        raise AccessDeniedError("Недостаточно прав")


class AdminService:
    """Статистика, выгрузка, список водителей, корректировка данных месяца."""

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

    @property
    def balances(self) -> MonthDataRepository:
        """ДЕПРЕКЕЙТ: старое имя репозитория данных месяца."""
        return self.month_data

    async def stats(self, actor: UserAccount, year_month: str | None = None) -> AdminStats:
        require_admin(actor)
        ym = year_month or self.clock.month_key()
        aggregate = await self.trips.stats(ym)
        return AdminStats(
            year_month=ym,
            drivers_total=await self.users.count_by_role(Role.DRIVER),
            drivers_active=int(aggregate["active_drivers"]),
            trips_count=int(aggregate["trips"]),
            total_distance=round2(aggregate["distance"]),
            total_norm_consumption=round3(aggregate["norm"]),
            total_received_fuel=round3(aggregate["received"]),
            total_calc_indicator=round3(aggregate.get("calc_indicator", 0.0)),
        )

    async def drivers(
        self,
        actor: UserAccount,
        *,
        year_month: str | None = None,
        page: int = 0,
        per_page: int = MAX_DRIVERS_PER_PAGE,
    ) -> DriversPage:
        require_admin(actor)
        ym = year_month or self.clock.month_key()
        per_page = max(int(per_page), 1)
        total = await self.users.count_drivers()
        pages = max(ceil(total / per_page) if total else 1, 1)
        page = min(max(int(page), 0), pages - 1)
        rows = await self.trips.drivers_with_counts(
            ym, limit=per_page, offset=page * per_page, role=Role.DRIVER
        )
        return DriversPage(year_month=ym, page=page, pages=pages, total=total, rows=rows)

    async def export_rows(
        self,
        actor: UserAccount,
        *,
        year_month: str | None = None,
        limit: int = 20000,
    ) -> list[StoredTripRow]:
        require_admin(actor)
        rows = await self.trips.list_all_with_users(year_month=year_month, limit=limit)
        logger.warning(
            "ADMIN ACTION: %s экспортировал смены (%s, %d шт.)",
            actor.telegram_id,
            year_month or "все месяцы",
            len(rows),
        )
        return rows

    async def find_driver(self, actor: UserAccount, telegram_id: int) -> UserAccount:
        require_admin(actor)
        user = await self.users.get_by_telegram_id(telegram_id)
        if user is None:
            raise UserNotFoundError(f"Пользователь {telegram_id} не найден")
        return user

    async def month_options(self, actor: UserAccount, telegram_id: int) -> list[str]:
        """Месяцы, которые стоит предложить: последние 6 + те, где уже есть данные."""
        require_admin(actor)
        user = await self.find_driver(actor, telegram_id)
        months = set(self.clock.recent_months(6))
        months.update(await self.month_data.months_with_data(user.id))
        return sorted(months, reverse=True)

    async def month_data_snapshot(
        self, actor: UserAccount, telegram_id: int, year_month: str
    ) -> MonthBalance | None:
        """Текущие данные месяца (показать администратору перед правкой)."""
        require_admin(actor)
        user = await self.find_driver(actor, telegram_id)
        return await self.month_data.get(user.id, year_month)

    async def current_balance(
        self, actor: UserAccount, telegram_id: int, year_month: str
    ) -> float | None:
        """ДЕПРЕКЕЙТ: только остаток на начало месяца (см. month_data_snapshot)."""
        data = await self.month_data_snapshot(actor, telegram_id, year_month)
        return None if data is None else data.start_balance

    async def set_month_data(
        self,
        actor: UserAccount,
        telegram_id: int,
        year_month: str,
        *,
        odometer_start: str | float | None = None,
        start_balance: str | float | None = None,
    ) -> BalanceUpdateResult:
        """Меняет данные месяца и пересчитывает показатели ПОСЛЕДНЕЙ смены.

        Новая смена не создаётся: обновляются только кэшированные поля
        ``distance_from_month_start``, ``norm_consumption_from_month_start``,
        ``received_fuel_month_total``, ``calc_indicator``, ``physical_remaining``.
        """
        require_admin(actor)
        if odometer_start is None and start_balance is None:
            raise ValidationError("⚠️ Не указано ни одного значения для изменения.")

        user = await self.find_driver(actor, telegram_id)
        current = await self.month_data.get(user.id, year_month)
        old_odometer = None if current is None else current.odometer_start
        old_balance = None if current is None else current.start_balance
        new_odometer = old_odometer if old_odometer is not None else 0.0
        new_balance = old_balance if old_balance is not None else 0.0

        if odometer_start is not None:
            new_odometer = round2(
                self._parse_admin_number(odometer_start, example="12400", field="показания")
            )
        if start_balance is not None:
            new_balance = round3(
                self._parse_admin_number(start_balance, example="150", field="остаток")
            )

        await self.month_data.upsert(user.id, year_month, new_odometer, new_balance)

        last = await self.trips.last_trip(user.id, year_month)
        recalculated = 0
        if last is not None:
            distance = self._safe_distance(new_odometer, last.odometer_end)
            norm = self._safe_norm(distance, last.fuel_per_100km)
            received_total = await self.trips.received_month_total(user.id, year_month)
            await self.trips.update_month_snapshot(
                last.id,
                distance_from_month_start=float(distance),
                norm_consumption_from_month_start=float(norm),
                received_fuel_month_total=received_total,
                calc_indicator=float(calc_indicator(norm, received_total, new_balance)),
                physical_remaining=float(
                    calc_physical_remaining(new_balance, received_total, norm)
                ),
            )
            recalculated = 1

        updated_last = await self.trips.last_trip(user.id, year_month)
        logger.warning(
            "ADMIN ACTION: %s изменил данные месяца пользователя %s (%s): "
            "odometer_start %s -> %.2f км, start_balance %s -> %.2f л, пересчитано смен: %d",
            actor.telegram_id,
            telegram_id,
            year_month,
            old_odometer,
            new_odometer,
            old_balance,
            new_balance,
            recalculated,
        )
        return BalanceUpdateResult(
            user=user,
            year_month=year_month,
            old_balance=old_balance,
            new_balance=new_balance,
            recalculated_trips=recalculated,
            last_trip=updated_last,
            old_odometer_start=old_odometer,
            new_odometer_start=new_odometer,
        )

    async def set_start_balance(
        self,
        actor: UserAccount,
        telegram_id: int,
        year_month: str,
        raw_value: str | float,
    ) -> BalanceUpdateResult:
        """ДЕПРЕКЕЙТ: меняет только остаток на начало месяца (см. set_month_data)."""
        return await self.set_month_data(actor, telegram_id, year_month, start_balance=raw_value)

    # ------------------------------------------------------------------ служебное
    @staticmethod
    def _parse_admin_number(raw: str | float, *, example: str, field: str) -> Decimal:
        parsed = parse_decimal(raw, example=example)
        if not parsed.ok or parsed.value is None:
            raise ValidationError(parsed.error or "Некорректное число")
        if parsed.value < 0:
            raise ValidationError(f"⚠️ {field} на начало месяца не может быть отрицательным.")
        return parsed.value

    @staticmethod
    def _safe_distance(odometer_start: float, odometer_end: float) -> Decimal:
        """Исторические показания могут оказаться меньше новых — тогда пробег 0."""
        try:
            return calc_distance_from_month_start(odometer_start, odometer_end)
        except Exception:  # noqa: BLE001
            logger.warning(
                "Пересчёт: odometer_end=%.2f меньше odometer_start=%.2f — пробег взят 0",
                odometer_end,
                odometer_start,
            )
            return Decimal("0.00")

    @staticmethod
    def _safe_norm(distance: Decimal, rate: float) -> Decimal:
        try:
            return calc_norm_from_month_start(distance, rate)
        except Exception:  # noqa: BLE001 - расход <= 0 в старых данных
            return Decimal("0.00")


__all__ = ["AdminService", "DriversPage", "require_admin"]
