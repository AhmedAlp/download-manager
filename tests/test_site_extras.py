"""Subtitles, chapters and cover image for video-site downloads, run through yt-dlp's real
post-processors on a local fake site (no internet needed)."""
from __future__ import annotations

import functools
import json
import shutil
import subprocess
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dlm.sites import ytdlp
from dlm.sites.ytdlp import SiteDownloader, pick_auto_langs, postprocessors

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def test_postprocessor_order():
    keys = [p["key"] for p in postprocessors(False, "mp3", True, True, True)]
    assert keys == ["FFmpegSubtitlesConvertor", "FFmpegThumbnailsConvertor", "FFmpegEmbedSubtitle",
                    "FFmpegMetadata", "EmbedThumbnail"]
    keys = [p["key"] for p in postprocessors(True, "mp3", True, False, False)]
    assert keys == ["FFmpegExtractAudio", "FFmpegMetadata"]


def test_pick_auto_langs():
    auto = {"en-orig": "English (Original)", "en": "English", "de": "German", "ar": "Arabic", "fr": "French"}
    assert set(pick_auto_langs(auto, ["en", "ar"])) == {"en-orig", "en", "ar"}


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "www"
    root.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "6", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(root / "v.mp4")], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:size=160x90",
                    "-frames:v", "1", str(root / "cover.jpg")], check=True)
    (root / "en.vtt").write_text("WEBVTT\n\n00:00:00.500 --> 00:00:02.000\nHello there\n", encoding="utf-8")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@needs_ffmpeg
async def test_subtitles_chapters_cover(site, tmp_path, monkeypatch):
    info = {
        "id": "abc", "title": "My Video", "extractor": "fake", "extractor_key": "Fake",
        "webpage_url": site + "/watch", "url": site + "/v.mp4", "ext": "mp4",
        "thumbnails": [{"url": site + "/cover.jpg"}],
        "subtitles": {"en": [{"url": site + "/en.vtt", "ext": "vtt"}]},
        "chapters": [{"start_time": 0, "end_time": 3, "title": "Intro"},
                     {"start_time": 3, "end_time": 6, "title": "Main part"}],
    }
    real = ytdlp.yt_dlp.YoutubeDL

    class FakeSite(real):  # skip the network lookup: hand yt-dlp the page's info directly
        def download(self, urls):
            self.process_ie_result(dict(info), download=True)

    monkeypatch.setattr(ytdlp.yt_dlp, "YoutubeDL", FakeSite)
    out = tmp_path / "out"
    d = SiteDownloader(site + "/watch", out, sub_langs=["en"], embed_chapters=True, embed_cover=True)
    await d.run()
    video = d.files[-1]
    assert video.suffix == ".mp4" and video.exists()
    assert (out / "My Video.en.srt").exists()  # sidecar subtitle kept for players
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_chapters",
                        str(video)], capture_output=True, text=True, check=True)
    p = json.loads(r.stdout)
    kinds = [s["codec_type"] for s in p["streams"]]
    assert "subtitle" in kinds
    assert any(s.get("disposition", {}).get("attached_pic") for s in p["streams"])
    assert [c["tags"]["title"] for c in p["chapters"]] == ["Intro", "Main part"]
