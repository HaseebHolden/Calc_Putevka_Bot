"""Inline-клавиатуры: подтверждение смены, админ-панель, выбор водителя и месяца."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.constants import (
    BTN_ABORT,
    BTN_ADMIN_DRIVERS,
    BTN_ADMIN_EDIT_BALANCE,
    BTN_ADMIN_EXPORT,
    BTN_ADMIN_STATS,
    BTN_BACK_TO_MENU,
    BTN_CONFIRM,
    BTN_DONE,
    BTN_EDIT,
    CB_ADMIN_BALANCE,
    CB_ADMIN_BAL_ABORT,
    CB_ADMIN_DRIVERS,
    CB_ADMIN_EXPORT,
    CB_ADMIN_PICK_MONTH,
    CB_ADMIN_PICK_FIELD,
    CB_ADMIN_STATS,
    CB_BACK_TO_MENU,
    CB_TRIP_ABORT,
    CB_TRIP_CONFIRM,
    CB_TRIP_EDIT,
    CB_TRIP_FIELD,
)
from app.services.clock import Clock

# Поля, которые можно править на экране подтверждения (накопительная модель).
EDITABLE_FIELDS: tuple[tuple[str, str], ...] = (
    ("odometer_start", "🔢 Показания на начало месяца"),
    ("start_balance", "⛽ Остаток в баке на начало месяца"),
    ("odometer_end", "🔢 Показания на конец смены"),
    ("fuel_per_100km", "⛽ Расход на 100 км"),
    ("received_fuel", "🛢 Получено топлива за смену"),
)
# Поля данных месяца (правятся и в wizard'е водителя, и в админ-панели)
MONTH_DATA_FIELD_NAMES: tuple[str, ...] = ("odometer_start", "start_balance")


def _kb(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_menu() -> InlineKeyboardMarkup:
    """Подтвердить / Изменить / Отмена."""
    return _kb([
        [InlineKeyboardButton(text=BTN_CONFIRM, callback_data=CB_TRIP_CONFIRM)],
        [InlineKeyboardButton(text=BTN_EDIT, callback_data=CB_TRIP_EDIT)],
        [InlineKeyboardButton(text=BTN_ABORT, callback_data=CB_TRIP_ABORT)],
    ])


def edit_field_menu(*, include_month: bool = True, include_balance: bool | None = None) -> InlineKeyboardMarkup:
    """Выбор поля для изменения после нажатия «Изменить».

    Данные месяца (``odometer_start``/``start_balance``) показываются, только если
    запись ``month_data`` ещё не сохранена: после сохранения их правит админ-панель.

    ``include_balance`` — ДЕПРЕКЕЙТ-алиас параметра ``include_month``.
    """
    show_month = include_month if include_balance is None else include_balance
    rows = [
        [InlineKeyboardButton(text=label, callback_data=f"{CB_TRIP_FIELD}{name}")]
        for name, label in EDITABLE_FIELDS
        if show_month or name not in MONTH_DATA_FIELD_NAMES
    ]
    rows.append([
        InlineKeyboardButton(text=BTN_ABORT, callback_data=CB_TRIP_ABORT),
    ])
    return _kb(rows)


def month_field_menu(
    telegram_id: int,
    year_month: str,
    current: tuple[float | None, float | None] | None = None,
) -> InlineKeyboardMarkup:
    """Кнопки выбора поля данных месяца для правки (админ-панель)."""
    odometer, balance = current if current else (None, None)
    prefix = CB_ADMIN_PICK_FIELD
    rows = [
        [
            InlineKeyboardButton(
                text=f"🔢 Показания на начало месяца ({num_text(odometer, 'км')})",
                callback_data=f"{prefix}{telegram_id}:{year_month}:odometer_start",
            )
        ],
        [
            InlineKeyboardButton(
                text=f"⛽ Остаток в баке ({num_text(balance, 'л')})",
                callback_data=f"{prefix}{telegram_id}:{year_month}:start_balance",
            )
        ],
        [
            InlineKeyboardButton(
                text="📝 Оба поля",
                callback_data=f"{prefix}{telegram_id}:{year_month}:both",
            )
        ],
        [InlineKeyboardButton(text=BTN_DONE, callback_data=CB_ADMIN_BAL_ABORT)],
    ]
    return _kb(rows)


def num_text(value: float | None, unit: str) -> str:
    return "не задано" if value is None else f"{value:.2f} {unit}"


def admin_panel_menu() -> InlineKeyboardMarkup:
    return _kb([
        [
            InlineKeyboardButton(text=BTN_ADMIN_STATS, callback_data=CB_ADMIN_STATS),
            InlineKeyboardButton(text=BTN_ADMIN_EXPORT, callback_data=CB_ADMIN_EXPORT),
        ],
        [
            InlineKeyboardButton(text=BTN_ADMIN_DRIVERS, callback_data=CB_ADMIN_DRIVERS),
            InlineKeyboardButton(text=BTN_ADMIN_EDIT_BALANCE, callback_data=CB_ADMIN_BALANCE),
        ],
        [InlineKeyboardButton(text=BTN_BACK_TO_MENU, callback_data=CB_BACK_TO_MENU)],
    ])


def users_menu(
    users: list[tuple[int, str]],
    *,
    page: int,
    pages: int,
    pick_prefix: str,
    page_prefix: str,
    done_callback: str | None = None,
    back_callback: str | None = None,
) -> InlineKeyboardMarkup:
    """Список водителей кнопками. users: [(telegram_id, подпись), ...]."""
    rows = [
        [InlineKeyboardButton(text=text, callback_data=f"{pick_prefix}{telegram_id}")]
        for telegram_id, text in users
    ]
    nav: list[InlineKeyboardButton] = []
    if pages > 1:
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀️", callback_data=f"{page_prefix}{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"стр. {page + 1}/{pages}", callback_data="noop"))
        if page < pages - 1:
            nav.append(InlineKeyboardButton(text="▶️", callback_data=f"{page_prefix}{page + 1}"))
    if nav:
        rows.append(nav)
    tail: list[InlineKeyboardButton] = []
    if back_callback:
        tail.append(InlineKeyboardButton(text=BTN_BACK_TO_MENU, callback_data=back_callback))
    if done_callback:
        tail.append(InlineKeyboardButton(text=BTN_DONE, callback_data=done_callback))
    if tail:
        rows.append(tail)
    return _kb(rows)


def months_menu(telegram_id: int, months: list[str], *, current: str | None = None) -> InlineKeyboardMarkup:
    """Выбор месяца для корректировки остатка."""
    rows: list[list[InlineKeyboardButton]] = []
    line: list[InlineKeyboardButton] = []
    for month in months:
        title = Clock.month_title(month)
        label = f"✅ {title}" if month == current else title
        line.append(
            InlineKeyboardButton(
                text=label,
                callback_data=f"{CB_ADMIN_PICK_MONTH}{telegram_id}:{month}",
            )
        )
        if len(line) == 2:
            rows.append(line)
            line = []
    if line:
        rows.append(line)
    rows.append([InlineKeyboardButton(text=BTN_DONE, callback_data=CB_ADMIN_BAL_ABORT)])
    return _kb(rows)


def pager_menu(page: int, pages: int, prefix: str, *, back_callback: str | None = None) -> InlineKeyboardMarkup:
    """Навигация по страницам текстовых списков."""
    rows: list[list[InlineKeyboardButton]] = []
    if pages > 1:
        line: list[InlineKeyboardButton] = []
        if page > 0:
            line.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"{prefix}{page - 1}"))
        line.append(InlineKeyboardButton(text=f"стр. {page + 1}/{pages}", callback_data="noop"))
        if page < pages - 1:
            line.append(InlineKeyboardButton(text="Вперёд ▶️", callback_data=f"{prefix}{page + 1}"))
        rows.append(line)
    if back_callback:
        rows.append([InlineKeyboardButton(text=BTN_BACK_TO_MENU, callback_data=back_callback)])
    return _kb(rows)


def back_home_menu() -> InlineKeyboardMarkup:
    return _kb([[InlineKeyboardButton(text=BTN_BACK_TO_MENU, callback_data=CB_BACK_TO_MENU)]])


__all__ = [
    "EDITABLE_FIELDS",
    "MONTH_DATA_FIELD_NAMES",
    "admin_panel_menu",
    "back_home_menu",
    "confirm_menu",
    "edit_field_menu",
    "month_field_menu",
    "months_menu",
    "num_text",
    "pager_menu",
    "users_menu",
]
