"""List every interface text that needs a translation (run: python tools/i18n_catalog.py).

Texts come from tr("...") calls in dlm/ui, plus texts built elsewhere (labels in tables,
notes and errors from the download engine) listed in EXTRA below."""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EXTRA = [
    # sidebar, sort, menus (passed to tr() through variables)
    "All downloads", "Downloading", "Completed", "Unfinished", "Failed",
    "All", "Video", "Music", "Documents", "Compressed", "Programs", "Images", "Other",
    "Newest first", "Queue order", "Oldest first", "Name", "Size", "Progress", "Status",
    "Unlimited", "Don't use", "Do nothing", "Sleep", "Shut down", "Restart",
    "Shut down now", "Sleep now", "Restart now", "The computer shuts down in {n} seconds.",
    "The computer goes to sleep in {n} seconds.", "The computer restarts in {n} seconds.",
    "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun",
    "Show in folder", "Download again", "Open", "Pause", "Resume", "More",
    "Main queue",
    # status names
    "Queued", "Connecting", "Paused", "Checking", "Converting",
    # convert presets (descriptions)
    "Audio only, 192 kbps, plays everywhere", "Audio only, smaller than MP3 at the same quality",
    "H.264 + AAC, works on phones, TVs and browsers", "Up to 720p and about 15 MB, ready to send",
    "Same size on screen, roughly half the file size", "Same audio and video, MKV container",
    "Video check: {error}",
    # notes and errors made by the download engine
    "Waiting for {queue} ({start})", "Converting to {preset}: {pct}%", "Conversion failed: {error}",
    "Converted from {name} ({preset})", "Video fixed for instant seeking ({reason})", "Video seeks correctly",
    "Video checked for instant seeking", "Checking video...", "Continuing with a fresh link",
    "Getting file list from peers ({n} connected)", "Checking what's already downloaded ({pct}%)",
    "Looking for peers…", "{n} peers ({seeds} with the whole file)",
    "HTTP {code} (link may have expired)", "Server refused the download: HTTP {code}",
    "Could not reach server: {error}", "Gave up after {n} retries: {error}", "Connection closed early",
    "Not every byte was downloaded", "Size mismatch: expected {expected}, got {got}",
    "seek index (moov) is at the end of the file", "seek index (moov) is missing",
    "file is fragmented, with no single seek index", "seek index (Cues) is missing",
    "Nothing downloaded yet", "Not enough downloaded yet to preview; try again in a moment",
    "This video can't be previewed until more of it is downloaded",
    "This video can't be previewed until it's finished",
    "Start the download first; preview works while it runs",
    "That's a different file ({name}, {size} bytes instead of {expected})",
    "The new link sends different data, so it isn't the same file",
    "The new link doesn't work either (HTTP {code})", "That download is still running",
    "This site isn't supported and no video was found on the page. "
    "Play the video in your browser, then use the Barq button on it.",
    "Threat found by Microsoft Defender ({detail})", "Threat found by Microsoft Defender",
    "Scanning for viruses…", "No threats found", "Everything", "Videos", "Audio",
    "No photos or videos found. If the post is private, open it in your browser while "
    "signed in and send it with the Barq extension.",
    "Website contains", "File type is", "Extension is",
]

# Clip cutter and auto-follow (notes and errors made outside dlm/ui)
EXTRA += [
    "Cutting clip: {pct}%", "Clip failed: {error}", "Clip of {name}", "Clip failed: {error} (the whole file was kept)",
    "Only the chosen part was downloaded", "GIF made from the chosen part", "Only the chosen part was kept",
    "The start is after the end of the file", "The end must be after the start", "A GIF can be at most 2 minutes long",
    "Only videos can be made into a GIF", "The file is gone", "Cancelled",
    "You already follow this", "That address isn't a feed", "The site answered HTTP {code}",
    "Nothing found at that address",
]


def catalog() -> list[str]:
    keys: dict[str, None] = {}
    for f in sorted((ROOT / "dlm" / "ui").glob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("tr", "_tr") \
                    and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                keys[node.args[0].value] = None
    for k in EXTRA:
        keys[k] = None
    return list(keys)


if __name__ == "__main__":
    lang = sys.argv[1] if len(sys.argv) > 1 else None
    have = {}
    if lang:
        sys.path.insert(0, str(ROOT))
        import importlib
        have = importlib.import_module(f"dlm.ui.lang.{lang}").STRINGS
    for k in catalog():
        if k not in have:
            print(repr(k))

# Download list header and multi-select bar (labels passed to tr() through variables)
EXTRA += ["Name", "Size", "Speed", "Time left", "Status", "Added", "Move to queue", "Move to folder…",
          "Start these first", "Download again", "Copy links", "Show in folder", "More", "Remove", "Delete files",
          "Resume", "Pause"]

# Day groups, side details panel and the Ctrl+K palette (passed to tr() through variables)
EXTRA += ["Today", "Yesterday", "Earlier", "Open", "Show in folder", "Copy link", "More", "Status", "Type", "Size",
          "Website", "Queue", "Added", "Finished", "Saved to", "Automatic", "Compact rows", "Larger cards",
          "Resume selected", "Pause selected", "Remove selected from list", "Show all downloads",
          "Show downloading", "Show completed", "Show unfinished", "Show failed", "Media library", "Auto-follow",
          "History", "Settings", "Check for updates", "Switch light / dark", "Turn off day groups",
          "Show details panel", "Hide details panel", "Group by day (Today, Yesterday, Earlier)", "Add many links",
          "New download", "Start all", "Stop all", "Select all", "Select finished", "Select failed"]

# Watch any web page (errors from dlm/core/watch.py)
EXTRA += ["That filter isn't a valid regular expression", "Couldn't open the page: {error}",
          "No Edge or Chrome found to read pages that are built by scripts", "The page took too long to load",
          "The hidden browser couldn't open the page", "Never", "Watch a web page for new links…"]
