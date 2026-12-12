"""REST API Яндекс Диска. Серверные тексты и ссылки в ошибки не попадают."""

import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests

from .errors import ConfigError, SyncError
from .local_files import open_regular
from .paths import check_name, disk_folder


@dataclass(frozen=True)
class RemoteFile:
    modified: str
    md5: str | None


def retry_delay(value):
    """Retry-After допускает и секунды, и дату HTTP."""
    try:
        seconds = int(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
            seconds = int((when - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 0
    return max(0, min(seconds, 300))


def check_status(response, expected, folder=False):
    code = response.status_code
    if code in expected:
        return
    reasons = {
        400: "проверьте путь и параметры запроса",
        401: "отказ в авторизации, проверьте TOKEN",
        403: "проверьте права доступа и квоту Диска",
        404: "ресурс не найден",
        409: "конфликт имён или версий",
        413: "слишком большой файл",
        423: "операция временно запрещена",
        429: "слишком много запросов",
        507: "недостаточно места на Диске",
    }
    default = "сервер временно недоступен" if 500 <= code < 600 else (
        "неожиданный ответ сервера"
    )
    reason = reasons.get(code, default)
    if folder and code == 404:
        reason = "папка не найдена, проверьте REMOTE_DIR"
    if folder and code in (400, 401, 403, 404):
        raise ConfigError(f"Диск HTTP {code} — {reason}.")
    delay = retry_delay(response.headers.get("Retry-After", "0"))
    raise SyncError(f"Диск HTTP {code} — {reason}.", delay)


def read_json(response):
    try:
        data = response.json()
    except ValueError:
        raise SyncError("Некорректный JSON от Диска.") from None
    if not isinstance(data, dict):
        raise SyncError("Неожиданный формат ответа Диска.")
    return data


def upload_url(link):
    url = link.get("href")
    if not isinstance(url, str) or link.get("method") != "PUT":
        raise SyncError("Не получена ссылка для загрузки.")
    try:
        parsed = urlsplit(url)
        valid = (
            parsed.scheme == "https"
            and parsed.hostname is not None
            and parsed.hostname.endswith((".yandex.net", ".yandex.ru"))
            and parsed.username is None
            and parsed.port in (None, 443)
            and not link.get("templated")
            and "\\" not in url
        )
    except ValueError:
        valid = False
    if not valid:
        raise SyncError("Отклонена недоверенная ссылка для загрузки.")
    return url


def operation_path(link):
    href = link.get("href", "")
    match = re.fullmatch(
        r"https://cloud-api\.yandex\.net/v1/disk/operations"
        r"(?:/|\?id=)([a-zA-Z0-9_-]+)", str(href)
    )
    if not match:
        raise SyncError("Не получен адрес проверки операции.")
    return "/operations/" + match.group(1)


def parse_file(item):
    modified = item.get("modified")
    if not isinstance(modified, str) or not modified:
        raise SyncError("Не удалось проверить время файла.")
    if item.get("type") != "file":
        raise SyncError("Не удалось проверить тип или время файла.")
    checksum = item.get("md5")
    if not isinstance(checksum, str):
        return RemoteFile(modified, None)
    if not re.fullmatch("[a-fA-F0-9]{32}", checksum):
        return RemoteFile(modified, None)
    return RemoteFile(modified, checksum.lower())


def page_items(data, folder, offset, total):
    if data.get("type") == "file":
        raise ConfigError("REMOTE_DIR указывает на файл. Выберите папку.")
    page = data.get("_embedded")
    if data.get("type") != "dir" or data.get("path") != folder:
        raise SyncError("Не удалось проверить облачную папку.")
    if not isinstance(page, dict) or page.get("path") != folder:
        raise SyncError("Нет полного списка содержимого папки.")
    count = page.get("total")
    limit = page.get("limit")
    items = page.get("items")
    if type(count) is not int or type(limit) is not int or limit <= 0:
        raise SyncError("Неполные сведения о странице Диска.")
    if type(page.get("offset")) is not int or page["offset"] != offset:
        raise SyncError("Неверное смещение страницы Диска.")
    if total not in (None, count):
        raise SyncError("Список Диска изменился при чтении страниц.")
    if not isinstance(items, list) or len(items) != min(limit, count - offset):
        raise SyncError("Получена неполная страница Диска.")
    return items, count


class YandexDisk:
    def __init__(self, token, folder, session=None):
        self.folder = disk_folder(folder)
        self._session = session or requests.Session()
        self._session.trust_env = False
        self._token = token
        self._listed = {}

    def close(self):
        self._session.close()

    def _request(self, method, url, expected, *, folder=False, **kwargs):
        try:
            response = self._session.request(
                method, url, allow_redirects=False, timeout=(5, 60), **kwargs
            )
        except requests.Timeout:
            raise SyncError("Истекло время ожидания ответа Диска.") from None
        except (requests.RequestException, ValueError):
            raise SyncError("Ошибка соединения с Диском.") from None
        check_status(response, expected, folder)
        return response

    def _api(self, path, params=None, *, delete=False, folder=False):
        return self._request(
            "DELETE" if delete else "GET",
            "https://cloud-api.yandex.net/v1/disk" + path,
            (204, 202) if delete else (200,),
            params=params, folder=folder,
            headers={
                "Authorization": "OAuth " + self._token,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )

    def _path(self, name):
        return self.folder + "/" + check_name(name)

    def _collect(self, items, seen, files):
        for item in items:
            self._add_item(item, seen, files)

    def _add_item(self, item, seen, files):
        if not isinstance(item, dict):
            raise SyncError("Повреждены сведения о ресурсе.")
        name = check_name(item.get("name"))
        if name in seen or item.get("path") != self._path(name):
            raise SyncError("Повтор ресурса или неверный путь на Диске.")
        seen.add(name)
        if item.get("type") == "dir":
            return
        files[name] = parse_file(item)

    def get_info(self):
        """Словарь имя → время изменения и MD5. Папки учитываем в offset."""
        total = None
        seen = set()
        files = {}
        self._listed = {}
        while total is None or len(seen) < total:
            params = {
                "path": self.folder, "offset": len(seen),
                "limit": 100, "sort": "name",
            }
            data = read_json(self._api("/resources", params, folder=True))
            items, total = page_items(data, self.folder, len(seen), total)
            self._collect(items, seen, files)
        self._listed = files.copy()
        return files

    def _finished(self, path):
        status = read_json(self._api(path)).get("status")
        if status not in ("in-progress", "success"):
            raise SyncError("Диск не подтвердил операцию.")
        return status == "success"

    def _confirm(self, path):
        if self._finished(path):
            return
        time.sleep(1)
        if self._finished(path):
            return
        raise SyncError("Диск ещё выполняет операцию. Нужна новая сверка.")

    def _upload(self, path, overwrite):
        name = os.path.basename(path)
        params = {"path": self._path(name), "overwrite": overwrite}
        link = read_json(self._api("/resources/upload", params))
        with open_regular(path) as stream:
            # Для файла нулевого размера не нужен Transfer-Encoding: chunked.
            content = stream if os.fstat(stream.fileno()).st_size else b""
            result = self._request(
                "PUT", upload_url(link), (201, 202), data=content
            )
        if result.status_code == 201:
            return
        operation = link.get("operation_id")
        if not isinstance(operation, str) or not re.fullmatch(
            "[a-zA-Z0-9_-]+", operation
        ):
            raise SyncError("Загрузка ещё не подтверждена Диском.")
        self._confirm("/operations/" + operation)

    def load(self, path):
        self._upload(path, "false")

    def reload(self, path):
        self._upload(path, "true")

    def delete(self, filename):
        """Проверяем тип повторно и требуем совпадения MD5 на сервере."""
        path = self._path(filename)
        item = read_json(self._api("/resources", {"path": path}))
        if item.get("path") != path or item.get("name") != filename:
            raise SyncError("Диск вернул другой ресурс.")
        current = parse_file(item)
        if not current.md5 or self._listed.get(filename, current) != current:
            raise SyncError("Версия файла на Диске не подтверждена.")
        params = {
            "path": path, "permanently": "false", "md5": current.md5,
        }
        result = self._api("/resources", params, delete=True)
        if result.status_code == 202:
            self._confirm(operation_path(read_json(result)))
