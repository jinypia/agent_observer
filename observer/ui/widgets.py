"""Small presentational widgets: cards, stat tiles, bar lists, sparklines."""
from __future__ import annotations

from typing import Optional, Sequence

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import theme


class Card(QFrame):
    """A surface panel with a hairline ring."""

    def __init__(self, parent: Optional[QWidget] = None, margin: int = 12, spacing: int = 8):
        super().__init__(parent)
        self.setObjectName("Card")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(margin, margin, margin, margin)
        self.box.setSpacing(spacing)


class SectionTitle(QLabel):
    def __init__(self, text: str, parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self.setObjectName("SectionTitle")


class StatTile(Card):
    """A headline number. No plot, so no hover layer is required."""

    def __init__(self, label: str, value: str = "-", sub: str = "",
                 accent: Optional[str] = None, parent: Optional[QWidget] = None):
        super().__init__(parent, margin=10, spacing=2)
        self._accent = accent
        self.lbl = QLabel(label)
        self.lbl.setObjectName("TileLabel")
        self.val = QLabel(value)
        self.val.setObjectName("TileValue")
        self.sub = QLabel(sub)
        self.sub.setObjectName("TileSub")
        self.sub.setVisible(bool(sub))
        for w in (self.lbl, self.val, self.sub):
            self.box.addWidget(w)
        if accent:
            self.val.setStyleSheet(f"color: {accent};")
        self.setMinimumWidth(118)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set(self, value: str, sub: str = "", accent: Optional[str] = None) -> None:
        self.val.setText(value)
        if sub:
            self.sub.setText(sub)
        self.sub.setVisible(bool(sub))
        if accent is not None and accent != self._accent:
            self._accent = accent
            self.val.setStyleSheet(f"color: {accent};" if accent else "")


class Sparkline(QWidget):
    """A 2px line over a rolling series. One series, so no legend is needed."""

    def __init__(self, color: str = theme.SERIES[0], parent: Optional[QWidget] = None,
                 height: int = 34, fill: bool = True):
        super().__init__(parent)
        self._values: list[float] = []
        self._color = QColor(color)
        self._fill = fill
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_values(self, values: Sequence[float]) -> None:
        self._values = [float(v or 0.0) for v in values]
        self.update()

    def paintEvent(self, event) -> None:                      # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        vals = self._values
        if len(vals) < 2:
            p.setPen(QPen(QColor(theme.AXIS), 1))
            p.drawLine(0, h - 1, w, h - 1)
            return

        top = max(vals) or 1.0
        pad = 3.0
        usable = max(1.0, h - pad * 2)
        step = w / float(len(vals) - 1)

        path = QPainterPath()
        for i, v in enumerate(vals):
            x = i * step
            y = pad + usable * (1.0 - min(1.0, v / top))
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)

        if self._fill:
            area = QPainterPath(path)
            area.lineTo(w, h)
            area.lineTo(0, h)
            area.closeSubpath()
            wash = QColor(self._color)
            wash.setAlpha(38)
            p.fillPath(area, wash)

        p.setPen(QPen(self._color, 2))
        p.drawPath(path)


class BarList(QWidget):
    """Horizontal bars with a name and a value, sorted by the caller.

    Single measure per row, so one hue -- magnitude is carried by length. Data
    ends are 4px-rounded and anchored to the baseline, per the mark spec.
    """

    def __init__(self, parent: Optional[QWidget] = None, row_height: int = 20,
                 name_width: int = 132, value_width: int = 96):
        super().__init__(parent)
        self._rows: list[tuple[str, float, str, str]] = []   # name, frac, value, color
        self._rh = row_height
        self._nw = name_width
        self._vw = value_width
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_rows(self, rows: Sequence[tuple[str, float, str, str]]) -> None:
        self._rows = list(rows)
        self.setFixedHeight(max(self._rh, self._rh * len(self._rows)))
        # Without this the enclosing card keeps its old height and clips rows.
        self.updateGeometry()
        self.update()

    def paintEvent(self, event) -> None:                      # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        f = p.font()
        f.setPointSizeF(8.5)
        p.setFont(f)

        track_x = self._nw + 6
        track_w = max(10, self.width() - track_x - self._vw - 6)
        for i, (name, frac, value, color) in enumerate(self._rows):
            y = i * self._rh
            mid = y + self._rh / 2.0

            p.setPen(QColor(theme.INK_SECONDARY))
            shown = p.fontMetrics().elidedText(
                name, Qt.TextElideMode.ElideRight, int(self._nw) - 4)
            p.drawText(QRectF(0, y, self._nw, self._rh),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), shown)

            bar_h = 9.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.SURFACE_RAISED))
            p.drawRoundedRect(QRectF(track_x, mid - bar_h / 2, track_w, bar_h), 4, 4)

            width = max(0.0, min(1.0, float(frac))) * track_w
            if width > 0.5:
                p.setBrush(QColor(color))
                p.drawRoundedRect(QRectF(track_x, mid - bar_h / 2, max(3.0, width), bar_h), 4, 4)

            p.setPen(QColor(theme.INK))
            p.drawText(QRectF(self.width() - self._vw, y, self._vw, self._rh),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), value)


class Legend(QWidget):
    """Colour swatch + label pairs. Present whenever a chart has >= 2 series."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._box = QHBoxLayout(self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(14)
        self._box.addStretch(1)

    def set_items(self, items: Sequence[tuple[str, str]]) -> None:
        while self._box.count():
            item = self._box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        for label, color in items:
            row = QWidget()
            hb = QHBoxLayout(row)
            hb.setContentsMargins(0, 0, 0, 0)
            hb.setSpacing(5)
            swatch = QLabel()
            swatch.setFixedSize(9, 9)
            swatch.setStyleSheet(f"background:{color}; border-radius:2px;")
            text = QLabel(label)
            text.setObjectName("Muted")
            hb.addWidget(swatch)
            hb.addWidget(text)
            self._box.addWidget(row)
        self._box.addStretch(1)


class StateBadge(QLabel):
    """Icon + text + colour. Never colour alone -- the label always shows."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)

    def set_state(self, state, detail: str = "") -> None:
        color = theme.state_color(state)
        icon = theme.STATE_ICONS.get(state, "")
        label = theme.STATE_LABELS.get(state, state.value)
        text = f"{icon}  {label}"
        if detail:
            text += f"  ·  {detail}"
        self.setText(text)
        self.setStyleSheet(f"color: {color}; font-weight: 600;")
