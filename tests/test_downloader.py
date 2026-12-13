import asyncio
import hashlib
import os
from pathlib import Path

import pytest

from dlm.engine import Downloader, DownloadError, DownloadState, Status
from dlm.engine.naming import sanitize, unique_path


async def test_multi_connection_download(server, tmp_path):
    d = Downloader(server.url, tmp_path, connections=8)
    st = await d.run()
    assert st.status == Status.COMPLETED
    out = Path(st.dest)
    assert out.name == "test file.bin"
    assert out.read_bytes() == server.data
    assert not Path(str(out) + ".part").exists()
    assert not Path(str(out) + ".dlm.json").exists()
    assert server.requests >= 8  # probe + several connections


async def test_server_without_ranges(server, tmp_path):
    server.ranges = False
    st = await Downloader(server.url, tmp_path, connections=8).run()
    assert Path(st.dest).read_bytes() == server.data


async def test_retries_after_dropped_connections(server, tmp_path):
    server.drop_after = 300_000
    server.drops_left = 6
    st = await Downloader(server.url, tmp_path, connections=4).run()
    assert Path(st.dest).read_bytes() == server.data


async def test_pause_and_resume(server, tmp_path):
    server.delay = 0.05
    d = Downloader(server.url, tmp_path, connections=4)
    task = asyncio.create_task(d.run())
    await asyncio.sleep(0.6)
    d.pause()
    st = await task
    assert st.status == Status.PAUSED
    assert 0 < st.downloaded < len(server.data)
    assert st.state_path.exists() and st.part_path.exists()

    server.delay = 0
    d2 = Downloader.from_state_file(st.state_path, connections=4)
    st2 = await d2.run()
    assert st2.status == Status.COMPLETED
    assert Path(st2.dest).read_bytes() == server.data


async def test_resume_after_crash_uses_saved_state(server, tmp_path):
    """Simulate a crash: only the state file + part file remain."""
    server.delay = 0.15
    d = Downloader(server.url, tmp_path, connections=4)
    task = asyncio.create_task(d.run())
    await asyncio.sleep(3)  # let at least one periodic save happen (slow CI machines need longer)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    d._close_file()
    state_file = d.state.state_path
    saved = DownloadState.load(state_file)
    assert saved.downloaded > 0
    server.delay = 0
    st = await Downloader.from_state_file(state_file).run()
    assert Path(st.dest).read_bytes() == server.data


async def test_file_changed_on_server_restarts(server, tmp_path):
    server.delay = 0.05
    d = Downloader(server.url, tmp_path, connections=4)
    task = asyncio.create_task(d.run())
    await asyncio.sleep(0.5)
    d.pause()
    st = await task
    server.set_data(os.urandom(3 * 1024 * 1024), '"v2"')
    server.delay = 0
    st2 = await Downloader.from_state_file(st.state_path).run()
    assert Path(st2.dest).read_bytes() == server.data  # the new file, not a corrupted mix


async def test_checksum_ok_and_bad(server, tmp_path):
    good = "sha256:" + hashlib.sha256(server.data).hexdigest()
    st = await Downloader(server.url, tmp_path, checksum=good).run()
    assert st.status == Status.COMPLETED
    with pytest.raises(DownloadError, match="Checksum mismatch"):
        await Downloader(server.url, tmp_path, checksum="sha256:00").run()


async def test_existing_file_gets_unique_name(server, tmp_path):
    (tmp_path / "test file.bin").write_bytes(b"old")
    st = await Downloader(server.url, tmp_path).run()
    assert Path(st.dest).name == "test file (1).bin"
    assert (tmp_path / "test file.bin").read_bytes() == b"old"


async def test_content_disposition_name(server, tmp_path):
    server.disposition = "attachment; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf"
    st = await Downloader(server.url, tmp_path).run()
    assert Path(st.dest).name == "résumé.pdf"


async def test_404_fails_fast(server, tmp_path):
    server.status_override = 404
    with pytest.raises(DownloadError, match="404"):
        await Downloader(server.url, tmp_path, max_retries=1).run()


async def test_speed_limit(server, tmp_path):
    server.data = os.urandom(600 * 1024)
    import time
    t = time.monotonic()
    await Downloader(server.url, tmp_path, connections=4, speed_limit=300 * 1024).run()
    assert time.monotonic() - t >= 1.0


def test_sanitize():
    assert sanitize('a<b>:c?.txt') == "a_b__c_.txt"
    assert sanitize("CON.txt") == "_CON.txt"
    assert sanitize("  ") == "download"


def test_unique_path(tmp_path):
    p = tmp_path / "a.zip"
    assert unique_path(p) == p
    p.write_text("x")
    assert unique_path(p).name == "a (1).zip"
