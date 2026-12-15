"""The main window: sidebar, toolbar, download list, details panel, tray icon."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections import deque
import sys
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QEvent, QObject, QPoint, QSize, Qt, QTimer, QUrl, QVariantAnimation,
                            Signal)
from PySide6.QtGui import QAction, QColor, QDesktopServices, QDrag, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFrame, QListView, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton,
                               QSizePolicy, QStatusBar, QSystemTrayIcon, QTableView, QToolBar,
                               QToolButton, QVBoxLayout, QWidget)

from ..core.manager import DownloadManager, Item
from . import format as fmt
from .dialogs import (AddDialog, BatchDialog, PropertiesDialog, SettingsDialog, extract_urls, set_autostart)
from .model import (COL_ADDED, COL_ETA, COL_NAME, COL_PROGRESS, COL_SIZE, COL_SPEED, COL_STATUS, CATEGORY_ICON, DownloadModel,
                    FilterProxy, ItemRole, SegmentMap, STATUS_TEXT, display_name)
from .widgets import CardDelegate, ListHeader, SpeedGraph, StatCard, day_group
from .front import bring_to_front
from .power import AutoShutdownDialog, timer_label
from ..core import power
from .theme import PALETTES, app_icon, icon, stylesheet
from .i18n import queue_name, tr, tr_dynamic
from . import player as _player  # noqa: F401 - registers the player/library/follow icons



def _alive_obj(w) -> bool:
    import shiboken6
    return w is not None and shiboken6.isValid(w)


HEADER_COLS = {"name": COL_NAME, "size": COL_SIZE, "speed": COL_SPEED, "eta": COL_ETA, "status": COL_STATUS,
               "added": COL_ADDED}


def _alive(w) -> bool:
    """A window closed with WA_DeleteOnClose is gone: touching it raises, so check first."""
    import shiboken6
    return shiboken6.isValid(w) and w.isVisible()

class EngineEvents(QObject):
    """Moves manager events (from the engine thread) onto the UI thread."""
    event = Signal(str, object)
    browser_add = Signal(object)
    follow_checked = Signal(object)


class MainWindow(QMainWindow):
    def __init__(self, manager: DownloadManager):
        super().__init__()
        self.m = manager
        self.s = manager.settings
        self._quitting = False
        self.setWindowTitle(tr("Barq Download Manager"))
        self.setWindowIcon(app_icon())
        avail = QGuiApplication.primaryScreen().availableGeometry() if QGuiApplication.primaryScreen() else None
        self.resize(1180, min(820, avail.height() - 40) if avail else 820)
        self.setAcceptDrops(True)

        self.events = EngineEvents()
        self.events.event.connect(self._on_event)
        manager.listeners.append(lambda kind, it: self.events.event.emit(kind, it))
        self.events.browser_add.connect(self._on_browser_add)
        manager.start_browser_bridge(self.events.browser_add.emit)
        manager.ui_handles_power = True  # ask with a countdown before sleep / shut down

        self._build()
        self.apply_theme()
        self._build_tray()
        self._start_follower()

        self._last_clip = QGuiApplication.clipboard().text()
        QGuiApplication.clipboard().dataChanged.connect(self._on_clipboard)

        self.timer = QTimer(self, interval=500, timeout=self._refresh)
        self.timer.start()
        # ~30 fps repaint of the list only while a download is running (gliding progress bars).
        self.anim_timer = QTimer(self, interval=33, timeout=self._animate_list)
        self.anim_timer.start()
        QTimer.singleShot(8000, self.check_updates)
        self.update_timer = QTimer(self, interval=6 * 3600 * 1000, timeout=self.check_updates)
        self.update_timer.start()
        self._refresh()

    # ------------------------------------------------------------------ layout
    def _build(self):
        root = QWidget()
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.setCentralWidget(root)

        # Sidebar
        side = QWidget(objectName="Sidebar")
        side.setFixedWidth(220)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(10, 14, 10, 10)
        sv.setSpacing(2)
        brand = QHBoxLayout()
        brand.setContentsMargins(4, 0, 0, 8)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(30, 30))
        brand.addWidget(logo)
        title = QLabel(tr("Barq"), objectName="AppTitle")
        brand.addWidget(title)
        brand.addStretch()
        self.add_btn = QPushButton(objectName="AddRound")
        self.add_btn.setFixedSize(36, 36)
        self.add_btn.setIconSize(QSize(20, 20))
        self.add_btn.setToolTip(tr("New download (Ctrl+N)"))
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.clicked.connect(lambda: self.add_download())
        brand.addWidget(self.add_btn)
        sv.addLayout(brand)
        sv.addWidget(QLabel(tr("DOWNLOADS"), objectName="SectionTitle"))
        self.nav_status = QListWidget(objectName="Nav")
        for label, key, ic in (("All downloads", None, "list"), ("Downloading", "active", "download"),
                               ("Completed", "completed", "check"), ("Unfinished", "unfinished", "pause"),
                               ("Failed", "failed", "alert")):
            li = QListWidgetItem(tr(label))
            li.setData(Qt.UserRole, key)
            li.setData(Qt.UserRole + 1, ic)
            self.nav_status.addItem(li)
        sv.addWidget(self.nav_status)
        qh = QHBoxLayout()
        qh.setContentsMargins(0, 0, 0, 0)
        qh.addWidget(QLabel(tr("QUEUES"), objectName="SectionTitle"))
        qh.addStretch()
        self.add_queue_btn = QToolButton(objectName="MiniBtn")
        self.add_queue_btn.setToolTip(tr("New queue"))
        self.add_queue_btn.setCursor(Qt.PointingHandCursor)
        self.add_queue_btn.setAutoRaise(True)
        self.add_queue_btn.clicked.connect(lambda: self.edit_queue(None))
        qh.addWidget(self.add_queue_btn)
        sv.addLayout(qh)
        self.nav_queue = QListWidget(objectName="Nav")
        self.nav_queue.setContextMenuPolicy(Qt.CustomContextMenu)
        self.nav_queue.customContextMenuRequested.connect(self._queue_menu)
        self.nav_queue.itemDoubleClicked.connect(
            lambda li: li.data(Qt.UserRole) and self.edit_queue(li.data(Qt.UserRole)))
        sv.addWidget(self.nav_queue)
        self._fill_queues()
        sv.addWidget(QLabel(tr("CATEGORIES"), objectName="SectionTitle"))
        self.nav_cat = QListWidget(objectName="NavSmall")
        self.nav_cat.setIconSize(QSize(16, 16))
        for cat in ("All", "Video", "Music", "Documents", "Compressed", "Programs", "Images", "Other"):
            li = QListWidgetItem(tr("All types") if cat == "All" else tr(cat))
            li.setData(Qt.UserRole, cat)
            li.setData(Qt.UserRole + 1, CATEGORY_ICON.get(cat, "list"))
            self.nav_cat.addItem(li)
        sv.addWidget(self.nav_cat, 1)
        self.nav_status.setCurrentRow(0)
        self.nav_cat.setCurrentRow(0)
        self.nav_status.currentItemChanged.connect(self._apply_filter)
        self.nav_cat.currentItemChanged.connect(self._apply_filter)
        self.nav_queue.currentItemChanged.connect(self._apply_filter)
        h.addWidget(side)

        # Content
        content = QWidget(objectName="Content")
        cv = QVBoxLayout(content)
        cv.setContentsMargins(14, 4, 14, 10)
        cv.setSpacing(8)
        h.addWidget(content, 1)

        tb = QToolBar()
        tb.setMovable(False)
        tb.setIconSize(QSize(18, 18))
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.actions = {}

        def act(key, text, ic, slot, shortcut=None, tip=None):
            a = QAction(text, self)
            a.setData(ic)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.setToolTip(tip or text)
            self.actions[key] = a
            tb.addAction(a)
            return a
        act("resume", tr("Resume"), "play", self.resume_selected, "Ctrl+R")
        act("pause", tr("Pause"), "pause", self.pause_selected, "Ctrl+P")
        act("delete", tr("Delete"), "trash", self.delete_selected, "Delete")
        tb.addSeparator()
        act("resume_all", tr("Start all"), "play-all", self.m.resume_all)
        act("pause_all", tr("Stop all"), "stop", self.m.pause_all)
        tb.addSeparator()
        act("batch", tr("Add many"), "list", self.batch_add, "Ctrl+Shift+N")
        act("open_folder", tr("Open folder"), "folder", self.open_folder_selected)
        act("history", tr("History"), "clock", self.open_history, "Ctrl+H")
        tb.addSeparator()
        act("library", tr("Library"), "library", lambda: self.open_library(), "Ctrl+L",
            tr("Media library: play your videos and music, continue where you stopped (Ctrl+L)"))
        act("follow", tr("Auto-follow"), "rss", lambda: self.open_follows(),
            tip=tr("Auto-follow: download new uploads from channels, playlists, podcasts and feeds"))
        for key in ("open_folder", "batch", "history", "library", "follow"):
            tb.widgetForAction(self.actions[key]).setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.search = QLineEdit(objectName="Search")
        self.search.setPlaceholderText(tr("Search downloads  (Ctrl+K: everything)"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda t: self.proxy.set_filter(text=t, status="keep"))
        self.theme_btn = QToolButton()
        self.theme_btn.setToolTip(tr("Switch light / dark"))
        self.theme_btn.clicked.connect(self.toggle_theme)
        self.settings_btn = QToolButton()
        self.settings_btn.setToolTip(tr("Settings (Ctrl+,)"))
        self.settings_btn.clicked.connect(self.open_settings)
        self.actions["add"] = QAction(self, shortcut=QKeySequence("Ctrl+N"), triggered=lambda: self.add_download())
        self.addAction(self.actions["add"])
        paste = QAction(self, shortcut=QKeySequence("Ctrl+V"), triggered=self._paste)
        self.addAction(paste)
        settings_sc = QAction(self, shortcut=QKeySequence("Ctrl+,"), triggered=self.open_settings)
        self.addAction(settings_sc)
        palette_sc = QAction(self, shortcut=QKeySequence("Ctrl+K"), triggered=self.open_palette)
        palette_sc.setShortcutContext(Qt.ApplicationShortcut)
        self.addAction(palette_sc)
        find_sc = QAction(self, shortcut=QKeySequence("Ctrl+F"), triggered=lambda: self.search.setFocus())
        self.addAction(find_sc)
        top = QHBoxLayout()
        top.setSpacing(6)
        tb.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        top.addWidget(tb)
        top.addStretch(1)
        top.addWidget(self.search)
        top.addWidget(self.theme_btn)
        top.addWidget(self.settings_btn)
        cv.addLayout(top)

        # Update banner (hidden until an update is found)
        self.banner = QWidget(objectName="Banner")
        self.banner.setAttribute(Qt.WA_StyledBackground, True)
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(14, 8, 8, 8)
        self.banner_text = QLabel("")
        self.banner_text.setWordWrap(True)
        bl.addWidget(self.banner_text, 1)
        self.banner_btn = QPushButton(tr("Update now"), objectName="Primary")
        self.banner_btn.clicked.connect(self._install_update)
        bl.addWidget(self.banner_btn)
        later = QPushButton(tr("Later"))
        later.clicked.connect(lambda: self.banner.setVisible(False))
        bl.addWidget(later)
        self.banner.setVisible(False)
        cv.addWidget(self.banner)
        self._pending_update = None

        # Dashboard: live stats
        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.card_speed = StatCard(tr("Download speed"), self.s.theme, graph=True)
        self.card_active = StatCard(tr("Active"), self.s.theme)
        self.card_today = StatCard(tr("Downloaded today"), self.s.theme)
        self.card_disk = StatCard(tr("Free space"), self.s.theme)
        stats.addWidget(self.card_speed, 2)
        for cw in (self.card_active, self.card_today, self.card_disk):
            stats.addWidget(cw, 1)
        cv.addLayout(stats)

        # List header: title + sort
        lh = QHBoxLayout()
        self.list_title = QLabel(tr("All downloads"), objectName="ListTitle")
        lh.addWidget(self.list_title)
        lh.addStretch()
        lh.addWidget(QLabel(tr("Sort by"), objectName="Muted"))
        self.sort_box = QComboBox()
        for label, col, order in (("Newest first", COL_ADDED, Qt.DescendingOrder),
                                  ("Queue order", "order", Qt.AscendingOrder),
                                  ("Oldest first", COL_ADDED, Qt.AscendingOrder),
                                  ("Name", COL_NAME, Qt.AscendingOrder),
                                  ("Size", COL_SIZE, Qt.DescendingOrder),
                                  ("Progress", COL_PROGRESS, Qt.DescendingOrder),
                                  ("Status", COL_STATUS, Qt.AscendingOrder)):
            self.sort_box.addItem(tr(label), (col, order))
        self.sort_box.currentIndexChanged.connect(self._apply_sort)
        lh.addWidget(self.sort_box)
        self.density_btn = QToolButton(objectName="MiniBtn")
        self.density_btn.setCursor(Qt.PointingHandCursor)
        self.density_btn.setToolTip(tr("View options"))
        view_menu = QMenu(self)
        view_menu.aboutToShow.connect(lambda: self._fill_view_menu(view_menu))
        self.density_btn.setMenu(view_menu)
        self.density_btn.setPopupMode(QToolButton.InstantPopup)
        self.density_btn.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0; }")
        lh.addWidget(self.density_btn)
        self.head_normal = QWidget()
        self.head_normal.setLayout(lh)
        lh.setContentsMargins(0, 0, 0, 0)
        self.bulk = self._build_bulk_bar()
        self.bulk.hide()
        # Never widen the window: labels fold into icons when there is no room
        self.bulk.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.head_normal.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.bulk.installEventFilter(self)
        head = QWidget()
        head.setFixedHeight(42)
        hh = QHBoxLayout(head)
        hh.setContentsMargins(0, 0, 0, 0)
        hh.addWidget(self.head_normal)
        hh.addWidget(self.bulk)
        cv.addWidget(head)

        # Download list (cards)
        self.model = DownloadModel(self.m, self.s.theme)
        self.proxy = FilterProxy()
        self.proxy.setSourceModel(self.model)
        self.proxy.setDynamicSortFilter(True)
        self.table = QListView(objectName="Cards")
        self.table.setModel(self.proxy)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setMouseTracking(True)
        self.table.setUniformItemSizes(False)  # day headers make some rows taller
        # Keeps a multi-selection when pressing a selected row, so several files can be dragged out together
        self.table.setDragEnabled(True)
        self.table.setResizeMode(QListView.Adjust)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setSpacing(0)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.doubleClicked.connect(self._double_click)
        self.delegate = CardDelegate(self.table, self.s.theme)
        self.delegate.action.connect(self._card_action)
        self.table.setItemDelegate(self.delegate)
        self.table.viewport().installEventFilter(self)
        self._drag = None  # drag-to-reorder state
        self.drop_line = QFrame(self.table.viewport())
        self.drop_line.setFixedHeight(3)
        self.drop_line.hide()
        self.proxy.sort(COL_ADDED, Qt.DescendingOrder)
        self.delegate.group_clicked.connect(
            lambda g: self._select_where(lambda i: day_group(i.added_at) == g))
        self._group_day = None
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._selection_changed())
        self.list_header = ListHeader(self.table, self.s.theme)
        self.list_header.sort_requested.connect(self._header_sort)
        self.list_header.select_all.connect(lambda on: self.table.selectAll() if on else self.table.clearSelection())
        self.proxy.rowsInserted.connect(lambda *_: self._sync_check_state())
        self.proxy.rowsRemoved.connect(lambda *_: self._sync_check_state())
        self.proxy.modelReset.connect(lambda *_: self._sync_check_state())
        esc = QAction(self, shortcut=QKeySequence("Escape"), triggered=self.table.clearSelection)
        self.addAction(esc)

        # Empty state
        self.empty = QWidget()
        ev = QVBoxLayout(self.empty)
        ev.addStretch()
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignCenter)
        ev.addWidget(self.empty_icon)
        et = QLabel(tr("No downloads yet"), objectName="Big")
        et.setAlignment(Qt.AlignCenter)
        ev.addWidget(et)
        es = QLabel(tr('Click New download, press Ctrl+V to paste a link,\nor drag a link into this window. In your browser, use the ⚡ button on any video.'), objectName="Muted")
        es.setAlignment(Qt.AlignCenter)
        ev.addWidget(es)
        eb = QPushButton(tr("  New download"), objectName="Primary")
        eb.setIcon(icon("plus", "#ffffff", 18))
        eb.clicked.connect(lambda: self.add_download())
        ev.addWidget(eb, 0, Qt.AlignCenter)
        ev.addStretch()

        # Details: a panel that slides in at the side of the list
        self.details = QWidget(objectName="Details")
        self.details.setFixedWidth(0)
        dv = QVBoxLayout(self.details)
        dv.setContentsMargins(16, 14, 16, 14)
        dv.setSpacing(8)
        top = QHBoxLayout()
        self.d_tile = QLabel()
        self.d_tile.setFixedSize(44, 44)
        self.d_tile.setAlignment(Qt.AlignCenter)
        top.addWidget(self.d_tile)
        top.addStretch()
        close = QToolButton(objectName="MiniBtn")
        close.setIcon(icon("x", PALETTES[self.s.theme]["muted"], 16))
        close.setToolTip(tr("Hide details (right-click a download to show them again)"))
        close.setAutoRaise(True)
        close.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(lambda: self.set_details_shown(False))
        top.addWidget(close, 0, Qt.AlignTop)
        dv.addLayout(top)
        self.d_name = QLabel("", objectName="DetailsName")
        self.d_name.setWordWrap(True)
        self.d_name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        dv.addWidget(self.d_name)
        self.d_stats = QLabel("", objectName="Muted")
        self.d_stats.setWordWrap(True)
        dv.addWidget(self.d_stats)
        acts = QHBoxLayout()
        acts.setSpacing(6)
        self.d_btns = {}
        for key, ico, tip in (("main", "play", "Open"), ("folder", "folder", "Show in folder"),
                              ("link", "link", "Copy link"), ("more", "dots", "More")):
            b = QToolButton(objectName="DetailsBtn")
            b.setProperty("ico", ico)
            b.setToolTip(tr(tip))
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self._details_action(k))
            self.d_btns[key] = b
            acts.addWidget(b)
        acts.addStretch()
        dv.addLayout(acts)
        dv.addSpacing(4)
        self.d_conn_lbl = conn_lbl = QLabel(tr("CONNECTIONS"), objectName="StatCaption")
        dv.addWidget(conn_lbl)
        self.segmap = SegmentMap(self.s.theme)
        dv.addWidget(self.segmap)
        self.d_graph_lbl = QLabel(tr("SPEED · LAST MINUTE"), objectName="StatCaption")
        dv.addWidget(self.d_graph_lbl)
        self.d_graph = SpeedGraph(self.s.theme)
        self.d_graph.setFixedHeight(56)
        dv.addWidget(self.d_graph)
        dv.addWidget(QLabel(tr("INFORMATION"), objectName="StatCaption"))
        self.d_props = QLabel("", objectName="DetailsProps")
        self.d_props.setWordWrap(True)
        self.d_props.setTextFormat(Qt.RichText)
        self.d_props.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.d_props.setAlignment(Qt.AlignTop)
        dv.addWidget(self.d_props)
        self.d_info = QLabel("", objectName="Muted")
        self.d_info.setWordWrap(True)
        self.d_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        dv.addWidget(self.d_info)
        dv.addStretch()
        self.details.setVisible(False)
        self._details_anim = QVariantAnimation(self)
        self._details_anim.valueChanged.connect(lambda v: self.details.setFixedWidth(int(v)))
        self._details_anim.setDuration(180)
        self._details_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._details_anim.finished.connect(self._details_anim_done)
        self._details_open = False
        self._details_item = None
        self._item_speed: dict[str, deque] = {}

        holder = QWidget()
        outer = QHBoxLayout(holder)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)
        left = QWidget()
        hl = QVBoxLayout(left)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(10)
        outer.addWidget(left, 1)
        outer.addWidget(self.details, 0)
        self.list_panel = QWidget(objectName="ListPanel")
        lp = QVBoxLayout(self.list_panel)
        lp.setContentsMargins(4, 2, 2, 4)
        lp.setSpacing(0)
        lp.addWidget(self.list_header)
        lp.addWidget(self.table, 1)
        hl.addWidget(self.list_panel, 1)
        hl.addWidget(self.empty, 1)
        cv.addWidget(holder, 1)

        # Status bar
        sb = QStatusBar()
        self.setStatusBar(sb)
        self.sb_speed = QLabel("")
        self.sb_active = QLabel("")
        self.sb_limit = QToolButton()
        self.sb_limit.setPopupMode(QToolButton.InstantPopup)
        self.sb_limit.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        menu = QMenu(self.sb_limit)
        for label, bps in (("Unlimited", 0), ("100 KB/s", 100 * 1024), ("500 KB/s", 500 * 1024),
                           ("1 MB/s", 1024**2), ("2 MB/s", 2 * 1024**2), ("5 MB/s", 5 * 1024**2),
                           ("10 MB/s", 10 * 1024**2)):
            menu.addAction(tr(label), lambda b=bps: self._set_global_limit(b))
        self.sb_limit.setMenu(menu)
        # Auto shutdown: when everything finishes (also in Settings), after a while, or at a set time.
        self.sb_done = QToolButton()
        self.sb_done.setPopupMode(QToolButton.InstantPopup)
        self.sb_done.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        dm = QMenu(self.sb_done)
        dm.addSection(tr("When all downloads finish"))
        for label, val in (("Do nothing", "nothing"), ("Sleep", "sleep"), ("Shut down", "shutdown"),
                           ("Restart", "restart")):
            a = dm.addAction(tr(label), lambda v=val: self._set_when_done(v))
            a.setCheckable(True)
            a.setData(val)
        dm.addSeparator()
        dm.addAction(tr("Auto shutdown on a timer…"), self.auto_shutdown)
        cancel_timer = dm.addAction(tr("Cancel the timer"), self._cancel_power_timer)
        dm.aboutToShow.connect(lambda: ([a.setChecked(a.data() == self.s.when_queue_done) for a in dm.actions()
                                         if a.isCheckable()],
                                        cancel_timer.setVisible(bool(self.s.power_timer_action))))
        self.sb_done.setMenu(dm)
        if power.is_stale(self.s.power_timer_at):  # its time passed while Barq was closed: don't run it late
            self.s.power_timer_action, self.s.power_timer_at = "", 0.0
            self.s.save()
        self._power_prompt = None
        self._update_done_label()
        sb.addWidget(self.sb_active)
        sb.addPermanentWidget(self.sb_speed)
        sb.addPermanentWidget(self.sb_done)
        sb.addPermanentWidget(self.sb_limit)

    def _build_tray(self):
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(tr("Barq Download Manager"))
        m = QMenu()
        m.addAction(tr("Show Barq"), self.show_normal)
        m.addAction(tr("New download…"), lambda: self.add_download())
        m.addSeparator()
        m.addAction(tr("Start all"), self.m.resume_all)
        m.addAction(tr("Stop all"), self.m.pause_all)
        m.addSeparator()
        m.addAction(tr("Auto shutdown…"), self.auto_shutdown)
        m.addSeparator()
        m.addAction(tr("Quit"), self.quit)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: self.show_normal() if r in (
            QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None)
        self.tray.messageClicked.connect(self.show_normal)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    # ------------------------------------------------------------------- theme
    def apply_theme(self):
        t = self.s.theme
        c = PALETTES[t]
        QApplication.instance().setStyleSheet(stylesheet(t))
        for a in self.actions.values():
            if a.data():
                a.setIcon(icon(a.data(), c["text"]))
        self.add_btn.setIcon(icon("plus", "#ffffff", 20))
        self.theme_btn.setIcon(icon("sun" if t == "dark" else "moon", c["text"]))
        self.settings_btn.setIcon(icon("settings", c["text"]))
        self.sb_limit.setIcon(icon("gauge", c["muted"], 16))
        self.sb_done.setIcon(icon("clock", c["muted"], 16))
        self.add_queue_btn.setIcon(icon("plus", c["muted"], 14))
        self.drop_line.setStyleSheet(f"background:{c['accent']}; border-radius:1px;")
        for lw in (self.nav_status, self.nav_cat, self.nav_queue):
            for i in range(lw.count()):
                li = lw.item(i)
                li.setIcon(icon(li.data(Qt.UserRole + 1), c["muted"], 18))
        QTimer.singleShot(0, self._fit_nav)
        self.model.set_theme(t)
        self.model.refresh_all()
        self.delegate.set_theme(t)
        self.list_header.set_theme(t)
        self._apply_density()
        for b in self.bulk.findChildren(QToolButton):
            if b.property("ico"):
                b.setIcon(icon(b.property("ico"), c["err"] if b.property("danger") else c["text"], 16))
        self.segmap.set_theme(t)
        self.d_graph.set_theme(t)
        self.card_speed.graph.set_theme(t)
        self.empty_icon.setPixmap(app_icon().pixmap(72, 72))
        self.table.viewport().update()
        self._update_limit_label()

    def toggle_theme(self):
        self.s.theme = "light" if self.s.theme == "dark" else "dark"
        self.m.settings_changed()
        self.apply_theme()

    # ----------------------------------------------------------------- refresh
    def _refresh(self):
        self.model.sync()
        self._update_grouping()
        has = self.model.rowCount() > 0
        self.list_panel.setVisible(has)
        self.empty.setVisible(not has)
        items = list(self.m.items.values())
        active = [i for i in items if i.status == "downloading"]
        queued = sum(1 for i in items if i.status == "queued")
        total_speed = sum(i.speed for i in active)
        self.sb_active.setText(tr("{active} downloading · {queued} queued · {total} total", active=len(active), queued=queued,
                                    total=len(items)))
        self.sb_speed.setText(f"↓ {fmt.speed(total_speed) or '0 B/s'}")
        self._check_power_timer()
        self.tray.setToolTip(tr("Barq: {n} downloading, {speed}", n=len(active), speed=fmt.speed(total_speed) or tr('idle')))
        self._update_dashboard(items, active, queued, total_speed)
        counts = {None: len(items), "active": len(active) + queued,
                  "completed": sum(1 for i in items if i.status == "completed"),
                  "unfinished": sum(1 for i in items if i.status != "completed"),
                  "failed": sum(1 for i in items if i.status == "failed")}
        for r in range(self.nav_status.count()):
            li = self.nav_status.item(r)
            base = li.text().split("  ")[0]
            n = counts.get(li.data(Qt.UserRole), 0)
            li.setText(f"{base}  {n}" if n else base)
        waiting: dict = {}
        for i in items:
            if i.status != "completed":
                waiting[i.queue or "main"] = waiting.get(i.queue or "main", 0) + 1
        for r in range(1, self.nav_queue.count()):
            li = self.nav_queue.item(r)
            base = li.text().split("  ")[0]
            n = waiting.get(li.data(Qt.UserRole), 0)
            li.setText(f"{base}  {n}" if n else base)
        self._update_details()
        self._update_actions()
        if getattr(self, "_limit_shown", None) != (self.m.effective_global_limit(), self.m.slow_hours_active()):
            self._limit_shown = (self.m.effective_global_limit(), self.m.slow_hours_active())
            self._update_limit_label()

    def _animate_list(self):
        if not self.isVisible() or self.isMinimized() or not self.table.isVisible():
            return
        if not self.delegate.animating:
            return
        self.delegate.animating = False  # set again by paint() while something is running
        self.table.viewport().update()

    def _update_dashboard(self, items, active, queued, total_speed):
        self.card_speed.value.setText(fmt.speed(total_speed) or "0 B/s")
        self.card_speed.graph.push(total_speed)
        self.card_active.set(str(len(active)), tr("{n} waiting in queue", n=queued) if queued
                             else tr("nothing waiting"))
        midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        today = sum(i.size for i in items if i.status == "completed" and i.completed_at >= midnight and i.size > 0)
        today += sum(i.downloaded for i in items if i.status != "completed" and i.added_at >= midnight)
        n_done = sum(1 for i in items if i.status == "completed" and i.completed_at >= midnight)
        self.card_today.set(fmt.size(today) if today else "0 B", tr("Files finished: {n}", n=n_done))
        try:
            folder = Path(self.s.download_dir)
            while not folder.exists() and folder.parent != folder:
                folder = folder.parent
            du = shutil.disk_usage(folder)
            self.card_disk.set(fmt.size(du.free), tr("of {total} on {drive}", total=fmt.size(du.total),
                                                     drive=folder.anchor or folder))
        except OSError:
            self.card_disk.set("—", "")
        # per-download speed history for the details graph
        for it in items:
            if it.status == "downloading" or it.id in self._item_speed:
                hist = self._item_speed.setdefault(it.id, deque([0.0] * 120, maxlen=120))
                hist.append(it.speed if it.status == "downloading" else 0.0)

    def _apply_sort(self):
        col, order = self.sort_box.currentData()
        self.proxy.by_order = col == "order"
        self.proxy.sort(-1)
        self.proxy.sort(COL_ADDED if col == "order" else col, order)
        key = {v: k for k, v in HEADER_COLS.items()}.get(col, "")
        self.list_header.set_sort(key, order == Qt.AscendingOrder)
        self._update_grouping()

    def _header_sort(self, key: str):
        col = HEADER_COLS[key]
        if key == self.list_header.sort_key:
            asc = not self.list_header.ascending
        else:
            asc = key in ("name", "status", "eta")
        order = Qt.AscendingOrder if asc else Qt.DescendingOrder
        self.proxy.by_order = False
        self.proxy.sort(-1)
        self.proxy.sort(col, order)
        self.list_header.set_sort(key, asc)
        i = next((n for n in range(self.sort_box.count()) if tuple(self.sort_box.itemData(n)) == (col, order)), -1)
        self.sort_box.blockSignals(True)
        self.sort_box.setCurrentIndex(i if i >= 0 else self.sort_box.currentIndex())
        self.sort_box.blockSignals(False)
        self._update_grouping()

    # ------------------------------------------------------ density + selection
    def _update_grouping(self, force: bool = False):
        """Day headers only make sense when the list is in date order."""
        on = (self.s.group_by_day and not self.proxy.by_order and self.proxy.sortColumn() == COL_ADDED)
        from collections import Counter
        from datetime import date
        counts = Counter(day_group(self.proxy.index(r, 0).data(ItemRole).added_at)
                         for r in range(self.proxy.rowCount())) if on else {}
        today = date.today()
        if force or on != self.delegate.grouping or (on and today != self._group_day):
            self.delegate.grouping = on
            self._group_day = today
            self.delegate.group_counts = dict(counts)
            self.table.doItemsLayout()
        elif counts != self.delegate.group_counts:
            self.delegate.group_counts = dict(counts)
            self.table.viewport().update()

    def set_group_by_day(self, on: bool):
        self.s.group_by_day = on
        self.s.save()
        self._update_grouping(force=True)

    def _fill_view_menu(self, m: QMenu):
        m.clear()
        c = PALETTES[self.s.theme]
        a = m.addAction(icon("list", c["text"], 16), tr("Compact rows"), lambda: self.set_compact(True))
        a.setCheckable(True)
        a.setChecked(self.s.list_compact)
        a = m.addAction(icon("cards", c["text"], 16), tr("Larger cards"), lambda: self.set_compact(False))
        a.setCheckable(True)
        a.setChecked(not self.s.list_compact)
        m.addSeparator()
        a = m.addAction(tr("Group by day (Today, Yesterday, Earlier)"),
                        lambda: self.set_group_by_day(not self.s.group_by_day))
        a.setCheckable(True)
        a.setChecked(self.s.group_by_day)
        a = m.addAction(tr("Details panel"), lambda: self.set_details_shown(not self.s.show_details))
        a.setCheckable(True)
        a.setChecked(self.s.show_details)
        m.addSeparator()
        a = m.addAction(icon("search", c["text"], 16), tr("Search downloads and actions…"), self.open_palette)
        a.setShortcut(QKeySequence("Ctrl+K"))

    # ---------------------------------------------------------- Ctrl+K palette
    def open_palette(self):
        from .palette import CommandPalette
        if getattr(self, "_palette", None) is not None and _alive(self._palette):
            return
        if not self.isVisible() or self.isMinimized():
            self.show_normal()
        self._palette = CommandPalette(self.palette_entries(), self, self.s.theme)
        self._palette.setAttribute(Qt.WA_DeleteOnClose)
        self._palette.show()
        self._palette.activateWindow()
        self._palette.input.setFocus()

    def palette_entries(self):
        from urllib.parse import urlparse
        from .palette import Entry
        from .widgets import TILE_COLORS
        out = []
        sel = self.selected()

        def a(title, ic, fn, hint="", words=""):
            out.append(Entry(tr(title), fn, ic, hint=hint, words=words))
        a("New download", "plus", lambda: self.add_download(), "Ctrl+N", "add url link")
        a("Add many links", "list", lambda: self.batch_add(), "Ctrl+Shift+N", "batch")
        a("Start all", "play", self.m.resume_all, words="resume")
        a("Stop all", "stop", self.m.pause_all, words="pause")
        if sel:
            a("Resume selected", "play", self.resume_selected, "Ctrl+R")
            a("Pause selected", "pause", self.pause_selected, "Ctrl+P")
            a("Remove selected from list", "trash", lambda: self.delete_selected(False), "Del")
        for label, row in (("Show all downloads", 0), ("Show downloading", 1), ("Show completed", 2),
                           ("Show unfinished", 3), ("Show failed", 4)):
            a(label, "list", lambda r=row: self.nav_status.setCurrentRow(r), words="filter")
        a("Select all", "check", self.table.selectAll, "Ctrl+A")
        a("Select finished", "check", lambda: self._select_where(lambda i: i.status == "completed"))
        a("Select failed", "alert", lambda: self._select_where(lambda i: i.status == "failed"))
        a("Media library", "library", lambda: self.open_library(), "Ctrl+L", "play video music")
        a("Auto-follow", "rss", lambda: self.open_follows(), words="channel feed podcast")
        a("Watch a web page for new links…", "eye", lambda: self.open_follows("https://", page=True),
          words="follow series episodes site")
        a("History", "clock", self.open_history, "Ctrl+H")
        a("Compact rows" if not self.s.list_compact else "Larger cards",
          "cards" if self.s.list_compact else "list", lambda: self.set_compact(not self.s.list_compact),
          words="view density")
        a("Turn off day groups" if self.s.group_by_day else "Group by day (Today, Yesterday, Earlier)", "clock",
          lambda: self.set_group_by_day(not self.s.group_by_day), words="view")
        a("Hide details panel" if self.s.show_details else "Show details panel", "eye",
          lambda: self.set_details_shown(not self.s.show_details), words="view")
        a("Switch light / dark", "moon", self.toggle_theme, words="theme")
        a("Settings", "settings", self.open_settings, "Ctrl+,", "options preferences")
        a("Check for updates", "refresh", lambda: self.check_updates(True), words="update version")
        for q in self.m.queues():
            a(tr("Show queue: {name}", name=queue_name(q)), "list",
              lambda qid=q.id: self._show_queue(qid), words="queue")
        c = PALETTES[self.s.theme]
        for it in sorted(self.m.items.values(), key=lambda i: -i.added_at):
            host = urlparse(it.referer or it.url).hostname or ""
            if it.status == "downloading":
                state = f"{it.percent:.0f}%  ·  {fmt.speed(it.speed)}"
            else:
                state = tr(STATUS_TEXT.get(it.status, it.status))
            sub = "  ·  ".join(x for x in (state, fmt.size(it.size) if it.size > 0 else "", host) if x)
            out.append(Entry(display_name(it), lambda i=it: self.show_item(i), CATEGORY_ICON.get(it.category, "file"),
                             sub=sub, hint=fmt.when(it.added_at), kind="download",
                             color=TILE_COLORS.get(it.category, c["accent"]), words=f"{it.url} {it.category}"))
        return out

    def _show_queue(self, qid: str):
        for r in range(self.nav_queue.count()):
            if self.nav_queue.item(r).data(Qt.UserRole) == qid:
                self.nav_queue.setCurrentRow(r)

    def show_item(self, it):
        """Select a download in the list (clearing filters that hide it) and scroll to it."""
        def find():
            for r in range(self.proxy.rowCount()):
                idx = self.proxy.index(r, 0)
                if idx.data(ItemRole) is it:
                    return idx
            return None
        idx = find()
        if idx is None:
            self.search.clear()
            self.nav_status.setCurrentRow(0)
            self.nav_cat.setCurrentRow(0)
            self.nav_queue.setCurrentRow(0)
            idx = find()
        if idx is None:
            return
        from PySide6.QtCore import QItemSelectionModel
        self.table.selectionModel().setCurrentIndex(idx, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        self.table.scrollTo(idx, QAbstractItemView.PositionAtCenter)
        self.table.setFocus()

    def set_compact(self, on: bool):
        self.s.list_compact = on
        self.s.save()
        self._apply_density()

    def _apply_density(self):
        on = self.s.list_compact
        c = PALETTES[self.s.theme]
        self.delegate.compact = on
        self.list_header.setVisible(on)
        self.density_btn.setIcon(icon("list" if on else "cards", c["muted"], 18))
        self.table.doItemsLayout()
        self.table.viewport().update()
        self.list_header.update()

    def _sync_check_state(self):
        n = len(self.table.selectionModel().selectedRows()) if self.table.selectionModel() else 0
        total = self.proxy.rowCount()
        self.list_header.set_check_state(0 if n == 0 else 2 if n >= total else 1)

    def _selection_changed(self):
        self._sync_check_state()
        sel = self.selected()
        multi = len(sel) >= 2
        self.bulk.setVisible(multi)
        self.head_normal.setVisible(not multi)
        if multi:
            self.bulk_count.setText(tr("{n} selected", n=len(sel)))
            self.bulk_btns["resume"].setEnabled(any(i.status in ("paused", "failed") for i in sel))
            self.bulk_btns["pause"].setEnabled(any(i.status in ("downloading", "queued") for i in sel))
            self.bulk_btns["first"].setEnabled(any(i.status != "completed" for i in sel))
            self.bulk_btns["folder"].setEnabled(any(i.dest for i in sel))
        self._update_details()

    def _build_bulk_bar(self) -> QWidget:
        bar = QWidget(objectName="BulkBar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(6, 3, 6, 3)
        h.setSpacing(2)
        clear = QToolButton(objectName="BulkBtn")
        clear.setProperty("ico", "x")
        clear.setToolTip(tr("Clear selection (Esc)"))
        clear.clicked.connect(lambda: self.table.clearSelection())
        h.addWidget(clear)
        self.bulk_count = QLabel("", objectName="BulkCount")
        h.addWidget(self.bulk_count)
        h.addSpacing(8)
        self.bulk_btns = {}

        def btn(key, ico, label, fn, text=True, danger=False, menu=None):
            b = QToolButton(objectName="BulkBtn")
            b.setProperty("ico", ico)
            b.setProperty("danger", danger)
            b.setCursor(Qt.PointingHandCursor)
            b.setText(tr(label))
            b.setProperty("label", text)
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if text else Qt.ToolButtonIconOnly)
            b.setToolTip(tr(label))
            if menu is not None:
                b.setMenu(menu)
                b.setPopupMode(QToolButton.InstantPopup)
            else:
                b.clicked.connect(fn)
            self.bulk_btns[key] = b
            h.addWidget(b)
            return b

        btn("resume", "play", "Resume", self.resume_selected)
        btn("pause", "pause", "Pause", self.pause_selected)
        qmenu = QMenu(self)
        qmenu.aboutToShow.connect(lambda: self._fill_queue_menu(qmenu))
        btn("queue", "list", "Move to queue", None, menu=qmenu)
        btn("move", "folder", "Move to folder…", self.move_selected_files)
        btn("first", "download", "Start these first", self._start_first, text=False)
        btn("again", "refresh", "Download again", lambda: [self.m.redownload(i.id) for i in self.selected()],
            text=False)
        btn("copy", "link", "Copy links", self._copy_links, text=False)
        btn("folder", "eye", "Show in folder", self.open_folder_selected, text=False)
        more = QMenu(self)
        more.aboutToShow.connect(lambda: self._fill_more_menu(more))
        btn("more", "dots", "More", None, text=False, menu=more)
        h.addStretch()
        btn("remove", "trash", "Remove", lambda: self.delete_selected(False))
        btn("delete", "trash", "Delete files", lambda: self.delete_selected(True), danger=True)
        return bar

    def _fit_bulk(self):
        """Show button labels while they fit; otherwise fold them into icons (tooltips keep the names)."""
        labelled = [b for b in self.bulk_btns.values() if b.property("label")]
        lay = self.bulk.layout()

        def fits():
            lay.invalidate()
            return lay.minimumSize().width() <= self.bulk.width()
        for b in labelled:
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        # fold the middle buttons first, the remove/delete ones last
        for b in sorted(labelled, key=lambda b: b.property("ico") == "trash"):
            if fits():
                return
            b.setToolButtonStyle(Qt.ToolButtonIconOnly)

    def _fill_queue_menu(self, qm: QMenu):
        qm.clear()
        sel = self.selected()
        for q in self.m.queues():
            a = qm.addAction(queue_name(q), lambda qid=q.id: self.m.move_to_queue([i.id for i in self.selected()], qid))
            a.setCheckable(True)
            a.setChecked(bool(sel) and all((i.queue or "main") == q.id for i in sel))
        qm.addSeparator()
        qm.addAction(tr("New queue…"), lambda: self.edit_queue(None, [i.id for i in self.selected()]))

    def _fill_more_menu(self, m: QMenu):
        m.clear()
        c = PALETTES[self.s.theme]
        sel = self.selected()
        lm = m.addMenu(icon("gauge", c["text"], 16), tr("Speed limit"))
        for label, bps in (("Unlimited", 0), ("200 KB/s", 200 * 1024), ("500 KB/s", 500 * 1024),
                           ("1 MB/s", 1024**2), ("3 MB/s", 3 * 1024**2)):
            lm.addAction(tr(label), lambda b=bps: [self.m.set_item_speed_limit(i.id, b) for i in self.selected()])
        done = [i for i in sel if i.status == "completed" and i.dest]
        if any(i.category == "Video" for i in done):
            m.addAction(icon("wand", c["text"], 16), tr("Fix video seeking"),
                        lambda: [self.m.fix_video_file(i.id) for i in done if i.category == "Video"])
        if done and sys.platform == "win32":
            m.addAction(icon("alert", c["text"], 16), tr("Scan for viruses"),
                        lambda: [self.m.scan_file(i.id) for i in done])
        m.addSeparator()
        m.addAction(tr("Select all"), self.table.selectAll)
        m.addAction(tr("Invert selection"), self._invert_selection)
        m.addAction(tr("Select finished"), lambda: self._select_where(lambda i: i.status == "completed"))
        m.addAction(tr("Select failed"), lambda: self._select_where(lambda i: i.status == "failed"))

    def _select_where(self, pred):
        from PySide6.QtCore import QItemSelection, QItemSelectionModel
        selm = self.table.selectionModel()
        s = QItemSelection()
        for r in range(self.proxy.rowCount()):
            idx = self.proxy.index(r, 0)
            it = self.model.item(self.proxy.mapToSource(idx).row())
            if it and pred(it):
                s.select(idx, idx)
        selm.select(s, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)

    def _invert_selection(self):
        ids = {i.id for i in self.selected()}
        self._select_where(lambda i: i.id not in ids)

    def _start_first(self):
        ids = [i.id for i in self.selected()]
        self.m.move_before(ids, next((o.id for o in self.m.ordered() if o.id not in set(ids)), None))

    def _copy_links(self):
        sel = self.selected()
        QGuiApplication.clipboard().setText("\n".join(i.url for i in sel))
        self.statusBar().showMessage(tr("Copied {n} link(s)", n=len(sel)), 3000)

    def move_selected_files(self):
        from PySide6.QtWidgets import QFileDialog
        sel = self.selected()
        if not sel:
            return
        start = next((str(Path(i.dest).parent) for i in sel if i.dest), self.s.download_dir)
        folder = QFileDialog.getExistingDirectory(self, tr("Move to folder"), start)
        if not folder:
            return
        busy = [i for i in sel if i.status != "completed" and i.downloaded > 0]
        self.m.move_files([i.id for i in sel], folder)
        msg = tr("Moving {n} file(s) to {folder}", n=len(sel) - len(busy), folder=folder)
        if busy:
            msg += "  ·  " + tr("{n} unfinished download(s) keep their folder", n=len(busy))
        self.statusBar().showMessage(msg, 6000)

    def _card_action(self, name: str, it):
        if name == "pause":
            self.m.pause(it.id)
        elif name == "play":
            if it.status == "completed":
                self.open_file(it)
            elif it.link_expired:
                self.refresh_link(it)
            else:
                self.m.resume(it.id)
        elif name == "folder":
            self.reveal(it)
        elif name == "more":
            row = self.model.ids.index(it.id) if it.id in self.model.ids else -1
            if row >= 0:
                idx = self.proxy.mapFromSource(self.model.index(row, 0))
                self.table.selectionModel().select(idx, self.table.selectionModel().ClearAndSelect)
                rect = self.table.visualRect(idx)
                self._context_menu(rect.topRight() - QPoint(260, -10))

    def eventFilter(self, obj, ev):
        if obj is getattr(self, "bulk", None) and ev.type() in (QEvent.Resize, QEvent.Show):
            QTimer.singleShot(0, self._fit_bulk)
            return False
        if "table" in self.__dict__ and obj is self.table.viewport():
            if self._drag_event(ev):
                return True
            if ev.type() == QEvent.MouseMove:
                idx = self.table.indexAt(ev.position().toPoint())
                row = idx.row() if idx.isValid() else -1
                if row != self.delegate.hover_row:
                    self.delegate.hover_row = row
                    self.table.viewport().update()
            elif ev.type() == QEvent.Leave:
                self.delegate.hover_row = -1
                self.delegate.hover_btn = ""
                self.table.viewport().update()
        return super().eventFilter(obj, ev)

    # --------------------------------------------------------- drag to reorder
    def _drag_event(self, ev) -> bool:
        """Drag downloads up/down to choose which starts first. Returns True if it used the event."""
        t = ev.type()
        if t == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
            idx = self.table.indexAt(ev.position().toPoint())
            self._drag = {"pos": ev.position().toPoint(), "item": idx.data(ItemRole), "on": False} \
                if idx.isValid() and not self.delegate.hover_btn else None
            return False
        if t == QEvent.MouseMove and self._drag and ev.buttons() & Qt.LeftButton:
            pos = ev.position().toPoint()
            if not self._drag["on"]:
                if (pos - self._drag["pos"]).manhattanLength() < 12:
                    return True  # ours: Qt must not start its own drag
                files = self._drag_files(self._drag["item"])
                if files:  # finished files: drag them out to Explorer, the desktop or another app
                    self._drag = None
                    self._start_file_drag(files)
                    return True
                self._drag["on"] = True
                self.table.viewport().setCursor(Qt.ClosedHandCursor)
                i = self.sort_box.findText("Queue order")
                if self.sort_box.currentIndex() != i:
                    # Reordering only makes sense when the list shows the order downloads start in.
                    self.sort_box.setCurrentIndex(i)
                    self.statusBar().showMessage(tr("Sorted by queue order: downloads start from the top"), 5000)
            row, y = self._drop_row(pos)
            self._drag["target"] = row
            self.drop_line.setGeometry(8, max(0, y - 1), self.table.viewport().width() - 16, 3)
            self.drop_line.show()
            self.drop_line.raise_()
            return True
        if t == QEvent.MouseButtonRelease and self._drag:
            d, self._drag = self._drag, None
            if not d["on"]:
                return False
            self.drop_line.hide()
            self.table.viewport().unsetCursor()
            self._drop(d["item"], d.get("target", 0))
            return True
        return False

    def _drag_files(self, dragged) -> list[str]:
        """Files on disk to drag out: the dragged download's, or every selected finished one."""
        if dragged is None or dragged.status != "completed":
            return []
        sel = self.selected()
        items = sel if dragged in sel else [dragged]
        return [i.dest for i in items if i.status == "completed" and i.dest and os.path.isfile(i.dest)]

    def _start_file_drag(self, files: list[str]):
        from PySide6.QtCore import QMimeData
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(f) for f in files])
        drag = QDrag(self.table)
        drag.setMimeData(mime)
        c = PALETTES[self.s.theme]
        drag.setPixmap(self._drag_badge(files, c))
        drag.exec(Qt.CopyAction | Qt.MoveAction | Qt.LinkAction, Qt.CopyAction)

    def _drag_badge(self, files, c):
        from PySide6.QtGui import QFont, QPainter, QPixmap
        name = os.path.basename(files[0]) if len(files) == 1 else tr("{n} files", n=len(files))
        f = QFont(self.font())
        f.setWeight(QFont.DemiBold)
        w = min(320, self.fontMetrics().horizontalAdvance(name) + 64)
        pm = QPixmap(w * 2, 40 * 2)
        pm.setDevicePixelRatio(2)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(c["panel"]))
        p.setPen(QColor(c["accent"]))
        p.drawRoundedRect(1, 1, w - 2, 38, 10, 10)
        p.drawPixmap(10, 10, icon("file", c["accent"], 20).pixmap(20, 20))
        p.setFont(f)
        p.setPen(QColor(c["text"]))
        p.drawText(38, 0, w - 46, 40, Qt.AlignVCenter | Qt.AlignLeft,
                   self.fontMetrics().elidedText(name, Qt.ElideMiddle, w - 48))
        p.end()
        return pm

    def _drop_row(self, pos) -> tuple[int, int]:
        """Row the dragged items would go before, and where to draw the line."""
        n = self.proxy.rowCount()
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            if n == 0:
                return 0, 0
            last = self.table.visualRect(self.proxy.index(n - 1, 0))
            if pos.y() < self.table.visualRect(self.proxy.index(0, 0)).top():
                return 0, self.table.visualRect(self.proxy.index(0, 0)).top()
            return n, last.bottom()
        r = self.table.visualRect(idx)
        if pos.y() < r.center().y():
            return idx.row(), r.top()
        return idx.row() + 1, r.bottom()

    def _drop(self, dragged, target_row: int):
        sel = self.selected()
        moving = [i.id for i in sel] if dragged in sel else [dragged.id]
        target = None
        for r in range(target_row, self.proxy.rowCount()):
            it = self.proxy.index(r, 0).data(ItemRole)
            if it.id not in moving:
                target = it.id
                break
        self.m.move_before(moving, target)

    # ------------------------------------------------------------------- queues
    def _fit_nav(self):
        """Downloads and queues always show every row; only the category list may scroll."""
        for lw in (self.nav_status, self.nav_queue):
            lw.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            lw.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            lw.doItemsLayout()
            rows = sum(max(lw.sizeHintForRow(i), 0) for i in range(lw.count()))
            lw.setFixedHeight(rows + 2 * lw.frameWidth() + 4)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._fit_nav)

    def _fill_queues(self):
        cur = self.nav_queue.currentItem()
        cur_id = cur.data(Qt.UserRole) if cur else None
        self.nav_queue.blockSignals(True)
        self.nav_queue.clear()
        li = QListWidgetItem(tr("All queues"))
        li.setData(Qt.UserRole, None)
        li.setData(Qt.UserRole + 1, "list")
        self.nav_queue.addItem(li)
        for q in self.m.queues():
            li = QListWidgetItem(queue_name(q))
            li.setData(Qt.UserRole, q.id)
            li.setData(Qt.UserRole + 1, "clock" if q.schedule_enabled else "download")
            tip = [tr("From {start} to {stop}", start=q.start, stop=q.stop) if q.schedule_enabled
                   else tr("Any time")]
            if q.max_active:
                tip.append(tr("{n} at once", n=q.max_active))
            if q.speed_limit:
                tip.append(tr("max {speed}", speed=fmt.speed(q.speed_limit)))
            li.setToolTip(" · ".join(tip) + "\n" + tr("Right-click for options"))
            self.nav_queue.addItem(li)
            if q.id == cur_id:
                self.nav_queue.setCurrentItem(li)
        if not self.nav_queue.currentItem():
            self.nav_queue.setCurrentRow(0)
        self._fit_nav()
        c = PALETTES[self.s.theme]
        for i in range(self.nav_queue.count()):
            li = self.nav_queue.item(i)
            li.setIcon(icon(li.data(Qt.UserRole + 1), c["muted"], 18))
        self.nav_queue.blockSignals(False)

    def edit_queue(self, qid: str | None, move_items: list | None = None):
        from ..core.queues import Queue
        from .dialogs import QueueDialog
        q = self.m.queue(qid) if qid else Queue("")
        if QueueDialog(q, self).exec():
            self.m.save_queue(q)
            if move_items:
                self.m.move_to_queue(move_items, q.id)
            self._fill_queues()

    def _queue_menu(self, pos):
        li = self.nav_queue.itemAt(pos)
        if not li or not li.data(Qt.UserRole):
            return
        qid = li.data(Qt.UserRole)
        c = PALETTES[self.s.theme]
        ids = [i.id for i in self.m.items.values() if (i.queue or "main") == qid]
        m = QMenu(self)
        m.addAction(icon("play", c["text"], 16), tr("Start queue"), lambda: self.m.resume_many(ids))
        m.addAction(icon("pause", c["text"], 16), tr("Pause queue"), lambda: [self.m.pause(i) for i in ids])
        m.addSeparator()
        m.addAction(icon("settings", c["text"], 16), tr("Edit queue…"), lambda: self.edit_queue(qid))
        if qid != "main":
            def delete():
                self.m.remove_queue(qid)
                self._fill_queues()
            m.addAction(icon("trash", c["err"], 16), tr("Delete queue (downloads go to Main queue)"), delete)
        m.exec(self.nav_queue.viewport().mapToGlobal(pos))

    def _set_when_done(self, val: str):
        self.s.when_queue_done = val
        self.s.save()
        self._update_done_label()

    def _update_done_label(self):
        self.sb_done.setText(" " + timer_label(self.s))

    def auto_shutdown(self):
        """Shut down / sleep / restart when downloads finish, after a while, or at a date and time."""
        self.show_normal()
        AutoShutdownDialog(self.s, self).exec()
        self._update_done_label()

    def _cancel_power_timer(self):
        self.s.power_timer_action, self.s.power_timer_at = "", 0.0
        self.s.save()
        self._update_done_label()

    def _check_power_timer(self):
        """Called by the refresh timer: when the shutdown timer runs out, warn with a countdown first."""
        self._update_done_label()
        action, at = self.s.power_timer_action, self.s.power_timer_at
        if not action or not at or self._power_prompt is not None or power.seconds_left(at) > 0:
            return
        self._cancel_power_timer()  # one-shot: it runs once, whatever the answer
        self._power_prompt = True  # until the countdown opens
        QTimer.singleShot(0, lambda: self._power_countdown(action, "timer"))

    def _queue_done(self):
        action = self.s.when_queue_done
        if action not in ("sleep", "shutdown", "restart") or self._power_prompt is not None:
            return
        self._power_countdown(action, "done")

    def _power_countdown(self, action: str, reason: str):
        from .dialogs import PowerCountdown
        self.show_normal()
        dlg = PowerCountdown(action, self, reason=reason)
        self._power_prompt = dlg
        try:
            go = dlg.exec()
        finally:
            self._power_prompt = None
        if go:
            self.m.power_action(action)  # saves the list first; running downloads reopen as paused

    def _update_limit_label(self):
        lim = self.m.effective_global_limit()
        text = tr("Limit: {speed}", speed=fmt.speed(lim) if lim else tr('Unlimited'))
        if self.m.slow_hours_active():
            text += "  " + tr("(slow hours until {time})", time=self.s.slow_stop)
        self.sb_limit.setText(" " + text)

    def _set_global_limit(self, bps: int):
        self.m.set_global_speed_limit(bps)
        self.m.settings_changed()
        self._update_limit_label()

    def selected(self) -> list[Item]:
        rows = {self.proxy.mapToSource(i).row() for i in self.table.selectionModel().selectedIndexes()}
        return [it for r in sorted(rows) if (it := self.model.item(r))]

    def _update_actions(self):
        sel = self.selected()
        self.actions["resume"].setEnabled(any(i.status in ("paused", "failed") for i in sel))
        self.actions["pause"].setEnabled(any(i.status in ("downloading", "queued") for i in sel))
        self.actions["delete"].setEnabled(bool(sel))
        self.actions["open_folder"].setEnabled(any(i.dest for i in sel))

    DETAILS_W = 320

    def _show_details_panel(self, show: bool):
        if show == self._details_open:
            return
        self._details_open = show
        self._details_anim.stop()
        if show:
            self.details.setVisible(True)
        self._details_anim.setStartValue(self.details.width() if self.details.isVisible() else 0)
        self._details_anim.setEndValue(self.DETAILS_W if show else 0)
        self._details_anim.start()

    def _details_anim_done(self):
        if not self._details_open:
            self.details.setVisible(False)

    def _details_action(self, key: str):
        it = self._details_item
        if not it or it.id not in self.m.items:
            return
        if key == "main":
            if it.status == "completed":
                self.open_file(it)
            elif it.status in ("downloading", "queued", "probing", "verifying"):
                self.m.pause(it.id)
            else:
                self.m.resume(it.id)
        elif key == "folder":
            self.reveal(it)
        elif key == "link":
            QGuiApplication.clipboard().setText(it.url)
            self.statusBar().showMessage(tr("Copied {n} link(s)", n=1), 3000)
        elif key == "more":
            b = self.d_btns["more"]
            self._context_menu(self.table.viewport().mapFromGlobal(b.mapToGlobal(b.rect().bottomLeft())))

    def _update_details(self):
        sel = self.selected()
        if len(sel) != 1 or not self.s.show_details:
            self._show_details_panel(False)
            return
        it = sel[0]
        self._details_item = it
        self._show_details_panel(True)
        c = PALETTES[self.s.theme]
        from .widgets import TILE_COLORS
        tc = TILE_COLORS.get(it.category, TILE_COLORS["Other"])
        q = QColor(tc)
        self.d_tile.setStyleSheet(f"background: rgba({q.red()},{q.green()},{q.blue()},46); border-radius: 12px;")
        self.d_tile.setPixmap(icon(CATEGORY_ICON.get(it.category, "file"), tc, 22).pixmap(22, 22))
        self.d_name.setText(display_name(it))
        if it.status == "downloading":
            stats = "  ·  ".join([tr("{done} of {total}", done=fmt.size(it.downloaded), total=fmt.size(it.size)),
                                  fmt.speed(it.speed), tr("{n} connections", n=it.active_conns),
                                  tr("{time} left", time=fmt.duration(it.eta))])
        elif it.status == "completed":
            stats = f"{fmt.size(it.size)}  ·  " + tr("finished {when}", when=fmt.when(it.completed_at))
        elif it.downloaded <= 0 and it.size <= 0:
            stats = tr("Not started yet") if it.status != "failed" else tr("Failed")
        else:
            stats = (tr("{done} of {total}", done=fmt.size(it.downloaded), total=fmt.size(it.size))
                     + "  ·  " + tr(STATUS_TEXT.get(it.status, it.status)))
        self.d_stats.setText(stats)
        running = it.status in ("downloading", "queued", "probing", "verifying")
        main_ico, main_tip = (("play", "Open") if it.status == "completed" else
                              ("pause", "Pause") if running else ("play", "Resume"))
        self.d_btns["main"].setProperty("ico", main_ico)
        self.d_btns["main"].setToolTip(tr(main_tip))
        for b in self.d_btns.values():
            b.setIcon(icon(b.property("ico"), c["text"], 18))
        self.d_btns["folder"].setEnabled(bool(it.dest))
        self.segmap.set_item(it)
        # Connections bar only for normal file downloads that have started.
        show_conn = it.kind == "direct" and (it.downloaded > 0 or it.status == "downloading")
        self.segmap.setVisible(show_conn)
        self.d_conn_lbl.setVisible(show_conn)
        hist = self._item_speed.get(it.id)
        self.d_graph.set_data(list(hist) if hist else [])
        show_graph = hist is not None
        self.d_graph.setVisible(show_graph)
        self.d_graph_lbl.setVisible(show_graph)
        from html import escape
        from urllib.parse import urlparse
        rows = [(tr("Status"), tr(STATUS_TEXT.get(it.status, it.status))),
                (tr("Type"), tr(it.category)),
                (tr("Size"), fmt.size(it.size) if it.size > 0 else "—"),
                (tr("Website"), urlparse(it.referer or it.url).hostname or "—"),
                (tr("Queue"), next((queue_name(q) for q in self.m.queues() if q.id == (it.queue or "main")), "—")),
                (tr("Added"), fmt.when(it.added_at))]
        if it.completed_at:
            rows.append((tr("Finished"), fmt.when(it.completed_at)))
        rows.append((tr("Saved to"), str(Path(it.dest).parent) if it.dest else it.dest_dir or tr("Automatic")))
        self.d_props.setText(
            "<table cellspacing='0' cellpadding='3' width='100%'>" + "".join(
                f"<tr><td style='color:{c['muted']}; padding-right:10px'>{escape(k)}</td>"
                f"<td>{escape(str(v))}</td></tr>" for k, v in rows) + "</table>")
        lines = []
        if it.note:
            lines.append(tr_dynamic(it.note))
        if it.error:
            lines.append(tr("Error: {error}", error=tr_dynamic(it.error)))
        self.d_info.setText("\n".join(lines))
        self.d_info.setVisible(bool(lines))

    # ----------------------------------------------------------------- actions
    def add_download(self, url: str = "", referer: str = "", cookies: str = "", filename: str = "",
                     silent: bool = False, kind: str | None = None):
        if url and kind not in ("direct", "torrent") and not silent:
            from ..sites.gallery import is_gallery
            if is_gallery(url):
                self.open_gallery(url, cookies)
                return
        if silent and url:
            self.m.add(url, referer=referer, cookies=cookies, filename=filename, kind=kind)
            return
        # A separate popup that jumps in front of the browser; the main window stays where it is.
        dlg = AddDialog(self.m, url, self, referer=referer, cookies=cookies, filename=filename, kind=kind)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        self._popups = [d for d in getattr(self, "_popups", []) if _alive(d)] + [dlg]
        bring_to_front(dlg)

    def open_gallery(self, url: str, cookies: str = ""):
        """Instagram / X / Reddit … post, album or profile: list every photo and video, then pick."""
        from ..sites.gallery import list_media
        from .dialogs import run_bg
        from .grab import GrabDialog
        self.statusBar().showMessage(tr("Looking for photos and videos…"))
        QApplication.setOverrideCursor(Qt.BusyCursor)

        def show(res):
            QApplication.restoreOverrideCursor()
            self.statusBar().clearMessage()
            if isinstance(res, Exception):
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.warning(self, tr("Couldn't open the gallery"), tr_dynamic(str(res))[:400])
                return
            dlg = GrabDialog(self.m, res.items, res.title, url, self)
            dlg.setAttribute(Qt.WA_DeleteOnClose)
            self._popups = [d for d in getattr(self, "_popups", []) if _alive(d)] + [dlg]
            bring_to_front(dlg)
        self._gallery_bridge = run_bg(lambda: list_media(url, cookies), show)

    def batch_add(self, text: str = ""):
        BatchDialog(self.m, text if isinstance(text, str) else "", self).exec()

    def _paste(self):
        urls = extract_urls(QGuiApplication.clipboard().text())
        if len(urls) == 1:
            self.add_download(urls[0])
        elif urls:
            self.batch_add("\n".join(urls))

    def resume_selected(self):
        for it in self.selected():
            self.m.resume(it.id)

    def pause_selected(self):
        for it in self.selected():
            self.m.pause(it.id)

    def delete_selected(self, with_file: bool = False):
        sel = self.selected()
        if not sel:
            return
        if with_file is True:
            msg = tr("Delete {n} download(s) and their files from disk?", n=len(sel))
        else:
            msg = tr("Remove {n} download(s) from the list? Files on disk are kept.", n=len(sel))
        if QMessageBox.question(self, tr("Delete"), msg) != QMessageBox.Yes:
            return
        for it in sel:
            self.m.remove(it.id, delete_file=with_file is True)

    def open_folder_selected(self):
        for it in self.selected()[:1]:
            self.reveal(it)

    def reveal(self, it: Item):
        p = Path(it.dest) if it.dest else None
        if p and p.exists() and sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(p)])
        elif p:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent if p.parent.exists() else Path.home())))

    def open_file(self, it: Item):
        if it.dest and Path(it.dest).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(it.dest))

    def _double_click(self, index):
        it = self.model.item(self.proxy.mapToSource(index).row())
        if not it:
            return
        if it.status == "completed":
            self.open_file(it)
        elif self.m.can_preview(it):
            self.preview(it)
        elif it.status in ("paused", "failed"):
            self.m.resume(it.id)
        else:
            PropertiesDialog(it, self).exec()

    def _context_menu(self, pos):
        sel = self.selected()
        if not sel:
            return
        it = sel[0]
        m = QMenu(self)
        c = PALETTES[self.s.theme]
        if it.status == "completed":
            m.addAction(icon("play", c["text"], 16), tr("Open"), lambda: self.open_file(it))
        if it.status == "completed" and it.category in ("Video", "Music") and it.dest and os.path.isfile(it.dest):
            m.addAction(icon("library", c["text"], 16), tr("Play in Barq (remembers where you stopped)"),
                        lambda: self.open_library(it.dest))
            m.addAction(icon("scissors", c["text"], 16), tr("Cut a clip / GIF…"), lambda: self.cut_clip(it))
        if self.m.can_preview(it):
            m.addAction(icon("eye", c["text"], 16), tr("Preview while downloading"), lambda: self.preview(it))
        m.addAction(icon("folder", c["text"], 16), tr("Show in folder"), lambda: self.reveal(it))
        m.addSeparator()
        if any(i.status in ("paused", "failed") for i in sel):
            m.addAction(icon("play", c["text"], 16), tr("Resume"), self.resume_selected)
        if any(i.status in ("downloading", "queued") for i in sel):
            m.addAction(icon("pause", c["text"], 16), tr("Pause"), self.pause_selected)
        if it.status == "failed" and it.kind == "direct":
            m.addAction(icon("link", c["text"], 16), tr("Refresh link (continue with a new link)…"),
                        lambda: self.refresh_link(it))
        m.addAction(icon("refresh", c["text"], 16), tr("Download again"),
                    lambda: [self.m.redownload(i.id) for i in sel])
        if it.status == "completed" and it.dest and os.path.isfile(it.dest):
            from .dialogs import ChecksumDialog
            m.addAction(icon("check", c["text"], 16), tr("Check file (checksum)…"),
                        lambda: ChecksumDialog(it.dest, it.checksum or "", self).exec())
        if it.status == "completed" and it.dest and sys.platform == "win32":
            m.addAction(icon("alert", c["text"], 16), tr("Scan for viruses"), lambda: self.m.scan_file(it.id))
        if it.status == "completed" and it.category == "Video":
            m.addAction(icon("wand", c["text"], 16), tr("Fix video seeking"), lambda: self.m.fix_video_file(it.id))
        if it.status == "completed" and it.category in ("Video", "Music") and it.dest:
            from ..postprocess.convert import available_for
            cm = m.addMenu(icon("refresh", c["text"], 16), tr("Convert to"))
            for p in available_for(it.dest):
                a = cm.addAction(p.label, lambda k=p.key: self.m.convert_file(it.id, k))
                a.setToolTip(tr(p.description))
        lm = m.addMenu(icon("gauge", c["text"], 16), tr("Speed limit"))
        for label, bps in (("Unlimited", 0), ("200 KB/s", 200 * 1024), ("500 KB/s", 500 * 1024),
                           ("1 MB/s", 1024**2), ("3 MB/s", 3 * 1024**2)):
            lm.addAction(tr(label), lambda b=bps: [self.m.set_item_speed_limit(i.id, b) for i in sel])
        qm = m.addMenu(icon("list", c["text"], 16), tr("Move to queue"))
        for q in self.m.queues():
            a = qm.addAction(queue_name(q), lambda qid=q.id: self.m.move_to_queue([i.id for i in sel], qid))
            a.setCheckable(True)
            a.setChecked(all((i.queue or "main") == q.id for i in sel))
        qm.addSeparator()
        qm.addAction(tr("New queue…"), lambda: self.edit_queue(None, [i.id for i in sel]))
        if any(i.status != "completed" for i in sel):
            m.addAction(icon("download", c["text"], 16), tr("Start these first"),
                        lambda: self.m.move_before([i.id for i in sel],
                                                   next((o.id for o in self.m.ordered()
                                                         if o.id not in {i.id for i in sel}), None)))
        m.addAction(icon("link", c["text"], 16), tr("Copy link"),
                    lambda: QGuiApplication.clipboard().setText("\n".join(i.url for i in sel)))
        m.addSeparator()
        m.addAction(icon("trash", c["text"], 16), tr("Remove from list"), lambda: self.delete_selected(False))
        m.addAction(icon("trash", c["err"], 16), tr("Delete file too"), lambda: self.delete_selected(True))
        m.addSeparator()
        a = m.addAction(tr("Show details panel"), lambda: self.set_details_shown(not self.s.show_details))
        a.setCheckable(True)
        a.setChecked(self.s.show_details)
        m.addAction(tr("Properties"), lambda: PropertiesDialog(it, self).exec())
        m.exec(self.table.viewport().mapToGlobal(pos))

    def set_details_shown(self, shown: bool):
        self.s.show_details = shown
        self.s.save()
        self._update_details()

    def preview(self, it):
        from .preview import PreviewDialog
        dlg = PreviewDialog(self.m, it, self)
        self._previews = [d for d in getattr(self, "_previews", []) if _alive(d)] + [dlg]
        dlg.show()

    # ------------------------------------------------- library, clips, follow
    def open_library(self, path: str = ""):
        from .library import LibraryWindow
        if not _alive_obj(getattr(self, "_library", None)):
            self._library = LibraryWindow(self.m)
        else:
            self._library.reload()
        self._library.show()
        self._library.setWindowState(self._library.windowState() & ~Qt.WindowMinimized)
        bring_to_front(self._library)
        if path:
            self._library.open_path(path)

    def cut_clip(self, it):
        from .clip import ClipDialog
        if it.dest and os.path.isfile(it.dest):
            ClipDialog(self.m, it.dest, it.id, self).exec()

    def _start_follower(self):
        from ..core.follow import Follower
        self.follower = Follower(self.m)
        self._follow_new = {f.id: f.last_new for f in self.follower.follows}
        self.events.follow_checked.connect(self._on_follow_checked)
        self.follower.listeners.append(self.events.follow_checked.emit)
        self.follower.start()

    def _on_follow_checked(self, f):
        before = self._follow_new.get(f.id, 0)
        self._follow_new[f.id] = f.last_new
        if f.last_new and f.last_new != before and before is not None and self.s.notify_on_complete:
            self.tray.showMessage(tr("New uploads"), tr("New from {name}: downloading now", name=f.name or f.url),
                                  QSystemTrayIcon.Information, 5000)

    def open_follows(self, url: str = "", page: bool = False, cookies: str = "", name: str = ""):
        from .follow import FollowsDialog
        if page:
            self.show_normal()
        dlg = FollowsDialog(self.follower, self)
        if url:
            QTimer.singleShot(0, lambda: dlg.add(url, page=page, cookies=cookies, name=name))
        dlg.exec()

    def refresh_link(self, it):
        from .dialogs import RefreshLinkDialog
        RefreshLinkDialog(self.m, it, self).exec()

    def open_history(self):
        from .dialogs import HistoryDialog
        HistoryDialog(self.m, self).exec()

    def open_settings(self):
        old_auto = self.s.start_with_windows
        if SettingsDialog(self.s, self).exec():
            self.m.settings_changed()
            if old_auto != self.s.start_with_windows:
                try:
                    set_autostart(self.s.start_with_windows)
                except OSError:
                    pass
            self.apply_theme()

    def _apply_filter(self, *_):
        st = self.nav_status.currentItem()
        cat = self.nav_cat.currentItem()
        qi = self.nav_queue.currentItem()
        self.proxy.set_filter(category=cat.data(Qt.UserRole) if cat else "All",
                              status=st.data(Qt.UserRole) if st else None,
                              queue=qi.data(Qt.UserRole) if qi else None)
        title = st.text().split("  ")[0] if st else tr("All downloads")
        if cat and cat.data(Qt.UserRole) != "All":
            title += f"  ·  {cat.text()}"
        if qi and qi.data(Qt.UserRole):
            title += f"  ·  {qi.text().split('  ')[0]}"
        self.list_title.setText(title)

    # ------------------------------------------------------------------ updates
    def check_updates(self, manual: bool = False):
        """Keep YouTube support and Barq up to date (runs in the background)."""
        from ..core import updater
        from .dialogs import run_bg
        if not (self.s.auto_update or manual):
            return
        self._upd_bridges = getattr(self, "_upd_bridges", [])

        async def yt():
            import asyncio
            if manual or updater.due("ytdlp", 24):
                r = await asyncio.to_thread(updater.update_ytdlp)
                updater.save_check_time("ytdlp")
                return r
            return None

        def yt_done(r):
            if isinstance(r, Exception) or r is None:
                return
            if r.updated:
                self.tray.showMessage(tr("Barq"), tr("YouTube support was updated. It's used from the next start."),
                                      QSystemTrayIcon.Information, 5000)
            if manual:
                self._update_msg.append(tr_dynamic(r.message))

        async def app():
            import asyncio
            r = await asyncio.to_thread(updater.check_app, self.s.update_token)
            updater.save_check_time("app")
            return r

        def app_done(r):
            if isinstance(r, Exception):
                if manual:
                    self._update_msg.append(tr("Couldn't check for Barq updates: {error}", error=r))
                return
            if r.available:
                self._pending_update = r
                self.banner_text.setText(tr("<b>A new version of Barq is ready</b> ({version}). Updating takes "
                                            "about a minute and keeps your downloads.", version=r.version))
                self.banner.setVisible(True)
            elif manual:
                self._update_msg.append(r.error or tr("Barq is up to date."))

        self._update_msg = []
        self._upd_bridges = [run_bg(yt, yt_done), run_bg(app, app_done)]

    def _install_update(self):
        from ..core import updater
        from .dialogs import run_bg
        upd = self._pending_update
        if not upd:
            return
        self.banner_btn.setEnabled(False)
        self.banner_text.setText(tr("Downloading the update…"))

        async def go():
            import asyncio
            await asyncio.to_thread(updater.download_and_install, upd, self.s.update_token)

        def done(r):
            if isinstance(r, Exception):
                self.banner_text.setText(tr("Update failed: {error}", error=r))
                self.banner_btn.setEnabled(True)
                return
            self.banner_text.setText(tr("Installing… Barq will restart by itself."))
            QTimer.singleShot(1500, self.quit)
        self._upd_bridges.append(run_bg(go, done))

    # ------------------------------------------------------------ engine events
    def _on_event(self, kind: str, it: Item):
        if kind == "queue_done":
            QTimer.singleShot(0, self._queue_done)
            return
        if kind == "threat" and self.tray.isVisible():
            self.tray.showMessage(tr("Threat found in a download"),
                                  f"{it.filename}\n{tr_dynamic(it.note)}", QSystemTrayIcon.Critical, 10000)
            return
        if kind == "completed" and self.s.notify_on_complete and self.tray.isVisible():
            self.tray.showMessage(tr("Download complete"), it.filename, QSystemTrayIcon.Information, 4000)
        elif kind == "failed" and self.tray.isVisible():
            self.tray.showMessage(tr("Download failed"), f"{it.filename or it.url}\n{tr_dynamic(it.error)[:120]}",
                                  QSystemTrayIcon.Warning, 6000)

    def _on_browser_add(self, data: dict):
        urls = data.get("urls", [])
        referer = data.get("referer", "") or ""
        cookies = data.get("cookies", "") or ""
        if data.get("kind") == "grab":
            from .grab import GrabDialog
            dlg = GrabDialog(self.m, data.get("items") or [{"url": u, "type": "image"} for u in urls],
                             data.get("title", "") or "", referer, self)
            dlg.setAttribute(Qt.WA_DeleteOnClose)
            self._popups = [d for d in getattr(self, "_popups", []) if _alive(d)] + [dlg]
            bring_to_front(dlg)
            return
        if data.get("kind") == "watch" and urls:  # extension: "Watch this page for new links"
            QTimer.singleShot(0, lambda: self.open_follows(urls[0], page=True, cookies=cookies,
                                                           name=data.get("title", "") or ""))
            return
        kind = data.get("kind") if data.get("kind") in ("site", "direct") else None
        if data.get("silent"):
            added = [self.m.add(u, referer=referer, cookies=cookies, kind=kind,
                                filename=data.get("filename", "") if len(urls) == 1 else "") for u in urls]
            # Say so, or a download from the browser starts with no sign at all.
            if hasattr(self, "tray") and self.tray.isVisible():
                name = display_name(added[0]) if len(added) == 1 else tr("{n} downloads", n=len(added))
                self.tray.showMessage(tr("Download started"), name, app_icon(), 3000)
            self.statusBar().showMessage(tr("Download started: {name}", name=display_name(added[0])), 6000)
            return
        if len(urls) == 1:
            self.add_download(urls[0], referer=referer, cookies=cookies, filename=data.get("filename", "") or "",
                              kind=kind)
        else:
            self.show_normal()
            self.batch_add("\n".join(urls))

    def _on_clipboard(self):
        text = QGuiApplication.clipboard().text()
        if not self.s.watch_clipboard or text == self._last_clip:
            return
        self._last_clip = text
        if self.isActiveWindow():
            return  # copying inside Barq (or about to paste here): no offer needed
        urls = extract_urls(text)
        if not urls:
            return
        from ..sites import is_supported_site
        from ..sites.torrent import is_torrent
        exts = {".zip", ".rar", ".7z", ".exe", ".msi", ".iso", ".mp4", ".mkv", ".mp3", ".pdf", ".apk",
                ".avi", ".mov", ".webm", ".m4a", ".flac", ".tar", ".gz", ".dmg", ".docx", ".xlsx", ".pptx",
                ".torrent", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".wav", ".ogg", ".epub", ".m3u8"}

        def downloadable(u):
            return is_torrent(u) or is_supported_site(u) or Path(u.split("?")[0]).suffix.lower() in exts
        good = [u for u in urls if downloadable(u)]
        if not good or (len(urls) == 1 and text.strip() != urls[0]):
            return  # a link inside other text (an email, a chat) isn't an ask to download
        if not hasattr(self, "_toast"):
            from .toast import Toast
            self._toast = Toast(self.s.theme)
            self._toast.accepted.connect(self._clip_accept)
        self._clip_urls = good
        if len(good) == 1:
            self._toast.offer(tr("Link copied"), good[0], tr("Download"))
        else:
            self._toast.offer(tr("{n} links copied", n=len(good)), good[0], tr("Review and download"))

    def _clip_accept(self):
        urls = getattr(self, "_clip_urls", [])
        if len(urls) == 1:
            self.add_download(urls[0])
        elif urls:
            self.show_normal()
            self.batch_add("\n".join(urls))

    # ------------------------------------------------------------ drag and drop
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasText():
            e.acceptProposedAction()

    def dropEvent(self, e):
        md = e.mimeData()
        urls = [u.toString() for u in md.urls() if u.scheme() in ("http", "https")] if md.hasUrls() else []
        if not urls and md.hasText():
            urls = extract_urls(md.text())
        if len(urls) == 1:
            self.add_download(urls[0])
        elif urls:
            self.batch_add("\n".join(urls))

    # --------------------------------------------------------------- lifecycle
    def show_normal(self):
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        bring_to_front(self)

    def closeEvent(self, e):
        if not self._quitting and self.s.minimize_to_tray and self.tray.isVisible():
            e.ignore()
            self.hide()
            if not getattr(self, "_told_tray", False):
                self._told_tray = True
                self.tray.showMessage(tr("Barq is still running"), tr("Downloads continue in the background. Right-click the tray icon to quit."), QSystemTrayIcon.Information, 4000)
            return
        self.quit()
        e.accept()

    def quit(self):
        self._quitting = True
        if _alive_obj(getattr(self, "_library", None)):
            self._library.shutdown()
        self.timer.stop()
        self.anim_timer.stop()
        self.tray.hide()
        self.m.shutdown()
        QApplication.instance().quit()
