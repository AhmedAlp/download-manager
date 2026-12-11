import shutil
import subprocess

import pytest

from dlm.postprocess import VideoFixError, diagnose, fix_video
from dlm.postprocess.video import mp4_top_level_boxes, probe
from dlm.sites import is_supported_site
from dlm.sites.ytdlp import format_selector

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def make_video(path, *extra):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=6",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
         "-c:v", "libx264", "-preset", "ultrafast", "-g", "25", "-c:a", "aac", *extra, str(path)],
        check=True,
    )
    return path


def test_mp4_with_index_at_end_gets_fixed(tmp_path):
    f = make_video(tmp_path / "v.mp4")  # ffmpeg's default puts moov at the end
    boxes = mp4_top_level_boxes(f)
    assert boxes.index("moov") > boxes.index("mdat")
    assert "at the end" in diagnose(f)
    r = fix_video(f)
    assert r.changed and r.path == f
    boxes = mp4_top_level_boxes(f)
    assert boxes.index("moov") < boxes.index("mdat")
    assert diagnose(f) is None
    assert abs(float(probe(f)["format"]["duration"]) - 6) < 0.2


def test_good_mp4_is_left_alone(tmp_path):
    f = make_video(tmp_path / "v.mp4", "-movflags", "+faststart")
    mtime = f.stat().st_mtime_ns
    r = fix_video(f)
    assert not r.changed
    assert f.stat().st_mtime_ns == mtime


def test_fragmented_mp4_gets_fixed(tmp_path):
    f = make_video(tmp_path / "v.mp4", "-movflags", "frag_keyframe+empty_moov")
    assert "fragmented" in diagnose(f)
    fix_video(f)
    assert "moof" not in mp4_top_level_boxes(f)
    assert diagnose(f) is None


def test_mkv_without_cues_gets_fixed(tmp_path):
    f = make_video(tmp_path / "v.mkv", "-live", "1")
    assert diagnose(f) == "seek index (Cues) is missing"
    fix_video(f)
    assert diagnose(f) is None


def test_ts_becomes_mp4(tmp_path):
    f = make_video(tmp_path / "v.ts")
    r = fix_video(f)
    assert r.path.suffix == ".mp4" and r.path.exists() and not f.exists()
    assert diagnose(r.path) is None
    assert len([s for s in probe(r.path)["streams"] if s["codec_type"] in ("audio", "video")]) == 2


def test_truncated_mp4_is_reported_not_touched(tmp_path):
    f = make_video(tmp_path / "v.mp4", "-movflags", "+faststart")
    data = f.read_bytes()
    f.write_bytes(data[: len(data) // 2])
    with pytest.raises(VideoFixError, match="incomplete"):
        fix_video(f)
    assert f.stat().st_size == len(data) // 2


def test_site_detection():
    assert is_supported_site("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert is_supported_site("https://vimeo.com/76979871")
    assert not is_supported_site("https://example.com/files/setup.exe")


def test_format_selector():
    assert "height<=1080" in format_selector(1080, False)
    assert format_selector(None, True).startswith("bestaudio")
