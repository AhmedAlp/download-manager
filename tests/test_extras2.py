"""Defender result parsing, checksums, browser cookies for video sites, page grabber dialog."""
import hashlib
import os

import pytest

from dlm.postprocess.scan import CLEAN, ERROR, THREAT, hashes, matches, parse_result
from dlm.sites.ytdlp import cookie_file


def test_defender_results():
    assert parse_result(0, "Scan finished.").status == CLEAN
    r = parse_result(2, "Threat                  : Trojan:Win32/Wacatac.B!ml\nResources : 1 total")
    assert r.status == THREAT and r.detail.startswith("Trojan:Win32")
    assert parse_result(5, "CmdTool: Failed with hr = 0x80508023").status == ERROR


def test_checksums(tmp_path):
    f = tmp_path / "x.bin"
    f.write_bytes(os.urandom(100_000))
    h = hashes(f)
    assert h["sha256"] == hashlib.sha256(f.read_bytes()).hexdigest()
    assert matches(h["sha256"].upper(), h) is True
    assert matches("sha256:" + h["sha256"], h) is True
    assert matches("SHA-1:" + h["sha1"], h) is True
    assert matches("md5:" + "0" * 32, h) is False
    assert matches("", h) is None


def test_cookie_file_for_signed_in_sites():
    p = cookie_file("SID=abc; token=x=y", "https://www.example.co/watch?v=1")
    lines = open(p, encoding="utf-8").read().splitlines()
    assert lines[0].startswith("# Netscape")
    assert lines[1].split("\t")[0] == ".example.co" and lines[2].split("\t")[5:] == ["token", "x=y"]
    assert cookie_file("", "https://a.com") is None


def test_grab_dialog_adds_picked(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("DLM_HOME", str(tmp_path))
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from dlm.core.manager import DownloadManager
    from dlm.core.settings import Settings
    from dlm.ui.grab import GrabDialog
    QApplication.instance() or QApplication([])
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")))
    m.start()
    try:
        items = [{"url": "http://127.0.0.1:1/big.jpg", "type": "image", "w": 1200, "h": 800},
                 {"url": "http://127.0.0.1:1/icon.png", "type": "image", "w": 64, "h": 64},
                 {"url": "http://127.0.0.1:1/v/master.m3u8", "type": "stream"}]
        d = GrabDialog(m, items, "My page", "http://127.0.0.1:1/page")
        assert len(d._picked()) == 2  # the small icon is hidden
        d.grid.item(0).setCheckState(Qt.Unchecked)
        d._download()
        kinds = sorted(i.kind for i in m.items.values())
        assert kinds == ["site"]
        it = next(iter(m.items.values()))
        assert it.dest_dir.endswith("My page") and it.referer == "http://127.0.0.1:1/page"
    finally:
        m.shutdown()


def test_slow_hours_limit(tmp_path, monkeypatch):
    from datetime import datetime
    monkeypatch.setenv("DLM_HOME", str(tmp_path))
    from dlm.core.manager import DownloadManager
    from dlm.core.settings import Settings
    m = DownloadManager(Settings(download_dir=str(tmp_path), global_speed_limit=2_000_000, slow_hours=True,
                                 slow_limit=300_000, slow_start="09:00", slow_stop="18:00"))
    assert m.effective_global_limit(datetime(2026, 12, 11, 10, 0)) == 300_000
    assert m.effective_global_limit(datetime(2026, 12, 11, 20, 0)) == 2_000_000
    m.settings.global_speed_limit = 0
    assert m.effective_global_limit(datetime(2026, 12, 11, 20, 0)) == 0


def test_sort_rules_and_site_folders():
    from dlm.core.settings import Settings, site_name
    s = Settings(download_dir="/d", sort_by_site=True,
                 sort_rules=[{"by": "ext", "value": "pdf, epub", "folder": "Books"},
                             {"by": "type", "value": "Music", "folder": "Songs"},
                             {"by": "site", "value": "github.com", "folder": "Code"}])
    assert s.folder_for("a.mp4", "https://www.youtube.com/watch?v=1").replace("\\", "/") == "/d/Video/YouTube"
    assert s.folder_for("b.jpg", "https://scontent.cdninstagram.com/b.jpg").replace("\\", "/") == "/d/Images/Instagram"
    assert s.folder_for("c.PDF", "https://x.com/c.pdf").replace("\\", "/") == "/d/Books"
    assert s.folder_for("d.mp3", "https://a.com/d.mp3").replace("\\", "/") == "/d/Songs"
    assert s.folder_for("e.zip", "https://codeload.github.com/e").replace("\\", "/") == "/d/Code"
    assert site_name("files.example.co.uk") == "Example"


def test_gallery_messages_to_items():
    pytest.importorskip("gallery_dl")
    from gallery_dl.extractor.message import Message
    from dlm.sites.gallery import GalleryError, is_gallery, items_from
    data = [(Message.Directory, {"category": "instagram", "description": "Sunset\nmore"}),
            (Message.Url, "https://cdn.example/a.jpg?x=1", {"filename": "a1", "extension": "jpg", "width": 1080}),
            (Message.Url, "https://cdn.example/b.mp4", {"filename": "b1", "extension": "mp4"}),
            (Message.Url, "ytdl:https://x.com/i/status/1", {})]
    g = items_from(data, "u")
    assert g.title == "Sunset" and g.site == "instagram"
    assert [(i["type"], i["name"]) for i in g.items] == [("image", "a1.jpg"), ("video", "b1.mp4"), ("stream", "")]
    assert g.items[2]["url"] == "https://x.com/i/status/1"
    assert is_gallery("https://www.instagram.com/p/ABC/") and not is_gallery("https://example.com/a.zip")
    with pytest.raises(GalleryError):
        items_from([(-1, {"error": "AuthRequired", "message": "login needed"})], "u")
