import os
from pathlib import Path

from dlm.core.manager import DownloadManager
from dlm.core.settings import Settings
from test_manager import wait_for


def _start_and_expire(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path / "home"))
    server.delay = 0.2
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")), db_path=tmp_path / "db.json")
    m.start()
    it = m.add(server.url)
    assert wait_for(lambda: it.downloaded > 300_000)
    m.pause(it.id)
    assert wait_for(lambda: it.status == "paused")
    server.status_override = 403  # next day: the link has expired
    m.resume(it.id)
    assert wait_for(lambda: it.status == "failed")
    assert it.link_expired, it.error
    server.status_override = None
    server.delay = 0
    return m, it


def test_continue_with_fresh_link(server, tmp_path, monkeypatch):
    m, it = _start_and_expire(server, tmp_path, monkeypatch)
    got = it.downloaded
    assert m.find_expired_match(it.filename, len(server.data)) is it
    before = server.requests
    new = server.url + "?token=fresh"
    assert m.refresh_link(it.id, new).result(10) == ""
    assert wait_for(lambda: it.status == "completed")
    assert it.url == new
    assert Path(it.dest).read_bytes() == server.data
    assert got > 0 and server.requests - before < 40  # continued, not started over
    m.shutdown()


def test_refuses_a_different_file(server, tmp_path, monkeypatch):
    m, it = _start_and_expire(server, tmp_path, monkeypatch)
    server.set_data(os.urandom(len(server.data)), '"v2"')  # same size, different bytes
    reason = m.refresh_link(it.id, server.url + "?other").result(10)
    assert "different" in reason
    assert it.status == "failed"
    server.set_data(b"x" * 1000, '"v3"')
    assert "different file" in m.refresh_link(it.id, server.url + "?small").result(10)
    m.shutdown()
