"""Контейнер сервисов: единая точка сборки репозиториев и сервисов.

Хэндлеры получают его через middleware и не знают ничего про БД.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import Config
from app.db.database import Database
from app.db.repositories.month_data import MonthDataRepository
from app.db.repositories.trips import TripsRepository
from app.db.repositories.users import UsersRepository
from app.services.admin_service import AdminService
from app.services.clock import Clock
from app.services.trip_service import TripService


@dataclass(slots=True)
class Services:
    """Готовый к работе набор репозиториев и сервисов."""

    db: Database
    clock: Clock
    users: UsersRepository
    trips: TripsRepository
    month_data: MonthDataRepository
    trip_service: TripService
    admin_service: AdminService

    @property
    def balances(self) -> MonthDataRepository:
        """ДЕПРЕКЕЙТ: старое имя репозитория данных месяца."""
        return self.month_data

    async def close(self) -> None:
        await self.db.close()


def build_services(db: Database, config: Config) -> Services:
    """Собирает сервисы поверх подключения к БД."""
    clock = Clock(config.timezone)
    users = UsersRepository(db)
    trips = TripsRepository(db)
    month_data = MonthDataRepository(db)
    return Services(
        db=db,
        clock=clock,
        users=users,
        trips=trips,
        month_data=month_data,
        trip_service=TripService(users, trips, month_data, clock),
        admin_service=AdminService(users, trips, month_data, clock),
    )


__all__ = ["Services", "build_services"]
