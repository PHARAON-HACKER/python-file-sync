"""Минимальный HTTP-стенд в памяти, доступный только на 127.0.0.1."""

import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from tests.support import md5


class LoopbackSession(requests.Session):
    """Подменяем адрес уже подготовленного Requests запроса."""

    def __init__(self, port):
        super().__init__()
        self.port = port

    def send(self, request, **kwargs):
        request.url = f"http://127.0.0.1:{self.port}" + request.path_url
        kwargs["proxies"] = {}
        return super().send(request, **kwargs)


class LocalDisk(HTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.folder = "disk:/Тест Диска"
        self.files = {}
        self.events = []
        self.failure = None

    def resource(self, name):
        return {
            "path": self.folder + "/" + name, "name": name, "type": "file",
            "modified": "2026-03-01T10:00:00Z", "md5": md5(self.files[name]),
        }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, code, payload=None):
        data = b"" if payload is None else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def query(self, key):
        return parse_qs(urlsplit(self.path).query).get(key, [""])[0]

    def authorized(self):
        return self.headers.get("Authorization") == "OAuth local-test-value"

    def do_GET(self):
        if not self.authorized():
            return self.respond(401)
        resource = self.query("path")
        if resource == self.server.folder:
            return self.list_files()
        if not resource.startswith(self.server.folder + "/"):
            return self.respond(404)
        name = resource.split("/")[-1]
        if urlsplit(self.path).path.endswith("/resources/upload"):
            return self.upload_link(name)
        if name not in self.server.files:
            return self.respond(404)
        self.respond(200, self.server.resource(name))

    def list_files(self):
        names = sorted(self.server.files)
        offset = int(self.query("offset"))
        limit = min(int(self.query("limit")), 2)
        items = [self.server.resource(n) for n in names[offset:offset + limit]]
        self.respond(200, {
            "type": "dir", "path": self.server.folder,
            "_embedded": {
                "path": self.server.folder, "items": items, "limit": limit,
                "offset": offset, "total": len(names),
            },
        })

    def upload_link(self, name):
        if name in self.server.files and self.query("overwrite") != "true":
            return self.respond(409)
        self.respond(200, {
            "method": "PUT",
            "href": "https://uploader.dst.yandex.net/upload?"
                    + urlencode({"name": name, "signature": "stand-only"}),
        })

    def do_PUT(self):
        if self.headers.get("Authorization") or not self.query("signature"):
            return self.respond(403)
        data = self.rfile.read(int(self.headers["Content-Length"]))
        failure, self.server.failure = self.server.failure, None
        if failure == "disconnect":
            self.close_connection = True
            return
        if failure:
            return self.respond(failure)
        name = self.query("name")
        self.server.events.append(("PUT", name))
        self.server.files[name] = data
        self.respond(201)

    def do_DELETE(self):
        if not self.authorized() or self.query("permanently") != "false":
            return self.respond(403)
        name = self.query("path").split("/")[-1]
        if self.query("md5") != md5(self.server.files[name]):
            return self.respond(409)
        self.server.events.append(("DELETE", name))
        del self.server.files[name]
        self.respond(204)


@contextmanager
def local_disk():
    with LocalDisk() as server:
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            with patch(
                "synchronizer.yandex_disk.requests.Session",
                side_effect=lambda: LoopbackSession(server.server_port),
            ):
                yield server
        finally:
            server.shutdown()
            thread.join()
