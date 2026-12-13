import io
from contextlib import redirect_stderr
from unittest.mock import patch

from main import main
from synchronizer.config import load_settings
from synchronizer.errors import ConfigError
from synchronizer.logging_setup import open_log
from tests.support import FolderTest, write_config


class ConfigurationTests(FolderTest):
    def test_env(self):
        config = write_config(self.root, LOG_FILE="Файл 100%.log")
        settings = load_settings(config)
        self.assertEqual(settings.local_dir, self.folder)
        self.assertEqual(settings.remote_dir, "disk:/Тест Диска")
        self.assertEqual(settings.interval, 5)
        self.assertNotIn(settings.token, repr(settings))
        with open_log(settings) as logger:
            logger.info("Начало")
            logger.error(f"Ошибка {settings.token}")
        log = settings.log_file.read_text(encoding="utf-8")
        self.assertRegex(log, r"synchroniser \d{4}-\d\d-\d\d .+ INFO Начало")
        self.assertIn("ERROR Ошибка", log)
        self.assertNotIn(settings.token, log)
        self.assertEqual(settings.log_file.name, "Файл 100%.log")

    def test_env_missing(self):
        fields = ("TOKEN", "INTERVAL", "REMOTE_DIR", "LOCAL_DIR", "LOG_FILE")
        for key in fields:
            config = write_config(self.root, **{key: None})
            with self.subTest(key=key), self.assertRaisesRegex(
                ConfigError, key
            ):
                load_settings(config)

    def test_non_env_path_rejected_before_http(self):
        path = write_config(self.root).rename(self.root / "config.ini")
        errors = io.StringIO()
        with patch("main.YandexDisk") as disk, redirect_stderr(errors):
            self.assertEqual(main(["--config", str(path), "--once"]), 2)
            disk.assert_not_called()
        self.assertIn(".env", errors.getvalue())

    def test_invalid_period(self):
        for value in ("0", "-1", "", "1.5", "inf", "утро", "9" * 100):
            path = write_config(self.root, INTERVAL=value)
            with self.subTest(value=value), self.assertRaisesRegex(
                ConfigError, "INTERVAL"
            ):
                load_settings(path)

    def test_missing_or_unreadable_env(self):
        path = self.root / ".env"
        with self.assertRaisesRegex(ConfigError, r"\.env"):
            load_settings(path)
        path.write_bytes(b"TOKEN=\xff")
        with self.assertRaisesRegex(ConfigError, "UTF-8"):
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
