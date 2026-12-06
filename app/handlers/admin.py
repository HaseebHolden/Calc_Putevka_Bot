"""Админ-хэндлеры: панель, статистика, экспорт CSV, список водителей, данные месяца.

Все хэндлеры зафильтрованы ``IsAdmin``: событие от водителя сюда не матчится
и перехватывается guard-роутером, который отвечает «Недостаточно прав».
"""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from app.config import Config
from app.constants import (
    ADMIN_COMMANDS,
    BTN_ADMIN_PANEL,
    CB_ADMIN_BALANCE,
    CB_ADMIN_BAL_ABORT,
    CB_ADMIN_DRIVERS,
    CB_ADMIN_EXPORT,
    CB_ADMIN_PICK_FIELD,
    CB_ADMIN_PICK_MONTH,
    CB_ADMIN_PICK_USER,
    CB_ADMIN_STATS,
    CB_BACK_TO_MENU,
    MAX_DRIVERS_PER_PAGE,
    MONTH_DATA_FIELDS,
)
from app.exceptions import AppError
from app.filters.roles import IsAdmin
from app.keyboards.inline import (
    admin_panel_menu,
    month_field_menu,
    months_menu,
    pager_menu,
    users_menu,
)
from app.keyboards.reply import main_menu
from app.models.domain import UserAccount
from app.services import reports
from app.services.container import Services
from app.services.export import csv_filename, export_bytes
from app.services.validation import parse_month, validate_odometer_start, validate_start_balance
from app.states.fsm import AdminBalanceStates

logger = logging.getLogger(__name__)

CB_ADMIN_USERS_PAGE = "admin:users:"
CB_ADMIN_BAL_PAGE = "admin:bal:page:"


def _page_from(data: str | None, prefix: str) -> int:
    raw = (data or "").removeprefix(prefix)
    return int(raw) if raw.isdigit() else 0


def _split_user_month(payload: str) -> tuple[int | None, str | None]:
    """'12345:2026-05' -> (12345, '2026-05')."""
    telegram_id, _, year_month = payload.partition(":")
    if not telegram_id.isdigit() or not year_month:
        return None, None
    return int(telegram_id), year_month


async def show_admin_panel(target: Message, account: UserAccount) -> None:
    """Открывает админ-панель (InlineKeyboardMarkup)."""
    await target.answer(
        "⚙️ <b>Админ-панель</b>\n"
        f"Вы администратор: {account.display_name_html}.\n"
        "Выберите действие:",
        reply_markup=admin_panel_menu(),
    )


async def send_stats(target: Message, account: UserAccount, services: Services) -> None:
    stats = await services.admin_service.stats(account)
    await target.answer(reports.stats_text(stats))
    logger.info("ADMIN ACTION: %s запросил статистику за %s", account.telegram_id, stats.year_month)


async def send_export(target: Message, account: UserAccount, services: Services) -> None:
    rows = await services.admin_service.export_rows(account)
    if not rows:
        await target.answer("📭 Смен ещё нет — экспортировать нечего.")
        return
    payload = export_bytes(rows)
    filename = csv_filename()
    await target.answer_document(
        BufferedInputFile(payload, filename=filename),
        caption=f"📤 Экспорт: {len(rows)} смен(ы). Разделитель «;», кодировка UTF-8 (BOM).",
    )


async def send_drivers(target: Message, account: UserAccount, services: Services, page: int) -> None:
    data = await services.admin_service.drivers(account, page=page)
    await target.answer(
        reports.drivers_text(data.rows, data.year_month, page=data.page, pages=data.pages, total=data.total),
        reply_markup=pager_menu(data.page, data.pages, CB_ADMIN_USERS_PAGE, back_callback=CB_BACK_TO_MENU),
    )


async def ask_for_driver(
    target: Message,
    account: UserAccount,
    services: Services,
    state: FSMContext,
    page: int,
) -> None:
    """Показывает водителей кнопками для выбора месяца и остатка."""
    data = await services.admin_service.drivers(
        account, page=page, per_page=MAX_DRIVERS_PER_PAGE
    )
    if not data.rows:
        await target.answer("👥 Водителей пока нет — пусть кто-нибудь нажмёт /start.")
        await state.clear()
        return
    labels = [
        (row.telegram_id, f"{row.display_name} · смен: {row.trips_count}") for row in data.rows
    ]
    await state.set_state(AdminBalanceStates.target_user)
    await state.update_data(target_telegram_id=None, target_year_month=None)
    await target.answer(
        "👆 Выберите водителя, которому нужно изменить данные месяца:",
        reply_markup=users_menu(
            labels,
            page=data.page,
            pages=data.pages,
            pick_prefix=CB_ADMIN_PICK_USER,
            page_prefix=CB_ADMIN_BAL_PAGE,
            done_callback=CB_ADMIN_BAL_ABORT,
            back_callback=CB_BACK_TO_MENU,
        ),
    )


async def ask_month_data(
    target: Message,
    account: UserAccount,
    services: Services,
    state: FSMContext,
    telegram_id: int,
    year_month: str,
    fields: list[str],
) -> None:
    """Показывает выбор поля данных месяца для правки."""
    snapshot = await services.admin_service.month_data_snapshot(account, telegram_id, year_month)
    current = None if snapshot is None else (snapshot.odometer_start, snapshot.start_balance)
    await state.set_state(AdminBalanceStates.target_field)
    await state.update_data(
        target_telegram_id=telegram_id,
        target_year_month=year_month,
        pending_fields=[],
        pending_values={},
    )
    await target.answer(
        f"Что изменить в данных месяца ({reports.month_title(year_month)})?",
        reply_markup=month_field_menu(telegram_id, year_month, current),
    )


async def collect_month_value(
    target: Message,
    account: UserAccount,
    services: Services,
    state: FSMContext,
    field: str,
    text: str | None,
) -> None:
    """Принимает одно значение данных месяца, затем следующее или применяет всё."""
    data = await state.get_data()
    telegram_id = int(data.get("target_telegram_id") or 0)
    year_month = str(data.get("target_year_month") or "")
    if not telegram_id or not year_month:
        await target.answer("⚠️ Диалог устарел — начните корректировку заново.")
        await state.clear()
        return

    result = (
        validate_odometer_start(text)
        if field == "odometer_start"
        else validate_start_balance(text)
    )
    if not result.ok:
        await target.answer(result.error or "⚠️ Некорректное значение.")
        await ask_next_month_field(target, account, services, state)
        return

    values = dict(data.get("pending_values") or {})
    values[field] = str(result.value)
    queue = [name for name in (data.get("pending_fields") or []) if name != field]
    await state.update_data(pending_values=values, pending_fields=queue)
    await ask_next_month_field(target, account, services, state)


async def ask_next_month_field(
    target: Message,
    account: UserAccount,
    services: Services,
    state: FSMContext,
) -> None:
    """Задаёт следующий вопрос или применяет собранные значения и отчитывается."""
    data = await state.get_data()
    telegram_id = int(data.get("target_telegram_id") or 0)
    year_month = str(data.get("target_year_month") or "")
    queue = list(data.get("pending_fields") or [])
    values = dict(data.get("pending_values") or {})

    if not queue:
        try:
            result = await services.admin_service.set_month_data(
                account, telegram_id, year_month, **values
            )
        except AppError as exc:
            await target.answer(f"⚠️ {exc}")
            await state.clear()
            return
        await state.clear()
        await target.answer(reports.month_data_update_text(result))
        return

    field = queue[0]
    user = await services.admin_service.find_driver(account, telegram_id)
    snapshot = await services.admin_service.month_data_snapshot(account, telegram_id, year_month)
    current = None if snapshot is None else (
        snapshot.odometer_start if field == "odometer_start" else snapshot.start_balance
    )
    await state.set_state(
        AdminBalanceStates.new_odometer_start
        if field == "odometer_start"
        else AdminBalanceStates.new_balance
    )
    await target.answer(
        reports.prompt_month_field(
            user,
            year_month,
            field,
            current,
            odometer_start=None if snapshot is None else snapshot.odometer_start,
        )
    )


# ДЕПРЕКЕЙТ: старый шаг — сразу просит только остаток в баке
async def ask_balance_value(
    target: Message,
    account: UserAccount,
    services: Services,
    state: FSMContext,
    telegram_id: int,
    year_month: str,
) -> None:
    user = await services.admin_service.find_driver(account, telegram_id)
    snapshot = await services.admin_service.month_data_snapshot(account, telegram_id, year_month)
    await state.set_state(AdminBalanceStates.new_balance)
    await state.update_data(
        target_telegram_id=telegram_id,
        target_year_month=year_month,
        pending_fields=["start_balance"],
        pending_values={},
    )
    await target.answer(
        reports.prompt_month_field(
            user,
            year_month,
            "start_balance",
            None if snapshot is None else snapshot.start_balance,
            odometer_start=None if snapshot is None else snapshot.odometer_start,
        )
    )


def create_admin_router(config: Config) -> Router:
    """Роутер админ-функций (каждый хэндлер дополнительно отфильтрован IsAdmin)."""
    router = Router(name="admin")
    admin = IsAdmin(config.admin_telegram_id)

    # ------------------------------------------------------------ открытие панели
    @router.message(Command(ADMIN_COMMANDS[0]), admin)
    async def cmd_admin(message: Message, account: UserAccount, state: FSMContext) -> None:
        await state.clear()
        await show_admin_panel(message, account)

    @router.message(F.text == BTN_ADMIN_PANEL, admin)
    async def btn_admin_panel(message: Message, account: UserAccount, state: FSMContext) -> None:
        await state.clear()
        await show_admin_panel(message, account)

    @router.callback_query(admin, F.data == CB_BACK_TO_MENU)
    async def cb_back(callback: CallbackQuery, account: UserAccount, state: FSMContext) -> None:
        await state.clear()
        await callback.answer()
        if callback.message is not None:
            await callback.message.answer("🏠 Главное меню.", reply_markup=main_menu(account.is_admin))

    # ------------------------------------------------------------ статистика
    @router.message(Command("stats"), admin)
    async def cmd_stats(message: Message, account: UserAccount, services: Services) -> None:
        await send_stats(message, account, services)

    @router.callback_query(admin, F.data == CB_ADMIN_STATS)
    async def cb_stats(callback: CallbackQuery, account: UserAccount, services: Services) -> None:
        await callback.answer()
        if callback.message is not None:
            await send_stats(callback.message, account, services)

    # ------------------------------------------------------------ экспорт CSV
    @router.message(Command("export"), admin)
    async def cmd_export(message: Message, account: UserAccount, services: Services) -> None:
        await send_export(message, account, services)

    @router.callback_query(admin, F.data == CB_ADMIN_EXPORT)
    async def cb_export(callback: CallbackQuery, account: UserAccount, services: Services) -> None:
        await callback.answer()
        if callback.message is not None:
            await send_export(callback.message, account, services)

    # --------------------------------------------------------- список водителей
    @router.message(Command("drivers"), admin)
    async def cmd_drivers(message: Message, account: UserAccount, services: Services) -> None:
        await send_drivers(message, account, services, 0)

    @router.callback_query(admin, F.data == CB_ADMIN_DRIVERS)
    async def cb_drivers(callback: CallbackQuery, account: UserAccount, services: Services) -> None:
        await callback.answer()
        if callback.message is not None:
            await send_drivers(callback.message, account, services, 0)

    @router.callback_query(admin, F.data.startswith(CB_ADMIN_USERS_PAGE))
    async def cb_drivers_page(
        callback: CallbackQuery, account: UserAccount, services: Services
    ) -> None:
        await callback.answer()
        if callback.message is not None:
            await send_drivers(
                callback.message, account, services, _page_from(callback.data, CB_ADMIN_USERS_PAGE)
            )

    # --------------------------------------- изменение остатка на начало месяца
    @router.message(Command("set_balance"), admin)
    async def cmd_set_balance(
        message: Message, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await state.clear()
        await ask_for_driver(message, account, services, state, 0)

    @router.callback_query(admin, F.data == CB_ADMIN_BALANCE)
    async def cb_balance_start(
        callback: CallbackQuery, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await callback.answer()
        if callback.message is not None:
            await ask_for_driver(callback.message, account, services, state, 0)

    @router.callback_query(admin, F.data.startswith(CB_ADMIN_BAL_PAGE))
    async def cb_balance_page(
        callback: CallbackQuery, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await callback.answer()
        if callback.message is not None:
            await ask_for_driver(
                callback.message,
                account,
                services,
                state,
                _page_from(callback.data, CB_ADMIN_BAL_PAGE),
            )

    @router.callback_query(admin, F.data.startswith(CB_ADMIN_PICK_USER))
    async def cb_balance_user(
        callback: CallbackQuery, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await callback.answer()
        if callback.message is None:
            return
        raw = (callback.data or "").removeprefix(CB_ADMIN_PICK_USER)
        if not raw.isdigit():
            await callback.message.answer("⚠️ Кнопка устарела — выберите водителя заново.")
            await state.clear()
            return
        telegram_id = int(raw)
        try:
            months = await services.admin_service.month_options(account, telegram_id)
        except AppError as exc:
            await callback.message.answer(f"⚠️ {exc}")
            await state.clear()
            return
        await state.update_data(target_telegram_id=telegram_id)
        await state.set_state(AdminBalanceStates.target_month)
        await callback.message.answer(
            reports.prompt_choose_month(telegram_id),
            reply_markup=months_menu(telegram_id, months),
        )

    @router.callback_query(admin, F.data.startswith(CB_ADMIN_PICK_MONTH))
    async def cb_balance_month(
        callback: CallbackQuery, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await callback.answer()
        if callback.message is None:
            return
        telegram_id, year_month = _split_user_month(
            (callback.data or "").removeprefix(CB_ADMIN_PICK_MONTH)
        )
        if telegram_id is None or year_month is None:
            await callback.message.answer("⚠️ Не удалось определить месяц. Начните заново.")
            await state.clear()
            return
        try:
            await ask_month_data(
                callback.message, account, services, state, telegram_id, year_month, []
            )
        except AppError as exc:
            await callback.message.answer(f"⚠️ {exc}")
            await state.clear()

    @router.callback_query(admin, F.data.startswith(CB_ADMIN_PICK_FIELD))
    async def cb_balance_field(
        callback: CallbackQuery, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        await callback.answer()
        if callback.message is None:
            return
        payload = (callback.data or "").removeprefix(CB_ADMIN_PICK_FIELD)
        telegram_id, _, rest = payload.partition(":")
        year_month, _, field = rest.partition(":")
        if not telegram_id.isdigit() or not year_month:
            await callback.message.answer("⚠️ Кнопка устарела — начните заново.")
            await state.clear()
            return
        fields = (
            ["odometer_start", "start_balance"]
            if field == "both"
            else [field] if field in MONTH_DATA_FIELDS else []
        )
        if not fields:
            await callback.message.answer("⚠️ Не удалось определить поле. Начните заново.")
            await state.clear()
            return
        await state.set_state(AdminBalanceStates.target_field)
        await state.update_data(
            target_telegram_id=int(telegram_id),
            target_year_month=year_month,
            pending_fields=fields,
            pending_values={},
        )
        await ask_next_month_field(callback.message, account, services, state)

    @router.callback_query(admin, F.data == CB_ADMIN_BAL_ABORT)
    async def cb_balance_abort(callback: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        await callback.answer("Готово")
        if callback.message is not None:
            await callback.message.answer("✅ Изменение данных месяца завершено.")

    @router.message(AdminBalanceStates.target_month, F.text, admin)
    async def balance_month_text(
        message: Message, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        """Месяц можно ввести текстом (ММ.ГГГГ), а не выбрать кнопкой."""
        parsed = parse_month(message.text)
        if not parsed.ok:
            await message.answer(parsed.error or "⚠️ Не понял формат месяца.")
            return
        data = await state.get_data()
        telegram_id = int(data.get("target_telegram_id") or 0)
        if not telegram_id:
            await message.answer(
                "⚠️ Водитель не выбран. Начните заново: ⚙️ Админ-панель → «Изменить данные месяца»."
            )
            await state.clear()
            return
        try:
            await ask_month_data(
                message, account, services, state, telegram_id, parsed.year_month or "", []
            )
        except AppError as exc:
            await message.answer(f"⚠️ {exc}")
            await state.clear()

    @router.message(AdminBalanceStates.new_odometer_start, F.text, admin)
    async def month_odometer_text(
        message: Message, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        """Показатели спидометра на начало месяца."""
        await collect_month_value(message, account, services, state, "odometer_start", message.text)

    @router.message(AdminBalanceStates.new_balance, F.text, admin)
    async def month_balance_text(
        message: Message, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        """Остаток топлива в баке на начало месяца."""
        await collect_month_value(message, account, services, state, "start_balance", message.text)

    @router.message(AdminBalanceStates.target_field, F.text, admin)
    async def month_field_text(
        message: Message, account: UserAccount, services: Services, state: FSMContext
    ) -> None:
        """На шаге выбора поля подсказываем, что нужно нажать кнопку."""
        await message.answer(
            "👆 Выберите, что изменить, кнопками ниже. Показания можно ввести текстом "
            "на следующем шаге."
        )

    return router


__all__ = [
    "ask_balance_value",
    "ask_for_driver",
    "ask_month_data",
    "collect_month_value",
    "create_admin_router",
    "ask_next_month_field",
    "send_drivers",
    "send_export",
    "send_stats",
    "show_admin_panel",
]
