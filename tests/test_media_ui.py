"""Library, clip cutter and auto-follow screens open and work end to end (offscreen)."""
import os
import shutil
import subprocess
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path))
    from PySide6.QtWidgets import QApplication
    from dlm.core.manager import DownloadManager
    from dlm.core.settings import Settings
    from dlm.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")))
    m.start()
    w = MainWindow(m)
    yield app, m, w
    w.timer.stop()
    if getattr(w, "_library", None):
        w._library.shutdown()
    m.shutdown()


def _wait(app, cond, secs=30):
    end = time.time() + secs
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.05)
    return False


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_library_and_clip(window, tmp_path):
    app, m, w = window
    from dlm.core.manager import Item
    vdir = tmp_path / "dl" / "Video"
    vdir.mkdir(parents=True)
    src = vdir / "clip me.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=25:duration=5",
                    "-f", "lavfi", "-i", "sine=duration=5", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(src)],
                   check=True)
    it = Item(url="https://example.com/v.mp4", filename=src.name, dest=str(src), status="completed",
              completed_at=time.time())
    m.items[it.id] = it

    w.open_library()
    lib = w._library
    assert lib.list.count() == 1
    lib.lib.remember(str(src), 10, 60)
    lib.reload()
    lib.kind.setCurrentIndex(lib.kind.findData("started"))
    assert lib.list.count() == 1
    lib.kind.setCurrentIndex(0)
    w.open_library(str(src))
    assert lib.current and lib.current.path == str(src)

    from dlm.ui.clip import ClipDialog
    dlg = ClipDialog(m, str(src), it.id, w)
    dlg.start.setText("1")
    dlg.end.setText("3")
    assert dlg.save_btn.isEnabled()
    dlg.end.setText("0:00.5")
    assert not dlg.save_btn.isEnabled()
    dlg.end.setText("3")
    gif = next(b for b in dlg.modes.buttons() if b.property("mode") == "gif")
    gif.setChecked(True)
    dlg._save()
    assert _wait(app, lambda: any(i.dest.endswith(".gif") and i.status == "completed" for i in m.items.values()))


def test_add_dialog_clip_option(window):
    app, m, w = window
    from dlm.ui.dialogs import AddDialog
    d = AddDialog(m, "")
    d.clip_opts.offer(300, video=True)
    d.clip_opts.enable.setChecked(True)
    assert d.clip_opts.value()["end"] == 300
    d.clip_opts.start.setText("4:00")
    d.clip_opts.end.setText("1:00")
    assert isinstance(d.clip_opts.value(), str)
    d.clip_opts.start.setText("1:00")
    d.clip_opts.end.setText("1:30")
    d.clip_opts.mode.setCurrentIndex(d.clip_opts.mode.findData("gif"))
    assert d.clip_opts.value() == {"start": 60, "end": 90, "mode": "gif", "width": 480, "fps": 12}
    d.close()


def test_follow_screens(window):
    app, m, w = window
    from dlm.core.follow import Entry
    from dlm.ui.follow import FollowEditDialog, FollowsDialog
    w.follower.fetch = lambda f: ("Test Pod", [Entry("e1", "http://127.0.0.1:1/e1.mp3", "Episode 1", 0, True)])
    dlg = FollowsDialog(w.follower, w)
    ed = FollowEditDialog(w.follower, None, dlg, "https://example.com/feed.xml")
    ed.keep.setValue(3)
    ed._ok()
    assert _wait(app, lambda: w.follower.follows and w.follower.follows[0].last_check > 0)
    f = w.follower.follows[0]
    assert f.name == "Test Pod" and f.keep_last == 3
    assert _wait(app, lambda: any(i.url.endswith("e1.mp3") for i in m.items.values()))
    dlg.fill()
    assert dlg.table.rowCount() == 1
    dlg.table.selectRow(0)
    dlg.toggle()
    assert not f.enabled
    dlg.done(0)
