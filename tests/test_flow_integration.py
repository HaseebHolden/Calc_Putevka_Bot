"""Интеграционные тесты: прогон апдейтов через настоящий Dispatcher.

Здесь проверяются сценарии целиком — роль из middleware, маршрутизация
фильтрами, FSM-диалог новой смены и отказ водителю в админ-командах.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from app.constants import (
    BTN_ADMIN_PANEL,
    BTN_BALANCE,
    BTN_CURRENT,
    BTN_MY_TRIPS,
    BTN_NEW_TRIP,
    CB_ADMIN_STATS,
    CB_TRIP_CONFIRM,
    CB_TRIP_EDIT,
    MSG_DENIED,
)
from app.handlers import (
    create_admin_router,
    create_common_router,
    create_driver_router,
    create_guard_router,
)
from app.middlewares import setup as setup_middlewares
from app.models.domain import TripDraft
from tests.conftest import ADMIN_ID, DRIVER_ID, RecordingSession, make_bot

OTHER_DRIVER_ID = DRIVER_ID + 1


@pytest.fixture
async def env(services: Any, config: Any):
    """Собирает живой Dispatcher с теми же роутерами и middleware, что и бот."""
    dp = Dispatcher(storage=MemoryStorage())
    setup_middlewares(dp, services, config)
    dp.include_router(create_common_router())
    dp.include_router(create_driver_router())
    dp.include_router(create_admin_router(config))
    dp.include_router(create_guard_router(config))
    bot = make_bot()
    return {"dp": dp, "bot": bot, "services": services, "config": config}


async def feed(env: dict, text: str, telegram_id: int = DRIVER_ID, update_id: int = 1) -> None:
    from aiogram.types import Update

    from tests.conftest import message_payload

    await env["dp"].feed_update(
        env["bot"], Update(update_id=update_id, message=message_payload(text, telegram_id, update_id))
    )


async def feed_cb(env: dict, data: str, telegram_id: int = DRIVER_ID, update_id: int = 1) -> None:
    from aiogram.types import Update

    from tests.conftest import callback_payload

    await env["dp"].feed_update(
        env["bot"], Update(update_id=update_id, callback_query=callback_payload(data, telegram_id))
    )


def session(env: dict) -> RecordingSession:
    return env["bot"].session


# ------------------------------------------------------------------ базовые команды
async def test_start_registers_user_and_shows_driver_menu(env, services) -> None:
    await feed(env, "/start")
    assert session(env).contains("Привет")
    account = await services.users.get_by_telegram_id(DRIVER_ID)
    assert account is not None and account.role == "driver"
    buttons = session(env).calls[-1].reply_markup
    labels = [button.text for row in buttons.keyboard for button in row]
    assert BTN_ADMIN_PANEL not in labels


async def test_start_for_admin_shows_admin_button(env, services) -> None:
    await feed(env, "/start", ADMIN_ID)
    account = await services.users.get_by_telegram_id(ADMIN_ID)
    assert account.role == "admin"
    buttons = session(env).calls[-1].reply_markup
    labels = [button.text for row in buttons.keyboard for button in row]
    assert BTN_ADMIN_PANEL in labels


async def test_help_and_cancel(env) -> None:
    await feed(env, "/help")
    assert session(env).contains("Как пользоваться")
    await feed(env, "/new_trip")
    await feed(env, "/cancel")
    assert session(env).contains("Ввод отменён")
    # /balance — устаревший алиас: сначала уведомление, затем текущий расчёт
    await feed(env, BTN_BALANCE)
    assert session(env).contains("устарела")
    assert session(env).contains("Текущий расчёт за")
    await feed(env, "/current")
    assert session(env).contains("Текущий расчёт за")


async def test_unknown_text_gets_hint(env) -> None:
    await feed(env, "привет как дела")
    assert session(env).contains("не понял")


# ------------------------------------------------------- отказ водителю в админ-функциях
@pytest.mark.parametrize("command", ["/admin", "/stats", "/export", "/drivers", "/set_balance"])
async def test_driver_cannot_use_admin_commands(env, command: str) -> None:
    await feed(env, command)
    assert session(env).contains("Недостаточно прав")


async def test_admin_uses_admin_commands(env, services, driver_account) -> None:
    await feed(env, "/admin", ADMIN_ID)
    assert session(env).contains("Админ-панель")
    await feed(env, "/stats", ADMIN_ID)
    assert session(env).contains("Статистика")
    await feed(env, "/drivers", ADMIN_ID)
    assert session(env).contains(str(driver_account.telegram_id))


async def test_driver_clicking_admin_button_is_denied(env) -> None:
    """Кнопка могла остаться в истории чата — guard отвечает отказом."""
    await feed(env, BTN_ADMIN_PANEL)
    assert session(env).contains("Недостаточно прав")


async def test_driver_callback_on_admin_button(env) -> None:
    await feed_cb(env, CB_ADMIN_STATS)
    answers = [call for call in session(env).calls if type(call).__name__ == "AnswerCallbackQuery"]
    assert answers and MSG_DENIED in (answers[-1].text or "")


# ------------------------------------------------------- пошаговый ввод новой смены
async def test_new_trip_full_flow_saves_report(env, services) -> None:
    await feed(env, "/new_trip")
    assert session(env).contains("Показания спидометра на начало месяца")

    await feed(env, "12400")
    assert session(env).contains("Остаток топлива в баке на начало месяца")
    await feed(env, "150")
    assert session(env).contains("на конец смены")
    await feed(env, "12530")
    assert session(env).contains("Расход топлива на 100 км")
    await feed(env, "14,5")
    assert session(env).contains("полученного топлива за смену")
    await feed(env, "40")
    assert session(env).contains("Проверьте данные смены")
    assert session(env).contains("пробег с начала месяца")

    await feed_cb(env, CB_TRIP_CONFIRM)
    assert session(env).contains("Смена сохранена")

    account = await services.users.get_by_telegram_id(DRIVER_ID)
    trips = await services.trips.list_user(account.id)
    assert len(trips) == 1
    assert trips[0].distance_from_month_start == pytest.approx(130)
    assert trips[0].norm_consumption_from_month_start == pytest.approx(18.85)
    assert trips[0].received_fuel_month_total == pytest.approx(40)
    # 18.85 - 40 - 150 = -171.15
    assert trips[0].calc_indicator == pytest.approx(-171.15)
    assert trips[0].physical_remaining == pytest.approx(171.15)

    await feed(env, "/current")
    assert session(env).contains("-171,15")
    assert session(env).contains("171,15")


async def test_report_after_save_shows_all_spec_lines(env, services) -> None:
    """Отчёт по смене содержит все строки из ТЗ (пункт B)."""
    await feed(env, "/new_trip")
    await feed(env, "1000")   # показания на начало месяца
    await feed(env, "10")     # остаток в баке на начало месяца
    await feed(env, "1100")   # показания на конец смены
    await feed(env, "20")     # расход на 100 км
    await feed(env, "5")      # получено за смену
    await feed_cb(env, CB_TRIP_CONFIRM)
    text = session(env).last_text()
    for line in (
        "Показания на конец смены",
        "Пробег с начала месяца",
        "Расход на 100 км (из текущей смены)",
        "Нормативный расход с начала месяца",
        "Получено топлива за смену",
        "Получено топлива за месяц (нарастающим итогом)",
        "Остаток на начало месяца",
        "Расчётный показатель",
        "Физический остаток в баке (справочно)",
    ):
        assert line in text, line
    # 200 - 5 - 10 = 185 > 0 -> предупреждение (пункт C), смена всё равно сохранена
    assert "Возможен перерасход или ошибка в данных" in text
    assert await services.trips.count_user((await services.users.get_by_telegram_id(DRIVER_ID)).id) == 1


async def test_button_new_trip_works(env) -> None:
    await feed(env, BTN_NEW_TRIP)
    assert session(env).contains("Показания спидометра на начало месяца")


async def test_invalid_end_odometer_reasks_only_that_step(env, services) -> None:
    await feed(env, "/new_trip")
    await feed(env, "12400")
    await feed(env, "100")
    # конец меньше начала месяца -> ошибка, диалог не сбрасывается
    await feed(env, "12000")
    assert session(env).contains("меньше")
    assert session(env).contains("на конец смены")

    await feed(env, "12500")
    assert session(env).contains("Расход топлива на 100 км")

    # некорректный расход
    await feed(env, "0")
    assert session(env).contains("больше нуля")
    await feed(env, "20")
    await feed(env, "abc")
    assert session(env).contains("Не удалось распознать число")
    await feed(env, "0")
    assert session(env).contains("Проверьте данные смены")

    await feed_cb(env, CB_TRIP_CONFIRM)
    account = await services.users.get_by_telegram_id(DRIVER_ID)
    trips = await services.trips.list_user(account.id)
    assert len(trips) == 1
    assert trips[0].distance_from_month_start == pytest.approx(100)


async def test_menu_buttons_work_during_wizard(env, services, driver_account) -> None:
    """Кнопки главного меню не «съедаются» шагами ввода."""
    await feed(env, "/new_trip")
    await feed(env, "12400")  # показания на начало месяца
    # в середине wizard'а можно посмотреть текущий расчёт и вернуться к вводу
    await feed(env, BTN_CURRENT)
    assert session(env).contains("Текущий расчёт за")
    await feed(env, BTN_BALANCE)
    assert session(env).contains("устарела")
    await feed(env, "100")  # остаток в баке на начало месяца
    assert session(env).contains("на конец смены")
    await feed(env, "12500")
    assert session(env).contains("Расход топлива на 100 км")
    await feed(env, BTN_MY_TRIPS)
    assert session(env).contains("Последние смены") or session(env).contains("нет смен")


async def test_second_trip_skips_month_data_steps(env, services, driver_account) -> None:
    """Данные месяца уже заданы — wizard начинается сразу с показаний смены."""
    year_month = services.clock.month_key()
    await services.month_data.upsert(driver_account.id, year_month, 12400, 200)

    await feed(env, "/new_trip")
    assert session(env).contains("на конец смены")
    assert not session(env).contains("Показания спидометра на начало месяца")

    await feed(env, "12500")
    await feed(env, "10")
    await feed(env, "5")
    assert session(env).contains("Проверьте данные смены")
    await feed_cb(env, CB_TRIP_CONFIRM)
    # норматив 10 л, получено 5, остаток 200 -> 10 - 5 - 200 = -195
    assert session(env).contains("-195,00")
    assert session(env).contains("195,00")


async def test_month_data_cannot_be_changed_by_driver_after_save(env, services) -> None:
    """После сохранения смены данные месяца правит только администратор."""
    await feed(env, "/new_trip")
    await feed(env, "12400")
    await feed(env, "100")
    await feed(env, "12500")
    await feed(env, "10")
    await feed(env, "0")
    await feed_cb(env, CB_TRIP_CONFIRM)
    assert session(env).contains("Смена сохранена")

    # вторая смена: данные месяца уже в БД, на экране сводки их не поменять
    await feed(env, "/new_trip")
    await feed(env, "12600")
    await feed(env, "10")
    await feed(env, "0")
    assert session(env).contains("Проверьте данные смены")
    await feed_cb(env, CB_TRIP_EDIT)
    assert session(env).contains("Какое поле изменить?")
    await feed_cb(env, "trip:field:start_balance")
    assert session(env).contains("изменить их может только администратор")


async def test_edit_flow_changes_single_field(env, services, driver_account) -> None:
    await feed(env, "/new_trip")
    await feed(env, "1000")  # показания на начало месяца
    await feed(env, "100")   # остаток в баке
    await feed(env, "1100")  # показания на конец смены
    await feed(env, "10")    # расход на 100 км
    await feed(env, "0")     # получено за смену
    assert session(env).contains("Проверьте данные смены")

    await feed_cb(env, CB_TRIP_EDIT)
    assert session(env).contains("Какое поле изменить?")

    await feed_cb(env, "trip:field:odometer_end")
    assert session(env).contains("на конец смены")
    await feed(env, "1200")
    assert session(env).contains("Проверьте данные смены")
    # 200 км * 10 / 100 = 20 л, остаток 100 -> 20 - 0 - 100 = -80
    assert session(env).contains("200,00")
    assert session(env).contains("-80,00")

    await feed_cb(env, CB_TRIP_CONFIRM)
    assert session(env).contains("Смена сохранена")


async def test_abort_callback_does_not_save(env, services, driver_account) -> None:
    await feed(env, "/new_trip")
    await feed(env, "1000")
    await feed(env, "100")
    await feed(env, "1100")
    await feed(env, "10")
    await feed(env, "0")
    await feed_cb(env, "trip:abort")
    assert session(env).contains("Смена не сохранена")
    assert await services.trips.count_user(driver_account.id) == 0


async def test_overuse_shows_warning_but_saves(env, services, driver_account) -> None:
    await feed(env, "/new_trip")
    await feed(env, "0")     # показания на начало месяца
    await feed(env, "10")    # остаток в баке
    await feed(env, "1000")  # показания на конец смены
    await feed(env, "20")    # расход на 100 км
    await feed(env, "0")     # получено за смену
    assert session(env).contains("Возможен перерасход")
    await feed_cb(env, CB_TRIP_CONFIRM)
    assert session(env).contains("Смена сохранена")
    assert session(env).contains("⚠️ Возможен перерасход или ошибка в данных")
    assert await services.trips.count_user(driver_account.id) == 1


async def test_my_trips_shows_only_own(env, services, driver_account, second_driver_account) -> None:
    year_month = services.clock.month_key()
    for account in (driver_account, second_driver_account):
        await services.month_data.upsert(account.id, year_month, 12400, 100)
    await services.trip_service.save(
        driver_account,
        TripDraft(
            year_month=year_month,
            odometer_start=Decimal("12400"),
            start_balance=Decimal("100"),
            odometer_end=Decimal("12500"),
            fuel_per_100km=Decimal("10"),
            received_fuel=Decimal("0"),
            month_data_exists=True,
        ),
    )
    assert await services.trip_service.list_my(driver_account)

    # второй водитель не видит чужую смену и чужие цифры
    await feed(env, "/my_trips", OTHER_DRIVER_ID)
    text = session(env).last_text()
    assert "нет смен" in text
    assert "12 500" not in text and "100,00 км" not in text



# ----------------------------------------- админ: экспорт и правка данных месяца
async def test_admin_export_sends_document(env, services, driver_account) -> None:
    year_month = services.clock.month_key()
    await services.month_data.upsert(driver_account.id, year_month, 12450, 150)
    await services.trip_service.save(
        driver_account,
        TripDraft(
            year_month=year_month,
            odometer_start=Decimal("12450"),
            start_balance=Decimal("150"),
            odometer_end=Decimal("12530"),
            fuel_per_100km=Decimal("14.5"),
            received_fuel=Decimal("40"),
            month_data_exists=True,
        ),
    )

    await feed_cb(env, "admin:export", ADMIN_ID)
    documents = [c for c in session(env).calls if type(c).__name__ == "SendDocument"]
    assert documents, "ожидался файл CSV"
    filename = getattr(documents[-1].document, "filename", "")
    assert filename.endswith(".csv")


async def test_admin_edit_balance_flow_end_to_end(env, services, driver_account) -> None:
    year_month = services.clock.month_key()
    await services.month_data.upsert(driver_account.id, year_month, 12400, 100)
    await services.trip_service.save(
        driver_account,
        TripDraft(
            year_month=year_month,
            odometer_start=Decimal("12400"),
            start_balance=Decimal("100"),
            odometer_end=Decimal("12500"),
            fuel_per_100km=Decimal("20"),
            received_fuel=Decimal("0"),
            month_data_exists=True,
        ),
    )

    await feed_cb(env, "admin:balance", ADMIN_ID)
    assert session(env).contains("Выберите водителя")

    await feed_cb(env, f"admin:bal:user:{DRIVER_ID}", ADMIN_ID)
    assert session(env).contains("Выберите месяц")

    await feed_cb(env, f"admin:bal:month:{DRIVER_ID}:{year_month}", ADMIN_ID)
    assert session(env).contains("Что изменить в данных месяца")

    await feed_cb(env, f"admin:bal:field:{DRIVER_ID}:{year_month}:start_balance", ADMIN_ID)
    assert session(env).contains("Остаток топлива в баке на начало месяца")

    await feed(env, "250", ADMIN_ID)
    assert session(env).contains("Данные месяца обновлены")
    # 20 - 0 - 250 = -230 (физический остаток 230 л)
    assert session(env).contains("-230,00")
    assert session(env).contains("Пересчитано смен: 1")

    trips = await services.trips.month_trips(driver_account.id, year_month)
    assert len(trips) == 1  # новая смена не создавалась
    assert trips[0].calc_indicator == pytest.approx(-230)
    assert trips[0].physical_remaining == pytest.approx(230)
    assert await services.month_data.get_value(driver_account.id, year_month) == pytest.approx(250)


async def test_admin_edit_month_data_without_trips_answers_clearly(
    env, services, driver_account
) -> None:
    """Пункт G: правка данных месяца, где смен нет, — понятный ответ без трейсбека."""
    year_month = services.clock.month_key()
    await feed_cb(env, "admin:balance", ADMIN_ID)
    await feed_cb(env, f"admin:bal:user:{DRIVER_ID}", ADMIN_ID)
    await feed_cb(env, f"admin:bal:month:{DRIVER_ID}:{year_month}", ADMIN_ID)
    await feed_cb(env, f"admin:bal:field:{DRIVER_ID}:{year_month}:both", ADMIN_ID)
    assert session(env).contains("Показания спидометра на начало месяца")

    await feed(env, "12400", ADMIN_ID)
    assert session(env).contains("Остаток топлива в баке на начало месяца")
    await feed(env, "50", ADMIN_ID)

    text = session(env).last_text()
    assert "Данные месяца обновлены" in text
    assert "Смен в этом месяце нет" in text
    assert "Пересчитано смен: 0" in text
    data = await services.month_data.get(driver_account.id, year_month)
    assert data.odometer_start == pytest.approx(12400)
    assert data.start_balance == pytest.approx(50)


async def test_admin_balance_month_can_be_typed(env, services, driver_account) -> None:
    year_month = "2026-02"
    await feed_cb(env, "admin:balance", ADMIN_ID)
    await feed_cb(env, f"admin:bal:user:{DRIVER_ID}", ADMIN_ID)
    await feed(env, "13.2026", ADMIN_ID)  # некорректный месяц
    assert session(env).contains("Не понял формат месяца")
    await feed(env, "02.2026", ADMIN_ID)
    assert session(env).contains("Что изменить в данных месяца")
    await feed_cb(env, f"admin:bal:field:{DRIVER_ID}:{year_month}:start_balance", ADMIN_ID)
    await feed(env, "55", ADMIN_ID)
    assert session(env).contains("Данные месяца обновлены")
    assert await services.month_data.get_value(driver_account.id, year_month) == pytest.approx(55)


async def test_admin_cancel_stops_flow(env, services, driver_account) -> None:
    await feed_cb(env, "admin:balance", ADMIN_ID)
    await feed(env, "/cancel", ADMIN_ID)
    assert session(env).contains("Ввод отменён")
    # после отмены случайное число не меняет остаток
    await feed(env, "999", ADMIN_ID)
    assert await services.balances.get_value(driver_account.id, services.clock.month_key()) is None


async def test_stale_trip_callback_is_handled(env) -> None:
    await feed_cb(env, CB_TRIP_CONFIRM)  # FSM-состояния нет -> «кнопка устарела»
    answers = [c for c in session(env).calls if type(c).__name__ == "AnswerCallbackQuery"]
    assert answers


async def test_admin_callback_opens_stats(env) -> None:
    await feed_cb(env, CB_ADMIN_STATS, ADMIN_ID)
    assert session(env).contains("Статистика")
