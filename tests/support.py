"""Файлы стенда живут только внутри временной папки проекта."""

import hashlib
import tempfile
import unittest
from pathlib import Path


def md5(content):
    return hashlib.md5(content, usedforsecurity=False).hexdigest()


def temporary_folder():
    parent = Path(__file__).resolve().parents[1] / ".local"
    parent.mkdir(exist_ok=True)
    return tempfile.TemporaryDirectory(dir=parent)


def write_config(root, **updates):
    values = {
        "LOCAL_DIR": "Локальные файлы",
        "REMOTE_DIR": "/Тест Диска",
        "TOKEN": "local-test-value",
        "INTERVAL": "5",
        "LOG_FILE": "sync.log",
    }
    values.update(updates)
    lines = (
        f"{key}={value}" for key, value in values.items() if value is not None
    )
    path = root / ".env"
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
