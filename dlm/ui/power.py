"""Auto shutdown: sleep, shut down or restart the PC when downloads finish, after a while, or at a set time."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDateTimeEdit, QDialog, QHBoxLayout, QLabel, QPushButton,
                               QRadioButton, QSpinBox, QVBoxLayout)

from ..core import power
from ..core.settings import Settings
from .i18n import tr

ACTION_LABELS = (("Shut down", "shutdown"), ("Sleep", "sleep"), ("Restart", "restart"))
DONE, AFTER, AT = "done", "after", "at"


def timer_label(s: Settings) -> str:
    """Status bar text: what happens and when, or the 'when done' choice when no timer is set."""
    if s.power_timer_action and s.power_timer_at:
        left = power.fmt_left(power.seconds_left(s.power_timer_at))
        return {"sleep": tr("Sleep in {time}", time=left),
                "restart": tr("Restart in {time}", time=left)}.get(s.power_timer_action,
                                                                    tr("Shut down in {time}", time=left))
    label = {"sleep": "Sleep", "shutdown": "Shut down", "restart": "Restart"}.get(s.when_queue_done, "Do nothing")
    return tr("When done: {action}", action=tr(label))


class AutoShutdownDialog(QDialog):
    """Pick what to do (shut down / sleep / restart) and when (downloads finish / after / at)."""

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.s = settings
        self.setWindowTitle(tr("Auto shutdown"))
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(12)
        lay.addWidget(QLabel(tr("Auto shutdown"), objectName="Big"))

        row = QHBoxLayout()
        row.addWidget(QLabel(tr("What to do")))
        self.action = QComboBox()
        for label, val in ACTION_LABELS:
            self.action.addItem(tr(label), val)
        current = settings.power_timer_action or (settings.when_queue_done
                                                  if settings.when_queue_done != "nothing" else "shutdown")
        self.action.setCurrentIndex(max(0, self.action.findData(current)))
        row.addWidget(self.action, 1)
        lay.addLayout(row)

        lay.addWidget(QLabel(tr("When"), objectName="SectionTitle"))
        self.modes = QButtonGroup(self)
        self.r_done = QRadioButton(tr("When all downloads finish"))
        self.r_after = QRadioButton(tr("After"))
        self.r_at = QRadioButton(tr("At a date and time"))
        for i, rb in enumerate((self.r_done, self.r_after, self.r_at)):
            self.modes.addButton(rb, i)
        lay.addWidget(self.r_done)

        after_row = QHBoxLayout()
        after_row.addWidget(self.r_after)
        self.hours = QSpinBox(minimum=0, maximum=99, value=1)
        self.hours.setSuffix(" " + tr("h"))
        self.minutes = QSpinBox(minimum=0, maximum=59, value=0)
        self.minutes.setSuffix(" " + tr("min"))
        after_row.addWidget(self.hours)
        after_row.addWidget(self.minutes)
        after_row.addStretch()
        lay.addLayout(after_row)

        at_row = QHBoxLayout()
        at_row.addWidget(self.r_at)
        start = QDateTime.currentDateTime().addSecs(3600)
        start = start.addSecs(-start.time().second())
        self.when = QDateTimeEdit(start, calendarPopup=True)
        # Left-to-right before the format is set: Qt flips the sections (mm:HH dd-MM-yyyy) in Arabic otherwise.
        self.when.setLayoutDirection(Qt.LeftToRight)
        self.when.setDisplayFormat("yyyy-MM-dd  HH:mm")
        self.when.setMinimumDateTime(QDateTime.currentDateTime())
        at_row.addWidget(self.when)
        at_row.addStretch()
        lay.addLayout(at_row)

        self.note = QLabel("", objectName="Muted")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        lay.addWidget(QLabel(tr("A one-minute warning with a Cancel button comes first, so you can stop it."),
                             objectName="Muted", wordWrap=True))

        if settings.power_timer_action and settings.power_timer_at:
            self.r_at.setChecked(True)
            self.when.setDateTime(QDateTime.fromSecsSinceEpoch(int(settings.power_timer_at)))
        elif settings.when_queue_done != "nothing":
            self.r_done.setChecked(True)
        else:
            self.r_after.setChecked(True)

        buttons = QHBoxLayout()
        self.off_btn = QPushButton(tr("Turn off"))
        self.off_btn.setEnabled(bool(settings.power_timer_action) or settings.when_queue_done != "nothing")
        self.off_btn.clicked.connect(self.turn_off)
        buttons.addWidget(self.off_btn)
        buttons.addStretch()
        close = QPushButton(tr("Close"))
        close.clicked.connect(self.reject)
        self.ok = QPushButton(tr("Start"), objectName="Primary")
        self.ok.clicked.connect(self.apply)
        buttons.addWidget(close)
        buttons.addWidget(self.ok)
        lay.addLayout(buttons)

        for rb in (self.r_done, self.r_after, self.r_at):
            rb.toggled.connect(lambda *_: self._sync())
        for w in (self.hours, self.minutes):
            w.valueChanged.connect(self._sync)
        self.when.dateTimeChanged.connect(self._sync)
        self._sync()

    def mode(self) -> str:
        return DONE if self.r_done.isChecked() else AT if self.r_at.isChecked() else AFTER

    def due(self) -> float:
        if self.mode() == AFTER:
            return power.due_after(self.hours.value(), self.minutes.value())
        if self.mode() == AT:
            return self.when.dateTime().toSecsSinceEpoch()
        return 0.0

    def _sync(self):
        m = self.mode()
        self.hours.setEnabled(m == AFTER)
        self.minutes.setEnabled(m == AFTER)
        self.when.setEnabled(m == AT)
        ok, note = True, ""
        if m == DONE:
            note = tr("Runs every time the download list empties, until you turn it off.")
        else:
            left = power.seconds_left(self.due())
            if left < 60:
                ok, note = False, tr("Pick a time at least one minute away.")
            else:
                at = datetime.fromtimestamp(self.due())
                note = tr("At {time} ({left} from now).", time=at.strftime("%Y-%m-%d %H:%M"), left=power.fmt_left(left))
        self.note.setText(note)
        self.ok.setEnabled(ok)

    def apply(self):
        action = self.action.currentData()
        if self.mode() == DONE:
            self.s.when_queue_done = action
            self.s.power_timer_action, self.s.power_timer_at = "", 0.0
        else:
            due = self.due()
            if power.seconds_left(due) < 60:
                self._sync()
                return
            self.s.power_timer_action, self.s.power_timer_at = action, float(due)
        self.s.save()
        self.accept()

    def turn_off(self):
        self.s.when_queue_done = "nothing"
        self.s.power_timer_action, self.s.power_timer_at = "", 0.0
        self.s.save()
        self.accept()

