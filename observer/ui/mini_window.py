"""Mini mode: a compact always-on-top status strip.

A small frameless window showing only what matters at a glance -- how many
agents are live, whether any of them needs you, what they are costing, and what
they are taking from the machine. By default it docks into the taskbar band just
left of the tray icons and clock (see ``taskbar_slot``). Drag it anywhere to
undock; double-click, or the restore button, brings the full window back.

The point of the strip is the attention slot: an agent blocked on a permission
prompt is something you want to notice without opening anything.

Deliberately cheap -- a handful of ``QLabel`` updates per poll, no charts, and
every value slot is fixed to the width of its widest possible value so the strip
never jitters (which would otherwise force a re-dock on every update).
"""
from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QWidget,
)

from ..models import AgentState
from ..registry import Snapshot
from . import fmt, taskbar_slot, theme
from .shellguard import guard

# Re-checking the slot means cross-process calls into explorer, so keep it
# infrequent: the taskbar only changes when icons appear or it is moved.
DOCK_KEEP_MS = 10000
RAISE_MIN_INTERVAL_S = 60.0     # re-assert z-order rarely, never every tick

STRIP_HEIGHT = 32

# The widest value each slot must fit, so the strip never clips and never
# changes width as the numbers move. These are deliberately generous: CPU is
# summed across cores so it can exceed 100%, an agent's process tree can pass
# 100 GB on a large machine, and the token rate across several busy agents can
# reach thousands per second. Measured against the *polished* font below --
# measuring before the stylesheet applies gives the wrong metrics.
WIDEST = {
    "agents": "99",
    "attention": "99",
    "cpu": "9999%",
    "mem": "999.9 GB",
    "rate": "9999.9k/s",
    "cost": "$9999.99",
}

# Slack added to every measured width. horizontalAdvance() can fall a pixel or
# two short of a glyph's actual ink, which clips the final character.
SLOT_PADDING = 6


class MiniWindow(QWidget):
    restore_requested = Signal()
    hide_requested = Signal()
    quit_requested = Signal()
    docked_changed = Signal(bool)

    def __init__(self, parent: Optional[QWidget] = None):
        # Qt.Tool keeps it off the alt-tab list: it is a companion window, not
        # a second application window.
        super().__init__(parent, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Agent Observer — mini")
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_menu)

        self._drag_offset: Optional[QPoint] = None
        self._auto_shrunk_at = 0.0
        self._docked = True
        self._last_raise = 0.0
        self._dock_timer = QTimer(self)
        self._dock_timer.setInterval(DOCK_KEEP_MS)
        self._dock_timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._dock_timer.timeout.connect(self._keep_docked)

        # Undocking, or a monitor being unplugged, can leave a floating strip
        # stranded outside the visible desktop -- where it has no taskbar button
        # and no alt-tab entry, so it cannot be reached or dragged back. The
        # docked strip repairs itself in _keep_docked; a floating one has
        # nothing watching it, so react to layout changes directly.
        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(self._on_screens_changed)
            app.screenRemoved.connect(self._on_screens_changed)
            app.primaryScreenChanged.connect(self._on_screens_changed)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("miniCard")
        outer.addWidget(card)

        row = QHBoxLayout(card)
        row.setContentsMargins(9, 4, 5, 4)
        # Groups are separated more widely than a key is from its own value, so
        # each label/number pair reads as one unit at a glance.
        row.setSpacing(11)

        self._dot = QLabel(theme.STATE_ICONS[AgentState.IDLE])
        self._dot.setObjectName("miniDot")
        row.addWidget(self._dot)

        self._slots: dict[str, QLabel] = {}
        self._keys: dict[str, QLabel] = {}
        for key, label, color in (
            ("agents", "AG", theme.INK_MUTED),
            ("attention", "⚠", theme.INK_MUTED),
            ("cpu", "CPU", theme.SERIES[0]),
            ("mem", "MEM", theme.SERIES[1]),
            ("rate", "TOK", theme.INK_MUTED),
            ("cost", "", theme.INK_MUTED),
        ):
            group = QWidget()
            pair = QHBoxLayout(group)
            pair.setContentsMargins(0, 0, 0, 0)
            pair.setSpacing(4)

            if label:
                name = QLabel(label)
                name.setObjectName("miniKey")
                name.setStyleSheet(f"color: {color};")
                pair.addWidget(name)
                self._keys[key] = name

            value = QLabel("–")
            value.setObjectName("miniValue")
            # Fixed to the widest value it can ever hold: a strip that changes
            # width as the numbers move would jitter and force a re-dock.
            # ensurePolished() first, so the measurement uses the stylesheet's
            # font rather than the default one.
            value.ensurePolished()
            value.setFixedWidth(
                value.fontMetrics().horizontalAdvance(WIDEST[key]) + SLOT_PADDING)
            value.setAlignment(Qt.AlignmentFlag.AlignRight
                               | Qt.AlignmentFlag.AlignVCenter)
            pair.addWidget(value)
            self._slots[key] = value
            row.addWidget(group)

        row.addSpacing(2)
        restore = QPushButton("▣")
        restore.setObjectName("miniButton")
        restore.setToolTip("Back to the full window")
        restore.setFixedSize(19, 19)
        restore.setCursor(Qt.CursorShape.PointingHandCursor)
        restore.clicked.connect(self.restore_requested)
        row.addWidget(restore)

        self.setFixedSize(self.sizeHint().width(), STRIP_HEIGHT)

    def note_auto_shrink(self) -> None:
        """Record that the app shrank itself rather than being asked to.

        Worth saying: a window that vanishes on its own looks like a crash. The
        tooltip explains it for a while, and the restore hint is always visible
        as the button.
        """
        self._auto_shrunk_at = time.monotonic()

    # -- live values -------------------------------------------------------
    def update_snapshot(self, snap: Snapshot, token_rate: float) -> None:
        t = snap.totals
        blocked = t.by_state.get(AgentState.BLOCKED.value, 0)
        stalled = sum(
            1 for a in snap.agents
            if a.state is AgentState.IDLE and "stalled" in (a.state_detail or "")
        )
        attention = blocked + stalled

        # The dot takes the most urgent live state, so colour and icon together
        # say what is going on without reading any numbers.
        worst = AgentState.IDLE
        for state in (AgentState.BLOCKED, AgentState.TOOL, AgentState.THINKING,
                      AgentState.WAITING_INPUT):
            if t.by_state.get(state.value, 0):
                worst = state
                break
        self._dot.setText(theme.STATE_ICONS.get(worst, "○"))
        self._dot.setStyleSheet(
            f"color: {theme.state_color(worst)}; font-size: 12px;")

        self._slots["agents"].setText(str(t.live_agents))
        self._slots["attention"].setText(str(attention))
        # The attention slot keeps its width whatever happens, but only earns
        # the reserved warning colour when something actually needs a human.
        colour = theme.STATUS_WARNING if attention else theme.INK_MUTED
        self._keys["attention"].setStyleSheet(f"color: {colour};")
        self._slots["attention"].setStyleSheet(
            f"color: {colour};" if attention else "")

        self._slots["cpu"].setText(fmt.pct(t.cpu_percent, 0))
        self._slots["mem"].setText(fmt.mb(t.rss_mb))
        self._slots["rate"].setText(
            fmt.rate(token_rate).replace(" tok/s", "/s") if token_rate else "–")
        self._slots["cost"].setText(fmt.money(t.cost_today))

        tip = self._tooltip(snap, attention)
        if self._auto_shrunk_at and time.monotonic() - self._auto_shrunk_at < 60.0:
            tip = "shrank automatically: the window was hidden behind others\n" + tip
        self.setToolTip(tip)

    @staticmethod
    def _tooltip(snap: Snapshot, attention: int) -> str:
        t = snap.totals
        lines = [
            f"{t.live_agents} live of {t.total_agents} known",
        ]
        for state in (AgentState.THINKING, AgentState.TOOL, AgentState.BLOCKED,
                      AgentState.WAITING_INPUT, AgentState.IDLE):
            n = t.by_state.get(state.value, 0)
            if n:
                lines.append(f"   {theme.STATE_LABELS[state]}: {n}")
        busiest = [a for a in snap.agents
                   if a.state in (AgentState.THINKING, AgentState.TOOL)]
        if busiest:
            a = busiest[0]
            lines.append(f"busiest: {a.project or a.label} — "
                         f"{a.state_detail or a.state.value}")
        if attention:
            lines.append(f"{attention} agent(s) need attention")
        lines.append(f"today: {fmt.tokens(t.tokens_today)} tokens · "
                     f"{fmt.money(t.cost_today)}")
        lines.append("double-click to open · right-click for options")
        return "\n".join(lines)

    # -- placement ---------------------------------------------------------
    def is_docked(self) -> bool:
        return self._docked

    def set_docked(self, docked: bool, announce: bool = True) -> None:
        """Docked = pinned into the taskbar band beside the tray cluster.

        ``docked`` is the user's *intent*, recorded even when the taskbar
        cannot be used at this instant -- see ``dock_to_taskbar``.
        """
        self._docked = docked
        if docked:
            self.dock_to_taskbar()
        else:
            self._dock_timer.stop()
        if announce:
            self.docked_changed.emit(self._docked)

    def dock_to_taskbar(self) -> bool:
        """Move into the taskbar slot. False if there is no room *right now*.

        A missing slot is temporary, not permanent: the taskbar is absent while
        auto-hidden, while a fullscreen app covers it, and during an Explorer
        restart. Giving up at the first such moment would leave the strip
        stranded at a stale position for the rest of the session. So the intent
        is kept and the timer keeps retrying; only the user dragging it away or
        unticking the menu item actually undocks it.
        """
        pos = taskbar_slot.dock_position(self.size(), self.screen())
        if pos is None:
            # Never leave it somewhere nobody can see it.
            if not self._is_on_screen():
                self.park_bottom_right()
            if self.isVisible():
                self._dock_timer.start()
            return False
        self.move(pos)
        if self.isVisible():
            self._dock_timer.start()
        return True

    def _is_on_screen(self) -> bool:
        """True if the strip sits fully inside some screen's usable area.

        A strip half a desktop away is as good as gone: it has no taskbar button
        and no alt-tab entry, so an unreachable position would leave the tray
        icon as the only way back into the app.
        """
        frame = self.frameGeometry()
        for screen in QGuiApplication.screens():
            if screen.availableGeometry().contains(frame):
                return True
        return False

    def _keep_docked(self) -> None:
        """Follow the taskbar: its notification area grows and shrinks as icons
        come and go, and the whole bar can move between edges or screens.

        Skipped entirely while the shell is slow -- a frozen position is far
        better than a frozen window.
        """
        if not self._docked or not self.isVisible() or guard.degraded:
            return
        pos = taskbar_slot.dock_position(self.size(), self.screen())
        if pos is None:
            return                       # taskbar hidden right now; sit tight
        if pos != self.pos():
            self.move(pos)
        self._raise_if_due()

    def _on_screens_changed(self, *_args) -> None:
        if not self.isVisible():
            return
        if self._docked and not guard.degraded:
            self.dock_to_taskbar()
        else:
            self.clamp_to_screen()

    def _raise_if_due(self) -> None:
        """Re-assert z-order occasionally. Doing it every tick fights the shell
        for stacking order and costs a shell round-trip each time."""
        now = time.monotonic()
        if now - self._last_raise >= RAISE_MIN_INTERVAL_S:
            self._last_raise = now
            self.raise_()

    def park_bottom_right(self) -> None:
        """Fallback position: floating just above the taskbar, right side."""
        screen = self.screen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(area.right() - self.width() - 12,
                  area.bottom() - self.height() - 12)

    def clamp_to_screen(self) -> None:
        """Keep the window reachable after a display layout change."""
        screen = self.screen()
        if screen is None:
            return
        area = screen.availableGeometry()
        pos = self.pos()
        x = min(max(pos.x(), area.left()), max(area.right() - self.width(), area.left()))
        y = min(max(pos.y(), area.top()), max(area.bottom() - self.height(), area.top()))
        if (x, y) != (pos.x(), pos.y()):
            self.move(x, y)

    def position(self) -> QPoint:
        return self.pos()

    # -- context menu ------------------------------------------------------
    def _show_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        act_open = QAction("Open full window", menu)
        act_open.triggered.connect(self.restore_requested)
        menu.addAction(act_open)

        act_dock = QAction("Dock to taskbar", menu)
        act_dock.setCheckable(True)
        act_dock.setChecked(self._docked)
        act_dock.triggered.connect(lambda checked: self.set_docked(checked))
        menu.addAction(act_dock)

        menu.addSeparator()
        act_hide = QAction("Hide to tray", menu)
        act_hide.triggered.connect(self.hide_requested)
        menu.addAction(act_hide)
        act_quit = QAction("Quit", menu)
        act_quit.triggered.connect(self.quit_requested)
        menu.addAction(act_quit)
        menu.exec(self.mapToGlobal(pos))

    # -- drag to move, double-click to restore ------------------------------
    def mousePressEvent(self, event) -> None:                    # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = (event.globalPosition().toPoint()
                                 - self.frameGeometry().topLeft())
            event.accept()

    def mouseMoveEvent(self, event) -> None:                     # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            if self._docked:            # dragging it away undocks it
                self._docked = False
                self._dock_timer.stop()
                self.docked_changed.emit(False)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:                  # noqa: N802
        self._drag_offset = None
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:              # noqa: N802
        self.restore_requested.emit()
        event.accept()

    def showEvent(self, event) -> None:                          # noqa: N802
        super().showEvent(event)
        if self._docked:
            self.dock_to_taskbar()
            self._dock_timer.start()

    def hideEvent(self, event) -> None:                          # noqa: N802
        super().hideEvent(event)
        self._dock_timer.stop()
