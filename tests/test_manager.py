import time
from pathlib import Path

from dlm.core.manager import DownloadManager
from dlm.core.settings import Settings


def wait_for(cond, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def test_queue_pause_resume_and_persist(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path / "home"))
    s = Settings(download_dir=str(tmp_path / "dl"), max_active=1)
    m = DownloadManager(s, db_path=tmp_path / "db.json")
    m.start()
    server.delay = 0.2
    a = m.add(server.url)
    b = m.add(server.url)
    assert wait_for(lambda: a.status == "downloading" and a.downloaded > 0)
    assert b.status == "queued"  # max_active=1
    m.pause(a.id)
    assert wait_for(lambda: a.status == "paused")
    assert wait_for(lambda: b.status == "downloading")
    server.delay = 0
    m.resume(a.id)
    assert wait_for(lambda: a.status == "completed" and b.status == "completed")
    assert Path(a.dest).read_bytes() == server.data
    assert Path(b.dest).read_bytes() == server.data
    assert a.dest != b.dest
    assert Path(a.dest).parent == tmp_path / "dl"  # .bin -> "Other" -> root folder
    m.shutdown()

    m2 = DownloadManager(s, db_path=tmp_path / "db.json")
    assert {i.status for i in m2.items.values()} == {"completed"}


def test_category_folder(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path / "home"))
    server.disposition = 'attachment; filename="clip.zip"'
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")), db_path=tmp_path / "db.json")
    m.start()
    it = m.add(server.url)
    assert wait_for(lambda: it.status == "completed")
    assert Path(it.dest) == tmp_path / "dl" / "Compressed" / "clip.zip"
    m.remove(it.id, delete_file=True)
    assert wait_for(lambda: not Path(it.dest).exists())
    m.shutdown()


def test_many_adds_start_each_item_once(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path / "home"))
    server.data = server.data[:300_000]
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl"), max_active=2), db_path=tmp_path / "db.json")
    m.start()
    items = [m.add(server.url.replace("test%20file", f"file{i}")) for i in range(6)]
    assert wait_for(lambda: all(i.status == "completed" for i in items))
    names = sorted(p.name for p in (tmp_path / "dl").iterdir())
    assert names == [f"file{i}.bin" for i in range(6)]
    m.shutdown()


def test_web_page_link_is_treated_as_video_page(server, tmp_path, monkeypatch):
    """Sending a page URL (not a file) must not save the HTML: it goes to the video extractor."""
    monkeypatch.setenv("DLM_HOME", str(tmp_path / "home"))
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")), db_path=tmp_path / "db.json")
    called = []

    async def fake_site(it):
        called.append(it.url)
        m._complete(it)
    monkeypatch.setattr(m, "_run_site", fake_site)
    server.content_type = "text/html; charset=utf-8"
    m.start()
    it = m.add(server.url.replace("test%20file.bin", "watch"))
    assert wait_for(lambda: it.status == "completed")
    assert called and it.kind == "site"
    assert not (tmp_path / "dl").exists() or not any((tmp_path / "dl").rglob("*"))
    m.shutdown()


def test_duplicate_detection_after_remove(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path / "home"))
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")), db_path=tmp_path / "db.json")
    m.start()
    assert m.find_duplicate(server.url) is None
    it = m.add(server.url)
    assert wait_for(lambda: it.status == "completed")
    assert m.find_duplicate(server.url + "#x")["where"] == "list"
    m.remove(it.id)
    assert wait_for(lambda: it.id not in m.items)
    d = m.find_duplicate(server.url)
    assert d["where"] == "history" and d["dest"] == it.dest
    m.shutdown()


def test_convert_finished_download_adds_new_item(tmp_path, monkeypatch):
    import shutil
    import subprocess
    import pytest
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    monkeypatch.setenv("DLM_HOME", str(tmp_path / "home"))
    f = tmp_path / "song.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=2", "-f", "lavfi",
                    "-i", "sine=duration=2", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(f)],
                   check=True)
    m = DownloadManager(Settings(download_dir=str(tmp_path)), db_path=tmp_path / "db.json")
    m.start()
    it = m.add("https://example.com/song.mp4", start=False, kind="direct")
    it.status, it.dest, it.filename = "completed", str(f), f.name
    m.convert_file(it.id, "mp3")
    assert wait_for(lambda: any(i.filename == "song (MP3).mp3" for i in m.items.values()))
    assert it.status == "completed"
    m.shutdown()
