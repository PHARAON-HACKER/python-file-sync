from unittest.mock import Mock, patch

import requests

from synchronizer.errors import ConfigError, SyncError
from synchronizer.sync import Synchronizer
from synchronizer.yandex_disk import YandexDisk, retry_delay
from tests.support import FolderTest, md5


def response(status=200, data=None, **headers):
    reply = Mock(status_code=status, headers=headers)
    reply.json.return_value = data
    return reply


def resource(name="data", content=b"abc", kind="file"):
    return {
        "type": kind, "name": name, "path": "disk:/test/" + name,
        "modified": "2026-03-01T10:00:00Z", "md5": md5(content),
    }


def page(items, offset=0, total=None, limit=100):
    return response(data={
        "type": "dir", "path": "disk:/test",
        "_embedded": {
            "items": items, "path": "disk:/test",
            "offset": offset, "limit": limit,
            "total": len(items) if total is None else total,
        },
    })


def upload_link():
    return response(data={
        "href": "https://uploader.dst.yandex.net:443/upload/secret-link",
        "method": "PUT", "operation_id": "upload-1",
    })


class DiskTests(FolderTest):
    def setUp(self):
        super().setUp()
        self.session = Mock()
        self.request = self.session.request
        self.disk = YandexDisk("test-key", "/test", self.session)
        self.addCleanup(self.disk.close)
        self.api = "https://cloud-api.yandex.net/v1/disk"

    def test_pagination_with_directory(self):
        self.request.side_effect = [
            page([resource("dir", kind="dir")], total=2, limit=1),
            page([resource()], offset=1, total=2, limit=1),
        ]
        info = self.disk.get_info()
        self.assertEqual(list(info), ["data"])
        self.assertEqual(info["data"].modified, resource()["modified"])
        self.assertEqual(info["data"].md5, md5(b"abc"))
        first, second = self.request.call_args_list
        self.assertEqual(first.args, ("GET", self.api + "/resources"))
        self.assertEqual(first.kwargs["params"]["offset"], 0)
        self.assertEqual(second.kwargs["params"]["offset"], 1)
        self.assertEqual(second.kwargs["params"]["path"], "disk:/test")
        self.assertEqual(
            first.kwargs["headers"]["Authorization"], "OAuth test-key"
        )
        self.assertFalse(first.kwargs["allow_redirects"])
        self.assertEqual(first.kwargs["timeout"], (5, 60))

    def test_partial_second_page_blocks_all_writes(self):
        self.write("new")
        self.request.side_effect = [
            page([resource()], total=2, limit=1),
            page([], offset=1, total=2, limit=1),
        ]
        service = Synchronizer(self.folder, self.disk, Mock())
        self.assertFalse(service.sync_once())
        self.assertEqual(self.request.call_count, 2)

    def test_duplicate_changed_count_and_bad_paths(self):
        for last in (
            page([resource()], offset=1, total=2),
            page([resource("b")], offset=1, total=3),
            page([resource("../a")], offset=1, total=2),
            page([resource("b")], offset=0, total=2),
            page([dict(resource("b"), path="disk:/else/b")], 1, 2),
        ):
            self.request.side_effect = [page([resource()], 0, 2, 1), last]
            with self.assertRaises(SyncError):
                self.disk.get_info()

    def test_invalid_page_and_json(self):
        invalid = response()
        invalid.json.side_effect = ValueError("sensitive")
        for reply in (
            invalid, response(data=[]), response(data={"type": "dir"}),
            page([None]), page([resource(kind="other")]),
            page([resource()], limit=0), page([], total=1),
        ):
            self.request.return_value = reply
            with self.assertRaises(SyncError):
                self.disk.get_info()

    def test_invalid_token_and_folder(self):
        for code in (400, 401, 403, 404):
            self.request.return_value = response(code)
            with self.assertRaisesRegex(ConfigError, str(code)):
                self.disk.get_info()
        self.request.return_value = response(data=resource())
        with self.assertRaisesRegex(ConfigError, "файл"):
            self.disk.get_info()

    def test_temporary_status_codes(self):
        for code in (409, 423, 429, 500, 503, 507):
            self.request.return_value = response(code, **{"Retry-After": "9"})
            with self.assertRaises(SyncError) as error:
                self.disk.get_info()
            self.assertEqual(error.exception.retry_after, 9)
        self.assertEqual(retry_delay("1000"), 300)
        self.assertEqual(retry_delay("garbage"), 0)
        self.assertEqual(retry_delay("Sun, 06 Nov 1994 08:49:37 GMT"), 0)

    def test_timeout_and_connection_failure(self):
        self.request.side_effect = [
            requests.Timeout("test-key"), requests.ConnectionError(), page([])
        ]
        with self.assertRaisesRegex(SyncError, "ожидания"):
            self.disk.get_info()
        with self.assertRaisesRegex(SyncError, "соединения"):
            self.disk.get_info()
        self.assertEqual(self.disk.get_info(), {})

    def test_load_and_reload_use_stream_and_no_token(self):
        path = self.write("Отчёт #1.txt", b"data")
        self.request.side_effect = [
            upload_link(), response(201), upload_link(), response(201),
        ]
        self.disk.load(path)
        self.disk.reload(path)
        load, put, reload, second_put = self.request.call_args_list
        self.assertEqual(load.args, ("GET", self.api + "/resources/upload"))
        self.assertEqual(load.kwargs["params"], {
            "path": "disk:/test/Отчёт #1.txt", "overwrite": "false",
        })
        self.assertEqual(reload.kwargs["params"]["overwrite"], "true")
        for request in (put, second_put):
            self.assertEqual(request.args[0], "PUT")
            self.assertNotIn("headers", request.kwargs)
            self.assertTrue(request.kwargs["data"].closed)
            self.assertFalse(request.kwargs["allow_redirects"])

    def test_signed_url_error_is_safe(self):
        path = self.write("file")
        self.request.side_effect = [
            upload_link(), requests.ConnectionError("test-key secret-link"),
        ]
        with self.assertRaises(SyncError) as error:
            self.disk.load(path)
        self.assertNotIn("test-key", str(error.exception))
        self.assertNotIn("secret-link", str(error.exception))

    def test_untrusted_upload_url_rejected(self):
        path = self.write("new")
        for url in (
            "https://yandex.net.example.org/", "http://u.yandex.net/",
            "https://user@u.yandex.net/", "https://[bad", None,
        ):
            self.request.return_value = response(data={
                "href": url, "method": "PUT",
            })
            with self.assertRaises(SyncError):
                self.disk.load(path)
        self.assertEqual(self.request.call_count, 5)

    def test_async_upload(self):
        self.request.side_effect = [
            upload_link(), response(202),
            response(data={"status": "in-progress"}),
            response(data={"status": "success"}),
        ]
        with patch("time.sleep") as sleep:
            self.disk.load(self.write("empty", b""))
        sleep.assert_called_once_with(1)
        self.assertEqual(self.request.call_args_list[1].kwargs["data"], b"")
        self.assertEqual(
            self.request.call_args.args,
            ("GET", self.api + "/operations/upload-1"),
        )

    def test_upload_not_confirmed(self):
        path = self.write("new")
        for status in ("failed", "in-progress", "unknown"):
            result = response(data={"status": status})
            self.request.side_effect = [
                upload_link(), response(202), result, result,
            ]
            with patch("time.sleep"), self.assertRaises(SyncError):
                self.disk.reload(path)

    def test_delete_uses_trash_and_checksum(self):
        self.request.side_effect = [response(data=resource()), response(204)]
        self.disk.delete("data")
        inspect, delete = self.request.call_args_list
        self.assertEqual(inspect.args[0], "GET")
        self.assertEqual(delete.args, ("DELETE", self.api + "/resources"))
        self.assertEqual(delete.kwargs["params"], {
            "path": "disk:/test/data", "md5": md5(b"abc"),
            "permanently": "false",
        })

    def test_changed_resource_directory_or_missing_file(self):
        self.request.side_effect = [
            page([resource()]), response(data=resource(content=b"new")),
            response(data=resource(kind="dir")), response(404),
        ]
        self.disk.get_info()
        for _ in range(3):
            with self.assertRaises(SyncError):
                self.disk.delete("data")
        methods = [item.args[0] for item in self.request.call_args_list]
        self.assertEqual(methods, ["GET"] * 4)

    def test_async_delete_only_polls_api(self):
        self.request.side_effect = [
            response(data=resource()),
            response(202, {"href": self.api + "/operations?id=abc"}),
            response(data={"status": "success"}),
            response(data=resource()),
            response(202, {"href": "https://example.org/operations/abc"}),
        ]
        self.disk.delete("data")
        self.assertEqual(
            self.request.call_args.args, ("GET", self.api + "/operations/abc")
        )
        with self.assertRaises(SyncError):
            self.disk.delete("data")
        self.assertEqual(self.request.call_count, 5)

    def test_no_root_or_traversal(self):
        for path in ("", "/", "disk:/", "../outside", "a//b", r"a\b", "app:"):
            with self.assertRaises(ConfigError):
                YandexDisk("local", path, self.session)
        for name in ("", ".", "..", "c:/test", "a/b", r"a\b", "../data"):
            with self.assertRaises(SyncError):
                self.disk.delete(name)
        self.request.assert_not_called()
