"""DDL-схема БД и утилиты совместимости SQLite/PostgreSQL.

Различия диалектов изолированы здесь:
  • автоинкремент: INTEGER PRIMARY KEY AUTOINCREMENT vs BIGSERIAL PRIMARY KEY;
  • числа с плавающей точкой: REAL vs DOUBLE PRECISION;
  • плейсхолдеры: репозитории всегда пишут '?', для asyncpg они переводятся в '$1..$n'.

Актуальная схема (после миграции 001):
  users, month_data (одометр и остаток на начало месяца), trips (накопительные поля смены).
LEGACY_* используются миграцией при откате (``python -m migrations.rollback 000``).
"""

from __future__ import annotations

import re

SQLITE = "sqlite"
POSTGRES = "postgres"

PK_TYPE: dict[str, str] = {
    SQLITE: "INTEGER PRIMARY KEY AUTOINCREMENT",
    POSTGRES: "BIGSERIAL PRIMARY KEY",
}
FLOAT_TYPE: dict[str, str] = {
    SQLITE: "REAL",
    POSTGRES: "DOUBLE PRECISION",
}

# --------------------------------------------------------------------------- актуальная схема
USERS_DDL = """
CREATE TABLE IF NOT EXISTS users (
    id {pk},
    telegram_id BIGINT NOT NULL UNIQUE,
    username TEXT,
    first_name TEXT,
    role TEXT NOT NULL DEFAULT 'driver',
    created_at TEXT NOT NULL
)
"""

MONTH_DATA_DDL = """
CREATE TABLE IF NOT EXISTS month_data (
    id {pk},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    year_month TEXT NOT NULL,
    odometer_start {float} NOT NULL DEFAULT 0,
    start_balance {float} NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (user_id, year_month)
)
"""

TRIPS_DDL = """
CREATE TABLE IF NOT EXISTS trips (
    id {pk},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    year_month TEXT NOT NULL,
    odometer_end {float} NOT NULL,
    distance_from_month_start {float} NOT NULL,
    fuel_per_100km {float} NOT NULL,
    norm_consumption_from_month_start {float} NOT NULL,
    received_fuel {float} NOT NULL,
    received_fuel_month_total {float} NOT NULL,
    calc_indicator {float} NOT NULL,
    physical_remaining {float} NOT NULL
)
"""

TRIPS_COLUMNS: tuple[str, ...] = (
    "id",
    "user_id",
    "created_at",
    "year_month",
    "odometer_end",
    "distance_from_month_start",
    "fuel_per_100km",
    "norm_consumption_from_month_start",
    "received_fuel",
    "received_fuel_month_total",
    "calc_indicator",
    "physical_remaining",
)

INDEXES_DDL: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_users_role ON users (role)",
    "CREATE INDEX IF NOT EXISTS idx_md_user_id ON month_data (user_id)",
    "CREATE INDEX IF NOT EXISTS idx_md_year_month ON month_data (year_month)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_md_user_month ON month_data (user_id, year_month)",
    "CREATE INDEX IF NOT EXISTS idx_trips_user_id ON trips (user_id)",
    "CREATE INDEX IF NOT EXISTS idx_trips_year_month ON trips (year_month)",
    "CREATE INDEX IF NOT EXISTS idx_trips_user_month ON trips (user_id, year_month)",
    "CREATE INDEX IF NOT EXISTS idx_trips_created_at ON trips (created_at)",
)

# --------------------------------------------------------------------------- legacy (откат)
LEGACY_MONTH_BALANCES_DDL = """
CREATE TABLE IF NOT EXISTS month_balances (
    id {pk},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    year_month TEXT NOT NULL,
    start_balance {float} NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (user_id, year_month)
)
"""

LEGACY_TRIPS_DDL = """
CREATE TABLE IF NOT EXISTS trips_legacy (
    id {pk},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    year_month TEXT NOT NULL,
    start_odometer {float} NOT NULL,
    end_odometer {float} NOT NULL,
    distance {float} NOT NULL,
    fuel_per_100km {float} NOT NULL,
    norm_consumption {float} NOT NULL,
    received_fuel {float} NOT NULL,
    month_start_balance {float} NOT NULL,
    remaining_fuel_end {float} NOT NULL
)
"""

LEGACY_INDEXES_DDL: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_mb_user_id ON month_balances (user_id)",
    "CREATE INDEX IF NOT EXISTS idx_mb_year_month ON month_balances (year_month)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_mb_user_month ON month_balances (user_id, year_month)",
)

_PLACEHOLDER_RE = re.compile(r"\?")


def _format(ddl: str, backend: str) -> str:
    return ddl.format(pk=PK_TYPE[backend], float=FLOAT_TYPE[backend]).strip()


def build_schema(backend: str) -> list[str]:
    """DDL актуальной схемы: таблицы (users, month_data, trips) + индексы."""
    if backend not in PK_TYPE:
        raise ValueError(f"Неизвестный бэкенд БД: {backend!r}")
    return [
        _format(USERS_DDL, backend),
        _format(MONTH_DATA_DDL, backend),
        _format(TRIPS_DDL, backend),
        *(ddl.strip() for ddl in INDEXES_DDL),
    ]


def legacy_schema(backend: str) -> list[str]:
    """DDL старой схемы (нужен только для отката миграции 001)."""
    if backend not in PK_TYPE:
        raise ValueError(f"Неизвестный бэкенд БД: {backend!r}")
    return [
        _format(LEGACY_MONTH_BALANCES_DDL, backend),
        _format(LEGACY_TRIPS_DDL, backend),
        *(ddl.strip() for ddl in LEGACY_INDEXES_DDL),
    ]


def translate_placeholders(sql: str) -> str:
    """Преобразует '? -> $1, $2, ...' для asyncpg (SQLite оставляет '?' как есть)."""
    counter = 0

    def _repl(match: re.Match[str]) -> str:
        nonlocal counter
        counter += 1
        return f"${counter}"

    return _PLACEHOLDER_RE.sub(_repl, sql)


__all__ = [
    "FLOAT_TYPE",
    "INDEXES_DDL",
    "LEGACY_INDEXES_DDL",
    "LEGACY_MONTH_BALANCES_DDL",
    "LEGACY_TRIPS_DDL",
    "MONTH_DATA_DDL",
    "PK_TYPE",
    "POSTGRES",
    "SQLITE",
    "TRIPS_COLUMNS",
    "TRIPS_DDL",
    "USERS_DDL",
    "build_schema",
    "legacy_schema",
    "translate_placeholders",
]
