"""The Resources tab: where the machine's capacity is going."""
from __future__ import annotations

from typing import Optional

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..models import AgentRecord
from ..registry import Registry
from . import charts, fmt, theme
from .widgets import BarList, Card, Legend, SectionTitle

MAX_SERIES = 8            # categorical slots available; the rest fold to "Other"


class ResourcesTab(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        # A scroll area so a tall stack of cards is never silently clipped.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        scroll.setWidget(body)
        outer.addWidget(scroll)

        root = QVBoxLayout(body)
        root.setContentsMargins(0, 0, 6, 0)
        root.setSpacing(10)

        # -- system-wide CPU / memory. Both are percentages, so one shared axis
        #    is legitimate here; a legend is mandatory at two series.
        syscard = Card(margin=12, spacing=6)
        head = QHBoxLayout()
        head.addWidget(SectionTitle("System utilisation"))
        head.addStretch(1)
        self.sys_now = QLabel("-")
        self.sys_now.setObjectName("Secondary")
        head.addWidget(self.sys_now)
        syscard.box.addLayout(head)

        self.sys_plot = charts.make_plot(height=176, y_label="percent")
        self.sys_plot.setYRange(0, 100, padding=0.02)
        self.sys_plot.getPlotItem().getAxis("bottom").setStyle(showValues=False)
        self.cpu_curve = charts.line(self.sys_plot, theme.SERIES[0], "CPU", fill=True)
        self.mem_curve = charts.line(self.sys_plot, theme.SERIES[1], "Memory")
        syscard.box.addWidget(self.sys_plot)
        sys_legend = Legend()
        sys_legend.set_items([("CPU %", theme.SERIES[0]), ("Memory %", theme.SERIES[1])])
        syscard.box.addWidget(sys_legend)
        root.addWidget(syscard)
        self._sys_points: list[tuple[float, float, float]] = []   # x, cpu, mem
        self._sys_summary = "-"
        self._sys_hover = charts.HoverReadout(self.sys_plot, self._on_sys_hover)

        # -- per-agent CPU over time
        cpucard = Card(margin=12, spacing=6)
        cpucard.box.addWidget(SectionTitle("CPU by agent"))
        self.cpu_plot = charts.make_plot(height=190, y_label="percent")
        self.cpu_plot.getPlotItem().getAxis("bottom").setStyle(showValues=False)
        self._curves: dict[str, pg.PlotDataItem] = {}
        cpucard.box.addWidget(self.cpu_plot)
        self.cpu_legend = Legend()
        cpucard.box.addWidget(self.cpu_legend)
        root.addWidget(cpucard)

        # -- current memory per agent: one measure, one hue, length carries it
        memcard = Card(margin=12, spacing=8)
        memcard.box.addWidget(SectionTitle("Memory by agent (resident, process tree)"))
        self.mem_bars = BarList(name_width=210, value_width=110, row_height=22)
        memcard.box.addWidget(self.mem_bars)
        self.mem_empty = QLabel("no agent processes running")
        self.mem_empty.setObjectName("Muted")
        self.mem_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        memcard.box.addWidget(self.mem_empty)
        root.addWidget(memcard)

        root.addStretch(1)

    # -- hover -------------------------------------------------------------
    def _on_sys_hover(self, x) -> None:
        if x is None or not self._sys_points:
            self.sys_now.setText(self._sys_summary)
            return
        near = min(self._sys_points, key=lambda p: abs(p[0] - x))
        self.sys_now.setText(
            f"{fmt.duration(abs(near[0]))} ago   ·   CPU {fmt.pct(near[1])}"
            f"   ·   RAM {fmt.pct(near[2], 0)}")

    # -- updates -----------------------------------------------------------
    def update_view(self, agents: list[AgentRecord], registry: Registry,
                    system: dict, window_minutes: float) -> None:
        self._update_system(registry, system, window_minutes)
        # One row per process, not per agent: subagents share their parent's
        # pid, and only the owner carries a real sample.
        rows = sorted(
            (a for a in agents if a.owns_process and a.pid),
            key=lambda a: -a.resources.cpu_percent,
        )
        self._update_cpu(rows, registry, window_minutes)
        self._update_mem(rows)

    def _update_system(self, registry: Registry, system: dict, window_minutes: float) -> None:
        hist = list(registry.system_history)
        if not hist:
            return
        cutoff = hist[-1][0] - window_minutes * 60.0
        hist = [h for h in hist if h[0] >= cutoff]
        xs = [h[0] - hist[-1][0] for h in hist]          # seconds relative to now
        self.cpu_curve.setData(xs, [h[1] for h in hist])
        self.mem_curve.setData(xs, [h[2] for h in hist])
        if len(xs) >= 2:
            # Fit to the span actually collected, and grow with it. A fixed
            # window would squeeze the first few samples into the right-hand
            # edge of an otherwise empty chart.
            self.sys_plot.setXRange(xs[0], 0, padding=0.01)
        elif xs:
            self.sys_plot.setXRange(-1.0, 0, padding=0.01)
        self._sys_points = [(x, h[1], h[2]) for x, h in zip(xs, hist)]
        self._sys_summary = (
            f"CPU {fmt.pct(system.get('cpu_percent'))} of {system.get('cpu_count', '?')} cores"
            f"   ·   RAM {fmt.mb(system.get('mem_used_mb'))} / {fmt.mb(system.get('mem_total_mb'))}"
            f" ({fmt.pct(system.get('mem_percent'), 0)})"
        )
        self.sys_now.setText(self._sys_summary)

    def _update_cpu(self, rows: list[AgentRecord], registry: Registry,
                    window_minutes: float) -> None:
        top = rows[:MAX_SERIES]
        rest = rows[MAX_SERIES:]
        wanted: dict[str, tuple[str, str]] = {}          # key -> (label, color)
        for i, a in enumerate(top):
            wanted[a.key] = (self._series_label(a), theme.series_color(i))

        for key in [k for k in self._curves if k not in wanted and k != "__other__"]:
            self.cpu_plot.removeItem(self._curves.pop(key))

        now = None
        legend: list[tuple[str, str]] = []
        for key, (label, color) in wanted.items():
            curve = self._curves.get(key)
            if curve is None:
                curve = self._curves[key] = charts.line(self.cpu_plot, color)
            curve.setPen(pg.mkPen(color, width=2))
            hist = list(registry.agent_history.get(key) or [])
            if hist:
                now = hist[-1][0]
                cutoff = now - window_minutes * 60.0
                hist = [h for h in hist if h[0] >= cutoff]
                curve.setData([h[0] - now for h in hist], [h[1] for h in hist])
            else:
                curve.setData([], [])
            legend.append((label, color))

        # Everything past slot 8 becomes one muted "Other" line, never a 9th hue.
        other = self._curves.get("__other__")
        if rest:
            if other is None:
                other = self._curves["__other__"] = charts.line(
                    self.cpu_plot, theme.SERIES_OTHER)
            series: dict[float, float] = {}
            for a in rest:
                for ts, cpu, _rss in (registry.agent_history.get(a.key) or []):
                    series[round(ts, 1)] = series.get(round(ts, 1), 0.0) + cpu
            if series:
                ref = now or max(series)
                cutoff = ref - window_minutes * 60.0
                pts = sorted((t, v) for t, v in series.items() if t >= cutoff)
                other.setData([t - ref for t, _ in pts], [v for _, v in pts])
            legend.append((f"Other ({len(rest)})", theme.SERIES_OTHER))
        elif other is not None:
            self.cpu_plot.removeItem(self._curves.pop("__other__"))

        self.cpu_legend.set_items(legend)

    def _update_mem(self, rows: list[AgentRecord]) -> None:
        if not rows:
            self.mem_bars.set_rows([])
            self.mem_bars.setVisible(False)
            self.mem_empty.setVisible(True)
            return
        self.mem_bars.setVisible(True)
        self.mem_empty.setVisible(False)
        top = max(a.resources.rss_mb for a in rows) or 1.0
        self.mem_bars.set_rows([
            (
                self._series_label(a),
                a.resources.rss_mb / top,
                f"{fmt.mb(a.resources.rss_mb)}  ·  {a.resources.proc_count}p",
                theme.SEQ_BLUE[3],
            )
            for a in sorted(rows, key=lambda a: -a.resources.rss_mb)
        ])

    @staticmethod
    def _series_label(a: AgentRecord) -> str:
        proj = a.project or "?"
        return f"{proj} · pid {a.pid}"
