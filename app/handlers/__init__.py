"""Хэндлеры приложения."""

from app.handlers.admin import create_admin_router
from app.handlers.common import create_common_router
from app.handlers.driver import create_driver_router
from app.handlers.guards import create_guard_router

ROUTERS_ORDER = ("common", "driver", "admin", "guards")

__all__ = [
    "ROUTERS_ORDER",
    "create_admin_router",
    "create_common_router",
    "create_driver_router",
    "create_guard_router",
]
