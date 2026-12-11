"""GUI entry point. Only one Barq runs at a time: starting it again (or a link from the
browser extension) is handed to the running window."""
from __future__ import annotations

import json
import os
import sys

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

SERVER_NAME = "dlm-download-manager-single-instance"


def send_to_running(msg: dict) -> bool:
    s = QLocalSocket()
    s.connectToServer(SERVER_NAME)
    if not s.waitForConnected(500):
        return False
    s.write(QByteArray(json.dumps(msg).encode()))
    s.flush()
    s.waitForBytesWritten(1000)
    s.disconnectFromServer()
    return True


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    from ..core.updater import bootstrap_ytdlp
    bootstrap_ytdlp()  # use the newest downloaded YouTube support, if any
    urls = [a for a in argv if a.startswith(("http://", "https://", "magnet:"))
            or a.lower().endswith(".torrent")]  # links, magnet links and .torrent files opened with Barq
    minimized = "--minimized" in argv

    if sys.platform == "win32":
        import ctypes
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Barq.DownloadManager")
        except (AttributeError, OSError):
            pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication([sys.argv[0]])
    from .smooth import install as _smooth
    app._smooth = _smooth(app)
    app.setApplicationName("Barq")
    app.setQuitOnLastWindowClosed(False)

    if send_to_running({"cmd": "show", "urls": urls}):
        return 0  # already running: it will show itself / add the links

    from ..core.manager import DownloadManager
    from ..core.settings import Settings
    from .i18n import install_qt_translations, is_rtl, set_language
    settings = Settings.load()
    set_language(settings.language)
    install_qt_translations(app)
    if is_rtl():
        app.setLayoutDirection(Qt.RightToLeft)
    from .main_window import MainWindow

    manager = DownloadManager(settings)
    manager.start()
    win = MainWindow(manager)

    server = QLocalServer()
    QLocalServer.removeServer(SERVER_NAME)
    server.listen(SERVER_NAME)

    def on_conn():
        sock = server.nextPendingConnection()

        def read():
            try:
                msg = json.loads(bytes(sock.readAll()).decode() or "{}")
            except ValueError:
                return
            if not msg.get("urls"):
                win.show_normal()
            for u in msg.get("urls", []):
                win.add_download(u)
        sock.readyRead.connect(read)
    server.newConnection.connect(on_conn)

    if not minimized:
        win.show()
    for u in urls:
        win.add_download(u)
    code = app.exec()
    # Everything is saved by now. End the process for sure: a leftover background thread
    # (yt-dlp, torrents) would keep Barq.exe open and stop the updater replacing it.
    if getattr(sys, "frozen", False):
        sys.stdout and sys.stdout.flush()
        os._exit(code)
    return code
