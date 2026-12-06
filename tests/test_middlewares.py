"""Тесты middleware: внедрение роли и антифлуд."""

from __future__ import annotations

from app.constants import Role
from app.middlewares.role import RoleMiddleware
from app.middlewares.services import ServicesMiddleware
from app.middlewares.throttling import ThrottlingMiddleware


class FakeEvent:
    def __init__(self, telegram_id: int = 100):
        self.from_user = type(
            "User", (), {"id": telegram_id, "first_name": "Иван", "username": "ivan"}
        )
        self.chat = type("Chat", (), {"id": telegram_id})

    async def answer(self, text: str, **kwargs):
        self.answered = text
        return True


async def test_services_middleware_injects_container(services, config) -> None:
    middleware = ServicesMiddleware(services)
    captured: dict = {}

    async def handler(event, data):
        captured.update(data)
        return "done"

    assert await middleware(handler, FakeEvent(), {}) == "done"
    assert captured["services"] is services


async def test_role_middleware_injects_role(services, config) -> None:
    middleware = RoleMiddleware(services, config)

    async def handler(event, data):
        return data

    driver = await middleware(handler, FakeEvent(100), {})
    assert driver["role"] == Role.DRIVER
    assert driver["is_admin"] is False
    stored = await services.users.get_by_telegram_id(100)
    assert stored is not None and stored.role == Role.DRIVER  # пользователь создан

    admin = await middleware(handler, FakeEvent(config.admin_telegram_id), {})
    assert admin["is_admin"] is True and admin["role"] == Role.ADMIN


async def test_role_middleware_passes_events_without_user(services, config) -> None:
    middleware = RoleMiddleware(services, config)

    async def handler(event, data):
        return data

    result = await middleware(handler, object(), {"a": 1})
    assert result == {"a": 1}


async def test_throttling_blocks_burst() -> None:
    middleware = ThrottlingMiddleware(limit=2, period=60)
    calls: list[str] = []

    async def handler(event, data):
        calls.append("hit")
        return "ok"

    events = [FakeEvent(555) for _ in range(5)]
    for event in events:
        await middleware(handler, event, {})

    assert len(calls) == 2
    assert getattr(events[-1], "answered", "").startswith("⏳")


async def test_throttling_can_be_disabled() -> None:
    middleware = ThrottlingMiddleware(limit=0, period=5)
    calls: list[str] = []

    async def handler(event, data):
        calls.append("hit")
        return "ok"

    for _ in range(10):
        await middleware(handler, FakeEvent(555), {})
    assert len(calls) == 10


async def test_throttling_is_per_user() -> None:
    middleware = ThrottlingMiddleware(limit=1, period=60)
    calls: list[int] = []

    async def handler(event, data):
        calls.append(event.from_user.id)
        return "ok"

    await middleware(handler, FakeEvent(1), {})
    await middleware(handler, FakeEvent(2), {})
    await middleware(handler, FakeEvent(1), {})
    assert calls == [1, 2]


__all__: list[str] = []
