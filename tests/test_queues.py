from datetime import datetime

from dlm.core.manager import DownloadManager
from dlm.core.queues import Queue
from dlm.core.settings import Settings
from test_manager import wait_for


def test_time_window():
    q = Queue("Night", schedule_enabled=True, start="23:00", stop="07:00", days=[0])  # Monday nights
    mon, tue = datetime(2026, 12, 7), datetime(2026, 12, 8)
    assert q.is_open(mon.replace(hour=23, minute=30))
    assert q.is_open(tue.replace(hour=6, minute=59))  # still Monday's window
    assert not q.is_open(tue.replace(hour=7))
    assert not q.is_open(tue.replace(hour=23, minute=30))  # Tuesday not ticked
    day = Queue("Day", schedule_enabled=True, start="09:00", stop="17:00")
    assert day.is_open(mon.replace(hour=12)) and not day.is_open(mon.replace(hour=18))
    assert Queue("Always").is_open(mon)


def test_closed_queue_waits_and_own_limit(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path / "home"))
    server.data = server.data[:400_000]
    server.delay = 0.05
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl"), max_active=5), db_path=tmp_path / "db.json")
    closed = Queue("Night", schedule_enabled=True, start="00:00", stop="00:00", days=[])  # never open
    one = Queue("One at a time", max_active=1)
    m.save_queue(closed)
    m.save_queue(one)
    m.start()
    night = m.add(server.url.replace("test%20file", "night"), queue=closed.id)
    a = m.add(server.url.replace("test%20file", "a"), queue=one.id)
    b = m.add(server.url.replace("test%20file", "b"), queue=one.id)
    assert wait_for(lambda: a.status == "downloading")
    assert b.status == "queued"  # its queue runs one at a time
    assert wait_for(lambda: a.status == "completed" and b.status == "completed")
    assert night.status == "queued" and night.note.startswith("Waiting for Night")
    m.move_to_queue([night.id], "main")
    assert wait_for(lambda: night.status == "completed")
    m.remove_queue(one.id)
    assert a.queue == "main"
    m.shutdown()


def test_reorder_decides_what_starts_first(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path / "home"))
    server.data = server.data[:200_000]
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl"), max_active=1), db_path=tmp_path / "db.json")
    items = [m.add(server.url.replace("test%20file", f"f{i}"), start=False) for i in range(3)]
    m.start()
    m.move_before([items[2].id], items[0].id)
    assert wait_for(lambda: [i.id for i in m.ordered()] == [items[2].id, items[0].id, items[1].id])
    m.resume_all()
    assert wait_for(lambda: all(i.status == "completed" for i in items))
    done = sorted(items, key=lambda i: i.completed_at)
    assert [i.id for i in done] == [items[2].id, items[0].id, items[1].id]
    m.shutdown()
