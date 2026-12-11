from dlm.core.history import History, normalize_url


def test_normalize_url_same_video_same_key():
    a = normalize_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s")
    assert a == normalize_url("https://youtu.be/dQw4w9WgXcQ?si=abc")
    assert a == normalize_url("https://youtube.com/shorts/dQw4w9WgXcQ")
    assert normalize_url("https://EX.com/a.zip?utm_source=x#frag") == normalize_url("https://ex.com/a.zip")
    assert normalize_url("https://ex.com/a.zip?id=1") != normalize_url("https://ex.com/a.zip?id=2")


def test_history_persists_and_finds(tmp_path):
    h = History(tmp_path / "h.jsonl")
    h.add("https://ex.com/file.zip?utm_campaign=y", "file.zip", str(tmp_path / "file.zip"), 123)
    h2 = History(tmp_path / "h.jsonl")
    e = h2.find("https://ex.com/file.zip")
    assert e and e.filename == "file.zip" and not e.exists
    assert h2.search("FILE")[0].size == 123
    h2.clear()
    assert History(tmp_path / "h.jsonl").find("https://ex.com/file.zip") is None
