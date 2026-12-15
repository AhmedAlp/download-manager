"""App settings, stored as JSON in %APPDATA%\\Barq (or ~/.config/dlm elsewhere)."""
from __future__ import annotations

import json
import os
import sys
from urllib.parse import urlsplit
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path


def app_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        d = base / "Barq"
    else:
        d = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "dlm"
    if os.environ.get("DLM_HOME"):
        d = Path(os.environ["DLM_HOME"])
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_download_dir() -> str:
    return str(Path.home() / "Downloads")


CATEGORIES: dict[str, set[str]] = {
    "Video": {".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".wmv", ".flv", ".ts", ".3gp", ".mpg", ".mpeg"},
    "Music": {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".wma"},
    "Documents": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".epub", ".csv", ".rtf"},
    "Compressed": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"},
    "Programs": {".exe", ".msi", ".msix", ".apk", ".bat", ".appx"},
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic"},
}


SITE_NAMES = {"youtube": "YouTube", "youtu": "YouTube", "instagram": "Instagram", "cdninstagram": "Instagram",
              "x": "X", "twitter": "X", "twimg": "X", "reddit": "Reddit", "redd": "Reddit", "tiktok": "TikTok",
              "facebook": "Facebook", "fbcdn": "Facebook", "vimeo": "Vimeo", "pinterest": "Pinterest",
              "pinimg": "Pinterest", "github": "GitHub", "dailymotion": "Dailymotion", "soundcloud": "SoundCloud"}


def site_name(host: str) -> str:
    """A tidy folder name for a website: www.youtube.com -> YouTube, files.example.org -> Example."""
    parts = [p for p in host.lower().split(".") if p and p != "www"]
    if not parts:
        return "Web"
    for p in reversed(parts[:-1] or parts):
        if p in SITE_NAMES:
            return SITE_NAMES[p]
    main = parts[-2] if len(parts) >= 2 else parts[0]
    if len(parts) >= 3 and main in ("co", "com", "org", "net", "gov", "ac"):
        main = parts[-3]
    return SITE_NAMES.get(main, main.capitalize())


def category_for(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    for cat, exts in CATEGORIES.items():
        if ext in exts:
            return cat
    return "Other"


@dataclass
class Settings:
    download_dir: str = field(default_factory=default_download_dir)
    sort_into_category_folders: bool = True
    connections: int = 8
    max_active: int = 3
    global_speed_limit: int = 0  # bytes/sec, 0 = unlimited
    fix_videos: bool = True
    convert_ts_to_mp4: bool = True
    video_quality: int = 1080  # 0 = best available
    subtitle_langs: str = ""  # video sites: default subtitle languages, e.g. "en,ar" ("" = none)
    embed_chapters: bool = True  # video sites: keep chapters so players can jump between parts
    embed_cover: bool = True  # video sites: thumbnail as the file's cover image
    theme: str = "dark"  # dark | light
    slow_hours: bool = False  # a slower overall limit during set hours, so browsing stays fast
    slow_limit: int = 500 * 1024
    slow_start: str = "09:00"
    slow_stop: str = "18:00"
    sort_rules: list = field(default_factory=list)  # [{"by": "site"|"type"|"ext", "value": ..., "folder": ...}]
    sort_by_site: bool = False  # Videos\YouTube, Images\Instagram ...
    scan_downloads: bool = True  # check finished files with Microsoft Defender
    show_details: bool = True  # details panel under the list for the selected download
    list_compact: bool = True  # slim table-like rows (False: the larger cards)
    group_by_day: bool = True  # Today / Yesterday / Earlier headers when the list is sorted by date
    language: str = "auto"  # auto (Windows language) | en | ar | tr
    watch_clipboard: bool = True
    notify_on_complete: bool = True
    minimize_to_tray: bool = True
    start_with_windows: bool = False
    ask_where_to_save: bool = False
    browser_port: int = 51945
    schedule_enabled: bool = False
    schedule_start: str = "02:00"
    schedule_stop: str = "08:00"
    schedule_days: list[int] = field(default_factory=lambda: list(range(7)))  # 0 = Monday
    queues: list[dict] = field(default_factory=list)  # extra queues (see core.queues.Queue)
    when_queue_done: str = "nothing"  # nothing | sleep | shutdown | restart
    power_timer_action: str = ""  # shutdown | sleep | restart on a timer ("" = no timer, see core.power)
    power_timer_at: float = 0.0  # Unix time the timer runs out
    cookies_from_browser: str = ""  # chrome | edge | firefox | brave | ""
    auto_update: bool = True
    update_token: str = ""  # GitHub token, only needed while the repository is private

    @classmethod
    def load(cls) -> "Settings":
        p = app_dir() / "settings.json"
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                known = {f.name for f in fields(cls)}
                return cls(**{k: v for k, v in data.items() if k in known})
            except (ValueError, TypeError):
                pass
        return cls()

    def save(self) -> None:
        p = app_dir() / "settings.json"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        os.replace(tmp, p)

    def folder_for(self, filename: str, url: str = "") -> str:
        """Where a file goes: the first matching sorting rule, else Type folder (\\Website)."""
        cat = category_for(filename)
        ext = Path(filename).suffix.lower().lstrip(".")
        host = (urlsplit(url).hostname or "").lower() if url else ""
        for r in self.sort_rules or []:
            by, value, folder = r.get("by"), (r.get("value") or "").strip().lower(), (r.get("folder") or "").strip()
            if not value or not folder:
                continue
            hit = (by == "site" and host and (host == value or host.endswith("." + value) or value in host)) or \
                  (by == "type" and cat.lower() == value) or \
                  (by == "ext" and ext in [x.strip().lstrip(".") for x in value.replace(";", ",").split(",")])
            if hit:
                return folder if Path(folder).is_absolute() else str(Path(self.download_dir) / folder)
        base = Path(self.download_dir)
        if self.sort_into_category_folders and cat != "Other":
            base = base / cat
        if self.sort_by_site and host:
            base = base / site_name(host)
        return str(base)
