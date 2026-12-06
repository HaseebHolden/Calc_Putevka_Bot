"""ДЕПРЕКЕЙТ: совместимость со старым импортом ``MonthBalancesRepository``.

После миграции 001 данные месяца живут в таблице ``month_data``
(``app/db/repositories/month_data.py``). Этот модуль оставлен только чтобы
существующие импорты не сломались; новая кода должна использовать
``MonthDataRepository``.
"""

from __future__ import annotations

from app.db.repositories.month_data import MonthDataRepository

# Таблица и класс переименованы миграцией 001: month_balances -> month_data
MonthBalancesRepository = MonthDataRepository

__all__ = ["MonthBalancesRepository"]
