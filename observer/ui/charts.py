"""pyqtgraph plumbing: styled plot widgets and axis helpers.

House rules enforced here (from the bundled data-viz reference):

* 2px lines, recessive hairline grid, muted axes.
* **Never a dual y-axis.** Two measures of different scale get two charts --
  which is why tokens and cost are plotted separately rather than sharing a
  frame.
* Categorical series take fixed slots in order; past slot 8 everything folds
  into a single muted "Other" series.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional, Sequence

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPen

from . import fmt, theme

pg.setConfigOption("background", theme.SURFACE)
pg.setConfigOption("foreground", theme.INK_MUTED)
pg.setConfigOption("antialias", True)


class HourAxis(pg.AxisItem):
    """Bottom axis for hourly buckets: ticks are indices into ``labels``.

    Ticks are set explicitly rather than left to pyqtgraph's auto-ranging --
    bucket positions are integers, and the automatic tick values land on
    fractions, which produced an axis with no labels at all.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.labels: list[str] = []

    def set_keys(self, keys: Sequence[str], max_ticks: int = 12) -> None:
        """Label the axis from UTC hour keys (``YYYY-MM-DDTHH``).

        Formatting happens here rather than in the caller so that a tick which
        opens a new local calendar day can carry the weekday -- otherwise 48
        hours of ``07:00`` labels are indistinguishable from each other.
        """
        n = len(keys)
        self.labels = [hour_label(k) for k in keys]
        if not n:
            self.setTicks([])
            return

        stride = max(1, -(-n // max_ticks))               # ceil division
        idxs = sorted(range(n - 1, -1, -stride))          # anchor on newest bucket
        major: list[tuple[int, str]] = []
        prev_day: str | None = None
        for i in idxs:
            day = local_day(keys[i])
            text = self.labels[i]
            if day and day != prev_day:
                text = f"{weekday(keys[i])} {text}"
            prev_day = day or prev_day
            major.append((i, text))
        minor = [(i, "") for i in range(n) if i not in set(idxs)]
        self.setTicks([major, minor])

    def tickStrings(self, values, scale, spacing):        # noqa: N802 (pyqtgraph)
        out = []
        for v in values:
            i = int(round(v))
            out.append(self.labels[i] if 0 <= i < len(self.labels) else "")
        return out


class CompactAxis(pg.AxisItem):
    """Left axis that renders large numbers as 1.2M / 340k."""

    def tickStrings(self, values, scale, spacing):        # noqa: N802 (pyqtgraph)
        return [fmt.tokens(v) if abs(v) >= 1000 else f"{v:g}" for v in values]


class MoneyAxis(pg.AxisItem):
    def tickStrings(self, values, scale, spacing):        # noqa: N802 (pyqtgraph)
        return [f"${v:,.2f}" if abs(v) < 10 else f"${v:,.0f}" for v in values]


def make_plot(left_axis: Optional[pg.AxisItem] = None,
              bottom_axis: Optional[pg.AxisItem] = None,
              height: Optional[int] = None,
              y_label: str = "") -> pg.PlotWidget:
    """A dark, chrome-light plot widget."""
    axis_items = {}
    if left_axis is not None:
        axis_items["left"] = left_axis
    if bottom_axis is not None:
        axis_items["bottom"] = bottom_axis

    plot = pg.PlotWidget(axisItems=axis_items or None)
    plot.setBackground(theme.SURFACE)
    plot.showGrid(x=False, y=True, alpha=0.16)
    plot.setMenuEnabled(False)
    plot.setMouseEnabled(x=False, y=False)
    plot.hideButtons()

    pi = plot.getPlotItem()
    for side in ("left", "bottom"):
        ax = pi.getAxis(side)
        ax.setPen(QPen(QColor(theme.AXIS), 1))
        ax.setTextPen(QPen(QColor(theme.INK_MUTED)))
        ax.setStyle(tickLength=-4, tickTextOffset=6)
    for side in ("top", "right"):
        pi.showAxis(side, False)
    if y_label:
        pi.getAxis("left").setLabel(y_label, color=theme.INK_MUTED, size="8pt")
    if height:
        plot.setFixedHeight(height)
    plot.setStyleSheet(f"border:1px solid {theme.BORDER_SOLID}; border-radius:8px;")
    return plot


def line(plot: pg.PlotWidget, color: str, name: Optional[str] = None,
         fill: bool = False, width: int = 2):
    """Add a 2px line series, optionally with a low-alpha wash beneath it."""
    pen = pg.mkPen(QColor(color), width=width)
    brush = None
    if fill:
        wash = QColor(color)
        wash.setAlpha(38)
        brush = pg.mkBrush(wash)
    curve = plot.plot([], [], pen=pen, name=name,
                      fillLevel=0.0 if fill else None, brush=brush)
    curve.setZValue(10)
    return curve


def bars(plot: pg.PlotWidget, color: str, width: float = 0.62) -> pg.BarGraphItem:
    item = pg.BarGraphItem(x=[], height=[], width=width,
                           brush=pg.mkBrush(QColor(color)), pen=pg.mkPen(None))
    plot.addItem(item)
    return item


def crosshair(plot: pg.PlotWidget) -> pg.InfiniteLine:
    """A vertical crosshair, the hover affordance for time-series charts."""
    vline = pg.InfiniteLine(angle=90, movable=False,
                            pen=pg.mkPen(QColor(theme.INK_MUTED), width=1,
                                         style=Qt.PenStyle.DashLine))
    vline.setVisible(False)
    vline.setZValue(5)
    plot.addItem(vline, ignoreBounds=True)
    return vline


class HoverReadout:
    """Crosshair + callback giving the x value under the cursor.

    Every plot here gets one: a chart the user can point at should say what it
    is showing at that point, rather than making them estimate against the axis.
    ``on_hover`` receives the view-space x, or None when the cursor leaves.
    """

    def __init__(self, plot: pg.PlotWidget, on_hover):
        self.plot = plot
        self.on_hover = on_hover
        self.vline = crosshair(plot)
        plot.scene().sigMouseMoved.connect(self._moved)

    def _moved(self, scene_pos) -> None:
        if not self.plot.sceneBoundingRect().contains(scene_pos):
            if self.vline.isVisible():
                self.vline.setVisible(False)
                self.on_hover(None)
            return
        point = self.plot.getPlotItem().vb.mapSceneToView(scene_pos)
        self.vline.setPos(point.x())
        self.vline.setVisible(True)
        self.on_hover(point.x())


def _local(hour_key: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(hour_key + ":00:00+00:00").astimezone()
    except ValueError:
        return None


def hour_label(hour_key: str) -> str:
    """``2026-08-28T01`` (UTC) -> local ``01:00``."""
    local = _local(hour_key)
    return local.strftime("%H:00") if local else hour_key[-2:]


def local_day(hour_key: str) -> Optional[str]:
    local = _local(hour_key)
    return local.strftime("%Y-%m-%d") if local else None


def weekday(hour_key: str) -> str:
    local = _local(hour_key)
    return local.strftime("%a") if local else ""
