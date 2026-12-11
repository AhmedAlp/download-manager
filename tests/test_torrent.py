import os

import pytest

lt = pytest.importorskip("libtorrent")

from dlm.sites.torrent import TorrentDownloader, is_torrent, magnet_name  # noqa: E402


def _same(a, b) -> bool:
    import hashlib
    return hashlib.sha256(a.read_bytes()).digest() == hashlib.sha256(b.read_bytes()).digest()


def test_detect():
    assert is_torrent("magnet:?xt=urn:btih:abc&dn=Ubuntu%2024.04")
    assert is_torrent("https://example.com/file.torrent?x=1")
    assert not is_torrent("https://example.com/file.zip")
    assert magnet_name("magnet:?xt=urn:btih:abc&dn=Ubuntu%2024.04") == "Ubuntu 24.04"


@pytest.fixture
def seeder(tmp_path):
    """A second torrent client on this machine, sharing a small folder."""
    src = tmp_path / "seed" / "My Pack"
    src.mkdir(parents=True)
    (src / "a.bin").write_bytes(os.urandom(700_000))
    (src / "b.txt").write_bytes(b"hello torrent\n" * 1000)
    fs = lt.file_storage()
    lt.add_files(fs, str(src))
    ct = lt.create_torrent(fs, 16 * 1024)
    lt.set_piece_hashes(ct, str(src.parent))
    data = lt.bencode(ct.generate())
    tfile = tmp_path / "pack.torrent"
    tfile.write_bytes(data)
    ses = lt.session({"listen_interfaces": "127.0.0.1:0", "enable_dht": False, "enable_lsd": False,
                      "enable_upnp": False, "enable_natpmp": False, "allow_multiple_connections_per_ip": True})
    atp = lt.add_torrent_params()
    atp.ti = lt.torrent_info(str(tfile))
    atp.save_path = str(src.parent)
    h = ses.add_torrent(atp)
    h.force_recheck()
    yield tfile, src, ("127.0.0.1", ses.listen_port()), atp.ti
    del ses


async def test_download_torrent_file(seeder, tmp_path):
    tfile, src, peer, ti = seeder
    got = []
    d = TorrentDownloader(str(tfile), tmp_path / "dl", on_progress=got.append, peers=[peer],
                          cache_dir=tmp_path / "cache")
    import asyncio
    status = await asyncio.wait_for(d.run(), 60)
    assert status.value == "completed"
    assert d.files == [tmp_path / "dl" / "My Pack"]
    assert _same(tmp_path / "dl" / "My Pack" / "a.bin", src / "a.bin")
    assert _same(tmp_path / "dl" / "My Pack" / "b.txt", src / "b.txt")
    assert got and got[-1].total == 700_000 + 14_000


async def test_magnet_gets_file_list_from_peer(seeder, tmp_path):
    tfile, src, peer, ti = seeder
    magnet = lt.make_magnet_uri(ti)
    d = TorrentDownloader(magnet, tmp_path / "dl2", peers=[peer], cache_dir=tmp_path / "cache")
    import asyncio
    assert (await asyncio.wait_for(d.run(), 60)).value == "completed"
    assert _same(tmp_path / "dl2" / "My Pack" / "a.bin", src / "a.bin")
    assert list((tmp_path / "cache").glob("*.torrent"))  # remembered for next time


def test_manager_recognizes_magnets(tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path / "home"))
    from dlm.core.manager import DownloadManager
    from dlm.core.settings import Settings
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")), db_path=tmp_path / "db.json")
    it = m.add("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Big%20Buck%20Bunny", start=False)
    assert it.kind == "torrent" and it.filename == "Big Buck Bunny"
