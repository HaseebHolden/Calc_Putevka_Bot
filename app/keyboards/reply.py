"""Reply-клавиатуры (главное меню)."""

from __future__ import annotations

from aiogram.types import ReplyKeyboardMarkup, KeyboardButton

from app.constants import ADMIN_MENU, BTN_ADMIN_PANEL, DRIVER_MENU


def main_menu(is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Главное меню.

    Водитель получает три кнопки, админ — дополнительные «⚙️ Админ-панель».
    """
    labels = list(ADMIN_MENU) if is_admin else list(DRIVER_MENU)
    keyboard = [
        [KeyboardButton(text=labels[0])],
        [KeyboardButton(text=labels[1]), KeyboardButton(text=labels[2])],
    ]
    if is_admin:
        keyboard.append([KeyboardButton(text=BTN_ADMIN_PANEL)])
    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Выберите раздел меню",
    )


def driver_menu() -> ReplyKeyboardMarkup:
    return main_menu(is_admin=False)


def admin_menu() -> ReplyKeyboardMarkup:
    return main_menu(is_admin=True)


__all__ = ["admin_menu", "driver_menu", "main_menu"]
