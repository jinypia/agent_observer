"""The application window: header KPIs plus the four tabs."""
from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import QMetaObject, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSystemTrayIcon,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import paths
from ..engine import Engine
from ..models import AgentState
from ..registry import Snapshot
from ..version import APP_NAME, __version__
from . import fmt, theme
from .agents_tab import AgentsTab
from .mini_window import MiniWindow
from .occlusion import visible_fraction
from .shellguard import guard
from .widgets import Card, SectionTitle, StatTile
from .workers import spawn


def make_icon(color: str = theme.SERIES[0], size: int = 32) -> QIcon:
    """A round badge on a rounded tile, drawn rather than shipped as a binary.

    ``size`` is a real parameter, not decoration: the same artwork is rendered
    at nine sizes to build the installer's .ico, and drawing at a fixed 32px and
    scaling up produced a blurry 256px shortcut icon.
    """
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(theme.SURFACE_RAISED))
    radius = size / 4.0
    p.drawRoundedRect(0, 0, size, size, radius, radius)
    p.setBrush(QColor(color))
    inset = size * 9.0 / 32.0
    p.drawEllipse(int(inset), int(inset),
                  int(size - inset * 2), int(size - inset * 2))
    p.end()
    return QIcon(pix)


class SettingsTab(QWidget):
    changed = Signal()

    def __init__(self, engine: Engine, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.engine = engine
        cfg = engine.config

        # Scrolled, like the chart tabs: the cards outgrew the window height
        # once "Shrink when buried" was added, and a fixed layout silently
        # squashed the spin boxes rather than letting them scroll.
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

        polling = Card(margin=14, spacing=10)
        polling.box.addWidget(SectionTitle("Polling"))

        blurb = QLabel(
            "The observer throttles itself so it does not tax the machine it is "
            "watching. It only polls at the fast rate when an agent is actually "
            "working and the window is on screen."
        )
        blurb.setObjectName("Muted")
        blurb.setWordWrap(True)
        polling.box.addWidget(blurb)

        self.interval = QSpinBox()
        self.interval.setRange(250, 60000)
        self.interval.setSingleStep(250)
        self.interval.setSuffix(" ms")
        self.interval.setValue(int(cfg.poll_interval_ms))
        polling.box.addLayout(self._row(
            "Active", self.interval,
            "Used while an agent is thinking or running a tool."))

        self.idle_interval = QSpinBox()
        self.idle_interval.setRange(500, 300000)
        self.idle_interval.setSingleStep(500)
        self.idle_interval.setSuffix(" ms")
        self.idle_interval.setValue(int(cfg.idle_interval_ms))
        polling.box.addLayout(self._row(
            "Idle", self.idle_interval,
            "Window open, but nothing is working."))

        self.mini_interval = QSpinBox()
        self.mini_interval.setRange(500, 300000)
        self.mini_interval.setSingleStep(500)
        self.mini_interval.setSuffix(" ms")
        self.mini_interval.setValue(int(cfg.mini_interval_ms))
        polling.box.addLayout(self._row(
            "Mini strip", self.mini_interval,
            "Shrunk to the taskbar strip  (Ctrl+M)."))

        self.hidden_interval = QSpinBox()
        self.hidden_interval.setRange(1000, 600000)
        self.hidden_interval.setSingleStep(1000)
        self.hidden_interval.setSuffix(" ms")
        self.hidden_interval.setValue(int(cfg.hidden_interval_ms))
        polling.box.addLayout(self._row(
            "Hidden", self.hidden_interval,
            "Minimised or closed to the tray; no repaints happen at all."))

        self.budget = QDoubleSpinBox()
        self.budget.setRange(0.1, 30.0)
        self.budget.setSingleStep(0.5)
        self.budget.setSuffix(" s")
        self.budget.setValue(float(cfg.cold_budget_seconds))
        polling.box.addLayout(self._row(
            "Cold index budget", self.budget,
            "Time per poll spent indexing history not yet seen this run."))

        self.window_min = QDoubleSpinBox()
        self.window_min.setRange(1.0, 240.0)
        self.window_min.setSuffix(" min")
        self.window_min.setValue(float(cfg.chart_window_minutes))
        polling.box.addLayout(self._row(
            "Chart window", self.window_min,
            "Time span shown by the live resource charts."))

        self.active_hours = QDoubleSpinBox()
        self.active_hours.setRange(0.5, 24 * 30.0)
        self.active_hours.setSuffix(" h")
        self.active_hours.setValue(float(cfg.active_window_hours))
        polling.box.addLayout(self._row(
            "Recent window", self.active_hours,
            "Sessions older than this are treated as history."))

        self.children_box = QCheckBox("Include child processes in an agent's CPU and memory")
        self.children_box.setChecked(bool(cfg.roll_up_children))
        polling.box.addWidget(self.children_box)

        self.start_mini_box = QCheckBox("Start in mini mode (taskbar strip) instead of the full window")
        self.start_mini_box.setChecked(bool(cfg.start_in_mini))
        polling.box.addWidget(self.start_mini_box)
        root.addWidget(polling)

        shrink = Card(margin=14, spacing=10)
        shrink.box.addWidget(SectionTitle("Shrink when buried"))
        blurb2 = QLabel(
            "This is a glance-at-it app, so when the window ends up behind "
            "everything else it moves itself to the taskbar strip rather than "
            "sitting there unseen. A focused window is never considered buried, "
            "however much overlaps it."
        )
        blurb2.setObjectName("Muted")
        blurb2.setWordWrap(True)
        shrink.box.addWidget(blurb2)

        self.auto_mini_box = QCheckBox(
            "Shrink to the taskbar strip when the window is hidden behind others")
        self.auto_mini_box.setChecked(bool(cfg.auto_mini_when_obscured))
        shrink.box.addWidget(self.auto_mini_box)

        self.auto_mini_pct = QSpinBox()
        self.auto_mini_pct.setRange(1, 90)
        self.auto_mini_pct.setSuffix(" %")
        self.auto_mini_pct.setValue(int(round(cfg.auto_mini_visible_fraction * 100)))
        shrink.box.addLayout(self._row(
            "Visible below", self.auto_mini_pct,
            "How little of the window must be showing before it counts as buried."))

        self.auto_mini_grace = QDoubleSpinBox()
        self.auto_mini_grace.setRange(0.5, 120.0)
        self.auto_mini_grace.setSingleStep(0.5)
        self.auto_mini_grace.setSuffix(" s")
        self.auto_mini_grace.setValue(float(cfg.auto_mini_grace_seconds))
        shrink.box.addLayout(self._row(
            "For at least", self.auto_mini_grace,
            "Stops a quick alt-tab past the window from shrinking it."))
        root.addWidget(shrink)

        sources = Card(margin=14, spacing=10)
        sources.box.addWidget(SectionTitle("Data sources"))
        primary = QLabel(
            "Claude Code and Codex are both primary runtimes and always collected. "
            "Each writes a complete session log locally, so their tokens and cost "
            "are read rather than estimated."
        )
        primary.setObjectName("Secondary")
        primary.setWordWrap(True)
        sources.box.addWidget(primary)
        for label, value in (
            ("Claude Code", str(paths.claude_projects_dir())),
            ("Codex", str(paths.codex_home() / "sessions")),
        ):
            row = QLabel(f"    {label}:  {value}")
            row.setObjectName("Muted")
            row.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            sources.box.addWidget(row)

        note = QLabel(
            "Ollama is opt-in because it polls a local HTTP endpoint instead of "
            "reading a file an agent already wrote. It reports resident models and "
            "their memory, but exposes no token telemetry."
        )
        note.setObjectName("Muted")
        note.setWordWrap(True)
        sources.box.addWidget(note)
        self.ollama_box = QCheckBox(f"Poll Ollama at {cfg.ollama_url} for loaded models")
        self.ollama_box.setChecked(bool(cfg.enable_ollama))
        sources.box.addWidget(self.ollama_box)
        root.addWidget(sources)

        slack = Card(margin=14, spacing=10)
        slack.box.addWidget(SectionTitle("Slack notifications"))
        slack_note = QLabel(
            "The only thing this app sends anywhere. Off by default. It messages "
            "you for the two moments an agent stops making progress without you: "
            "blocked on a permission prompt (or stalled mid-tool), and a turn "
            "finishing. Never message or tool-result content — only the metadata "
            "shown in the Agents tab. "
            "Create an Incoming Webhook in Slack (Apps → Incoming WebHooks) and "
            "paste its URL below. Treat it as a password: anyone holding it can "
            "post to that channel."
        )
        slack_note.setObjectName("Muted")
        slack_note.setWordWrap(True)
        slack.box.addWidget(slack_note)

        self.slack_box = QCheckBox("Send Slack messages")
        self.slack_box.setChecked(bool(cfg.slack_enabled))
        slack.box.addWidget(self.slack_box)

        self.slack_url = QLineEdit(cfg.slack_webhook_url)
        self.slack_url.setPlaceholderText("https://hooks.slack.com/services/…")
        # Masked so the credential is not readable over a shoulder or in a
        # screen share; the reveal button is there when pasting.
        self.slack_url.setEchoMode(QLineEdit.EchoMode.Password)
        url_row = QHBoxLayout()
        url_lbl = QLabel("Webhook URL")
        url_lbl.setFixedWidth(150)
        url_row.addWidget(url_lbl)
        url_row.addWidget(self.slack_url, 1)
        self.slack_reveal = QPushButton("show")
        self.slack_reveal.setCheckable(True)
        self.slack_reveal.setFixedWidth(56)
        self.slack_reveal.toggled.connect(
            lambda on: self.slack_url.setEchoMode(
                QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        url_row.addWidget(self.slack_reveal)
        slack.box.addLayout(url_row)

        self.slack_attention_box = QCheckBox(
            "When an agent needs me (blocked on a prompt, or stalled)")
        self.slack_attention_box.setChecked(bool(cfg.slack_notify_attention))
        slack.box.addWidget(self.slack_attention_box)
        self.slack_finished_box = QCheckBox(
            "When an agent finishes a turn and is waiting for me")
        self.slack_finished_box.setChecked(bool(cfg.slack_notify_finished))
        slack.box.addWidget(self.slack_finished_box)

        self.slack_detail = QComboBox()
        self.slack_detail.addItem("Full — path, branch, session id, model, cost", "full")
        self.slack_detail.addItem("Brief — project and model only, no paths", "brief")
        self.slack_detail.addItem("Numbers only — counts and totals", "numbers")
        idx = max(0, self.slack_detail.findData(cfg.slack_detail or "full"))
        self.slack_detail.setCurrentIndex(idx)
        slack.box.addLayout(self._row(
            "Message detail", self.slack_detail,
            "How much leaves your machine and lands in the channel's history.",
            width=340))

        self.slack_cooldown = QDoubleSpinBox()
        self.slack_cooldown.setRange(0.0, 3600.0)
        self.slack_cooldown.setSingleStep(30.0)
        self.slack_cooldown.setSuffix(" s")
        self.slack_cooldown.setValue(float(cfg.slack_cooldown_seconds))
        slack.box.addLayout(self._row(
            "Quiet period", self.slack_cooldown,
            "Per agent, per event — stops a flapping session messaging repeatedly."))

        test_row = QHBoxLayout()
        self.slack_test = QPushButton("Send a test message")
        self.slack_test.clicked.connect(self._send_slack_test)
        self.slack_status = QLabel("")
        self.slack_status.setObjectName("Muted")
        self.slack_status.setWordWrap(True)
        test_row.addWidget(self.slack_test)
        test_row.addWidget(self.slack_status, 1)
        slack.box.addLayout(test_row)
        root.addWidget(slack)

        info = Card(margin=14, spacing=6)
        info.box.addWidget(SectionTitle("Data locations"))
        for label, value in (
            ("Index cache", str(paths.index_db_path())),
            ("Settings", str(paths.cache_dir() / "config.json")),
        ):
            lbl = QLabel(f"{label}:  {value}")
            lbl.setObjectName("Muted")
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            info.box.addWidget(lbl)
        self.stats_lbl = QLabel("")
        self.stats_lbl.setObjectName("Secondary")
        info.box.addWidget(self.stats_lbl)
        root.addWidget(info)

        for w in (self.interval, self.idle_interval, self.mini_interval,
                  self.hidden_interval, self.budget, self.window_min,
                  self.active_hours, self.auto_mini_pct, self.auto_mini_grace):
            w.valueChanged.connect(self._emit)
        for b in (self.children_box, self.start_mini_box, self.auto_mini_box,
                  self.ollama_box, self.slack_box, self.slack_attention_box,
                  self.slack_finished_box):
            b.toggled.connect(self._emit)
        self.slack_url.editingFinished.connect(self._emit)
        self.slack_detail.currentIndexChanged.connect(self._emit)
        self.slack_cooldown.valueChanged.connect(self._emit)

        root.addStretch(1)

    @staticmethod
    def _row(label: str, widget: QWidget, hint: str = "",
             width: int = 120) -> QHBoxLayout:
        row = QHBoxLayout()
        lbl = QLabel(label)
        lbl.setFixedWidth(150)
        row.addWidget(lbl)
        # 120 suits the spin boxes, which hold a number and a unit. A combo
        # holding a sentence needs its own width or it silently truncates the
        # option the user is looking at.
        widget.setFixedWidth(width)
        row.addWidget(widget)
        if hint:
            h = QLabel(hint)
            h.setObjectName("Muted")
            row.addWidget(h, 1)
        row.addStretch(1)
        return row

    def _emit(self, *_a) -> None:
        cfg = self.engine.config
        cfg.poll_interval_ms = int(self.interval.value())
        cfg.idle_interval_ms = int(self.idle_interval.value())
        cfg.mini_interval_ms = int(self.mini_interval.value())
        cfg.hidden_interval_ms = int(self.hidden_interval.value())
        cfg.cold_budget_seconds = float(self.budget.value())
        cfg.chart_window_minutes = float(self.window_min.value())
        cfg.active_window_hours = float(self.active_hours.value())
        cfg.roll_up_children = self.children_box.isChecked()
        cfg.start_in_mini = self.start_mini_box.isChecked()
        cfg.auto_mini_when_obscured = self.auto_mini_box.isChecked()
        cfg.auto_mini_visible_fraction = self.auto_mini_pct.value() / 100.0
        cfg.auto_mini_grace_seconds = float(self.auto_mini_grace.value())
        cfg.enable_ollama = self.ollama_box.isChecked()
        cfg.slack_enabled = self.slack_box.isChecked()
        cfg.slack_webhook_url = self.slack_url.text().strip()
        cfg.slack_notify_attention = self.slack_attention_box.isChecked()
        cfg.slack_notify_finished = self.slack_finished_box.isChecked()
        cfg.slack_detail = self.slack_detail.currentData() or "full"
        cfg.slack_cooldown_seconds = float(self.slack_cooldown.value())
        self.engine.registry.active_window = cfg.active_window_hours * 3600.0
        self.engine.procs.roll_up_children = cfg.roll_up_children
        cfg.save()
        self.changed.emit()

    def _send_slack_test(self) -> None:
        """Post a test message synchronously and report what Slack said.

        Synchronous here, unlike every other send: the user pressed a button and
        is waiting for an answer, and "queued" would tell them nothing about
        whether the webhook actually works.
        """
        from ..notify import build_test_payload
        from ..version import __version__

        self._emit()                      # save whatever was just typed
        self.slack_test.setEnabled(False)
        self.slack_status.setText("sending…")
        QApplication.processEvents()
        sender = self.engine.slack
        sender.url = self.engine.config.slack_webhook_url
        ok, error = sender.send_now(build_test_payload(__version__))
        if not ok:
            text, colour = f"failed: {error}", theme.STATUS_WARNING
        elif sender.tls_note:
            # It worked, but not on the terms we asked for. Saying only "sent"
            # would hide that someone in the middle can read these messages.
            text, colour = f"⚠ {sender.tls_note}", theme.STATUS_WARNING
        else:
            text, colour = "sent — check your channel", theme.STATUS_GOOD
        self.slack_status.setText(text)
        self.slack_status.setStyleSheet(f"color: {colour};")
        self.slack_test.setEnabled(True)

    def set_stats(self, text: str) -> None:
        self.stats_lbl.setText(text)


class MainWindow(QWidget):
    interval_changed = Signal(int)

    def __init__(self, engine: Engine):
        super().__init__()
        self.engine = engine
        self.setWindowTitle(f"{APP_NAME}  {__version__}")
        self.setWindowIcon(make_icon())
        self.resize(1440, 900)
        self.setMinimumSize(1040, 640)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        root.addLayout(self._build_header())

        self.tabs = QTabWidget()
        self.agents_tab = AgentsTab()
        self.settings_tab = SettingsTab(engine)

        # The two chart tabs are built on first visit. Importing pyqtgraph and
        # numpy and instantiating their plot widgets was measured at ~90 MB of
        # RSS, and the Agents tab -- where the app is normally used -- needs
        # none of it.
        self._resources = None
        self._tokens = None
        self._res_holder, self._res_layout = self._holder()
        self._tok_holder, self._tok_layout = self._holder()

        self.tabs.addTab(self.agents_tab, "Agents")
        self.tabs.addTab(self._res_holder, "Resources")
        self.tabs.addTab(self._tok_holder, "Tokens && Cost")
        self.tabs.addTab(self.settings_tab, "Settings")
        self.tabs.currentChanged.connect(self._on_tab_changed)

        mini_btn = QPushButton("▭  Mini mode")
        mini_btn.setObjectName("miniToggle")
        mini_btn.setToolTip("Shrink to a strip in the taskbar  (Ctrl+M)")
        mini_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        mini_btn.clicked.connect(self.enter_mini_mode)
        self.tabs.setCornerWidget(mini_btn, Qt.Corner.TopRightCorner)
        root.addWidget(self.tabs, 1)

        self.status = QLabel("starting…")
        self.status.setObjectName("Muted")
        root.addWidget(self.status)

        # Restore the "show ended sessions" choice, and persist it when toggled.
        self.agents_tab.ended_box.setChecked(bool(engine.config.show_ended))
        self.agents_tab.ended_box.toggled.connect(self._on_show_ended_toggled)

        self.agents_tab.selection_changed.connect(self._refresh_detail)
        self.settings_tab.changed.connect(self._apply_settings)

        self._last: Optional[Snapshot] = None
        self._tray: Optional[QSystemTrayIcon] = None
        self._tray_tip = ""
        self._mini: Optional[MiniWindow] = None
        self._obscured_since: Optional[float] = None
        # Do not judge visibility while the app is still starting: the window may
        # not be mapped or raised yet, and shrinking on launch would look broken.
        self._auto_mini_suppressed_until = time.monotonic() + 8.0
        self._force_quit = False
        self._shut_down = False

        self._interval_ms = 0
        self.thread, self.worker = spawn(engine)
        self.worker.snapshot.connect(self.on_snapshot)
        self.worker.failed.connect(self.on_failure)
        self.interval_changed.connect(self.worker.set_interval)

        self._build_tray()
        self._build_shortcuts()

        # Keeps the relative "Last seen" column honest between polls. 5s rather
        # than 1s: the column shows "3m ago", which does not need per-second
        # precision, and this repaints the table viewport every time it fires.
        self._tick = QTimer(self)
        self._tick.setInterval(5000)
        self._tick.timeout.connect(self._retint)
        self._tick.start()

        # Watches for the window being buried behind other windows. Coarse timer
        # and a cheap early-out, so it costs nothing while the window is focused.
        self._obscured_timer = QTimer(self)
        self._obscured_timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._obscured_timer.setInterval(
            max(250, int(engine.config.auto_mini_check_ms)))
        self._obscured_timer.timeout.connect(self._check_obscured)
        self._obscured_timer.start()

    # -- lazily built chart tabs -------------------------------------------
    @staticmethod
    def _holder() -> tuple[QWidget, QVBoxLayout]:
        holder = QWidget()
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 0, 0)
        return holder, box

    @property
    def resources_tab(self):
        if self._resources is None:
            from .resources_tab import ResourcesTab      # imports pyqtgraph
            self._resources = ResourcesTab()
            self._res_layout.addWidget(self._resources)
        return self._resources

    @property
    def tokens_tab(self):
        if self._tokens is None:
            from .tokens_tab import TokensTab            # imports pyqtgraph
            self._tokens = TokensTab()
            self._tok_layout.addWidget(self._tokens)
        return self._tokens

    def _on_tab_changed(self, _index: int) -> None:
        # Populate a freshly built tab straight away rather than leaving it
        # blank until the next poll lands.
        if self._last is not None:
            self._update_current_tab(self._last)

    def _update_current_tab(self, snap: Snapshot) -> None:
        idx = self.tabs.currentIndex()
        if idx == 1:
            self.resources_tab.update_view(
                snap.agents, self.engine.registry, snap.system,
                self.engine.config.chart_window_minutes)
        elif idx == 2:
            self.tokens_tab.update_view(
                snap.agents,
                self.engine.merged_hourly(),
                self.engine.model_breakdown(),
                self.engine.project_breakdown(snap.agents),
                providers=self.engine.provider_breakdown(),
                credits=self.engine.total_credits(),
            )

    # -- header ------------------------------------------------------------
    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        self.tile_live = StatTile("Live agents", "-", "", theme.SERIES[0])
        self.tile_attention = StatTile("Needs attention", "-", "")
        self.tile_cpu = StatTile("Agent CPU", "-", "")
        self.tile_ram = StatTile("Agent memory", "-", "")
        self.tile_rate = StatTile("Token rate", "-", "")
        self.tile_today = StatTile("Tokens today", "-", "")
        self.tile_cost = StatTile("Cost today", "-", "", theme.SERIES[1])
        for t in (self.tile_live, self.tile_attention, self.tile_cpu, self.tile_ram,
                  self.tile_rate, self.tile_today, self.tile_cost):
            row.addWidget(t)
        return row

    def _build_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(make_icon(), self)
        menu = QMenu()
        show = QAction("Show window", self)
        show.triggered.connect(self._restore)
        mini = QAction("Mini mode", self)
        mini.triggered.connect(self.enter_mini_mode)
        quit_act = QAction("Quit", self)
        quit_act.triggered.connect(self._quit)
        menu.addAction(show)
        menu.addAction(mini)
        menu.addSeparator()
        menu.addAction(quit_act)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self._restore()
            if reason == QSystemTrayIcon.ActivationReason.Trigger else None
        )
        tray.setToolTip("Agent Observer")
        tray.show()
        self._tray = tray

    def _build_shortcuts(self) -> None:
        refresh = QAction(self)
        refresh.setShortcut(QKeySequence("F5"))
        refresh.triggered.connect(self.worker.poll_now)
        self.addAction(refresh)

        mini = QAction(self)
        mini.setShortcut(QKeySequence("Ctrl+M"))
        mini.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        mini.triggered.connect(self.toggle_mini_mode)
        self.addAction(mini)

        focus = QAction(self)
        focus.setShortcut(QKeySequence("Ctrl+F"))
        focus.triggered.connect(self.agents_tab.search.setFocus)
        self.addAction(focus)

        quit_act = QAction(self)
        quit_act.setShortcut(QKeySequence("Ctrl+Q"))
        # Application scope: this action lives on the main window, which is
        # hidden in mini mode and in the tray. Without it, Ctrl+Q silently did
        # nothing exactly when the user most wanted it.
        quit_act.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        quit_act.triggered.connect(self._quit)
        self.addAction(quit_act)

    # -- data --------------------------------------------------------------
    # -- adaptive cadence --------------------------------------------------
    def _dashboard_on_screen(self) -> bool:
        # A minimised window is still "visible" to Qt but unreadable to a human.
        return self.isVisible() and not self.isMinimized()

    def _mini_on_screen(self) -> bool:
        return self._mini is not None and self._mini.isVisible()

    def view_mode(self) -> str:
        """``dashboard`` | ``mini`` | ``hidden`` -- derived from what is
        actually on screen rather than tracked as separate state."""
        if self._dashboard_on_screen():
            return "dashboard"
        if self._mini_on_screen():
            return "mini"
        return "hidden"

    def _desired_interval(self, snap: Optional[Snapshot]) -> int:
        """Poll fast only when something is working and someone is looking."""
        cfg = self.engine.config
        mode = self.view_mode()
        if mode == "hidden":
            return int(cfg.hidden_interval_ms)
        if snap is not None and snap.indexing:
            return int(cfg.poll_interval_ms)      # finish the backlog promptly
        if mode == "mini":
            # A live strip still needs to look live, but it is five labels
            # rather than a table and four charts.
            return int(cfg.mini_interval_ms)
        busy = snap is not None and any(
            a.state in (AgentState.THINKING, AgentState.TOOL) for a in snap.agents
        )
        return int(cfg.poll_interval_ms if busy else cfg.idle_interval_ms)

    def _apply_cadence(self, snap: Optional[Snapshot]) -> None:
        want = self._desired_interval(snap)
        if want != self._interval_ms:
            self._interval_ms = want
            self.interval_changed.emit(want)

    def _update_tray_tooltip(self, snap: Snapshot) -> None:
        """Refresh the tray tooltip, but only when the text actually changed.

        Setting it calls ``Shell_NotifyIcon``, a synchronous round-trip into
        explorer.exe, so it goes through the shell guard and is skipped entirely
        while the shell is known to be slow.
        """
        if self._tray is None or guard.degraded:
            return
        text = (f"Agent Observer — {snap.totals.live_agents} live, "
                f"{fmt.money(snap.totals.cost_today)} today")
        if text == self._tray_tip:
            return
        self._tray_tip = text
        guard.call("Shell_NotifyIcon setToolTip", self._tray.setToolTip, text)

    def on_snapshot(self, snap: Snapshot) -> None:
        self._last = snap
        self._apply_cadence(snap)
        if guard.due_for_retry():
            guard.restore()

        mode = self.view_mode()
        if mode == "mini":
            self._mini.update_snapshot(snap, self.engine.registry.hourly_token_rate())
            self._update_tray_tooltip(snap)
            return
        if mode == "hidden":
            # Nothing is on screen: keep the tray tooltip current and skip every
            # repaint, model reset and chart rebuild.
            self._update_tray_tooltip(snap)
            return

        t = snap.totals
        reg = self.engine.registry

        blocked = t.by_state.get(AgentState.BLOCKED.value, 0)
        stalled = sum(
            1 for a in snap.agents
            if a.state is AgentState.IDLE and "stalled" in (a.state_detail or "")
        )
        attention = blocked + stalled

        self.tile_live.set(
            str(t.live_agents),
            f"{t.total_agents} known · {t.by_state.get('tool', 0)} in tools",
        )
        self.tile_attention.set(
            str(attention),
            f"{blocked} blocked · {stalled} stalled",
            theme.STATUS_WARNING if attention else None,
        )
        sys_cpu = snap.system.get("cpu_percent") or 0.0
        self.tile_cpu.set(
            fmt.pct(t.cpu_percent, 0),
            f"machine {fmt.pct(sys_cpu, 0)} of {snap.system.get('cpu_count', '?')} cores",
        )
        self.tile_ram.set(
            fmt.mb(t.rss_mb),
            f"{t.proc_count} processes · machine {fmt.pct(snap.system.get('mem_percent'), 0)}",
        )
        self.tile_rate.set(
            fmt.rate(reg.hourly_token_rate()),
            f"this hour {fmt.tokens(t.tokens_this_hour)} · {fmt.money(t.cost_this_hour)}",
        )
        self.tile_today.set(fmt.tokens(t.tokens_today), f"all time {fmt.tokens(t.tokens_all_time)}")
        self.tile_cost.set(fmt.money(t.cost_today), f"all time {fmt.money(t.cost_all_time)}")

        visible = reg.visible(snap.agents, self.agents_tab.ended_box.isChecked())
        self.agents_tab.set_agents(visible)
        self._refresh_detail(self.agents_tab.current_agent())

        self._update_current_tab(snap)

        bits = [
            f"poll {snap.scan_ms} ms every {self._interval_ms / 1000:.0f}s",
            f"{self.engine.indexed_files} session logs indexed",
        ]
        if snap.indexing:
            bits.append(f"indexing history… {self.engine.pending_files} remaining")
        if snap.errors:
            bits.append("· " + "; ".join(snap.errors[:2]))
        self.status.setText("   ·   ".join(bits))
        self.settings_tab.set_stats(
            f"{self.engine.indexed_files} transcripts indexed · "
            f"{self.engine.store.indexed_count()} cached · last poll {snap.scan_ms} ms"
        )

        self._update_tray_tooltip(snap)

    def on_failure(self, message: str) -> None:
        self.status.setText(f"poll failed: {message}")

    def _on_show_ended_toggled(self, checked: bool) -> None:
        self.engine.config.show_ended = bool(checked)
        self.engine.config.save()
        if self._last is not None and self._dashboard_on_screen():
            self.agents_tab.set_agents(
                self.engine.registry.visible(self._last.agents, checked))

    def _refresh_detail(self, rec) -> None:
        if rec is None:
            self.agents_tab.detail.clear()
            return
        self.agents_tab.detail.show_agent(
            rec,
            self.engine.detail_for(rec),
            self.engine.registry.agent_history.get(rec.key),
        )

    def _retint(self) -> None:
        # Cheap: repaint the visible rows so relative times keep counting up.
        self.agents_tab.table.viewport().update()

    def _apply_settings(self) -> None:
        self._interval_ms = 0                 # force the cadence to be re-applied
        self._apply_cadence(self._last)
        self._obscured_timer.setInterval(
            max(250, int(self.engine.config.auto_mini_check_ms)))
        self._obscured_since = None
        if self._last:
            self.agents_tab.set_agents(
                self.engine.registry.visible(
                    self._last.agents, self.agents_tab.ended_box.isChecked())
            )

    # -- auto-shrink when buried -------------------------------------------
    def _check_obscured(self) -> None:
        """Shrink to the strip once the window is effectively out of sight.

        Three gates before the expensive part, in order of cost: the feature has
        to be on, the full window has to be the current surface, and it must not
        have focus. A focused window is never "obscured" no matter what overlaps
        it, and measuring one would be wasted work every tick.
        """
        cfg = self.engine.config
        if not cfg.auto_mini_when_obscured or self.view_mode() != "dashboard":
            self._obscured_since = None
            return
        if self.isActiveWindow():
            self._obscured_since = None
            return
        now = time.monotonic()
        if now < self._auto_mini_suppressed_until:
            return

        fraction = visible_fraction(int(self.winId()))
        if fraction is None:
            # Unavailable, or the window is minimised -- either way there is
            # nothing to decide here.
            self._obscured_since = None
            return

        if fraction >= float(cfg.auto_mini_visible_fraction):
            self._obscured_since = None
            return

        # Buried. Require it to stay that way, so alt-tabbing past the window or
        # a dialog briefly covering it does not shrink it out from under you.
        if self._obscured_since is None:
            self._obscured_since = now
            return
        if now - self._obscured_since >= float(cfg.auto_mini_grace_seconds):
            self._obscured_since = None
            self.enter_mini_mode(automatic=True)

    # -- mini mode ---------------------------------------------------------
    def _ensure_mini(self) -> MiniWindow:
        if self._mini is None:
            cfg = self.engine.config
            self._mini = MiniWindow()
            self._mini.restore_requested.connect(self.exit_mini_mode)
            self._mini.hide_requested.connect(self.hide_to_tray)
            self._mini.quit_requested.connect(self._quit)
            self._mini.docked_changed.connect(self._on_mini_docked_changed)
            # Docked into the taskbar by default; a remembered free position is
            # only used if the user dragged it out of the dock before.
            if cfg.mini_docked:
                self._mini.set_docked(True, announce=False)
            else:
                self._mini.set_docked(False, announce=False)
                if cfg.mini_pos and len(cfg.mini_pos) == 2:
                    self._mini.move(int(cfg.mini_pos[0]), int(cfg.mini_pos[1]))
                    self._mini.clamp_to_screen()
                else:
                    self._mini.park_bottom_right()
        return self._mini

    def _on_mini_docked_changed(self, docked: bool) -> None:
        cfg = self.engine.config
        cfg.mini_docked = bool(docked)
        if not docked and self._mini is not None:
            pos = self._mini.position()
            cfg.mini_pos = [pos.x(), pos.y()]
        cfg.save()

    def _remember_mini_pos(self) -> None:
        if self._mini is not None and not self._mini.is_docked():
            pos = self._mini.position()
            self.engine.config.mini_pos = [pos.x(), pos.y()]
            self.engine.config.save()

    def enter_mini_mode(self, automatic: bool = False) -> None:
        """Shrink to the compact strip; the full window hides entirely."""
        mini = self._ensure_mini()
        if automatic:
            mini.note_auto_shrink()
        # Show the strip *before* hiding the window: hiding first makes the app
        # flip through the "hidden" mode for a few milliseconds, which drops the
        # cadence to 20 s and then immediately raises it again on every toggle.
        mini.show()
        mini.raise_()
        if self._last is not None:
            mini.update_snapshot(self._last, self.engine.registry.hourly_token_rate())
        self.hide()
        self._apply_cadence(self._last)

    def exit_mini_mode(self) -> None:
        if self._mini is not None and self._mini.isVisible():
            self._remember_mini_pos()
            self._mini.hide()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        # Do not measure visibility for a moment: the window has just been
        # restored and may not be raised yet, and re-shrinking it immediately
        # would look like the restore had failed.
        self._obscured_since = None
        self._auto_mini_suppressed_until = time.monotonic() + 5.0

    def toggle_mini_mode(self) -> None:
        if self._mini_on_screen():
            self.exit_mini_mode()
        else:
            self.enter_mini_mode()

    def hide_to_tray(self) -> None:
        """Hide everything; only the tray icon remains."""
        if self._mini is not None:
            self._remember_mini_pos()
            self._mini.hide()
        self.hide()
        self._apply_cadence(self._last)

    # -- lifecycle ---------------------------------------------------------
    def showEvent(self, event) -> None:                          # noqa: N802
        super().showEvent(event)
        self._apply_cadence(self._last)
        self._tick.start()
        if self._last is not None:
            self.on_snapshot(self._last)      # repaint immediately on return

    def hideEvent(self, event) -> None:                          # noqa: N802
        super().hideEvent(event)
        self._tick.stop()                     # no 1 Hz repaint while invisible
        self._apply_cadence(self._last)

    def surface(self) -> None:
        """Bring the app forward. Called when a second launch pokes us.

        Respects mini mode: if the strip is the current surface, raise that
        rather than yanking the full window open.
        """
        if self._mini_on_screen():
            self._mini.raise_()
            self._mini.activateWindow()
            return
        self._restore()

    def _restore(self) -> None:
        if self._mini is not None and self._mini.isVisible():
            self._remember_mini_pos()
            self._mini.hide()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit(self) -> None:
        """Quit for real."""
        self._force_quit = True
        self.close()

    def _shutdown(self) -> None:
        """Release everything, then end the event loop.

        The explicit ``QApplication.quit()`` is load-bearing. ``main.py`` sets
        ``setQuitOnLastWindowClosed(False)`` so that closing the window hides to
        the tray instead of ending the session -- which also means *nothing*
        stops the event loop unless we stop it ourselves. Without this the
        process kept running forever after Quit: no window, no strip, still
        polling, and only killable from Task Manager.

        Guarded against re-entry: closeEvent can arrive more than once (Quit,
        then Qt tearing the window down).
        """
        if self._shut_down:
            return
        self._shut_down = True

        self._tick.stop()
        self._obscured_timer.stop()
        if self._mini is not None:
            self._remember_mini_pos()
            self._mini.close()
        if self._tray is not None:
            # Hide the icon before quitting, or a dead icon lingers in the
            # notification area until something makes explorer repaint it.
            self._tray.hide()

        # stop() touches a QTimer owned by the worker thread, so it must run
        # *there* -- calling it from here is a cross-thread timer operation Qt
        # refuses. Blocking rather than queued: a plain queued emit could still
        # be sitting in the queue when quit() tears the loop down, leaving the
        # timer live and producing "Timers cannot be stopped from another
        # thread" when the worker is finally destroyed.
        if self.thread.isRunning():
            QMetaObject.invokeMethod(
                self.worker, "stop", Qt.ConnectionType.BlockingQueuedConnection)
        self.thread.quit()
        if not self.thread.wait(5000):
            self.thread.terminate()          # a wedged poll must not block exit
            self.thread.wait(1000)

        self.engine.config.save()
        self.engine.close()
        QApplication.quit()

    def closeEvent(self, event: QCloseEvent) -> None:            # noqa: N802
        # Closing hides to the tray; quitting is explicit. With no tray icon
        # available there is nowhere to hide *to*, so closing must quit --
        # otherwise the window would vanish with no way to reach the app again.
        if self._tray is not None and not self._force_quit:
            event.ignore()
            self.hide()
            return
        self._shutdown()
        event.accept()
