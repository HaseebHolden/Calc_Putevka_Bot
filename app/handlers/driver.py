"""Хэндлеры водителя: новая смена (накопительная модель), мои смены, текущий расчёт.

Шаги wizard'а:
    данные месяца (только если записи в ``month_data`` ещё нет):
        1. odometer_start  — показания спидометра на начало месяца;
        2. start_balance   — остаток топлива в баке на начало месяца;
    данные смены:
        3. odometer_end    — показания на конец смены;
        4. fuel_per_100km  — расход на 100 км;
        5. received_fuel   — полученное топливо за смену;
        6. сводка → Подтвердить / Изменить / Отмена.
"""

from __future__ import annotations

import logging
from typing import Any

from aiogram import F, Router
from aiogram.filters import Command, StateFilter, or_f
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State
from aiogram.types import CallbackQuery, Message

from app.constants import (
    BTN_BALANCE,
    BTN_CURRENT,
    BTN_MY_TRIPS,
    BTN_NEW_TRIP,
    CB_TRIP_ABORT,
    CB_TRIP_CONFIRM,
    CB_TRIP_EDIT,
    CB_TRIP_FIELD,
    CMD_BALANCE,
    CMD_CURRENT,
    CMD_MY_TRIPS,
    CMD_NEW_TRIP,
    MAX_TRIPS_IN_LIST,
)
from app.exceptions import AppError
from app.keyboards.inline import confirm_menu, edit_field_menu
from app.keyboards.reply import main_menu
from app.models.domain import UserAccount
from app.services import reports
from app.services.container import Services
from app.services.trip_service import TripService
from app.services.validation import (
    ParseResult,
    validate_fuel_per_100km,
    validate_odometer_end,
    validate_odometer_start,
    validate_received_fuel,
    validate_start_balance,
)
from app.states.fsm import NewTripStates

logger = logging.getLogger(__name__)

# Порядок шагов wizard'а (данные месяца идут первыми, но пропускаются, если уже заданы).
STEP_ORDER: tuple[str, ...] = (
    "odometer_start",
    "start_balance",
    "odometer_end",
    "fuel_per_100km",
    "received_fuel",
)
MONTH_STEPS: tuple[str, ...] = ("odometer_start", "start_balance")
FIELD_STATE: dict[str, State] = {
    "odometer_start": NewTripStates.odometer_start,
    "start_balance": NewTripStates.start_balance,
    "odometer_end": NewTripStates.odometer_end,
    "fuel_per_100km": NewTripStates.fuel_per_100km,
    "received_fuel": NewTripStates.received_fuel,
}


def next_field(current: str, *, skip_month: bool = False) -> str | None:
    """Следующее поле wizard'а (или None, если поля закончились)."""
    index = STEP_ORDER.index(current)
    following = STEP_ORDER[index + 1] if index + 1 < len(STEP_ORDER) else None
    if skip_month and following in MONTH_STEPS:
        following = next_field(following, skip_month=True)
    return following


def validate_input(field: str, text: str | None, data: dict[str, Any]) -> ParseResult:
    """Валидация поля с учётом накопительной модели."""
    if field == "odometer_start":
        return validate_odometer_start(text)
    if field == "start_balance":
        return validate_start_balance(text)
    if field == "odometer_end":
        return validate_odometer_end(text, data.get("odometer_start", "0"))
    if field == "fuel_per_100km":
        return validate_fuel_per_100km(text)
    return validate_received_fuel(text)


async def ask_field(
    field: str,
    target: Message,
    account: UserAccount,
    services: Services,
    state: FSMContext,
) -> None:
    """Ставит FSM на шаг и задаёт вопрос по полю."""
    data = await state.get_data()
    year_month = str(data.get("year_month") or services.clock.month_key())
    await state.set_state(FIELD_STATE[field])
    if field == "odometer_start":
        await target.answer(
            reports.prompt_odometer_start(await services.trips.latest_odometer(account.id))
        )
    elif field == "start_balance":
        await target.answer(reports.prompt_start_balance(year_month))
    elif field == "odometer_end":
        await target.answer(reports.prompt_end_odometer(data.get("odometer_start", "0")))
    elif field == "fuel_per_100km":
        last_rate = await services.trips.latest_rate(account.id)
        await target.answer(reports.prompt_fuel_per_100(last_rate))
    else:
        await target.answer(reports.prompt_received_fuel())


async def send_summary(
    target: Message, account: UserAccount, services: Services, state: FSMContext
) -> None:
    """Сводка и кнопки подтверждения (уже накопительные показатели)."""
    data = await state.get_data()
    year_month = str(data.get("year_month") or services.clock.month_key())
    draft = TripService.build_draft(data, year_month=year_month)
    projected = await services.trip_service.preview(account, draft)
    await target.answer(reports.summary_text(draft, projected), reply_markup=confirm_menu())
    await state.set_state(NewTripStates.confirmation)

async def process_field(
    field: str,
    message: Message,
    account: UserAccount,
    services: Services,
    state: FSMContext,
) -> None:
    """Проверяет введённое значение и идёт дальше.

    При ошибке диалог не сбрасывается: FSM остаётся на этом же шаге,
    повторно спрашивается только некорректное поле.
    """
    data = await state.get_data()
    result = validate_input(field, message.text, data)
    if not result.ok:
        await message.answer(result.error or "⚠️ Некорректное значение.")
        await ask_field(field, message, account, services, state)
        return

    await state.update_data({field: str(result.value)})
    if data.get("editing"):
        await state.update_data(editing=False)
        await send_summary(message, account, services, state)
        return

    following = next_field(field, skip_month=bool(data.get("month_data_exists")))
    if following is None:
        await send_summary(message, account, services, state)
    else:
        await ask_field(following, message, account, services, state)


async def start_wizard(
    message: Message, account: UserAccount, services: Services, state: FSMContext
) -> None:
    """Начинает ввод смены; шаги данных месяца пропускаем, если запись уже есть."""
    await state.clear()
    flow = await services.trip_service.begin(account)
    payload: dict[str, Any] = {
        "year_month": flow.year_month,
        "editing": False,
        "month_data_exists": not flow.needs_month_data,
    }
    if flow.month_data is not None:
        payload["odometer_start"] = str(flow.month_data.odometer_start)
        payload["start_balance"] = str(flow.month_data.start_balance)
    await state.update_data(**payload)

    if flow.needs_month_data:
        logger.info(
            "Запрошены данные месяца %s у пользователя %s",
            flow.year_month,
            account.telegram_id,
        )
        await ask_field("odometer_start", message, account, services, state)
    else:
        logger.info(
            "Данные месяца %s уже есть (user=%s) — сразу спрашиваем показания смены",
            flow.year_month,
            account.telegram_id,
        )
        await ask_field("odometer_end", message, account, services, state)


async def show_current(
    target: Message, account: UserAccount, services: Services, *, deprecated: bool = False
) -> None:
    """Экран «Текущий расчёт за месяц» (/current, /balance — алиас)."""
    year_month = services.clock.month_key()
    month_row, totals, last_trip = await services.trip_service.month_state(account, year_month)
    if deprecated:
        await target.answer(reports.balance_deprecated_notice())
    await target.answer(reports.current_text(year_month, month_row, totals, last_trip))


def create_driver_router() -> Router:
    """Router с командами и кнопками водителя."""
    router = Router(name="driver")

    @router.message(or_f(Command(CMD_NEW_TRIP), F.text == BTN_NEW_TRIP))
    async def new_trip(
        message: Message, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await start_wizard(message, account, services, state)

    # --- пункты меню работают и во время пошагового ввода ---
    @router.message(or_f(Command(CMD_MY_TRIPS), F.text == BTN_MY_TRIPS))
    async def my_trips(message: Message, account: UserAccount, services: Services) -> None:
        """Последние смены только этого водителя (FSM-ввод не прерывается)."""
        year_month = services.clock.month_key()
        trips = await services.trip_service.list_my(account, limit=MAX_TRIPS_IN_LIST)
        month_row, totals, _ = await services.trip_service.month_state(account, year_month)
        await message.answer(reports.trips_list_text(trips, totals, year_month, month_row))

    @router.message(or_f(Command(CMD_CURRENT), F.text == BTN_CURRENT))
    async def current(message: Message, account: UserAccount, services: Services) -> None:
        """Текущий расчёт за месяц по последней смене."""
        await show_current(message, account, services)

    @router.message(or_f(Command(CMD_BALANCE), F.text == BTN_BALANCE))
    async def balance_alias(message: Message, account: UserAccount, services: Services) -> None:
        """/balance — устаревший алиас на /current (обратная совместимость)."""
        await show_current(message, account, services, deprecated=True)

    # --- шаги ввода (каждый спрашивает только своё поле) ---
    @router.message(F.text, NewTripStates.odometer_start)
    async def step_odometer_start(
        message: Message, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await process_field("odometer_start", message, account, services, state)

    @router.message(F.text, NewTripStates.start_balance)
    async def step_start_balance(
        message: Message, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await process_field("start_balance", message, account, services, state)

    @router.message(F.text, NewTripStates.odometer_end)
    async def step_odometer_end(
        message: Message, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await process_field("odometer_end", message, account, services, state)

    @router.message(F.text, NewTripStates.fuel_per_100km)
    async def step_fuel_per_100km(
        message: Message, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await process_field("fuel_per_100km", message, account, services, state)

    @router.message(F.text, NewTripStates.received_fuel)
    async def step_received_fuel(
        message: Message, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await process_field("received_fuel", message, account, services, state)

    @router.message(F.text, NewTripStates.confirmation)
    async def confirmation_text(message: Message) -> None:
        await message.answer(
            "Используйте кнопки под сводкой: «✅ Подтвердить», «✏️ Изменить» или «🚫 Отмена».\n"
            "Отменить ввод полностью — /cancel"
        )

    # --- кнопки подтверждения сводки ---
    @router.callback_query(F.data == CB_TRIP_CONFIRM, NewTripStates.confirmation)
    async def confirm_trip(
        callback: CallbackQuery, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await callback.answer()
        if callback.message is None:  # pragma: no cover
            return
        data = await state.get_data()
        try:
            draft = TripService.build_draft(data, year_month=str(data.get("year_month")))
            report = await services.trip_service.save(account, draft)
        except AppError as exc:
            logger.warning("Не удалось сохранить смену (user=%s): %s", account.telegram_id, exc)
            await callback.message.answer(f"⚠️ {exc}")
            return
        await state.clear()
        await callback.message.answer(reports.trip_report_text(report))

    @router.callback_query(F.data == CB_TRIP_EDIT, NewTripStates.confirmation)
    async def edit_trip(
        callback: CallbackQuery,
        account: UserAccount,
        services: Services,
        state: FSMContext,
    ) -> None:
        await callback.answer()
        if callback.message is None:  # pragma: no cover
            return
        data = await state.get_data()
        year_month = str(data.get("year_month") or services.clock.month_key())
        stored = await services.month_data.get(account.id, year_month)
        await callback.message.answer(
            "✏️ Какое поле изменить?",
            reply_markup=edit_field_menu(include_month=stored is None),
        )
        await state.set_state(NewTripStates.edit_field)

    @router.callback_query(F.data.startswith(CB_TRIP_FIELD), NewTripStates.edit_field)
    async def choose_field(
        callback: CallbackQuery, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await callback.answer()
        if callback.message is None:  # pragma: no cover
            return
        field = (callback.data or "").removeprefix(CB_TRIP_FIELD)
        if field not in FIELD_STATE:
            await callback.message.answer("⚠️ Кнопка устарела — начните смену заново: /new_trip")
            await state.clear()
            return
        if field in MONTH_STEPS:
            data = await state.get_data()
            stored = await services.month_data.get(
                account.id, str(data.get("year_month") or services.clock.month_key())
            )
            if stored is not None:
                await callback.message.answer(
                    "⛔ Данные месяца уже сохранены — изменить их может только "
                    "администратор (админ-панель → «Изменить данные месяца»)."
                )
                await state.set_state(NewTripStates.confirmation)
                return
        await state.update_data(editing=True)
        await ask_field(field, callback.message, account, services, state)

    @router.callback_query(F.data == CB_TRIP_ABORT, StateFilter(NewTripStates))
    async def abort_trip(callback: CallbackQuery, account: UserAccount, state: FSMContext) -> None:
        await state.clear()
        await callback.answer("Ввод отменён")
        if callback.message is not None:
            await callback.message.answer(
                "🚫 Смена не сохранена. Данные ввода сброшены.",
                reply_markup=main_menu(account.is_admin),
            )

    @router.callback_query(F.data.startswith("trip:"))
    async def stale_trip_callback(callback: CallbackQuery, state: FSMContext) -> None:
        """Кнопка из уже закрытого диалога."""
        await state.clear()
        await callback.answer("Этот шаг уже неактуален", show_alert=True)

    return router


__all__ = [
    "FIELD_STATE",
    "MONTH_STEPS",
    "STEP_ORDER",
    "create_driver_router",
    "next_field",
    "process_field",
    "send_summary",
    "show_current",
    "start_wizard",
    "validate_input",
]
