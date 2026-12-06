"""Middleware приложения."""

from aiogram import Dispatcher, Router

from app.config import Config
from app.middlewares.errors import ErrorNotifyMiddleware
from app.middlewares.role import RoleMiddleware
from app.middlewares.services import ServicesMiddleware
from app.middlewares.throttling import ThrottlingMiddleware
from app.services.container import Services


def setup(dp: Dispatcher | Router, services: Services, config: Config) -> None:
    """Регистрирует middleware на глобальном диспетчере.

    Порядок важен: сначала антифлуд и ошибки (внешний слой), затем сервисы и роль.
    """
    dp.message.outer_middleware(ErrorNotifyMiddleware())
    dp.callback_query.outer_middleware(ErrorNotifyMiddleware())

    dp.message.middleware(ThrottlingMiddleware(limit=config.throttle_limit, period=config.throttle_period))
    dp.callback_query.middleware(ThrottlingMiddleware(limit=config.throttle_limit, period=config.throttle_period))

    dp.message.middleware(ServicesMiddleware(services))
    dp.callback_query.middleware(ServicesMiddleware(services))

    dp.message.middleware(RoleMiddleware(services, config))
    dp.callback_query.middleware(RoleMiddleware(services, config))


__all__ = [
    "ErrorNotifyMiddleware",
    "RoleMiddleware",
    "ServicesMiddleware",
    "ThrottlingMiddleware",
    "setup",
]
