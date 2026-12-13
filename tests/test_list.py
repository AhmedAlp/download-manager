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


def test_day_groups_details_drag_and_palette(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from dlm.ui.main_window import MainWindow
    from dlm.ui.palette import rank
    from dlm.ui.widgets import day_group
    app = QApplication.instance() or QApplication([])
    m = _manager(tmp_path, monkeypatch)
    w = MainWindow(m)
    try:
        now = time.time()
        assert day_group(now) == "Today" and day_group(now - 86400) == "Yesterday"
        assert day_group(now - 9 * 86400) == "Earlier"
        f = tmp_path / "Holiday Trip.mp4"
        f.write_bytes(b"v")
        items = []
        for n, age in (("Holiday Trip.mp4", 0), ("b.zip", 86400), ("c.zip", 9 * 86400)):
            it = m.add(f"http://127.0.0.1:1/{n}", start=False)
            it.filename, it.added_at = n, now - age
            items.append(it)
        items[0].status, items[0].dest = "completed", str(f)
        w.show()
        w._refresh()
        app.processEvents()
        assert w.delegate.grouping and w.delegate.group_counts == {"Today": 1, "Yesterday": 1, "Earlier": 1}
        idx = [w.proxy.index(r, 0) for r in range(3)]
        assert [w.delegate.group_start(i) for i in idx] == ["Today", "Yesterday", "Earlier"]
        w._header_sort("name")
        assert not w.delegate.grouping
        w._header_sort("added")
        assert w.delegate.grouping
        w.set_group_by_day(False)
        assert not w.delegate.grouping
        w.set_group_by_day(True)

        # Ctrl+K: words must all match; picking a download selects it and opens the side panel
        entries = w.palette_entries()
        found = rank(entries, "holiday")
        assert found[0].title == "Holiday Trip.mp4" and found[0].kind == "download"
        assert not [e for e in rank(entries, "hol") if e.kind == "action"]
        assert rank(entries, "settings")[0].title == "Settings"
        w.search.setText("zzz")
        found[0].run()
        app.processEvents()
        assert w.search.text() == "" and [i.filename for i in w.selected()] == ["Holiday Trip.mp4"]
        assert w._details_open and w.details.isVisible()

        # Finished files drag out as files; unfinished ones reorder instead
        assert w._drag_files(items[0]) == [str(f)]
        assert w._drag_files(items[1]) == []

        w.open_palette()
        app.processEvents()
        assert w._palette.isVisible() and w._palette.list.currentItem() is not None
        w._palette.reject()
    finally:
        w.timer.stop()
        m.shutdown()
