"""Воспроизводимая демонстрация без учётной записи и выхода в интернет."""

import argparse
import os
from pathlib import Path
from unittest.mock import patch

from main import main
from tests.http_stand import local_disk
from tests.support import temporary_folder, write_config


def verify(server, expected, message):
    if server.files != expected:
        raise AssertionError(f"Содержимое стенда отличается — {message}")
    print(f"  OK   {message}")
    server.events.clear()


def scenario(folder, server):
    report = folder / "Отчёт 1.txt"
    report.write_bytes(b"v01")
    (folder / "копия.txt").write_bytes(b"same")
    server.files = {
        "Отчёт 1.txt": b"old", "копия.txt": b"same", "лишний.txt": b"x",
    }
    expected = {"Отчёт 1.txt": b"v01", "копия.txt": b"same"}
    yield
    verify(server, expected, "Первая сверка. Версия заменена, лишний удалён.")
    yield
    if server.events:
        raise AssertionError("Лишний запрос на запись")
    verify(server, expected, "Повторная сверка без записи.")
    empty = folder / "пустой.txt"
    empty.touch()
    expected[empty.name] = b""
    yield
    verify(server, expected, "Новый пустой файл загружен.")
    modified = report.stat().st_mtime_ns
    report.write_bytes(b"v02")
    os.utime(report, ns=(modified, modified))
    server.failure = "disconnect"
    yield
    verify(server, expected, "Обрыв связи. На стенде осталась версия v01.")
    server.failure = 503
    yield
    verify(server, expected, "HTTP 503. Перезапись отложена.")
    expected[report.name] = b"v02"
    yield
    verify(
        server, expected, "Связь восстановлена. Версия v02 при том же mtime."
    )
    empty.unlink()
    del expected[empty.name]
    yield
    verify(server, expected, "Удалённый локально файл убран со стенда.")
    print(
        "  OK   Все семь циклов проверены. Остановка через KeyboardInterrupt."
    )
    raise KeyboardInterrupt


def run_demo(legacy):
    mode = "config.ini + logging" if legacy else ".env + loguru"
    print(f"Локальный HTTP-стенд 127.0.0.1  /  {mode}")
    with temporary_folder() as directory, local_disk() as server:
        root = Path(directory)
        folder = root / "Локальные файлы"
        folder.mkdir()
        config = write_config(root, legacy)
        steps = scenario(folder, server)
        next(steps)
        with patch("synchronizer.sync.time.sleep", lambda _: next(steps)):
            result = main(["--config", str(config)])
        if result != 0:
            raise RuntimeError("Демонстрация прервана.")
        log = (root / "sync.log").read_text(encoding="utf-8")
        print("\nЖурнал запуска (корень временной папки скрыт)")
        print(log.replace(str(root), "<temp>"), end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy", action="store_true", help="режим DOCX")
    run_demo(parser.parse_args().legacy)
