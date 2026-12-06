"""Тесты репозиториев users / month_balances на временной SQLite."""

from __future__ import annotations

from typing import Any

import pytest

from app.constants import Role
from app.db.repositories.balances import MonthBalancesRepository
from app.db.repositories.users import UsersRepository
from app.exceptions import DatabaseError


# ---------------------------------------------------------------------- users
async def test_get_or_create_creates_driver(db: Any) -> None:
    repo = UsersRepository(db)
    user = await repo.get_or_create(1001, first_name="Иван", username="ivan", role=Role.DRIVER)
    assert user.id > 0
    assert user.role == Role.DRIVER
    assert user.telegram_id == 1001
    assert not user.is_admin
    assert user.display_name == "@ivan"


async def test_get_or_create_is_idempotent_and_updates_profile(db: Any) -> None:
    repo = UsersRepository(db)
    first = await repo.get_or_create(1002, first_name="Пётр", username="petr", role=Role.DRIVER)
    second = await repo.get_or_create(
        1002, first_name="Пётр Васильевич", username=None, role=Role.DRIVER
    )
    assert first.id == second.id
    assert await repo.count_drivers() == 1
    assert second.first_name == "Пётр Васильевич"


async def test_get_or_create_promotes_admin(db: Any) -> None:
    """Роль пересчитывается при каждом входе: ADMIN_TELEGRAM_ID из .env важнее записи в БД."""
    repo = UsersRepository(db)
    await repo.get_or_create(777, first_name="Admin", username="admin", role=Role.DRIVER)
    again = await repo.get_or_create(777, first_name="Admin", username="admin", role=Role.ADMIN)
    assert again.role == Role.ADMIN
    assert again.is_admin


async def test_list_drivers_and_counts(db: Any) -> None:
    repo = UsersRepository(db)
    for index in range(3):
        await repo.get_or_create(
            2000 + index, first_name=f"Водитель {index}", username=f"d{index}", role=Role.DRIVER
        )
    await repo.get_or_create(9, first_name="Админ", username="adm", role=Role.ADMIN)

    drivers = await repo.list_drivers(limit=10)
    assert [driver.telegram_id for driver in drivers] == [2000, 2001, 2002]
    assert await repo.count_drivers() == 3
    assert await repo.count_by_role(Role.ADMIN) == 1


async def test_list_drivers_search(db: Any) -> None:
    repo = UsersRepository(db)
    await repo.get_or_create(1, first_name="Иван", username="ivan", role=Role.DRIVER)
    await repo.get_or_create(2, first_name="Пётр", username="petr", role=Role.DRIVER)
    found = await repo.list_drivers(search="petr")
    assert [user.telegram_id for user in found] == [2]


async def test_get_by_telegram_id_missing(db: Any) -> None:
    assert await UsersRepository(db).get_by_telegram_id(4242) is None


# ----------------------------------------------------------------- balances
async def test_balance_upsert_keeps_unique_per_month(db: Any) -> None:
    users = UsersRepository(db)
    balances = MonthBalancesRepository(db)
    user = await users.get_or_create(3001, first_name="Иван", role=Role.DRIVER)

    assert await balances.get_value(user.id, "2026-05") is None
    await balances.set(user.id, "2026-05", 120.456)
    assert await balances.get_value(user.id, "2026-05") == pytest.approx(120.456)

    # повторная запись месяца не создаёт дубликат (UNIQUE user_id + year_month)
    await balances.set(user.id, "2026-05", 99.5)
    await balances.set(user.id, "2026-04", 10)
    assert await balances.get_value(user.id, "2026-05") == pytest.approx(99.5)
    assert await balances.months_with_balance(user.id) == ["2026-05", "2026-04"]
    rows = await db.fetch_all(
        "SELECT COUNT(*) AS cnt FROM month_data WHERE user_id = ?", (user.id,)
    )
    assert rows[0]["cnt"] == 2


async def test_balance_rounds_to_three_signs(db: Any) -> None:
    users = UsersRepository(db)
    balances = MonthBalancesRepository(db)
    user = await users.get_or_create(3002, first_name="Иван", role=Role.DRIVER)
    await balances.set(user.id, "2026-01", 10.005)
    assert await balances.get_value(user.id, "2026-01") == pytest.approx(10.005)
    await balances.set(user.id, "2026-02", 10.0056)  # ROUND_HALF_UP до 3 знаков
    assert await balances.get_value(user.id, "2026-02") == pytest.approx(10.006)


async def test_unknown_backend_schema_raises() -> None:
    from app.db.schema import build_schema

    with pytest.raises(ValueError):
        build_schema("mysql")


async def test_placeholder_translation_for_postgres() -> None:
    from app.db.schema import translate_placeholders

    assert (
        translate_placeholders("SELECT * FROM users WHERE id = ? AND role = ?")
        == "SELECT * FROM users WHERE id = $1 AND role = $2"
    )


async def test_postgres_schema_uses_bigserial() -> None:
    from app.db.schema import POSTGRES, build_schema

    ddl = "\n".join(build_schema(POSTGRES))
    assert "BIGSERIAL PRIMARY KEY" in ddl
    assert "AUTOINCREMENT" not in ddl
    assert "DOUBLE PRECISION" in ddl


async def test_database_error_is_wrapped(db: Any) -> None:
    with pytest.raises(DatabaseError):
        await db.fetch_all("SELECT * FROM nonexistent_table")
