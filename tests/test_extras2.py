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
