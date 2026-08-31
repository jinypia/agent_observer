"""The Agents tab: a live table of every observed agent plus a detail panel."""
from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..models import AgentRecord, AgentState
from ..pricing import rates_for
from . import fmt, theme
from .widgets import BarList, Card, Legend, SectionTitle, Sparkline, StateBadge

SORT_ROLE = int(Qt.ItemDataRole.UserRole) + 1
KEY_ROLE = int(Qt.ItemDataRole.UserRole) + 2


class Column:
    def __init__(self, title: str, width: int, align: Qt.AlignmentFlag,
                 display, sort=None, tip: str = ""):
        self.title = title
        self.width = width
        self.align = align
        self.display = display
        self.sort = sort or display
        self.tip = tip


RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

COLUMNS: list[Column] = [
    Column("State", 118, LEFT,
           lambda a: f"{theme.STATE_ICONS.get(a.state, '')}  {theme.STATE_LABELS.get(a.state, a.state.value)}",
           lambda a: (a.sort_key[0], -(a.last_activity or 0.0)),
           "Derived from the tail of the agent's transcript"),
    Column("Activity", 150, LEFT, lambda a: a.state_detail or "-",
           lambda a: a.state_detail or ""),
    Column("Agent", 150, LEFT, lambda a: a.label or "-", lambda a: (a.label or "").lower()),
    Column("Kind", 110, LEFT, lambda a: a.kind, lambda a: a.kind),
    Column("Project", 150, LEFT, lambda a: a.project or "-", lambda a: (a.project or "").lower()),
    Column("Model", 92, LEFT, lambda a: fmt.model_short(a.model), lambda a: a.model or ""),
    Column("Effort", 60, LEFT, lambda a: a.effort or "-", lambda a: a.effort or ""),
    Column("Tokens", 78, RIGHT, lambda a: fmt.tokens(a.tokens.total), lambda a: a.tokens.total,
           "All billed tokens: input + output + cache writes + cache reads"),
    Column("Cost", 82, RIGHT, lambda a: fmt.money(a.cost_usd), lambda a: a.cost_usd,
           "Claude: first-party API rates. Codex: the workspace credit table "
           "at 25 credits per USD. Unpriced models contribute $0.00."),
    Column("Context", 78, RIGHT, lambda a: fmt.tokens(a.last_context_tokens),
           lambda a: a.last_context_tokens,
           "Prompt size on the most recent turn (hover a row for the window)"),
    Column("CPU", 62, RIGHT, lambda a: fmt.pct(a.resources.cpu_percent, 0) if a.pid else "-",
           lambda a: a.resources.cpu_percent, "Process tree, summed across cores"),
    Column("RAM", 78, RIGHT, lambda a: fmt.mb(a.resources.rss_mb) if a.pid else "-",
           lambda a: a.resources.rss_mb, "Resident memory of the process tree"),
    Column("Proc", 48, RIGHT, lambda a: str(a.resources.proc_count) if a.pid else "-",
           lambda a: a.resources.proc_count, "Processes in the tree"),
    Column("Turns", 54, RIGHT, lambda a: str(a.turns), lambda a: a.turns),
    Column("Tools", 54, RIGHT, lambda a: str(a.tool_calls), lambda a: a.tool_calls),
    Column("Last seen", 84, RIGHT, lambda a: fmt.ago(a.idle_seconds), lambda a: -(a.last_activity or 0.0)),
    Column("PID", 62, RIGHT, lambda a: str(a.pid) if a.pid else "-", lambda a: a.pid or 0),
]


class AgentTableModel(QAbstractTableModel):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._agents: list[AgentRecord] = []

    # -- Qt API ------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()) -> int:            # noqa: N802
        return 0 if parent.isValid() else len(self._agents)

    def columnCount(self, parent=QModelIndex()) -> int:         # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation != Qt.Orientation.Horizontal:
            return None
        col = COLUMNS[section]
        if role == Qt.ItemDataRole.DisplayRole:
            return col.title
        if role == Qt.ItemDataRole.ToolTipRole:
            return col.tip or col.title
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(col.align)
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        agent = self._agents[index.row()]
        col = COLUMNS[index.column()]

        if role == Qt.ItemDataRole.DisplayRole:
            return col.display(agent)
        if role == SORT_ROLE:
            return col.sort(agent)
        if role == KEY_ROLE:
            return agent.key
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(col.align)
        if role == Qt.ItemDataRole.ForegroundRole:
            if col.title == "State":
                return QColor(theme.state_color(agent.state))
            if agent.state is AgentState.ENDED:
                return QColor(theme.INK_MUTED)
            if col.title in ("Cost", "Tokens"):
                return QColor(theme.INK)
            return QColor(theme.INK_SECONDARY)
        if role == Qt.ItemDataRole.FontRole and col.title == "State":
            f = QFont()
            f.setBold(True)
            return f
        if role == Qt.ItemDataRole.ToolTipRole:
            bits = [
                f"{agent.label}  ({agent.kind})",
                f"state: {agent.state.value} {agent.state_detail}".strip(),
                f"cwd: {agent.cwd or '-'}",
                f"model: {agent.model or '-'}  effort: {agent.effort or '-'}",
                f"tokens: {agent.tokens.total:,}   cost: {fmt.money(agent.cost_usd)}"
                + (f"   credits: {agent.credits:,.1f}" if agent.credits else ""),
            ]
            if agent.context_window:
                bits.append(
                    f"context: {fmt.tokens(agent.last_context_tokens)} of "
                    f"{fmt.tokens(agent.context_window)}")
            if agent.note:
                bits.append(f"note: {agent.note}")
            return "\n".join(bits)
        return None

    # -- updates -----------------------------------------------------------
    def set_agents(self, agents: list[AgentRecord]) -> None:
        """Replace the rows.

        A full reset is used deliberately: 250-ish rows is cheap, and the view
        restores its selection by key afterwards, which is simpler and less
        bug-prone than diffing row moves on every poll.
        """
        self.beginResetModel()
        self._agents = list(agents)
        self.endResetModel()

    def agent_at(self, row: int) -> Optional[AgentRecord]:
        if 0 <= row < len(self._agents):
            return self._agents[row]
        return None


class AgentFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSortRole(SORT_ROLE)
        self.text = ""
        self.show_ended = False

    def set_text(self, text: str) -> None:
        self.text = (text or "").strip().lower()
        self.invalidateFilter()

    def set_show_ended(self, show: bool) -> None:
        self.show_ended = bool(show)
        self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:   # noqa: N802
        model: AgentTableModel = self.sourceModel()
        agent = model.agent_at(row)
        if agent is None:
            return False
        if not self.show_ended and agent.state is AgentState.ENDED:
            return False
        if self.text:
            haystack = " ".join(
                str(x or "").lower()
                for x in (agent.label, agent.kind, agent.project, agent.model,
                          agent.cwd, agent.state.value, agent.state_detail, agent.session_id)
            )
            if self.text not in haystack:
                return False
        return True


class DetailPanel(QScrollArea):
    """Everything known about one agent."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self._agent_key: Optional[str] = None
        self._signature: Optional[tuple] = None

        body = QWidget()
        self.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(10, 0, 4, 10)
        root.setSpacing(10)

        # -- identity card
        idcard = Card(margin=12, spacing=6)
        self.title = QLabel("Select an agent")
        self.title.setObjectName("SectionTitle")
        self.title.setWordWrap(True)
        self.badge = StateBadge()
        self.meta = QLabel("")
        self.meta.setObjectName("Secondary")
        self.meta.setWordWrap(True)
        self.note = QLabel("")
        self.note.setObjectName("Muted")
        self.note.setWordWrap(True)
        for w in (self.title, self.badge, self.meta, self.note):
            idcard.box.addWidget(w)
        root.addWidget(idcard)

        # -- token breakdown
        tokcard = Card(margin=12, spacing=8)
        tokcard.box.addWidget(SectionTitle("Token breakdown"))
        self.tok_total = QLabel("-")
        self.tok_total.setObjectName("TileValue")
        tokcard.box.addWidget(self.tok_total)
        self.tok_sub = QLabel("")
        self.tok_sub.setObjectName("Muted")
        self.tok_sub.setWordWrap(True)
        tokcard.box.addWidget(self.tok_sub)
        self.tok_bars = BarList(name_width=118, value_width=120)
        tokcard.box.addWidget(self.tok_bars)
        root.addWidget(tokcard)

        # -- resources
        rescard = Card(margin=12, spacing=6)
        rescard.box.addWidget(SectionTitle("Resources"))
        self.res_line = QLabel("-")
        self.res_line.setObjectName("Secondary")
        rescard.box.addWidget(self.res_line)
        cpu_row = QHBoxLayout()
        cpu_lbl = QLabel("CPU")
        cpu_lbl.setObjectName("Muted")
        cpu_lbl.setFixedWidth(34)
        self.cpu_spark = Sparkline(theme.SERIES[0])
        cpu_row.addWidget(cpu_lbl)
        cpu_row.addWidget(self.cpu_spark)
        rescard.box.addLayout(cpu_row)
        ram_row = QHBoxLayout()
        ram_lbl = QLabel("RAM")
        ram_lbl.setObjectName("Muted")
        ram_lbl.setFixedWidth(34)
        self.ram_spark = Sparkline(theme.SERIES[1])
        ram_row.addWidget(ram_lbl)
        ram_row.addWidget(self.ram_spark)
        rescard.box.addLayout(ram_row)
        self.res_legend = Legend()
        self.res_legend.set_items([("CPU %", theme.SERIES[0]), ("RAM", theme.SERIES[1])])
        rescard.box.addWidget(self.res_legend)
        root.addWidget(rescard)

        # -- tools
        toolcard = Card(margin=12, spacing=8)
        toolcard.box.addWidget(SectionTitle("Tool usage"))
        self.tool_bars = BarList(name_width=132, value_width=64)
        toolcard.box.addWidget(self.tool_bars)
        root.addWidget(toolcard)

        # -- timeline
        tlcard = Card(margin=12, spacing=6)
        tlcard.box.addWidget(SectionTitle("Recent activity"))
        self.timeline = QLabel("-")
        self.timeline.setObjectName("Muted")
        self.timeline.setTextFormat(Qt.TextFormat.RichText)
        self.timeline.setWordWrap(True)
        tlcard.box.addWidget(self.timeline)
        root.addWidget(tlcard)

        root.addStretch(1)

    @staticmethod
    def _signature_of(agent: AgentRecord, history) -> tuple:
        """Everything the panel renders, cheaply comparable.

        The panel rebuilds bar lists, sparklines and rich-text timeline markup,
        which is wasted work on a poll where the selected agent did not change.
        """
        return (
            agent.key, agent.state, agent.state_detail, agent.tokens.total,
            agent.cost_usd, agent.credits, agent.turns, agent.tool_calls,
            agent.pid, agent.last_activity, agent.last_context_tokens,
            round(agent.resources.cpu_percent, 1), round(agent.resources.rss_mb, 1),
            len(history) if history is not None else 0,
        )

    def clear(self) -> None:
        self._signature = None
        self._agent_key = None
        self.title.setText("Select an agent")
        self.badge.setText("")
        self.meta.setText("")
        self.note.setText("")
        self.tok_total.setText("-")
        self.tok_sub.setText("")
        self.tok_bars.set_rows([])
        self.tool_bars.set_rows([])
        self.res_line.setText("-")
        self.timeline.setText("-")

    def show_agent(self, agent: AgentRecord, detail: dict, history) -> None:
        signature = self._signature_of(agent, history)
        if signature == self._signature:
            return                      # nothing on this panel would change
        self._signature = signature
        self._agent_key = agent.key
        self.title.setText(agent.label or agent.key)
        self.badge.set_state(agent.state, agent.state_detail)

        rates = rates_for(agent.model)
        rate_txt = f"${rates[0]:g} / ${rates[1]:g} per Mtok" if rates else "rates unknown"
        self.meta.setText(
            f"kind: {agent.kind}\n"
            f"model: {agent.model or '-'}   effort: {agent.effort or '-'}   ({rate_txt})\n"
            f"cwd: {agent.cwd or '-'}\n"
            f"branch: {agent.git_branch or '-'}   permission: {agent.permission_mode or '-'}\n"
            f"session: {agent.session_id or '-'}\n"
            f"cli version: {agent.version or '-'}   pid: {agent.pid or '-'}\n"
            f"started: {fmt.duration(agent.duration_seconds)} ago   "
            f"last seen: {fmt.ago(agent.idle_seconds)}\n"
            f"turns: {agent.turns}   tool calls: {agent.tool_calls}   "
            f"model time: {fmt.duration(agent.total_turn_ms / 1000.0)}"
        )
        self.note.setText(f"note: {agent.note}" if agent.note else "")
        self.note.setVisible(bool(agent.note))

        # -- tokens: one bar per billing bucket, single hue (magnitude only)
        u = agent.tokens
        buckets = [
            ("Input", u.input, theme.SEQ_BLUE[3]),
            ("Output", u.output, theme.SEQ_BLUE[3]),
            ("Cache write 5m", u.cache_write_5m, theme.SEQ_BLUE[3]),
            ("Cache write 1h", u.cache_write_1h, theme.SEQ_BLUE[3]),
            ("Cache read", u.cache_read, theme.SEQ_BLUE[3]),
        ]
        top = max((v for _, v, _ in buckets), default=0) or 1
        self.tok_bars.set_rows([
            (name, val / top, f"{val:,}", color) for name, val, color in buckets
        ])
        headline = f"{u.total:,} tokens · {fmt.money(agent.cost_usd)}"
        if agent.credits:
            headline += f" · {agent.credits:,.1f} credits"
        self.tok_total.setText(headline)
        thinking = f"   ·   thinking {u.thinking:,}" if u.thinking else ""
        served = ""
        if u.web_search_requests or u.web_fetch_requests:
            served = f"   ·   web search {u.web_search_requests}, fetch {u.web_fetch_requests}"
        cache_hit = (u.cache_read / u.context_tokens * 100.0) if u.context_tokens else 0.0
        window = ""
        if agent.context_window:
            used = agent.last_context_tokens / agent.context_window * 100.0
            window = (f"   ·   context {fmt.tokens(agent.last_context_tokens)}"
                      f" of {fmt.tokens(agent.context_window)} ({used:.0f}%)")
        self.tok_sub.setText(
            f"cache hit {cache_hit:.0f}% of prompt tokens{thinking}{served}{window}"
        )

        # -- resources
        if agent.pid:
            r = agent.resources
            self.res_line.setText(
                f"CPU {fmt.pct(r.cpu_percent)}   RAM {fmt.mb(r.rss_mb)}   "
                f"threads {r.threads}   processes {r.proc_count}   "
                f"IO r/w {r.read_mb:,.0f}/{r.write_mb:,.0f} MB"
            )
        else:
            self.res_line.setText("no live process attached")
        if history:
            self.cpu_spark.set_values([h[1] for h in history])
            self.ram_spark.set_values([h[2] for h in history])
        else:
            self.cpu_spark.set_values([])
            self.ram_spark.set_values([])

        # -- tool histogram
        hist = (detail.get("agg") or {}).get("tool_hist") or {}
        ranked = sorted(hist.items(), key=lambda kv: -kv[1])[:10]
        tmax = ranked[0][1] if ranked else 1
        self.tool_bars.set_rows([
            (name, count / tmax, f"{count}", theme.SEQ_BLUE[3]) for name, count in ranked
        ])

        # -- timeline
        events = list(detail.get("events") or [])[-14:]
        if events:
            lines = []
            for ts, kind, label in reversed(events):
                when = fmt.ago(time.time() - ts) if ts else "-"
                color = {
                    "assistant": theme.SERIES[0],
                    "tool_result": theme.SERIES[2],
                    "prompt": theme.INK_SECONDARY,
                }.get(kind, theme.INK_MUTED)
                lines.append(
                    f'<div style="margin-bottom:2px;">'
                    f'<span style="color:{theme.INK_MUTED};">{when:>10}</span> &nbsp;'
                    f'<span style="color:{color};">{kind}</span> &nbsp;'
                    f'<span style="color:{theme.INK_SECONDARY};">{label}</span></div>'
                )
            self.timeline.setText("".join(lines))
        else:
            self.timeline.setText("no recent events recorded this session")


class AgentsTab(QWidget):
    selection_changed = Signal(object)     # AgentRecord | None

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.model = AgentTableModel(self)
        self.proxy = AgentFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self._selected_key: Optional[str] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # -- filter row, above the table (one row, per the interaction spec)
        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by agent, project, model, state or path…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.proxy.set_text)
        self.ended_box = QCheckBox("Show ended sessions")
        self.ended_box.toggled.connect(self.proxy.set_show_ended)
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("Muted")
        controls.addWidget(self.search, 1)
        controls.addWidget(self.ended_box)
        controls.addWidget(self.count_lbl)
        root.addLayout(controls)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for i, col in enumerate(COLUMNS):
            self.table.setColumnWidth(i, col.width)
        self.table.selectionModel().selectionChanged.connect(self._on_selection)
        split.addWidget(self.table)

        self.detail = DetailPanel()
        self.detail.setMinimumWidth(330)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([980, 400])
        root.addWidget(split, 1)

    # -- data --------------------------------------------------------------
    def set_agents(self, agents: list[AgentRecord]) -> None:
        self.model.set_agents(agents)
        self._restore_selection()
        shown = self.proxy.rowCount()
        self.count_lbl.setText(f"{shown} of {len(agents)} agents")

    def _restore_selection(self) -> None:
        if not self._selected_key:
            return
        for row in range(self.proxy.rowCount()):
            idx = self.proxy.index(row, 0)
            if self.proxy.data(idx, KEY_ROLE) == self._selected_key:
                self.table.selectionModel().select(
                    idx,
                    self.table.selectionModel().SelectionFlag.ClearAndSelect
                    | self.table.selectionModel().SelectionFlag.Rows,
                )
                self.table.setCurrentIndex(idx)
                return

    def _on_selection(self, *_args) -> None:
        rec = self.current_agent()
        self._selected_key = rec.key if rec else None
        self.selection_changed.emit(rec)

    def current_agent(self) -> Optional[AgentRecord]:
        idxs = self.table.selectionModel().selectedRows()
        if not idxs:
            return None
        src = self.proxy.mapToSource(idxs[0])
        return self.model.agent_at(src.row())

    @property
    def selected_key(self) -> Optional[str]:
        return self._selected_key
