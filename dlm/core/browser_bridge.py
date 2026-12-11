"""Tiny local HTTP server that the browser extension talks to.

Listens on 127.0.0.1 only. Web pages always send an Origin header with their
requests, so any request whose Origin is not a browser extension
(chrome-extension:// or moz-extension://) is refused: ordinary web pages can't
add downloads behind your back. Extensions with host permissions may omit the
Origin header, and other programs on this PC are trusted like the user.
"""
from __future__ import annotations

import asyncio
import json
from typing import Callable

from .. import __version__

ALLOWED_ORIGINS = ("chrome-extension://", "moz-extension://", "extension://")
MAX_BODY = 1024 * 1024


class BrowserBridge:
    def __init__(self, port: int, on_add: Callable[[dict], None], status: Callable[[], dict] | None = None):
        self.port = port
        self.on_add = on_add
        self.status = status or (lambda: {})
        self.server: asyncio.base_events.Server | None = None

    async def start(self) -> bool:
        try:
            self.server = await asyncio.start_server(self._handle, "127.0.0.1", self.port)
            return True
        except OSError:
            return False  # port busy (another copy running?)

    async def stop(self) -> None:
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = (lines[0].split(" ") + ["", ""])[:3]
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            length = int(headers.get("content-length", "0") or 0)
            if length > MAX_BODY:
                return await self._send(writer, 413, {"error": "too large"})
            body = await asyncio.wait_for(reader.readexactly(length), 10) if length else b""
            origin = headers.get("origin", "")
            cors_origin = origin if origin.startswith(ALLOWED_ORIGINS) else ""

            if method == "OPTIONS":
                return await self._send(writer, 204, None, cors_origin)
            if origin and not cors_origin:
                return await self._send(writer, 403, {"error": "only the Barq browser extension may connect"})
            if method == "GET" and path == "/ping":
                return await self._send(writer, 200, {"app": "dlm", "version": __version__, **self.status()},
                                        cors_origin)
            if method == "POST" and path == "/add":
                try:
                    data = json.loads(body or b"{}")
                except ValueError:
                    return await self._send(writer, 400, {"error": "bad json"}, cors_origin)
                urls = data.get("urls") or ([data["url"]] if data.get("url") else [])
                urls = [u for u in urls if isinstance(u, str) and u.startswith(("http://", "https://", "magnet:?"))]
                if not urls:
                    return await self._send(writer, 400, {"error": "no http(s) url"}, cors_origin)
                data["urls"] = urls[:500]
                self.on_add(data)
                return await self._send(writer, 200, {"ok": True, "count": len(data["urls"])}, cors_origin)
            return await self._send(writer, 404, {"error": "not found"}, cors_origin)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, asyncio.LimitOverrunError, ConnectionError):
            pass
        finally:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    async def _send(writer, code: int, payload, cors_origin: str = "") -> None:
        reason = {200: "OK", 204: "No Content", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
                  413: "Payload Too Large"}.get(code, "OK")
        body = b"" if payload is None else json.dumps(payload).encode()
        hdr = [f"HTTP/1.1 {code} {reason}", "Content-Type: application/json", f"Content-Length: {len(body)}",
               "Connection: close"]
        if cors_origin:
            hdr += [f"Access-Control-Allow-Origin: {cors_origin}", "Access-Control-Allow-Methods: GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers: Content-Type", "Access-Control-Allow-Private-Network: true",
                    "Vary: Origin"]
        writer.write(("\r\n".join(hdr) + "\r\n\r\n").encode() + body)
        await writer.drain()
