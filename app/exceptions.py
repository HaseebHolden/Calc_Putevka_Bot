"""Исключения приложения."""

from __future__ import annotations


class AppError(Exception):
    """Базовое исключение приложения."""


class ConfigError(AppError):
    """Ошибка конфигурации / переменных окружения."""


class DatabaseError(AppError):
    """Ошибка слоя доступа к данным."""


class ValidationError(AppError):
    """Некорректный ввод пользователя."""


class CalculationError(AppError):
    """Невозможно выполнить расчёт (несовместимые значения)."""


class AccessDeniedError(AppError):
    """Обращение к админ-функции без прав администратора."""

    def __init__(self, message: str = "Недостаточно прав") -> None:
        super().__init__(message)


class UserNotFoundError(AppError):
    """Пользователь не найден в базе данных."""


class NotFoundError(AppError):
    """Запись не найдена."""
