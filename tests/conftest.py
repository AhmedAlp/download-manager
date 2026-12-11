"""A local test HTTP server that can support ranges, drop connections, be slow, or change the file."""
from __future__ import annotations

import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FileServer:
    def __init__(self):
        self.data = os.urandom(5 * 1024 * 1024 + 123)
        self.etag = '"v1"'
        self.ranges = True
        self.drop_after: int | None = None  # drop each response after this many bytes
        self.drops_left = 0
        self.delay = 0.0  # seconds to sleep per 64KB
        self.requests = 0
        self.disposition: str | None = None
        self.status_override: int | None = None
        self.content_type: str | None = None
        self.lock = threading.Lock()

    def set_data(self, data: bytes, etag: str):
        self.data, self.etag = data, etag


def make_handler(fs: FileServer):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            with fs.lock:
                fs.requests += 1
            if fs.status_override:
                self.send_response(fs.status_override)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            data = fs.data
            start, end, status = 0, len(data) - 1, 200
            rng = self.headers.get("Range")
            if_range = self.headers.get("If-Range")
            if fs.ranges and rng and (if_range is None or if_range == fs.etag):
                m = re.match(r"bytes=(\d+)-(\d*)", rng)
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else len(data) - 1
                end = min(end, len(data) - 1)
                status = 206
            body = data[start : end + 1]
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("ETag", fs.etag)
            if fs.content_type:
                self.send_header("Content-Type", fs.content_type)
            if fs.ranges:
                self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            if fs.disposition:
                self.send_header("Content-Disposition", fs.disposition)
            self.end_headers()
            sent = 0
            drop = None
            with fs.lock:
                if fs.drop_after is not None and fs.drops_left > 0 and len(body) > fs.drop_after:
                    fs.drops_left -= 1
                    drop = fs.drop_after
            try:
                for i in range(0, len(body), 65536):
                    chunk = body[i : i + 65536]
                    if drop is not None and sent + len(chunk) > drop:
                        self.wfile.write(chunk[: drop - sent])
                        self.wfile.flush()
                        self.close_connection = True
                        self.connection.shutdown(2)
                        return
                    self.wfile.write(chunk)
                    sent += len(chunk)
                    if fs.delay:
                        time.sleep(fs.delay)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

    return H


@pytest.fixture
def server():
    fs = FileServer()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(fs))
    httpd.daemon_threads = True
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    fs.url = f"http://127.0.0.1:{httpd.server_address[1]}/files/test%20file.bin"
    yield fs
    httpd.shutdown()
