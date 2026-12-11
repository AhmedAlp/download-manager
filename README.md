<p align="center"><img src="assets/logo.svg" width="420" alt="Barq Download Manager"></p>

# Barq: Download Manager for Windows

*Barq* means lightning.

A fast, reliable personal download manager.

## Status

**All 4 steps done:** download engine, video fix, video sites, full UI, browser extension and Windows installer.

![Barq main window](docs/screenshot-dark.png)

- Downloads over several connections at once (default 8), and keeps every connection busy until the end by splitting the largest remaining piece.
- Pause and resume, including after a crash or reboot (progress is saved every second to `<file>.dlm.json`).
- Automatic retry with backoff when a connection drops.
- Detects when the file changed on the server and restarts instead of producing a corrupt file.
- Verifies the size (and an optional checksum) before renaming `<file>.part` to the real name, so a finished file is never broken.
- Speed limit, safe Windows file names, and no overwriting of existing files (`file (1).zip`).

- **Video seeking fix:** every downloaded video is checked, and if skipping forward would freeze or keep loading (index at the end of an MP4, fragmented MP4, MKV/WebM with no index, TS/FLV streams), it is remuxed with ffmpeg. Streams are copied, not re-encoded: no quality loss, takes seconds. The fixed copy is verified against the original before it replaces it.
- **Video sites:** YouTube and ~1800 other sites through yt-dlp, with quality choice, audio-only (MP3), subtitles, playlists, and browser login cookies.

- **App window:** dark and light themes, sidebar filters (Downloading, Completed, Unfinished, Failed) and categories, search, live speed and time left, a per-connection map of each download, right-click menu (open, show in folder, resume, pause, download again, fix video, per-download speed limit, copy link, delete), drag-and-drop links, Ctrl+V to paste a link, "Add many" for batch links with `[01-20]` ranges.
- **Queue and scheduler:** how many downloads run at once, overall speed limit from the status bar, start and stop times by day, sleep or shut down when everything finishes.
- **Tray:** keeps running in the system tray, notifies on finish or failure, offers to download links you copy, can start with Windows.
- **Smart queues:** extra queues (e.g. "Night") with their own time window, speed limit and downloads-at-once; drag downloads in the list to choose which starts first.
- **Torrents and magnet links** (libtorrent), with pause/resume and speed limits. The installer can make Barq open magnet links and `.torrent` files.
- **Preview while downloading:** watch a video or listen to music before it finishes (for MP4s with the index at the end, just the index is fetched first).
- **Expired-link repair:** when a download stops with HTTP 403/410, click download again on the page (or paste a new link) and Barq continues the same file after checking it really is the same file.
- **Convert after download:** MP3, M4A, MP4, small for WhatsApp, smaller file, MKV.
- **History** of everything downloaded, with a warning before downloading the same thing twice.
- **Subtitles, chapters and cover image** for YouTube and other sites (subtitle language picker in the approve popup).
- **Auto-update** of Barq and of YouTube support (yt-dlp).
- **Languages:** English, Arabic (right-to-left) and Turkish (Settings > General > Language).
- **Page grabber:** "Grab images and videos on this page" (extension popup or right-click) opens a gallery of everything on the page; tick what you want and download it into one folder.
- **Whole playlists and channels:** each video becomes its own download in a folder named after the playlist.
- **Virus check and checksums:** finished files are scanned with Microsoft Defender; right-click > Check file shows MD5/SHA-1/SHA-256 and compares with the website's value.
- **Signed-in sites:** downloads from the extension carry your browser session, including video sites.
- **Slow hours:** a slower overall speed limit during set hours (Settings > Connection), so browsing stays fast.
- **Auto-sort rules:** folders by website (Video\\YouTube, Images\\Instagram) and your own rules by website, file type or extension.
- **Social galleries:** paste or send an Instagram, X, Reddit (and more) post, album or profile and pick its photos and videos from a gallery (gallery-dl).
- **When done:** sleep or shut down from the status bar, with a 60-second countdown you can cancel.
- **Clip cutter:** save part of a video or song, or make an animated GIF. Before downloading ("Only download a part" in the approve popup; video sites fetch just that part) or afterwards (right-click > Cut a clip / GIF, or from the library). Fast mode copies without quality loss; exact mode cuts on the exact frame.
- **Media library:** a built-in player (Ctrl+L) for everything you downloaded, with speed control, full screen and play-next. It remembers where you stopped each video and continues from there.
- **Auto-follow:** follow a YouTube channel or playlist, a podcast, an RSS/Atom feed or a channel page on other video sites; new uploads download by themselves while Barq runs. Per follow: video or audio, quality, folder, how often to check, skip uploads older than X days, keep only the newest N (older files go to the Recycle Bin). Everything is stored on your PC.

Next: the browser extension (Chrome, Brave, Edge, Firefox) and a Windows installer.

## Install

Download `Barq-Setup-<version>.exe` from the latest GitHub Actions run (artifact **Barq-Windows**) or from
Releases, and run it. It installs Barq with ffmpeg built in, adds Start menu and desktop shortcuts, and puts
the browser extension in `<install folder>\extension`.

To publish a release: `git tag v0.1.0 && git push --tags`.

## Run from source

```
pip install -r requirements.txt
python -m dlm
```

## Command line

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
