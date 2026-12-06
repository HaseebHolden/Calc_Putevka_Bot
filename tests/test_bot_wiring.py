"""Тесты сборки бота: роутеры, их порядок, фильтр «только личка».

Важно: во всех тестах используется фейковая сессия (make_bot), чтобы
ни один тест не обращался к Telegram API.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from aiogram.types import Update

from app.bot import DRIVER_COMMANDS, build, create_bot, create_dispatcher, setup_logging
from app.constants import BTN_ADMIN_PANEL
from app.exceptions import ConfigError
from tests.conftest import ADMIN_ID, make_bot, message_payload


def test_create_bot_reads_token_from_config(config: Any) -> None:
    bot = create_bot(config)
    assert bot.token == config.bot_token


def test_create_bot_rejects_malformed_token(config: Any) -> None:
    broken = dataclasses.replace(config, bot_token="123:not a valid token!")
    with pytest.raises(ConfigError):
        create_bot(broken)


def test_dispatcher_has_four_routers_and_guards_last(config: Any, services: Any) -> None:
    dp = create_dispatcher(config, services)
    assert [router.name for router in dp.sub_routers] == ["common", "driver", "admin", "guards"]


def test_dispatcher_limits_updates_to_private_chats(config: Any, services: Any) -> None:
    dp = create_dispatcher(config, services)
    assert dp.message._handler.filters, "должен быть корневой фильтр чата"


async def test_group_message_is_ignored(config: Any, services: Any) -> None:
    dp = create_dispatcher(config, services)
    bot = make_bot()
    payload = message_payload("/start")
    payload["chat"] = {"id": -100123, "type": "group", "title": "Парк"}
    await dp.feed_update(bot, Update(update_id=1, message=payload))
    assert bot.session.calls == []


async def test_admin_sees_admin_button_and_driver_does_not(config: Any, services: Any) -> None:
    dp = create_dispatcher(config, services)
    bot = make_bot()
    await dp.feed_update(bot, Update(update_id=1, message=message_payload("/start", 555)))
    await dp.feed_update(bot, Update(update_id=2, message=message_payload("/start", ADMIN_ID)))

    keyboards = [call.reply_markup for call in bot.session.calls if getattr(call, "reply_markup", None)]
    assert len(keyboards) == 2
    driver_labels = [button.text for row in keyboards[0].keyboard for button in row]
    admin_labels = [button.text for row in keyboards[1].keyboard for button in row]
    assert BTN_ADMIN_PANEL not in driver_labels
    assert BTN_ADMIN_PANEL in admin_labels


async def test_build_returns_ready_stack(config: Any, db: Any) -> None:
    bot, dp, services = build(config, db)
    assert bot.id > 0
    assert len(dp.sub_routers) == 4
    assert services.trip_service is not None and services.admin_service is not None


def test_driver_commands_declared() -> None:
    commands = [name for name, _ in DRIVER_COMMANDS]
    assert set(commands) >= {"start", "new_trip", "my_trips", "current", "help", "cancel"}
    # /balance — рабочий алиас, но в меню Telegram его больше нет (устарел)
    assert "balance" not in commands


def test_current_and_balance_are_known_commands() -> None:
    from app.constants import CMD_BALANCE, CMD_CURRENT

    assert CMD_CURRENT == "current"
    assert CMD_BALANCE == "balance"



def test_setup_logging_accepts_unknown_level() -> None:
    setup_logging("INFO")
    setup_logging("что-то непонятное")  # не падает, включает INFO
