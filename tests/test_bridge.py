import asyncio
import json

from dlm.core.browser_bridge import BrowserBridge


async def _req(port, method, path, origin=None, body=None):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    data = json.dumps(body).encode() if body is not None else b""
    hdr = f"{method} {path} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(data)}\r\n"
    if origin:
        hdr += f"Origin: {origin}\r\n"
    w.write(hdr.encode() + b"\r\n" + data)
    await w.drain()
    resp = await r.read()
    w.close()
    head, _, payload = resp.partition(b"\r\n\r\n")
    return int(head.split()[1]), head.decode(), payload


async def test_bridge_accepts_extensions_only():
    got = []
    b = BrowserBridge(0, got.append)
    b.port = 0
    b.server = await asyncio.start_server(b._handle, "127.0.0.1", 0)
    port = b.server.sockets[0].getsockname()[1]
    ext = "chrome-extension://abcdef"
    code, head, body = await _req(port, "GET", "/ping", ext)
    assert code == 200 and json.loads(body)["app"] == "dlm"
    assert f"Access-Control-Allow-Origin: {ext}" in head
    code, _, _ = await _req(port, "POST", "/add", "https://evil.example", {"url": "https://x.com/a.zip"})
    assert code == 403 and not got
    code, _, _ = await _req(port, "POST", "/add", "null", {"url": "https://x.com/a.zip"})
    assert code == 403 and not got
    code, _, _ = await _req(port, "POST", "/add", "moz-extension://1234", {"url": "https://x.com/a.zip",
                                                                         "referer": "https://x.com/"})
    assert code == 200 and got[0]["urls"] == ["https://x.com/a.zip"]
    code, _, _ = await _req(port, "POST", "/add", ext, {"url": "javascript:alert(1)"})
    assert code == 400
    await b.stop()
