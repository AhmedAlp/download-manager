"""Auto shutdown: when downloads finish, after a while, or at a date and time."""
import os
import time
from datetime import datetime

import pytest

from dlm.core import power


def test_time_helpers():
    assert power.due_after(1, 30, now=1000) == 1000 + 5400
    assert power.due_after(-1, 0, now=1000) == 1000
    assert power.fmt_left(65) == "1:05" and power.fmt_left(3725) == "1:02:05" and power.fmt_left(-3) == "0:00"
    assert power.seconds_left(1000, now=1100) == 0 and power.seconds_left(1100, now=1000) == 100
    assert power.due_at(datetime(2030, 1, 1, 22, 0)) == datetime(2030, 1, 1, 22, 0).timestamp()
    assert power.is_stale(1000, now=1000 + power.LATE_GRACE + 1)
    assert not power.is_stale(1000, now=1010) and not power.is_stale(0)


@pytest.fixture
def window(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("DLM_HOME", str(tmp_path))
    from PySide6.QtWidgets import QApplication
    from dlm.core.manager import DownloadManager
    from dlm.core.settings import Settings
    from dlm.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")))
    m.start()
    calls = []
    monkeypatch.setattr(m, "power_action", calls.append)
    w = MainWindow(m)
    w.calls = calls
    yield w, app
    w.timer.stop()
    m.shutdown()


def test_dialog_sets_after_and_at_timers(window):
    from PySide6.QtCore import QDateTime
    from dlm.ui.power import AutoShutdownDialog, timer_label
    w, _ = window
    d = AutoShutdownDialog(w.s, w)
    d.action.setCurrentIndex(d.action.findData("sleep"))
    d.r_after.setChecked(True)
    d.hours.setValue(0)
    d.minutes.setValue(0)
    assert not d.ok.isEnabled()  # under a minute
    d.minutes.setValue(30)
    d.apply()
    assert w.s.power_timer_action == "sleep"
    assert 29 * 60 < w.s.power_timer_at - time.time() <= 30 * 60
    assert timer_label(w.s).startswith("Sleep in ")

    d = AutoShutdownDialog(w.s, w)
    assert d.mode() == "at"  # reopens on the running timer
    d.action.setCurrentIndex(d.action.findData("shutdown"))
    target = QDateTime.currentDateTime().addSecs(2 * 3600)
    d.when.setDateTime(target)
    d.apply()
    assert w.s.power_timer_action == "shutdown"
    assert abs(w.s.power_timer_at - target.toSecsSinceEpoch()) < 1

    d = AutoShutdownDialog(w.s, w)
    d.r_done.setChecked(True)
    d.action.setCurrentIndex(d.action.findData("restart"))
    d.apply()
    assert w.s.when_queue_done == "restart" and not w.s.power_timer_action
    assert timer_label(w.s) == "When done: Restart"

    AutoShutdownDialog(w.s, w).turn_off()
    assert w.s.when_queue_done == "nothing" and not w.s.power_timer_action


@pytest.mark.parametrize("answer", [0, 1])
def test_timer_runs_out_warns_then_acts(window, monkeypatch, answer):
    from dlm.ui import dialogs
    w, app = window
    seen = []

    def fake_exec(self):
        seen.append((self.action, self.windowTitle()))
        return answer
    monkeypatch.setattr(dialogs.PowerCountdown, "exec", fake_exec)
    w.s.power_timer_action, w.s.power_timer_at = "shutdown", time.time() - 1
    w._check_power_timer()
    w._check_power_timer()  # no second warning while the first is pending
    for _ in range(5):
        app.processEvents()
    assert seen == [("shutdown", "Shutdown timer")]
    assert w.calls == (["shutdown"] if answer else [])
    assert not w.s.power_timer_action  # one-shot, even when cancelled


def test_queue_done_restart(window, monkeypatch):
    from dlm.ui import dialogs
    w, _ = window
    monkeypatch.setattr(dialogs.PowerCountdown, "exec", lambda self: 1)
    w.s.when_queue_done = "restart"
    w._queue_done()
    assert w.calls == ["restart"]
