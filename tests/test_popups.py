"""The Add dialog must open again after an earlier one was closed (it's deleted on close)."""
import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_add_dialog_reopens_after_close(tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path))
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    from dlm.core.manager import DownloadManager
    from dlm.core.settings import Settings
    from dlm.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")))
    m.start()
    w = MainWindow(m)
    try:
        for _ in range(3):
            w._on_browser_add({"urls": ["http://127.0.0.1:1/a.zip"], "referer": ""})
            app.processEvents()
            assert w._popups[-1].isVisible()
            w._popups[-1].close()
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    finally:
        w.timer.stop()
        m.shutdown()
