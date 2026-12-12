"""Два формата настроек, единая проверка значений."""

import configparser
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ConfigError
from .paths import disk_folder


@dataclass(frozen=True)
class Settings:
    local_dir: Path
    remote_dir: str
    token: str = field(repr=False)
    interval: int
    log_file: Path
    legacy: bool


def read_config(path, legacy):
    with path.open(encoding="utf-8-sig") as stream:
        if legacy:
            parser = configparser.ConfigParser(interpolation=None)
            parser.read_file(stream)
            return parser["sync"]
        from dotenv import dotenv_values

        return dotenv_values(stream=stream, interpolate=False)


def required(values, key):
    value = (values.get(key) or "").strip()
    if not value or "\x00" in value or "\n" in value or "\r" in value:
        raise ConfigError(f"Укажите значение {key} в одной строке.")
    return value


def period(value):
    if not value.isdecimal() or len(value) > 9 or int(value) < 1:
        raise ConfigError("INTERVAL должен быть целым числом секунд от 1.")
    return int(value)


def validate_paths(source, config, log):
    if not source.is_dir():
        raise ConfigError("Папка LOCAL_DIR недоступна. Проверьте путь.")
    if source.is_symlink() or source.is_junction():
        raise ConfigError("Укажите в LOCAL_DIR саму папку, без ссылки.")
    folder = source.resolve(strict=True)
    project = Path(__file__).resolve().parents[1]
    reserved = ("tests", ".local", "demo", "materials", ".git")
    if any((project / name).is_relative_to(folder) for name in reserved):
        raise ConfigError("Выберите отдельную папку без файлов проекта.")
    paths = (config, log, config.resolve(), log.resolve())
    if any(path.is_relative_to(folder) for path in paths):
        raise ConfigError(
            "Храните конфигурацию и LOG_FILE за пределами LOCAL_DIR."
        )
    if log.resolve() == config.resolve() or log.name.lower().endswith(
        (".env", ".ini")
    ):
        raise ConfigError("Выберите отдельный LOG_FILE для журнала.")
    if log.exists() and (not log.is_file() or log.stat().st_nlink > 1):
        raise ConfigError("Для LOG_FILE нужен отдельный обычный файл.")


def load_settings(filename=".env"):
    path = Path(filename).absolute()
    legacy = path.name.lower().endswith(".ini")
    if not legacy and not path.name.lower().endswith(".env"):
        raise ConfigError("Используйте файл .env или .ini.")
    try:
        values = read_config(path, legacy)
    except (OSError, UnicodeError, configparser.Error, KeyError):
        raise ConfigError(
            "Проверьте наличие и формат файла настроек (UTF-8), "
            "для INI нужна секция [sync]."
        ) from None
    token = required(values, "TOKEN")
    if not token.isascii() or not token.isprintable() or " " in token:
        raise ConfigError("Укажите TOKEN без пробелов и префикса OAuth.")
    source = path.parent / required(values, "LOCAL_DIR")
    log = path.parent / required(values, "LOG_FILE")
    try:
        validate_paths(source, path, log)
        source = source.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ConfigError("Проверьте пути LOCAL_DIR и LOG_FILE.") from None
    return Settings(
        source, disk_folder(required(values, "REMOTE_DIR")), token,
        period(required(values, "INTERVAL")), log, legacy,
    )
