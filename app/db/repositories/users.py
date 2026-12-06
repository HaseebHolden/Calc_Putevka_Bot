"""Репозиторий пользователей."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from app.constants import Role
from app.db.database import Database
from app.models.domain import UserAccount

logger = logging.getLogger(__name__)

_COLUMNS = "id, telegram_id, username, first_name, role, created_at"


class UsersRepository:
    """CRUD для таблицы ``users``."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    def _now_iso() -> str:
        return datetime.now().astimezone().isoformat(timespec="seconds")

    async def get_by_telegram_id(self, telegram_id: int) -> UserAccount | None:
        row = await self._db.fetch_one(
            f"SELECT {_COLUMNS} FROM users WHERE telegram_id = ?", (int(telegram_id),)
        )
        return UserAccount.from_row(row) if row else None

    async def get(self, user_id: int) -> UserAccount | None:
        row = await self._db.fetch_one(f"SELECT {_COLUMNS} FROM users WHERE id = ?", (int(user_id),))
        return UserAccount.from_row(row) if row else None

    async def get_or_create(
        self,
        telegram_id: int,
        *,
        first_name: str = "",
        username: str | None = None,
        role: str = Role.DRIVER,
    ) -> UserAccount:
        """Регистрирует пользователя при первом сообщении и держит профиль в актуальном состоянии.

        Роль пересчитывается на каждый вход: если telegram_id совпал с
        ADMIN_TELEGRAM_ID (например, админ сменился через .env и бот перезапущен),
        пользователь становится админом. Понижение до driver — только вручную.
        """
        telegram_id = int(telegram_id)
        existing = await self.get_by_telegram_id(telegram_id)
        now = self._now_iso()
        if existing is None:
            await self._db.execute(
                "INSERT INTO users (telegram_id, username, first_name, role, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (telegram_id, username, first_name, str(role), now),
            )
            logger.info("Новый пользователь: telegram_id=%s role=%s", telegram_id, role)
            created = await self.get_by_telegram_id(telegram_id)
            if created is None:  # pragma: no cover - гонка при параллельных апдейтах
                raise RuntimeError(f"Не удалось создать пользователя {telegram_id}")
            return created

        if existing.username != username or (existing.first_name or "") != (first_name or ""):
            await self._db.execute(
                "UPDATE users SET username = ?, first_name = ? WHERE id = ?",
                (username, first_name, existing.id),
            )
            existing.username = username
            existing.first_name = first_name

        if role == Role.ADMIN and existing.role != Role.ADMIN:
            await self._db.execute(
                "UPDATE users SET role = ? WHERE id = ?", (Role.ADMIN, existing.id)
            )
            logger.warning("Пользователь %s повышен до администратора", telegram_id)
            existing.role = Role.ADMIN
        return existing

    async def promote(self, user_id: int, role: str) -> None:
        await self._db.execute("UPDATE users SET role = ? WHERE id = ?", (str(role), int(user_id)))

    async def list_drivers(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        search: str | None = None,
    ) -> list[UserAccount]:
        sql = f"SELECT {_COLUMNS} FROM users WHERE role = ?"
        params: list[Any] = [Role.DRIVER]
        if search:
            sql += " AND (LOWER(COALESCE(username, '')) LIKE ? OR LOWER(COALESCE(first_name, '')) LIKE ?)"
            like = f"%{search.lower()}%"
            params += [like, like]
        sql += " ORDER BY telegram_id ASC LIMIT ? OFFSET ?"
        params += [int(limit), int(offset)]
        rows = await self._db.fetch_all(sql, params)
        return [UserAccount.from_row(row) for row in rows]

    async def list_all(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        search: str | None = None,
    ) -> list[UserAccount]:
        sql = "SELECT id, telegram_id, username, first_name, role, created_at FROM users"
        params: list[Any] = []
        clauses = []
        if search:
            clauses.append(
                "(LOWER(COALESCE(username, '')) LIKE ? OR LOWER(COALESCE(first_name, '')) LIKE ?"
                " OR CAST(telegram_id AS TEXT) LIKE ?)"
            )
            like = f"%{search.lower()}%"
            params += [like, like, like]
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY telegram_id ASC LIMIT ? OFFSET ?"
        params += [int(limit), int(offset)]
        rows = await self._db.fetch_all(sql, params)
        return [UserAccount.from_row(row) for row in rows]

    async def count_drivers(self) -> int:
        """Только водители: администратор не должен попадать в счётчик водителей."""
        row = await self._db.fetch_one(
            "SELECT COUNT(*) AS cnt FROM users WHERE role = ?", (Role.DRIVER,)
        )
        return int(row["cnt"]) if row else 0

    async def count_all(self) -> int:
        row = await self._db.fetch_one("SELECT COUNT(*) AS cnt FROM users")
        return int(row["cnt"]) if row else 0

    async def count_by_role(self, role: str) -> int:
        row = await self._db.fetch_one(
            "SELECT COUNT(*) AS cnt FROM users WHERE role = ?", (str(role),)
        )
        return int(row["cnt"]) if row else 0


__all__ = ["UsersRepository"]
