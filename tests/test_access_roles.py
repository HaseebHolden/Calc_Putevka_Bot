"""Тесты разграничения доступа: водитель не получает админ-функции.

Проверяются все уровни защиты:
  1. фильтры IsAdmin/IsDriver (и их инверсия в guard-роутере);
  2. сервисный guard require_admin / методы AdminService;
  3. факт наличия фильтра IsAdmin на каждом админ-хэндлере;
  4. клавиатуры (у водителя нет кнопки «Админ-панель»).
"""

from __future__ import annotations

import pytest

from app.constants import ADMIN_COMMANDS, ADMIN_MENU, BTN_ADMIN_PANEL, DRIVER_MENU, Role
from app.exceptions import AccessDeniedError
from app.filters.roles import IsAdmin, IsDriver, actor_telegram_id, chat_id_of
from app.handlers.admin import create_admin_router
from app.keyboards.reply import main_menu
from app.models.domain import UserAccount
from app.services.admin_service import require_admin


class FakeUser:
    def __init__(self, telegram_id: int, first_name: str = "Иван", username: str | None = "ivan"):
        self.id = telegram_id
        self.first_name = first_name
        self.username = username


class FakeEvent:
    """Минимальная заглушка события aiogram (message/callback_query)."""

    def __init__(self, telegram_id: int, chat_id: int | None = None):
        self.from_user = FakeUser(telegram_id)
        self.chat = type("Chat", (), {"id": chat_id if chat_id is not None else telegram_id})


ADMIN_ID = 777


# --------------------------------------------------------------------- фильтры
async def test_is_admin_denies_driver() -> None:
    assert await IsAdmin(ADMIN_ID)(FakeEvent(100)) is False


async def test_is_admin_allows_admin() -> None:
    assert await IsAdmin(ADMIN_ID)(FakeEvent(ADMIN_ID)) is True


async def test_is_admin_prefers_middleware_data() -> None:
    """Роль, определённая RoleMiddleware, важнее собственных выводов фильтра."""
    assert await IsAdmin(ADMIN_ID)(FakeEvent(ADMIN_ID), is_admin=False) is False
    assert await IsAdmin(ADMIN_ID)(FakeEvent(100), role=Role.ADMIN) is True
    assert await IsAdmin(ADMIN_ID)(FakeEvent(100), role=Role.DRIVER) is False


async def test_inverted_filter_for_guards() -> None:
    denied = ~IsAdmin(ADMIN_ID)
    assert await denied(FakeEvent(100)) is True
    assert await denied(FakeEvent(ADMIN_ID)) is False


async def test_is_driver_filter() -> None:
    assert await IsDriver(ADMIN_ID)(FakeEvent(100)) is True
    assert await IsDriver(ADMIN_ID)(FakeEvent(ADMIN_ID)) is False
    assert await IsDriver(ADMIN_ID)(FakeEvent(100), is_admin=True) is False


def test_event_helpers() -> None:
    event = FakeEvent(100, chat_id=555)
    assert actor_telegram_id(event) == 100
    assert chat_id_of(event) == 555
    assert actor_telegram_id(object()) is None
    assert chat_id_of(object()) is None


def test_account_roles() -> None:
    driver = UserAccount(id=1, telegram_id=100, role=Role.DRIVER)
    admin = UserAccount(id=2, telegram_id=ADMIN_ID, role=Role.ADMIN, username="adm")
    assert not driver.is_admin and driver.role == Role.DRIVER
    assert admin.is_admin and admin.display_name == "@adm"


# ------------------------------------------------------------------ сервисный guard
def test_require_admin_rejects_driver() -> None:
    driver = UserAccount(id=1, telegram_id=100, role=Role.DRIVER)
    with pytest.raises(AccessDeniedError):
        require_admin(driver)
    with pytest.raises(AccessDeniedError):
        require_admin(None)


def test_require_admin_accepts_admin() -> None:
    require_admin(UserAccount(id=2, telegram_id=ADMIN_ID, role=Role.ADMIN))


async def test_admin_service_blocks_every_method_for_driver(services, driver_account) -> None:
    """Водитель не может вызвать ни одну админ-функцию — AccessDeniedError."""
    admin_service = services.admin_service
    telegram_id = driver_account.telegram_id

    with pytest.raises(AccessDeniedError):
        await admin_service.stats(driver_account)
    with pytest.raises(AccessDeniedError):
        await admin_service.drivers(driver_account)
    with pytest.raises(AccessDeniedError):
        await admin_service.export_rows(driver_account)
    with pytest.raises(AccessDeniedError):
        await admin_service.month_options(driver_account, telegram_id)
    with pytest.raises(AccessDeniedError):
        await admin_service.current_balance(driver_account, telegram_id, "2026-05")
    with pytest.raises(AccessDeniedError):
        await admin_service.set_start_balance(driver_account, telegram_id, "2026-05", "10")
    with pytest.raises(AccessDeniedError):
        await admin_service.find_driver(driver_account, telegram_id)

    # ни одна запись не изменилась
    assert await services.balances.get_value(driver_account.id, "2026-05") is None


async def test_admin_service_works_for_admin(services, admin_account, driver_account) -> None:
    stats = await services.admin_service.stats(admin_account)
    assert stats.year_month == services.clock.month_key()
    assert stats.trips_count == 0

    page = await services.admin_service.drivers(admin_account)
    assert [row.telegram_id for row in page.rows] == [driver_account.telegram_id]


# ------------------------------------------- все админ-хэндлеры закрыты фильтром
def test_admin_router_handlers_have_isadmin_filter(config) -> None:
    router = create_admin_router(config)
    checked = 0
    for observer in (router.message, router.callback_query):
        for handler in observer.handlers:
            callbacks = [getattr(item, "callback", None) for item in handler.filters]
            assert any(isinstance(item, IsAdmin) for item in callbacks), (
                f"хэндлер {getattr(handler.callback, '__name__', handler)} без IsAdmin"
            )
            checked += 1
    assert checked >= 10


def test_admin_commands_listed_in_constants() -> None:
    assert set(ADMIN_COMMANDS) >= {"admin", "stats", "export", "drivers", "set_balance"}


# ------------------------------------------------------------------- клавиатуры
def test_driver_menu_has_no_admin_button() -> None:
    labels = [button.text for row in main_menu(is_admin=False).keyboard for button in row]
    assert labels == list(DRIVER_MENU)
    assert BTN_ADMIN_PANEL not in labels


def test_admin_menu_has_admin_button() -> None:
    labels = [button.text for row in main_menu(is_admin=True).keyboard for button in row]
    assert labels == list(ADMIN_MENU)
    assert BTN_ADMIN_PANEL in labels
    assert set(DRIVER_MENU) <= set(labels)

