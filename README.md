# DLM: Download Manager for Windows

A fast, reliable personal download manager.

## Status

**Steps 1 and 2 of 4 done** (download engine, video fix, video sites). Command line only for now.

- Downloads over several connections at once (default 8), and keeps every connection busy until the end by splitting the largest remaining piece.
- Pause and resume, including after a crash or reboot (progress is saved every second to `<file>.dlm.json`).
- Automatic retry with backoff when a connection drops.
- Detects when the file changed on the server and restarts instead of producing a corrupt file.
- Verifies the size (and an optional checksum) before renaming `<file>.part` to the real name, so a finished file is never broken.
- Speed limit, safe Windows file names, and no overwriting of existing files (`file (1).zip`).

- **Video seeking fix:** every downloaded video is checked, and if skipping forward would freeze or keep loading (index at the end of an MP4, fragmented MP4, MKV/WebM with no index, TS/FLV streams), it is remuxed with ffmpeg. Streams are copied, not re-encoded: no quality loss, takes seconds. The fixed copy is verified against the original before it replaces it.
- **Video sites:** YouTube and ~1800 other sites through yt-dlp, with quality choice, audio-only (MP3), subtitles, playlists, and browser login cookies.

Next: the full UI, then the browser extension (Chrome, Brave, Edge, Firefox) and installer.

## Try it

```
pip install -r requirements.txt
python -m dlm get "https://example.com/file.zip" -o Downloads -c 8
python -m dlm get URL -l 2M                          # limit to 2 MB/s
python -m dlm get URL --checksum sha256:<hash>       # verify after download
```

Video sites and fixing existing videos (needs ffmpeg on PATH for now; the installer will include it):

```
python -m dlm get "https://www.youtube.com/watch?v=..." -q 1080
python -m dlm get URL --audio-only
python -m dlm get URL --playlist
python -m dlm fix "C:\Videos\movie.mp4"            # fix a video you already have
python -m dlm fix --check "C:\Videos\*.mp4"         # just report
```

Press Ctrl+C to pause. Resume with:

```
python -m dlm resume "Downloads/file.zip.dlm.json"
```

## Tests

```
pip install -r requirements-dev.txt
python -m pytest
```
