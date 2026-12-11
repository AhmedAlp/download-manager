import shutil
import subprocess

import pytest

from dlm.postprocess.preview import PreviewError, contiguous_prefix, covered, prepare

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffprobe"), reason="ffmpeg not installed")


def test_prefix_and_covered():
    segs = [(0, 99, 50), (100, 199, 100), (200, 299, 0)]
    assert contiguous_prefix(segs) == 50
    assert covered(segs, 100, 199) and not covered(segs, 40, 120)
    assert contiguous_prefix([(0, 99, 100), (100, 199, 30)]) == 130


@needs_ffmpeg
async def test_mp4_with_index_at_end_becomes_playable(server, tmp_path):
    src = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25",
                    "-t", "20", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-b:v", "1M", str(src)], check=True)
    data = src.read_bytes()
    server.set_data(data, '"mp4"')
    n = len(data)
    half = n // 2
    part = tmp_path / "movie.mp4.part"
    part.write_bytes(data[:half] + bytes(n - half))  # first half downloaded, the rest still zeros
    segs = [(0, half - 1, half), (half, n - 1, 0)]
    with pytest.raises(PreviewError):
        await prepare(part, n, segs)  # no link to fetch the index from
    path, prefix = await prepare(part, n, segs, server.url)
    assert prefix == half
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                        str(path)], capture_output=True, text=True)
    assert r.returncode == 0 and float(r.stdout) > 19  # index found: players can open it
    # Decode the downloaded half without errors
    r = subprocess.run(["ffmpeg", "-v", "error", "-t", "8", "-i", str(path), "-f", "null", "-"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
