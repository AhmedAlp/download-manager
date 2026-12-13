"""Watch any page: link extraction, filters, the automatic "main list", and new-link downloads."""
import asyncio

import pytest

from dlm.core.follow import Follow, Follower, FollowStore, page_entries
from dlm.core.watch import WatchError, extract_links, normalize, parse_pattern, read_page, select

PAGE = """<html><head><title>My Show - Watch</title></head><body>
<nav><a href="/">Home</a><a href="/login">Login</a><a href="/series/">Series</a><a href="/about">About</a></nav>
<ul>
 <li><a href="/watch/my-show-s01e01">Episode 1</a></li>
 <li><a href="/watch/my-show-s01e02#play">Episode <b>2</b></a></li>
 <li><a href="/watch/my-show-s01e03">Episode 3</a></li>
 <li><a href="/watch/my-show-trailer">Trailer</a></li>
</ul>
<a href="https://ads.example.net/x">Ad</a><a href="javascript:void(0)">x</a>
<a href="/files/extra.zip">Extras</a>
</body></html>"""
URL = "https://films.example.com/series/my-show"


def test_extract_and_auto_select():
    links = extract_links(PAGE, URL)
    urls = [link.url for link in links]
    assert "https://films.example.com/watch/my-show-s01e02" in urls  # fragment dropped
    assert not any(u.startswith("javascript") for u in urls)
    ep2 = next(link for link in links if link.url.endswith("e02"))
    assert ep2.text == "Episode 2"
    chosen = [link.url.rsplit("/", 1)[-1] for link in select(links, URL)]
    # the episode list (look-alike links) plus files; not the menu, the ad or the login page
    assert chosen == ["my-show-s01e01", "my-show-s01e02", "my-show-s01e03", "my-show-trailer", "extra.zip"]


def test_filters():
    links = extract_links(PAGE, URL)
    pick = lambda p: [link.url.rsplit("/", 1)[-1] for link in select(links, URL, p)]  # noqa: E731
    assert pick("episode, -trailer") == ["my-show-s01e01", "my-show-s01e02", "my-show-s01e03"]
    assert pick("/s01e0[13]/") == ["my-show-s01e01", "my-show-s01e03"]
    assert parse_pattern("Trailer")("…/my-show-TRAILER")
    with pytest.raises(WatchError):
        parse_pattern("/([/")


def test_hidden_browser_fallback():
    calls = []
    empty = "<html><title>App</title><div id=root></div></html>"
    title, links, used = read_page(URL, "episode", "SID=1", "auto",
                                   fetch=lambda u, c: calls.append(("get", c)) or empty,
                                   renderer=lambda u: calls.append(("render",)) or PAGE)
    assert used and len(links) == 3 and title == "My Show - Watch"
    assert calls == [("get", "SID=1"), ("render",)]
    _, links, used = read_page(URL, "episode", fetch=lambda u, c: PAGE, renderer=lambda u: 1 / 0)
    assert not used and len(links) == 3


def test_new_links_download(tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path))
    from dlm.core.manager import DownloadManager
    from dlm.core.settings import Settings
    import dlm.core.watch as watch
    m = DownloadManager(Settings(download_dir=str(tmp_path / "dl")))
    m.start()
    pages = [PAGE]
    monkeypatch.setattr(watch, "fetch_html", lambda url, cookies="": pages[-1])
    try:
        fol = Follower(m, FollowStore(tmp_path / "follows.json"))
        f = Follow(url=URL, kind="page", pattern="episode", cookies="SID=1", backfill=0)
        fol.store.follows.append(f)

        def check():
            return asyncio.run_coroutine_threadsafe(fol._check(f), m._loop).result(10)
        assert check() == []  # first check: remembers what's there
        assert f.name == "My Show - Watch" and len(f.seen) == 3
        pages.append(PAGE.replace("</ul>", '<li><a href="/watch/my-show-s01e04">Episode 4</a></li></ul>'))
        added = check()
        assert [i.url for i in added] == ["https://films.example.com/watch/my-show-s01e04"]
        it = added[0]
        assert it.referer == URL and it.cookies == "SID=1" and it.kind == "site"
        assert check() == []  # nothing new the next time
        assert normalize(it.url) in f.seen
        title, entries = page_entries(f)
        assert len(entries) == 4
    finally:
        m.shutdown()
