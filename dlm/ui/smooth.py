"""Smooth mouse-wheel scrolling for every scrollable view in the app.

Qt jumps a fixed number of pixels per wheel notch. This glides there instead (like browsers do),
and keeps adding up when the wheel is turned quickly. Touchpads already send smooth pixel steps,
so they're left alone.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QObject, Qt, QVariantAnimation
from PySide6.QtWidgets import QAbstractItemView, QAbstractScrollArea, QApplication, QComboBox

STEP = 110      # pixels per wheel notch
DURATION = 260  # ms


class SmoothScroller(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._anims: dict[int, tuple[QVariantAnimation, int]] = {}

    def eventFilter(self, obj, ev):
        if ev.type() != QEvent.Wheel:
            return False
        area = obj.parent() if obj is not None else None
        if not isinstance(area, QAbstractScrollArea) or obj is not area.viewport():
            return False
        if ev.modifiers() != Qt.NoModifier or not ev.pixelDelta().isNull():
            return False  # Ctrl+wheel zoom etc., and touchpads (already smooth)
        if isinstance(area, QAbstractItemView) and area.verticalScrollMode() != QAbstractItemView.ScrollPerPixel:
            return False  # lists that move one row at a time (drop-down lists)
        if isinstance(area.parent(), QComboBox) or area.window().inherits("QComboBoxPrivateContainer"):
            return False
        dy = ev.angleDelta().y()
        horizontal = dy == 0
        delta = ev.angleDelta().x() if horizontal else dy
        if not delta:
            return False
        bar = area.horizontalScrollBar() if horizontal else area.verticalScrollBar()
        if bar.maximum() <= bar.minimum():
            return False  # nothing to scroll here: let the parent scroll
        key = id(bar)
        anim, target = self._anims.get(key, (None, bar.value()))
        if anim is None or anim.state() != QVariantAnimation.Running:
            target = bar.value()
        target = max(bar.minimum(), min(bar.maximum(), int(target - delta / 120 * STEP)))
        if anim is None:
            anim = QVariantAnimation(self)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            anim.valueChanged.connect(lambda v, b=bar: b.setValue(int(v)))
            bar.destroyed.connect(lambda *_, k=key: self._anims.pop(k, None))
        anim.stop()
        anim.setDuration(DURATION)
        anim.setStartValue(bar.value())
        anim.setEndValue(target)
        anim.start()
        self._anims[key] = (anim, target)
        return True


def install(app: QApplication) -> SmoothScroller:
    s = SmoothScroller(app)
    app.installEventFilter(s)
    return s
