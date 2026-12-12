import io
import os
import unittest
from contextlib import chdir, redirect_stderr
from unittest.mock import patch

from main import main
from tests.http_stand import local_disk
from tests.support import FolderTest, platform_installed, write_config


class ApplicationTests(FolderTest):
    def scenario(self, legacy):
        config = write_config(self.root, legacy)
        args = ["--config", str(config), "--once"]
        empty = self.write("Пустой #1 + %.txt", b"")
        updated = self.write("версия", b"abc")
        self.write("same", b"same")
        with local_disk() as disk, redirect_stderr(io.StringIO()):
            disk.files = {"same": b"same", "версия": b"old", "extra": b"x"}
            self.assertEqual(main(args + ["--dry-run"]), 0)
            self.assertFalse(disk.events)
            self.assertEqual(main(args), 0)
            self.assertEqual(disk.files, {
                "same": b"same", "версия": b"abc", empty.name: b"",
            })
            self.assertEqual(len(disk.events), 3)
            self.assertEqual(main(args), 0)
            self.assertEqual(len(disk.events), 3)
            timestamp = updated.stat().st_mtime_ns
            updated.write_bytes(b"xyz")
            os.utime(updated, ns=(timestamp, timestamp))
            disk.failure = "disconnect"
            self.assertEqual(main(args), 1)
            self.assertEqual(disk.files["версия"], b"abc")
            disk.failure = 503
            self.assertEqual(main(args), 1)
            self.assertEqual(main(args), 0)
            self.assertEqual(disk.files["версия"], b"xyz")
            empty.unlink()
            self.assertEqual(main(args), 0)
            self.assertNotIn(empty.name, disk.files)
            self.assertEqual(disk.events[-1], ("DELETE", empty.name))
        log = (self.root / "sync.log").read_text(encoding="utf-8")
        self.assertIn("Начало синхронизации", log)
        self.assertIn(str(self.folder), log)
        self.assertIn("Ошибка соединения", log)
        self.assertIn("HTTP 503", log)
        self.assertEqual(log.count("успешно обновлён"), 2)
        self.assertNotIn("local-test-value", log)
        self.assertNotIn("stand-only", log)
        self.assertNotIn("Authorization", log)

    def test_ini_real_http(self):
        self.scenario(True)

    @unittest.skipUnless(platform_installed(), "Только окружение платформы")
    def test_default_command_starts_without_waiting(self):
        write_config(self.root, legacy=False)
        self.write("новый")
        with local_disk() as disk, chdir(self.root), patch(
            "synchronizer.sync.time.sleep", side_effect=KeyboardInterrupt
        ) as sleep:
            self.assertEqual(main([]), 0)
            self.assertEqual(disk.files, {"новый": b"abc"})
            sleep.assert_called_once_with(5)

    @unittest.skipUnless(platform_installed(), "Только окружение платформы")
    def test_env_real_http(self):
        self.scenario(False)

    def test_cli_invalid_token_and_missing_cloud_folder(self):
        with local_disk() as server, redirect_stderr(io.StringIO()):
            path = write_config(self.root, TOKEN="invalid")
            self.assertEqual(main(["--config", str(path), "--once"]), 2)
            path = write_config(self.root, REMOTE_DIR="missing")
            self.assertEqual(main(["--config", str(path), "--once"]), 2)
            self.assertEqual(server.events, [])
        log = (self.root / "sync.log").read_text(encoding="utf-8")
        self.assertIn("401", log)
        self.assertIn("404", log)
        self.assertNotIn("invalid", log)

    def test_keyboard_interrupt_closes_session(self):
        path = write_config(self.root)
        with patch("main.YandexDisk") as factory, redirect_stderr(
            io.StringIO()
        ):
            factory.return_value.get_info.side_effect = KeyboardInterrupt
            self.assertEqual(main(["--config", str(path)]), 0)
            factory.return_value.close.assert_called_once_with()
