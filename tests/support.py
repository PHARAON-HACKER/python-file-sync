"""Файлы стенда живут только внутри временной папки проекта."""

import hashlib
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path


def platform_installed():
    return bool(find_spec("dotenv") and find_spec("loguru"))


def md5(content):
    return hashlib.md5(content, usedforsecurity=False).hexdigest()


def temporary_folder():
    parent = Path(__file__).resolve().parents[1] / ".local"
    parent.mkdir(exist_ok=True)
    return tempfile.TemporaryDirectory(dir=parent)


def write_config(root, legacy=True, **updates):
    values = {
        "LOCAL_DIR": "Локальные файлы",
        "REMOTE_DIR": "/Тест Диска",
        "TOKEN": "local-test-value",
        "INTERVAL": "5",
        "LOG_FILE": "sync.log",
    }
    values.update(updates)
    lines = ["[sync]"] if legacy else []
    lines.extend(f"{k}={v}" for k, v in values.items() if v is not None)
    path = root / ("config.ini" if legacy else ".env")
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    return path


class FolderTest(unittest.TestCase):
    def setUp(self):
        temporary = temporary_folder()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.folder = self.root / "Локальные файлы"
        self.folder.mkdir()

    def write(self, name, data=b"abc"):
        path = self.folder / name
        path.write_bytes(data)
        return path
