"""Валидация пользовательского ввода.

Принимает и точку, и запятую как десятичный разделитель, а также пробелы
(включая неразрывные). Возвращает готовый русский текст ошибки, чтобы
хэндлер мог повторно спросить только неверное поле, не сбрасывая диалог.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.constants import MAX_INPUT_LENGTH
from app.services.calculation import round2d, round3d

# Разрешаем «12», «12,5», «.5», «-3.75»; остальное отсекаем.
_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)$")
_MONTH_RE = re.compile(r"^(\d{1,2})[./-](\d{4})$")
_ISO_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")

ERR_NOT_A_NUMBER = (
    "⚠️ Не удалось распознать число.\n"
    "Введите значение, например {example} (можно через точку или запятую)."
)
ERR_TOO_LARGE = "⚠️ Слишком большое значение. Проверьте ввод."
ERR_NEGATIVE = "⚠️ Значение не может быть отрицательным. Введите {example}."
ERR_ZERO_OR_LESS = "⚠️ Значение должно быть больше нуля. Введите {example}."
ERR_END_LESS_START = (
    "⚠️ Показания на конец смены должны быть не меньше показаний на начало месяца "
    "({start} км). Введите другое значение."
)
ERR_BAD_MONTH = (
    "⚠️ Не понял формат месяца. Введите ММ.ГГГГ, например {example}, "
    "или выберите месяц кнопкой."
)


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Результат разбора/проверки одного числового поля."""

    value: Decimal | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.value is not None


@dataclass(frozen=True, slots=True)
class MonthResult:
    """Результат разбора месяца в формате 'YYYY-MM'."""

    year_month: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.year_month is not None


def normalize(raw: Any) -> str:
    """Убирает обычные и неразрывные пробелы."""
    if raw is None:
        return ""
    text = str(raw).strip()
    for ch in ("\u00a0", "\u2009", "\u202f", " ", "\t", "\n", "\r", "'", "`"):
        text = text.replace(ch, "")
    return text


def parse_decimal(raw: Any, *, example: str = "120.5") -> ParseResult:
    """Базовый разбор числа: точка или запятая, необязательный знак."""
    text = normalize(raw)
    if not text:
        return ParseResult(error=ERR_NOT_A_NUMBER.format(example=example))
    if len(text) > MAX_INPUT_LENGTH:
        return ParseResult(error=ERR_TOO_LARGE)
    if not _NUMBER_RE.match(text):
        return ParseResult(error=ERR_NOT_A_NUMBER.format(example=example))
    try:
        value = Decimal(text.replace(",", "."))
    except InvalidOperation:  # pragma: no cover - регулярка уже отсекает мусор
        return ParseResult(error=ERR_NOT_A_NUMBER.format(example=example))
    return ParseResult(value=value)


def _check_range(
    result: ParseResult,
    *,
    minimum: Decimal | None,
    example: str,
    exclusive: bool = False,
    decimals: int = 2,
) -> ParseResult:
    if not result.ok or result.value is None:
        return result
    # Литровые поля (decimals=3) сохраняют три знака, пробег и расход — два.
    value = round3d(result.value) if decimals == 3 else round2d(result.value)
    if minimum is not None:
        if exclusive and value <= minimum:
            return ParseResult(error=ERR_ZERO_OR_LESS.format(example=example))
        if not exclusive and value < minimum:
            return ParseResult(error=ERR_NEGATIVE.format(example=example))
    return ParseResult(value=value)


def validate_month_start_balance(raw: Any) -> ParseResult:
    """Остаток топлива в баке на начало месяца: >= 0, литры — 3 знака."""
    return _check_range(
        parse_decimal(raw, example="150"),
        minimum=Decimal("0"),
        example="150",
        decimals=3,
    )


# Новое имя того же правила (данные месяца)
def validate_start_balance(raw: Any) -> ParseResult:
    """Остаток топлива в баке на начало месяца: >= 0."""
    return validate_month_start_balance(raw)


def validate_start_odometer(raw: Any) -> ParseResult:
    """ДЕПРЕКЕЙТ (старая модель): показания на начало смены: >= 0."""
    return _check_range(
        parse_decimal(raw, example="12450"),
        minimum=Decimal("0"),
        example="12450",
    )


def validate_odometer_start(raw: Any) -> ParseResult:
    """Показания спидометра на начало месяца: >= 0."""
    return _check_range(
        parse_decimal(raw, example="12400"),
        minimum=Decimal("0"),
        example="12400",
    )


def validate_end_odometer(raw: Any, odometer_start: Any) -> ParseResult:
    """Показания на конец смены: >= 0 и >= показаний на начало месяца."""
    parsed = _check_range(
        parse_decimal(raw, example="12530"),
        minimum=Decimal("0"),
        example="12530",
    )
    if not parsed.ok:
        return parsed
    start = parse_decimal(odometer_start, example="12400")
    if start.ok and start.value is not None and parsed.value is not None:
        start_value = round2d(start.value)
        if parsed.value < start_value:
            pretty = f"{start_value.quantize(Decimal('0.01'))}".replace(".", ",")
            return ParseResult(error=ERR_END_LESS_START.format(start=pretty))
    return parsed


# Новое имя (одометр конца смены сравнивается с началом месяца)
def validate_odometer_end(raw: Any, odometer_start: Any) -> ParseResult:
    """Показания спидометра на конец смены: >= odometer_start месяца."""
    return validate_end_odometer(raw, odometer_start)


def validate_fuel_per_100km(raw: Any) -> ParseResult:
    """Расход на 100 км: строго > 0."""
    return _check_range(
        parse_decimal(raw, example="14.5"),
        minimum=Decimal("0"),
        exclusive=True,
        example="14.5",
    )


def validate_received_fuel(raw: Any) -> ParseResult:
    """Полученное за смену топливо: >= 0, литры — 3 знака."""
    return _check_range(
        parse_decimal(raw, example="40"),
        minimum=Decimal("0"),
        example="40",
        decimals=3,
    )


def parse_month(raw: Any) -> MonthResult:
    """Разбирает «ММ.ГГГГ» / «ММ-ГГГГ» / «ГГГГ-ММ» -> 'YYYY-MM'."""
    text = normalize(raw)
    if not text or len(text) > MAX_INPUT_LENGTH:
        return MonthResult(error=ERR_BAD_MONTH.format(example="05.2026"))
    year = month = 0
    match = _MONTH_RE.match(text)
    if match:
        month, year = int(match.group(1)), int(match.group(2))
    else:
        match = _ISO_MONTH_RE.match(text)
        if not match:
            return MonthResult(error=ERR_BAD_MONTH.format(example="05.2026"))
        year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        return MonthResult(error=ERR_BAD_MONTH.format(example="05.2026"))
    try:
        date(year, month, 1)
    except ValueError:  # pragma: no cover
        return MonthResult(error=ERR_BAD_MONTH.format(example="05.2026"))
    return MonthResult(year_month=f"{year:04d}-{month:02d}")


__all__ = [
    "ERR_BAD_MONTH",
    "ERR_END_LESS_START",
    "ERR_NEGATIVE",
    "ERR_NOT_A_NUMBER",
    "ERR_TOO_LARGE",
    "ERR_ZERO_OR_LESS",
    "MonthResult",
    "ParseResult",
    "normalize",
    "parse_decimal",
    "parse_month",
    "validate_end_odometer",
    "validate_fuel_per_100km",
    "validate_month_start_balance",
    "validate_odometer_end",
    "validate_odometer_start",
    "validate_received_fuel",
    "validate_start_balance",
    "validate_start_odometer",
]
