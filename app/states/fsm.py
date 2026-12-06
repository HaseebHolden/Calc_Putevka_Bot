"""FSM-состояния диалогов."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class NewTripStates(StatesGroup):
    """Пошаговый ввод данных смены (накопительная модель).

    Шаги данных месяца (``odometer_start``, ``start_balance``) проходятся только
    если за текущий месяц запись в ``month_data`` ещё не создана.
    """

    odometer_start = State()  # данные месяца: показания на начало месяца
    start_balance = State()  # данные месяца: остаток в баке
    odometer_end = State()  # данные смены
    fuel_per_100km = State()
    received_fuel = State()
    confirmation = State()  # сводка + кнопки Подтвердить / Изменить / Отмена
    edit_field = State()  # выбор поля, которое правим после «Изменить»

    # ДЕПРЕКЕЙТ: старые имена шагов (чтобы_fsm-состояния из диалогов до апдейта
    # не «проваливались», а вели на эквивалентный новый шаг)
    month_start_balance = start_balance
    start_odometer = odometer_end


class AdminBalanceStates(StatesGroup):
    """Корректировка данных месяца (только админ)."""

    target_user = State()  # показаны кнопки-водители
    target_month = State()  # показаны кнопки-месяцы
    target_field = State()  # выбрано поле (odometer_start / start_balance / оба)
    new_odometer_start = State()  # ждём число
    new_balance = State()  # ждём число


__all__ = ["AdminBalanceStates", "NewTripStates"]
