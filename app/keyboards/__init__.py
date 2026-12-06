"""Клавиатуры."""

from app.keyboards.inline import (
    EDITABLE_FIELDS,
    admin_panel_menu,
    back_home_menu,
    confirm_menu,
    edit_field_menu,
    month_field_menu,
    months_menu,
    pager_menu,
    users_menu,
)
from app.keyboards.reply import admin_menu, driver_menu, main_menu

__all__ = [
    "EDITABLE_FIELDS",
    "admin_menu",
    "admin_panel_menu",
    "back_home_menu",
    "confirm_menu",
    "driver_menu",
    "edit_field_menu",
    "main_menu",
    "month_field_menu",
    "months_menu",
    "pager_menu",
    "users_menu",
]
