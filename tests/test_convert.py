import shutil
import subprocess

import pytest

from dlm.postprocess.convert import available_for, convert
from dlm.postprocess.video import probe

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


@pytest.fixture
def clip(tmp_path):
    f = tmp_path / "clip.webm"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=25:duration=4",
                    "-f", "lavfi", "-i", "sine=duration=4", "-c:v", "libvpx-vp9", "-deadline", "realtime",
                    "-cpu-used", "8", "-b:v", "2M", "-c:a", "libopus", str(f)], check=True)
    return f


def streams(p):
    return {s["codec_type"]: s for s in probe(p)["streams"]}


def test_to_mp3(clip):
    seen = []
    out = convert(clip, "mp3", seen.append)
    assert out.name == "clip (MP3).mp3" and out.exists() and clip.exists()
    s = streams(out)
    assert s["audio"]["codec_name"] == "mp3" and "video" not in s
    assert seen[-1] == 100.0


def test_to_mp4_and_whatsapp(clip):
    out = convert(clip, "mp4")
    s = streams(out)
    assert s["video"]["codec_name"] == "h264" and s["audio"]["codec_name"] == "aac"
    wa = convert(clip, "whatsapp")
    s = streams(wa)
    assert int(s["video"]["height"]) <= 720 and wa.stat().st_size < 15 * 1024 * 1024


def test_presets_for_audio_files(tmp_path):
    assert {p.key for p in available_for(tmp_path / "a.mp3")} == {"m4a"}
    assert "mkv" not in {p.key for p in available_for(tmp_path / "a.mkv")}
