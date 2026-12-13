"""Вывод сообщений через Loguru с маскированием токена."""

from contextlib import contextmanager

from .errors import ConfigError


class SafeLogger:
    """Маскирует секрет даже при случайном совпадении с частью пути."""

    def __init__(self, logger, token):
        self._logger = logger
        self._token = token

    def info(self, message):
        self._logger.info(message.replace(self._token, "***"))

    def error(self, message):
        self._logger.error(message.replace(self._token, "***"))


@contextmanager
def open_log(settings):
    from loguru import logger

    try:
        stream = settings.log_file.open("a", encoding="utf-8")
    except OSError:
        raise ConfigError(
            "Не удалось открыть LOG_FILE. Проверьте каталог и права записи."
        ) from None
    with stream:
        sink = logger.add(
            stream, level="INFO", diagnose=False,
            format=(
                "synchroniser {time:YYYY-MM-DD HH:mm:ss,SSS} {level} {message}"
            ),
        )
        try:
            yield SafeLogger(logger, settings.token)
        finally:
            logger.remove(sink)
