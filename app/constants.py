"""Константы приложения: роли, тексты кнопок, команды, префиксы callback."""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    """Роль пользователя в системе."""

    ADMIN = "admin"
    DRIVER = "driver"


# ---------------------------------------------------------------------------
# Команды
# ---------------------------------------------------------------------------
CMD_START = "start"
CMD_HELP = "help"
CMD_CANCEL = "cancel"
CMD_NEW_TRIP = "new_trip"
CMD_MY_TRIPS = "my_trips"
CMD_CURRENT = "current"
CMD_BALANCE = "balance"  # ДЕПРЕКЕЙТ: алиас на /current

# Команды, доступные только администратору.
ADMIN_COMMANDS: tuple[str, ...] = (
    "admin",
    "stats",
    "export",
    "drivers",
    "set_balance",
)

# ---------------------------------------------------------------------------
# Тексты кнопок главного меню (ReplyKeyboardMarkup)
# ---------------------------------------------------------------------------
BTN_NEW_TRIP = "🚗 Новая смена"
BTN_MY_TRIPS = "📊 Мои смены"
BTN_CURRENT = "📌 Текущий расчёт"
BTN_BALANCE = "⛽ Остаток топлива"  # ДЕПРЕКЕЙТ: принимается как алиас BTN_CURRENT
BTN_ADMIN_PANEL = "⚙️ Админ-панель"

DRIVER_MENU: tuple[str, ...] = (BTN_NEW_TRIP, BTN_MY_TRIPS, BTN_CURRENT)
ADMIN_MENU: tuple[str, ...] = (*DRIVER_MENU, BTN_ADMIN_PANEL)

# ---------------------------------------------------------------------------
# Тексты кнопок админ-панели (InlineKeyboardMarkup)
# ---------------------------------------------------------------------------
BTN_ADMIN_STATS = "📈 Статистика"
BTN_ADMIN_EXPORT = "📤 Экспорт CSV"
BTN_ADMIN_EDIT_MONTH_DATA = "✏️ Изменить данные месяца"
BTN_ADMIN_EDIT_BALANCE = BTN_ADMIN_EDIT_MONTH_DATA  # ДЕПРЕКЕЙТ: старое название кнопки
BTN_ADMIN_DRIVERS = "👥 Список водителей"
BTN_BACK_TO_MENU = "🏠 В главное меню"
BTN_CANCEL = "🚫 Отмена"
BTN_DONE = "✅ Готово"

# ---------------------------------------------------------------------------
# Тексты кнопок подтверждения смены
# ---------------------------------------------------------------------------
BTN_CONFIRM = "✅ Подтвердить"
BTN_EDIT = "✏️ Изменить"
BTN_ABORT = "🚫 Отмена"

# ---------------------------------------------------------------------------
# Префиксы callback_data
# ---------------------------------------------------------------------------
CB_MENU_PREFIX = "menu:"
CB_TRIP_PREFIX = "trip:"
CB_TRIP_CONFIRM = "trip:confirm"
CB_TRIP_EDIT = "trip:edit"
CB_TRIP_ABORT = "trip:abort"
CB_TRIP_FIELD = "trip:field:"  # + name
CB_ADMIN_PREFIX = "admin:"
CB_ADMIN_PANEL = "admin:panel"
CB_ADMIN_STATS = "admin:stats"
CB_ADMIN_EXPORT = "admin:export"
CB_ADMIN_BALANCE = "admin:balance"
CB_ADMIN_DRIVERS = "admin:drivers"
CB_ADMIN_USERS_PAGE = "admin:users:"  # + page
CB_ADMIN_PICK_USER = "admin:bal:user:"  # + telegram_id
CB_ADMIN_PICK_MONTH = "admin:bal:month:"  # + telegram_id:YYYY-MM
CB_ADMIN_PICK_FIELD = "admin:bal:field:"  # + telegram_id:YYYY-MM:field
CB_ADMIN_BAL_ABORT = "admin:bal:abort"
CB_BACK_TO_MENU = "admin:back"

# Поля данных месяца, которые правит администратор
MONTH_DATA_FIELDS: tuple[str, ...] = ("odometer_start", "start_balance")

# ---------------------------------------------------------------------------
# Пользовательские тексты
# ---------------------------------------------------------------------------
MSG_DENIED = "⛔ Недостаточно прав."
MSG_UNKNOWN = (
    "Я не понял это сообщение. 🤔\n"
    "Воспользуйтесь командами или кнопками главного меню."
)
MSG_NO_ACCESS_SETTINGS = "Настройки бота доступны только администратору."
MSG_INTERNAL_ERROR = (
    "😔 Произошла внутренняя ошибка. Попробуйте ещё раз позже.\n"
    "Если ошибка повторяется — обратитесь к администратору."
)

# Ограничения
MAX_TRIPS_IN_LIST = 10
MAX_TRIPS_PER_PAGE = 8
MAX_DRIVERS_PER_PAGE = 8
MAX_INPUT_LENGTH = 24
MONTHS_IN_PICKER = 6
CSV_MAX_ROWS = 20000
