"""Clip cutter, media library positions and auto-follow."""
import shutil
import subprocess
import time
from types import SimpleNamespace

import pytest

from dlm.core.follow import Entry, Follow, Follower, FollowStore, parse_feed, youtube_feed_url
from dlm.core.library import Library
from dlm.postprocess.clip import clip_path, cut, fmt_time, make_gif, media_duration, parse_time

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


# ------------------------------------------------------------------- clip
def test_parse_and_format_time():
    assert parse_time("75") == 75
    assert parse_time("1:15") == 75
    assert parse_time("1:02:03.5") == 3723.5
    assert parse_time("1m15s") == 75
    assert parse_time("2,5") == 2.5
    assert parse_time(3) == 3.0
    for bad in ("", "abc", "1:2:3:4", "-5"):
        with pytest.raises(ValueError):
            parse_time(bad)
    assert fmt_time(75) == "1:15"
    assert fmt_time(3723.5) == "1:02:03.5"
    assert fmt_time(2.25) == "0:02.25"


def test_clip_names(tmp_path):
    src = tmp_path / "Song.mp4"
    assert clip_path(src, 65, 125.5).name == "Song (clip 1m05s-2m05.5s).mp4"
    assert clip_path(src, 3, 9, ".gif").name == "Song (clip 3s-9s).gif"


def _video(path, secs=6):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=320x240:rate=25:duration={secs}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={secs}", "-c:v", "libx264", "-g", "25",
                    "-c:a", "aac", "-shortest", str(path)], check=True)
    return path


@needs_ffmpeg
@pytest.mark.parametrize("exact", [False, True])
def test_cut_video(tmp_path, exact):
    src = _video(tmp_path / "v.mp4")
    seen = []
    out = cut(src, 2, 4, exact=exact, on_progress=seen.append)
    assert out.exists() and out != src and src.exists()
    assert 1.5 <= media_duration(out) <= 3.2
    assert seen and seen[-1] == 100


@needs_ffmpeg
def test_cut_audio_and_bad_range(tmp_path):
    from dlm.postprocess.clip import ClipError
    src = tmp_path / "a.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=5", str(src)], check=True)
    out = cut(src, 1, 3)
    assert out.suffix == ".mp3" and 1.7 <= media_duration(out) <= 2.3
    with pytest.raises(ClipError):
        cut(src, 4, 2)
    with pytest.raises(ClipError):
        cut(src, 9, 12)


@needs_ffmpeg
def test_make_gif(tmp_path):
    src = _video(tmp_path / "v.mp4")
    out = make_gif(src, 1, 3, width=160, fps=8)
    assert out.suffix == ".gif" and out.read_bytes()[:3] == b"GIF"


# ---------------------------------------------------------------- library
def test_library_positions_and_listing(tmp_path):
    vids = tmp_path / "Video"
    vids.mkdir()
    a, b = vids / "a.mp4", vids / "b.mp3"
    a.write_bytes(b"x" * 10)
    b.write_bytes(b"y" * 10)
    (vids / "notes.txt").write_text("no")
    lib = Library(tmp_path / "library.json")
    lib.remember(a, 120, 600)
    assert lib.position(a) == 120
    lib.remember(b, 590, 600)  # watched to the end -> starts over next time
    assert lib.position(b) == 0
    lib2 = Library(tmp_path / "library.json")
    items = SimpleNamespace(items={"1": SimpleNamespace(status="completed", dest=str(a), completed_at=time.time())},
                            history=None)
    entries = lib2.entries(items, [str(tmp_path)])
    assert {e.path for e in entries} == {str(a), str(b)}
    ea = next(e for e in entries if e.path == str(a))
    assert ea.kind == "video" and ea.started and abs(ea.progress - 0.2) < 1e-6
    assert [e.path for e in Library.continue_watching(entries)] == [str(a)]
    lib2.forget(a)
    assert Library(tmp_path / "library.json").position(a) == 0


# ----------------------------------------------------------------- follow
PODCAST = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>My Podcast</title>
<item><title>Ep 2</title><guid>ep2</guid><pubDate>Wed, 09 Dec 2026 08:00:00 +0000</pubDate>
<enclosure url="https://cdn.example.com/ep2.mp3" type="audio/mpeg"/></item>
<item><title>Ep 1</title><guid>ep1</guid><pubDate>Wed, 02 Dec 2026 08:00:00 +0000</pubDate>
<enclosure url="https://cdn.example.com/ep1.mp3" type="audio/mpeg"/></item>
</channel></rss>"""

YT = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
<title>Some Channel</title>
<entry><id>yt:video:aaaaaaaaaaa</id><yt:videoId>aaaaaaaaaaa</yt:videoId><title>Old</title>
<link rel="alternate" href="https://www.youtube.com/watch?v=aaaaaaaaaaa"/><published>2026-11-01T10:00:00+00:00</published></entry>
<entry><id>yt:video:bbbbbbbbbbb</id><yt:videoId>bbbbbbbbbbb</yt:videoId><title>New</title>
<link rel="alternate" href="https://www.youtube.com/watch?v=bbbbbbbbbbb"/><published>2026-12-10T10:00:00+00:00</published></entry>
</feed>"""


def test_parse_feeds():
    title, eps = parse_feed(PODCAST)
    assert title == "My Podcast" and [e.key for e in eps] == ["ep2", "ep1"]
    assert eps[0].direct and eps[0].url.endswith("ep2.mp3") and eps[0].published > eps[1].published
    title, vids = parse_feed(YT)
    assert title == "Some Channel" and vids[0].key == "youtube:bbbbbbbbbbb" and not vids[0].direct
    assert youtube_feed_url("https://www.youtube.com/playlist?list=PL123").endswith("playlist_id=PL123")
    assert youtube_feed_url("https://www.youtube.com/channel/UC" + "x" * 22).endswith("channel_id=UC" + "x" * 22)
    assert youtube_feed_url("https://www.youtube.com/@someone") == ""


class FakeManager:
    def __init__(self, tmp_path):
        import asyncio
        self.db_path = tmp_path / "downloads.json"
        self.settings = SimpleNamespace(download_dir=str(tmp_path / "dl"))
        self.items, self.listeners, self.added, self.removed = {}, [], [], []
        self._loop = asyncio.new_event_loop()

    def add(self, url, **opts):
        it = SimpleNamespace(id=f"i{len(self.added)}", url=url, dest="", **opts)
        self.items[it.id] = it
        self.added.append(it)
        return it

    def remove(self, item_id, delete_file=False):
        self.removed.append(item_id)
        self.items.pop(item_id, None)


def _entries(n, start=0):
    now = time.time()
    return [Entry(key=f"k{i}", url=f"https://www.youtube.com/watch?v={i:011d}", title=f"Video {i}",
                  published=now - (n - i) * 3600) for i in reversed(range(start, start + n))]


def test_follow_first_check_then_new_uploads(tmp_path):
    import asyncio
    m = FakeManager(tmp_path)
    feed = {"entries": _entries(5)}
    fol = Follower(m, FollowStore(tmp_path / "follows.json"), fetch=lambda f: ("Chan", feed["entries"]))
    f = fol.add(Follow(url="https://www.youtube.com/@chan", backfill=2), check=False)
    asyncio.run(fol._check(f))
    assert f.name == "Chan" and [it.filename for it in m.added] == ["Video 3", "Video 4"]
    assert m.added[0].dest_dir.endswith("Chan") and m.added[0].kind == "site"
    asyncio.run(fol._check(f))
    assert len(m.added) == 2  # nothing new
    feed["entries"] = _entries(7)
    asyncio.run(fol._check(f))
    assert [it.filename for it in m.added[2:]] == ["Video 5", "Video 6"]
    # Saved to disk and loaded back.
    f2 = FollowStore(tmp_path / "follows.json").get(f.id)
    assert f2 and set(f2.seen) == {f"k{i}" for i in range(7)}


def test_follow_age_limit_and_errors(tmp_path):
    import asyncio
    m = FakeManager(tmp_path)
    old = [Entry("old", "https://x/old.mp3", "Old", time.time() - 30 * 86400, direct=True)]
    fol = Follower(m, FollowStore(tmp_path / "follows.json"), fetch=lambda f: ("Pod", old))
    f = fol.add(Follow(url="https://example.com/feed.xml", backfill=3, max_age_days=7), check=False)
    asyncio.run(fol._check(f))
    assert not m.added and "old" in f.seen

    def boom(_f):
        raise RuntimeError("feed is down")
    fol.fetch = boom
    asyncio.run(fol._check(f))
    assert f.last_error == "feed is down"


def test_follow_keeps_newest(tmp_path):
    import asyncio
    m = FakeManager(tmp_path)
    fol = Follower(m, FollowStore(tmp_path / "follows.json"),
                   fetch=lambda f: ("Pod", [Entry(f"e{i}", f"https://x/e{i}.mp3", f"E{i}", 1000 + i, True)
                                            for i in (3, 2, 1)]))
    f = fol.add(Follow(url="https://example.com/feed.xml", backfill=3, keep_last=2), check=False)
    asyncio.run(fol._check(f))
    assert [it.filename for it in m.added] == ["E1.mp3", "E2.mp3", "E3.mp3"]
    for it in m.added:
        p = tmp_path / it.filename
        p.write_text("audio")
        it.dest = str(p)
        fol._on_item_event("completed", it)
    fol._prune(f)
    assert not (tmp_path / "E1.mp3").exists() and (tmp_path / "E3.mp3").exists()
    assert m.removed == ["i0"]
    with pytest.raises(Exception):
        fol.add(Follow(url="https://example.com/feed.xml"), check=False)


@needs_ffmpeg
def test_download_only_a_part_of_a_file(server, tmp_path, monkeypatch):
    from pathlib import Path

    from dlm.core.manager import DownloadManager
    from dlm.core.settings import Settings
    monkeypatch.setenv("DLM_HOME", str(tmp_path / "home"))
    server.set_data(_video(tmp_path / "src.mp4").read_bytes(), '"vid"')
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")), db_path=tmp_path / "db.json")
    m.start()
    try:
        it = m.add(server.url, filename="movie.mp4", clip={"start": 1, "end": 3, "mode": "fast"})
        end = time.time() + 30
        while time.time() < end and it.status != "completed":
            time.sleep(0.1)
        assert it.status == "completed", (it.status, it.error, it.note)
        assert "(clip 1s-3s)" in it.filename and Path(it.dest).exists()
        assert not (tmp_path / "dl" / "Video" / "movie.mp4").exists()  # only the part was kept
        assert media_duration(it.dest) < 3.5
    finally:
        m.shutdown()
