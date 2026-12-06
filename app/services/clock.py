"""Время по часовому поясу проекта.

Вынесено в отдельный сервис, чтобы:
  • «текущий месяц» и дата смены считались в одной таймзоне (TIMEZONE в .env);
  • тесты могли подставить фиксированную дату (FixedClock).

На Windows IANA-база часовых поясов отсутствует, поэтому в requirements.txt
есть пакет ``tzdata``; если зона всё равно недоступна — Clock деградирует до
UTC с предупреждением, а не роняет бота.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone as dt_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

logger = logging.getLogger(__name__)


def resolve_timezone(name: str):
    """Возвращает tzinfo для имени IANA; при недоступности — UTC с предупреждением."""
    if name in ("UTC", "utc"):
        return dt_timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        known = sorted(available_timezones())
        logger.warning(
            "Часовая зона %r недоступна (TIMEZONE). Установите пакет tzdata. "
            "Доступные примеры: %s. Работаю в UTC.",
            name,
            ", ".join(known[:5]),
        )
        return dt_timezone.utc


class Clock:
    """Часы с фиксированным часовым поясом (по умолчанию — из config)."""

    def __init__(self, timezone: str = "Europe/Moscow", *, fixed: datetime | None = None) -> None:
        self.timezone = timezone
        self.tz = resolve_timezone(timezone)
        self.fixed = fixed.astimezone(self.tz) if fixed and fixed.tzinfo else fixed

    # ------------------------------------------------------------------ время
    def now(self) -> datetime:
        if self.fixed is not None:
            return self.fixed
        return datetime.now(self.tz)

    def month_key(self, moment: datetime | None = None) -> str:
        """'YYYY-MM' для текущего (или переданного) момента."""
        moment = moment or self.now()
        return f"{moment.year:04d}-{moment.month:02d}"

    # ------------------------------------------------------------- месяцы
    @staticmethod
    def shift_month(year_month: str, months_back: int = 1) -> str:
        """Смещает 'YYYY-MM' на N месяцев назад (можно отрицательный шаг)."""
        year, month = (int(part) for part in year_month.split("-")[:2])
        total = year * 12 + (month - 1) - months_back
        return f"{total // 12:04d}-{total % 12 + 1:02d}"

    def recent_months(self, count: int = 6, *, anchor: str | None = None) -> list[str]:
        """Список месяцев от текущего к прошлым: ['2026-05', '2026-04', ...]."""
        start = anchor or self.month_key()
        return [self.shift_month(start, back) for back in range(max(count, 1))]

    @staticmethod
    def month_title(year_month: str) -> str:
        """'2026-05' -> 'май 2026' (именительный падеж)."""
        names = (
            "январь", "февраль", "март", "апрель", "май", "июнь",
            "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
        )
        try:
            year, month = (int(part) for part in year_month.split("-")[:2])
            return f"{names[month - 1]} {year}"
        except (ValueError, IndexError):
            return year_month


__all__ = ["Clock", "resolve_timezone"]
