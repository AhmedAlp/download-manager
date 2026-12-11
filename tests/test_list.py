"""Download list: moving files in bulk, header sorting, select-all and the multi-select bar."""
import os
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _manager(tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path))
    from dlm.core.manager import DownloadManager
    from dlm.core.settings import Settings
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")))
    m.start()
    return m


def test_move_files(tmp_path, monkeypatch):
    m = _manager(tmp_path, monkeypatch)
    try:
        src = tmp_path / "dl" / "a.zip"
        src.parent.mkdir(parents=True)
        src.write_bytes(b"x" * 10)
        done = m.add("http://127.0.0.1:1/a.zip", start=False)
        done.status, done.dest = "completed", str(src)
        waiting = m.add("http://127.0.0.1:1/b.zip", start=False)
        half = m.add("http://127.0.0.1:1/c.zip", start=False)
        half.status, half.downloaded = "paused", 5
        target = tmp_path / "moved"
        moved, skipped = m.move_files([done.id, waiting.id, half.id], str(target)).result(10)
        assert (moved, skipped) == (2, 1)
        assert (target / "a.zip").read_bytes() == b"x" * 10 and not src.exists()
        assert done.dest == str(target / "a.zip")
        assert waiting.dest_dir == str(target) and half.dest_dir == ""
    finally:
        m.shutdown()


def test_header_sort_and_bulk_bar(tmp_path, monkeypatch):
    from PySide6.QtCore import QItemSelectionModel, Qt
    from PySide6.QtWidgets import QApplication
    from dlm.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    m = _manager(tmp_path, monkeypatch)
    w = MainWindow(m)
    try:
        for n, size in (("b.zip", 30), ("a.zip", 10), ("c.zip", 20)):
            it = m.add(f"http://127.0.0.1:1/{n}", start=False)
            it.filename, it.size = n, size
            time.sleep(0.01)
        w._refresh()
        app.processEvents()
        names = lambda: [w.proxy.index(r, 0).data() for r in range(w.proxy.rowCount())]  # noqa: E731
        w._header_sort("name")
        assert names() == ["a.zip", "b.zip", "c.zip"] and w.list_header.ascending
        w._header_sort("name")
        assert names() == ["c.zip", "b.zip", "a.zip"]
        w._header_sort("size")
        assert names() == ["b.zip", "c.zip", "a.zip"]
        assert w.sort_box.currentData() == (w.proxy.sortColumn(), Qt.DescendingOrder)

        w.show()
        w.table.selectionModel().select(w.proxy.index(0, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        app.processEvents()
        assert not w.bulk.isVisible() and w.list_header.check_state == 1
        w.list_header.select_all.emit(True)
        app.processEvents()
        assert w.bulk.isVisible() and w.list_header.check_state == 2
        assert "3" in w.bulk_count.text()
        w._select_where(lambda i: i.filename == "a.zip")
        w._invert_selection()
        assert sorted(i.filename for i in w.selected()) == ["b.zip", "c.zip"]
        w.table.clearSelection()
        app.processEvents()
        assert not w.bulk.isVisible() and w.list_header.check_state == 0

        w.set_compact(False)
        assert not w.delegate.compact and w.list_header.isHidden()
        w.set_compact(True)
        assert w.delegate.compact and m.settings.list_compact
    finally:
        w.timer.stop()
        m.shutdown()
