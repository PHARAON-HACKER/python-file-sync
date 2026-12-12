"""Сообщения этих исключений можно показывать пользователю."""


class ConfigError(Exception):
    """Для запуска нужно изменить настройки или подготовить папки."""


class SyncError(Exception):
    """При следующей сверке можно повторить попытку."""

    def __init__(self, message, retry_after=0):
        super().__init__(message)
        self.retry_after = retry_after
