"""Единый цикл зеркалирования. Каждая попытка начинает с полной сверки."""

import time

from .errors import ConfigError, SyncError
from .local_files import (
    directory_version,
    ensure_absent,
    fingerprint,
    scan,
)


class Synchronizer:
    def __init__(self, folder, disk, logger, dry_run=False):
        self.folder = folder
        self.disk = disk
        self.logger = logger
        self.dry_run = dry_run
        self.started = False
        self.delay = 0
        try:
            self.identity = directory_version(folder)[:2]
        except (OSError, SyncError):
            raise ConfigError("Проверьте доступ к LOCAL_DIR.") from None

    def _error(self, action, error):
        detail = "Проверьте доступ к локальным файлам."
        if isinstance(error, (SyncError, ConfigError)):
            detail = str(error)
        self.delay = max(self.delay, getattr(error, "retry_after", 0))
        self.logger.error(f"{action} — {detail}")

    def _file_error(self, action, error):
        delay = getattr(error, "retry_after", 0)
        if delay:
            raise SyncError(f"{action} — {error}", delay) from None
        self._error(action, error)

    def _transfer(self, path, local, remote):
        exists = path.name in remote
        if exists and not remote[path.name].md5:
            raise SyncError("У файла на Диске нет достоверной суммы MD5.")
        if exists and local.md5 == remote[path.name].md5:
            return
        if self.dry_run:
            verb = "обновить" if exists else "загрузить"
            self.logger.info(f"План — {verb} {path.name!r}.")
            return
        if fingerprint(path) != local:
            raise SyncError("Файл изменился до отправки.")
        send = self.disk.reload if exists else self.disk.load
        send(path)
        if fingerprint(path) != local:
            raise SyncError("Файл изменился при отправке. Нужна сверка.")
        verb = "обновлён" if exists else "загружен"
        self.logger.info(f"Файл {path.name!r} успешно {verb}.")

    def _transfer_all(self, files, remote):
        success = True
        for name, local in files.items():
            try:
                self._transfer(self.folder / name, local, remote)
            except (OSError, SyncError) as error:
                action = f"Не удалось синхронизировать {name!r}"
                self._file_error(action, error)
                success = False
        return success

    def _remove(self, name, directory):
        ensure_absent(self.folder / name, directory)
        if self.dry_run:
            self.logger.info(f"План — переместить в корзину {name!r}.")
            return
        self.disk.delete(name)
        self.logger.info(f"Файл {name!r} успешно удалён в корзину.")

    def _remove_all(self, names, snapshot):
        if not names:
            return True
        if scan(self.folder, self.identity, self.logger) != snapshot:
            raise SyncError("Локальные данные изменились. Удаление отменено.")
        success = True
        for name in sorted(names):
            try:
                self._remove(name, snapshot.directory)
            except (OSError, SyncError) as error:
                self._file_error(f"Не удалось удалить {name!r}", error)
                success = False
        return success

    def _sync(self):
        local = scan(self.folder, self.identity, self.logger)
        remote = self.disk.get_info()
        self.started = True
        sent = self._transfer_all(local.files, remote)
        if any(not item.md5 for item in remote.values()):
            raise SyncError("Нет MD5 в списке Диска. Удаление отложено.")
        if not local.complete or not sent:
            self.logger.error("Неполная сверка. Удаление отложено.")
            return False
        return self._remove_all(remote.keys() - local.names, local)

    def sync_once(self):
        self.delay = 0
        try:
            return self._sync()
        except ConfigError as error:
            if not self.started:
                raise
            self._error("Облачная папка недоступна", error)
        except (OSError, SyncError) as error:
            self._error("Сверка прервана", error)
        return False

    def run(self, interval, sleep=None):
        wait = sleep or time.sleep
        while True:
            self.sync_once()
            wait(max(interval, self.delay))
