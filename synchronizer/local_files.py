"""Проверка локальных файлов без перехода по ссылкам."""

import hashlib
import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass

from .errors import SyncError
from .paths import check_name


@dataclass(frozen=True)
class LocalFile:
    modified: float
    version: tuple
    md5: str


@dataclass
class Snapshot:
    files: dict[str, LocalFile]
    names: set[str]
    directory: tuple
    complete: bool = True


def version(info):
    return (
        info.st_dev, info.st_ino, info.st_size,
        info.st_mtime_ns, info.st_ctime_ns,
    )


def is_link(info):
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(
        attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def directory_version(folder):
    info = os.lstat(folder)
    if is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise SyncError("Исходная папка заменена или стала ссылкой.")
    return version(info)


def regular_version(path):
    info = os.lstat(path)
    if is_link(info) or not stat.S_ISREG(info.st_mode):
        raise SyncError("Файл заменён или стал ссылкой.")
    return version(info)


@contextmanager
def open_regular(path):
    before = regular_version(path)
    with open(path, "rb") as stream:
        # На Windows lstat и fstat могут по-разному трактовать ctime.
        # Сравниваем ctime только между двумя вызовами одного вида.
        opened = version(os.fstat(stream.fileno()))
        if opened[:4] != before[:4]:
            raise SyncError("Файл изменился при открытии.")
        yield stream
        after = version(os.fstat(stream.fileno()))
        if after != opened or regular_version(path) != before:
            raise SyncError("Файл изменился во время чтения или отправки.")


def fingerprint(path):
    with open_regular(path) as stream:
        details = version(os.fstat(stream.fileno()))
        modified = os.path.getmtime(path)
        checksum = hashlib.md5(usedforsecurity=False)
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return LocalFile(modified, details, checksum.hexdigest())


def inspect_entry(path, snapshot):
    info = os.lstat(path)
    if is_link(info) or not stat.S_ISREG(info.st_mode):
        return
    name = check_name(path.name)
    if name.lower() in (".env", "config.ini") or info.st_nlink > 1:
        raise SyncError("Служебное имя или жёсткая ссылка в LOCAL_DIR.")
    snapshot.files[name] = fingerprint(path)


def scan(folder, identity, logger):
    directory = directory_version(folder)
    if directory[:2] != identity:
        raise SyncError("Исходная папка заменена. Проверьте LOCAL_DIR.")
    snapshot = Snapshot({}, set(os.listdir(folder)), directory)
    for name in sorted(snapshot.names):
        try:
            inspect_entry(folder / name, snapshot)
        except (OSError, SyncError) as error:
            snapshot.complete = False
            reason = str(error) if isinstance(error, SyncError) else (
                "проверьте доступ к файлу"
            )
            logger.error(f"Ошибка чтения {name!r} — {reason}")
    if directory_version(folder) != directory:
        raise SyncError("Состав локальной папки изменился при проверке.")
    return snapshot


def ensure_absent(path, directory):
    if directory_version(path.parent) != directory:
        raise SyncError("Состав папки изменился. Удаление отменено.")
    try:
        os.lstat(path)
    except FileNotFoundError:
        return
    raise SyncError("Локальное имя уже занято. Удаление отменено.")
