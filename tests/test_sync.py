import os
from unittest.mock import Mock, call, patch

from synchronizer.errors import ConfigError, SyncError
from synchronizer.local_files import fingerprint
from synchronizer.sync import Synchronizer
from synchronizer.yandex_disk import RemoteFile
from tests.support import FolderTest, md5


def remote_file(content=b"abc"):
    return RemoteFile("2026-03-01T10:00:00Z", md5(content))


class EngineTests(FolderTest):
    def setUp(self):
        super().setUp()
        self.disk = Mock()
        self.disk.get_info.return_value = {"extra": remote_file()}
        self.logger = Mock()
        self.service = Synchronizer(self.folder, self.disk, self.logger)

    def test_first_mirror(self):
        new = self.write("Пустой файл.txt", b"")
        changed = self.write("changed", b"xyz")
        self.write("same")
        self.disk.get_info.return_value.update(
            same=remote_file(), changed=remote_file()
        )
        self.assertTrue(self.service.sync_once())
        self.disk.load.assert_called_once_with(new)
        self.disk.reload.assert_called_once_with(changed)
        self.disk.delete.assert_called_once_with("extra")
        self.assertEqual(changed.read_bytes(), b"xyz")

    def test_matching_size_and_mtime_then_unchanged(self):
        path = self.write("same")
        self.disk.get_info.return_value = {"same": remote_file()}
        before = path.stat()
        path.write_bytes(b"xyz")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertTrue(self.service.sync_once())
        self.disk.get_info.return_value = {"same": remote_file(b"xyz")}
        self.assertTrue(self.service.sync_once())
        self.disk.reload.assert_called_once_with(path)
        self.disk.load.assert_not_called()

    def test_retry_uses_remote_state_even_after_unknown_result(self):
        path = self.write("data")
        self.disk.get_info.side_effect = [{}, {"data": remote_file()}]
        self.disk.load.side_effect = SyncError("обрыв")
        self.assertFalse(self.service.sync_once())
        self.assertTrue(self.service.sync_once())
        self.disk.load.assert_called_once_with(path)
        self.logger.info.assert_not_called()

    def test_dry_run(self):
        self.write("новый")
        plan = Synchronizer(self.folder, self.disk, self.logger, dry_run=True)
        self.assertTrue(plan.sync_once())
        self.assertEqual(self.disk.mock_calls, [call.get_info()])
        self.assertEqual(self.logger.info.call_count, 2)

    def test_failed_transfer_retried_and_neighbor_uploaded(self):
        bad = self.write("a")
        good = self.write("b")
        self.disk.load.side_effect = [SyncError("таймаут"), None, None]
        self.assertFalse(self.service.sync_once())
        self.disk.delete.assert_not_called()
        self.disk.get_info.return_value = {"b": remote_file()}
        self.assertTrue(self.service.sync_once())
        self.assertEqual(
            self.disk.load.call_args_list, [call(bad), call(good), call(bad)]
        )

    def test_failed_delete_does_not_skip_neighbor(self):
        self.disk.get_info.return_value["z"] = remote_file()
        self.disk.delete.side_effect = [SyncError("ошибка"), None, None]
        self.assertFalse(self.service.sync_once())
        self.disk.get_info.return_value.pop("z")
        self.assertTrue(self.service.sync_once())
        self.assertEqual(
            self.disk.delete.call_args_list,
            [call("extra"), call("z"), call("extra")],
        )

    def test_listing_error(self):
        with patch("os.listdir", side_effect=PermissionError):
            self.assertFalse(self.service.sync_once())
        self.disk.delete.assert_not_called()

    def test_unreadable_file(self):
        self.write("a")
        good = self.write("b")
        real = os.path.getmtime

        def read_time(path):
            if path.name == "a":
                raise PermissionError
            return real(path)

        with patch("os.path.getmtime", side_effect=read_time):
            self.assertFalse(self.service.sync_once())
        self.disk.load.assert_called_once_with(good)
        self.disk.delete.assert_not_called()

    def test_change_during_read(self):
        path = self.write("a")

        def mutate(filename):
            path.write_bytes(b"new length")
            return 0

        with patch("os.path.getmtime", side_effect=mutate):
            with self.assertRaises(SyncError):
                fingerprint(path)

    def test_change_during_upload(self):
        self.write("a")
        self.disk.load.side_effect = lambda path: path.write_bytes(b"other")
        self.assertFalse(self.service.sync_once())
        self.logger.info.assert_not_called()
        self.disk.delete.assert_not_called()

    def test_new_file_appears_before_delete(self):
        self.write("a")
        self.disk.load.side_effect = lambda path: self.write("extra")
        self.assertFalse(self.service.sync_once())
        self.disk.delete.assert_not_called()

    def test_missing_and_replaced_local_directory(self):
        self.folder.rename(self.root / "old")
        self.assertFalse(self.service.sync_once())
        self.folder.mkdir()
        self.assertFalse(self.service.sync_once())
        self.disk.delete.assert_not_called()

    def test_skipped_directory_protects_same_name(self):
        child = self.folder / "extra"
        child.mkdir()
        (child / "private.txt").write_bytes(b"private")
        self.assertTrue(self.service.sync_once())
        self.disk.load.assert_not_called()
        self.disk.delete.assert_not_called()

    def test_link_not_followed(self):
        self.write("extra")
        with patch("synchronizer.local_files.is_link",
                   side_effect=lambda info: info.st_size == 3):
            self.assertTrue(self.service.sync_once())
        self.disk.load.assert_not_called()
        self.disk.delete.assert_not_called()

    def test_reserved_names(self):
        self.write(".env")
        self.write("config.ini")
        self.assertFalse(self.service.sync_once())
        self.disk.load.assert_not_called()
        self.disk.delete.assert_not_called()

    def test_missing_checksum_blocks_unsafe_changes(self):
        self.write("file")
        self.disk.get_info.return_value["file"] = RemoteFile("time", None)
        self.assertFalse(self.service.sync_once())
        self.disk.reload.assert_not_called()
        self.disk.delete.assert_not_called()

    def test_disappearing_remote_folder_recovers(self):
        self.disk.get_info.side_effect = [{}, ConfigError("нет папки"), {}]
        self.assertTrue(self.service.sync_once())
        self.assertFalse(self.service.sync_once())
        self.assertTrue(self.service.sync_once())

    def test_first_configuration_failure_after_network_error(self):
        self.disk.get_info.side_effect = [
            SyncError("таймаут"), ConfigError("токен"),
        ]
        self.assertFalse(self.service.sync_once())
        with self.assertRaises(ConfigError):
            self.service.sync_once()

    def test_periodic_retry_and_interrupt(self):
        self.disk.get_info.side_effect = [
            SyncError("перегрузка", 9), SyncError("сеть"), {},
        ]
        sleep = Mock(side_effect=[None, None, KeyboardInterrupt])
        with self.assertRaises(KeyboardInterrupt):
            self.service.run(5, sleep=sleep)
        self.assertEqual(sleep.call_args_list, [call(9), call(5), call(5)])
        self.assertEqual(self.disk.get_info.call_count, 3)

    def test_rate_limit_pauses_requests_until_next_cycle(self):
        self.write("a")
        self.write("b")
        self.disk.load.side_effect = [SyncError("пауза", 12), None, None]
        sleep = Mock(side_effect=[None, KeyboardInterrupt])
        with self.assertRaises(KeyboardInterrupt):
            self.service.run(5, sleep=sleep)
        self.assertEqual(sleep.call_args_list, [call(12), call(5)])
        self.assertEqual(self.disk.load.call_count, 3)
        self.disk.delete.assert_called_once_with("extra")
