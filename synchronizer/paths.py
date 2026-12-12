"""Пути Диска всегда используют прямой слеш, в том числе на Windows."""

from .errors import ConfigError, SyncError


def check_name(name):
    if not isinstance(name, str) or name in ("", ".", ".."):
        raise SyncError("Некорректное имя файла или папки.")
    if any(char in name for char in "/\\:\x00\r\n"):
        raise SyncError("Недопустимый символ в имени файла или папки.")
    if not name.isprintable() or not name.strip():
        raise SyncError("Недопустимое имя файла или папки.")
    return name


def disk_folder(value):
    path = value.removeprefix("disk:") if value.startswith("disk:/") else value
    path = path.removeprefix("/")
    parts = path.removesuffix("/").split("/")
    try:
        return "disk:/" + "/".join(map(check_name, parts))
    except SyncError:
        raise ConfigError(
            "REMOTE_DIR должна указывать на отдельную папку, например "
            "/skillbox-sync-test. Проверьте разделители и имя."
        ) from None
