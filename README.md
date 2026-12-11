# DLM: Download Manager for Windows

A fast, reliable personal download manager.

## Status

**Step 1 of 4: download engine (done).** Command line only for now.

- Downloads over several connections at once (default 8), and keeps every connection busy until the end by splitting the largest remaining piece.
- Pause and resume, including after a crash or reboot (progress is saved every second to `<file>.dlm.json`).
- Automatic retry with backoff when a connection drops.
- Detects when the file changed on the server and restarts instead of producing a corrupt file.
- Verifies the size (and an optional checksum) before renaming `<file>.part` to the real name, so a finished file is never broken.
- Speed limit, safe Windows file names, and no overwriting of existing files (`file (1).zip`).

Next: video index fix (fixes freezing when you skip forward in a video) and video site support, then the full UI, then the browser extension (Chrome, Brave, Edge, Firefox) and installer.

## Try it

```
pip install -r requirements.txt
python -m dlm get "https://example.com/file.zip" -o Downloads -c 8
python -m dlm get URL -l 2M                          # limit to 2 MB/s
python -m dlm get URL --checksum sha256:<hash>       # verify after download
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
