"""Entry point for the packaged Windows app (Barq.exe)."""
import sys

if len(sys.argv) > 2 and sys.argv[1] == "--self-test":
    # Used by the build: check that every optional part made it into the package.
    results = []
    for mod in ("yt_dlp", "libtorrent", "mutagen", "PySide6.QtMultimedia", "PySide6.QtSvg",
                "dlm.ui.lang.ar", "dlm.ui.lang.tr", "dlm.ui.smooth", "dlm.sites.scrape",
                "gallery_dl.extractor.instagram", "gallery_dl.extractor.twitter", "gallery_dl.extractor.reddit",
                "dlm.ui.lang.ar_media", "dlm.ui.lang.tr_media", "dlm.ui.player", "dlm.ui.library",
                "dlm.ui.clip", "dlm.ui.follow", "dlm.core.follow", "dlm.postprocess.clip",
                "PySide6.QtMultimediaWidgets"):
        try:
            __import__(mod)
            results.append(f"ok {mod}")
        except Exception as e:  # noqa: BLE001
            results.append(f"FAIL {mod}: {e!r}")
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        f.write("\n".join(results) + "\n")
    sys.exit(1 if any(r.startswith("FAIL") for r in results) else 0)

if len(sys.argv) > 1 and sys.argv[1] in ("get", "resume", "fix"):
    from dlm.cli import main
else:
    from dlm.ui.app import main

sys.exit(main())
