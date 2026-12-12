"""Оба адаптера записывают строки в UTF-8 и выводят их на консоль."""

import logging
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
def standard_logger(stream):
    logger = logging.Logger("synchroniser", level=logging.INFO)
    formatter = logging.Formatter(
        "%(name)s %(asctime)s %(levelname)s %(message)s"
    )
    for handler in (logging.StreamHandler(stream), logging.StreamHandler()):
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    try:
        yield logger
    finally:
        for handler in logger.handlers[:]:
            logger.removeHandler(handler)
            handler.close()


@contextmanager
def platform_logger(stream):
    from loguru import logger

    sink = logger.add(
        stream, level="INFO", diagnose=False,
        format=(
            "synchroniser {time:YYYY-MM-DD HH:mm:ss,SSS} {level} {message}"
        ),
    )
    try:
        yield logger
    finally:
        logger.remove(sink)


@contextmanager
def open_log(settings):
    try:
        stream = settings.log_file.open("a", encoding="utf-8")
    except OSError:
        raise ConfigError(
            "Не удалось открыть LOG_FILE. Проверьте каталог и права записи."
        ) from None
    adapter = standard_logger if settings.legacy else platform_logger
    with stream, adapter(stream) as logger:
        yield SafeLogger(logger, settings.token)
