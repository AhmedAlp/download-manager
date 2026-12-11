"""Finding the video on pages yt-dlp doesn't know (packed player JavaScript, embed pages)."""
import asyncio
import os
import shutil
import subprocess
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dlm.sites.scrape import _DIGITS, find_media, media_links, unpack


def pack(src: str, base: int = 62) -> str:
    """A tiny Dean Edwards style packer, enough to produce what these hosts serve."""
    words = []
    for w in re.findall(r"\b\w+\b", src):
        if w not in words:
            words.append(w)

    def enc(n):
        s = ""
        while True:
            s = _DIGITS[n % base] + s
            n //= base
            if not n:
                return s
    p = re.sub(r"\b\w+\b", lambda m: enc(words.index(m.group(0))), src).replace("'", "\\'")
    return (f"eval(function(p,a,c,k,e,d){{while(c--)if(k[c])p=p.replace(new RegExp('\\\\b'+c.toString(a)+'\\\\b','g'),k[c]);return p}}"
            f"('{p}',{base},{len(words)},'{'|'.join(words)}'.split('|'),0,{{}}))")


def test_unpack_round_trip():
    js = 'player.src({type:"video/mp4",src:"https://a4.example.com:183/d/abc123/video.mp4"});'
    assert unpack(pack(js)) == js
    assert media_links(pack(js), "https://example.com/") == ["https://a4.example.com:183/d/abc123/video.mp4"]


def test_media_links_prefers_files_and_skips_ads():
    page = r'''<video src="/media/preview.mp4"></video>
      <script>var cfg = {"hls":"https:\/\/cdn.x.com\/v\/master.m3u8","file":"https:\/\/cdn.x.com\/v\/movie.mp4?t=1"};</script>'''
    assert media_links(page, "https://x.com/v/1") == ["https://cdn.x.com/v/movie.mp4?t=1", "https://cdn.x.com/v/master.m3u8"]


@pytest.fixture
def host(tmp_path_factory):
    video = os.urandom(300_000)
    if shutil.which("ffmpeg"):
        out = tmp_path_factory.mktemp("v") / "v.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=25:duration=2",
                        "-c:v", "libx264", "-preset", "ultrafast", str(out)], check=True)
        video = out.read_bytes()
    state = {"port": 0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="text/html"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            base = f"http://127.0.0.1:{state['port']}"
            if self.path == "/qe0dxhye1baa":  # download page: no player, just a form
                return self._send(200, b"<html><title>My Clip - FileHost</title><form method=post></form></html>")
            if self.path == "/embed-qe0dxhye1baa.html":
                js = f'player.src({{type:"video/mp4",src:"{base}/d/token/video.mp4"}});'
                return self._send(200, f"<html><script>{pack(js)}</script></html>".encode())
            if self.path == "/d/token/video.mp4":
                if "embed-" not in (self.headers.get("Referer") or ""):
                    return self._send(403, b"no")
                return self._send(200, video, "video/mp4")
            if self.path == "/wrap":
                return self._send(200, b'<html><title>Wrapped</title><iframe src="/embed-qe0dxhye1baa.html"></iframe></html>')
            return self._send(404, b"")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    state["port"] = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{state['port']}", video
    srv.shutdown()


def test_find_media_via_embed_page(host):
    base, _ = host
    f = find_media(f"{base}/qe0dxhye1baa")
    assert f and f.url == f"{base}/d/token/video.mp4"
    assert f.referer == f"{base}/embed-qe0dxhye1baa.html"
    assert f.title == "My Clip"
    f2 = find_media(f"{base}/wrap")
    assert f2 and f2.url == f.url and f2.referer == f.referer
    assert find_media(f"{base}/nothing") is None


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_site_download_falls_back_to_page(host, tmp_path):
    from dlm.sites import SiteDownloader, fetch_info
    base, video = host
    info = asyncio.run(fetch_info(f"{base}/qe0dxhye1baa"))
    assert info.title == "My Clip"
    d = SiteDownloader(f"{base}/qe0dxhye1baa", tmp_path, embed_cover=False, embed_chapters=False)
    asyncio.run(d.run())
    assert d.files and d.files[-1].stat().st_size > 1000
    assert d.files[-1].name.startswith("My Clip")
