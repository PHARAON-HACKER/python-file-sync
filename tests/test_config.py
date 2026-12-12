import io
import sys
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from main import main
from synchronizer.config import load_settings
from synchronizer.errors import ConfigError
from synchronizer.logging_setup import open_log
from tests.support import FolderTest, platform_installed, write_config


class ConfigurationTests(FolderTest):
    def check_valid(self, legacy):
        config = write_config(self.root, legacy, LOG_FILE="Файл 100%.log")
        settings = load_settings(config)
        self.assertEqual(settings.local_dir, self.folder)
        self.assertEqual(settings.remote_dir, "disk:/Тест Диска")
        self.assertEqual(settings.interval, 5)
        self.assertEqual(settings.legacy, legacy)
        self.assertNotIn(settings.token, repr(settings))
        with open_log(settings) as logger:
            logger.info("Начало")
            logger.error(f"Ошибка {settings.token}")
        log = settings.log_file.read_text(encoding="utf-8")
        self.assertRegex(log, r"synchroniser \d{4}-\d\d-\d\d .+ INFO Начало")
        self.assertIn("ERROR Ошибка", log)
        self.assertNotIn(settings.token, log)
        self.assertEqual(settings.log_file.name, "Файл 100%.log")

    def test_ini_without_optional_imports(self):
        with patch.dict(sys.modules, {"dotenv": None, "loguru": None}):
            self.check_valid(True)

    @unittest.skipUnless(platform_installed(), "Только окружение платформы")
    def test_env(self):
        self.check_valid(False)

    def check_missing(self, legacy):
        fields = ("TOKEN", "INTERVAL", "REMOTE_DIR", "LOCAL_DIR", "LOG_FILE")
        for key in fields:
            config = write_config(self.root, legacy, **{key: None})
            with self.subTest(key=key), self.assertRaisesRegex(
                ConfigError, key
            ):
                load_settings(config)

    def test_ini_missing(self):
        self.check_missing(True)

    @unittest.skipUnless(platform_installed(), "Только окружение платформы")
    def test_env_missing(self):
        self.check_missing(False)

    def test_invalid_period(self):
        for value in ("0", "-1", "", "1.5", "inf", "утро", "9" * 100):
            path = write_config(self.root, INTERVAL=value)
            with self.subTest(value=value), self.assertRaisesRegex(
                ConfigError, "INTERVAL"
            ):
                load_settings(path)

    def test_unreadable_or_bad_syntax(self):
        path = self.root / "config.ini"
        with self.assertRaises(ConfigError):
            load_settings(path)
        for text in ("[other]", "[", "TOKEN=bad", "[sync]\na=1\na=2"):
            path.write_text(text, encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_settings(path)

    def test_missing_source_is_not_created(self):
        config = write_config(self.root, LOCAL_DIR="нет папки")
        with self.assertRaisesRegex(ConfigError, "LOCAL_DIR"):
            load_settings(config)
        self.assertFalse((self.root / "нет папки").exists())

    def test_log_and_config_separated(self):
        for name in ("config.ini", ".env", "Локальные файлы/log.txt"):
            path = write_config(self.root, LOG_FILE=name)
            with self.assertRaises(ConfigError):
                load_settings(path)
        path = write_config(self.folder, LOCAL_DIR=".", LOG_FILE="../out")
        with self.assertRaises(ConfigError):
            load_settings(path)

    def test_bad_log_path_and_empty_token_stop_before_http(self):
        with patch("main.YandexDisk") as disk, redirect_stderr(io.StringIO()):
            path = write_config(self.root, LOG_FILE="missing/log.txt")
            self.assertEqual(main(["--config", str(path), "--once"]), 2)
            path = write_config(self.root, TOKEN="")
            self.assertEqual(main(["--config", str(path), "--once"]), 2)
            disk.assert_not_called()

    def test_absolute_path(self):
        config = write_config(self.root, LOCAL_DIR=str(self.folder))
        self.assertEqual(load_settings(config).local_dir, self.folder)

    def test_reject_test_artifacts(self):
        project = self.root.parents[1]
        path = write_config(self.root, LOCAL_DIR=project / "tests")
        with self.assertRaises(ConfigError):
            load_settings(path)
