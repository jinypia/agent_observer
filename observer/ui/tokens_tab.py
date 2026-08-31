"""The Tokens & Cost tab: where the spend went.

Tokens and dollars are different scales, so they get **two charts** rather than
one frame with two y-axes.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..models import AgentRecord, TokenUsage
from ..pricing import rates_for
from . import charts, fmt, theme
from .widgets import BarList, Card, Legend, SectionTitle

HOURS_SHOWN = 48


class TokensTab(QWidget):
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

        # -- provider split: the headline comparison between the two runtimes
        provcard = Card(margin=12, spacing=8)
        phead = QHBoxLayout()
        phead.addWidget(SectionTitle("By provider (all time)"))
        phead.addStretch(1)
        self.prov_head = QLabel("-")
        self.prov_head.setObjectName("Secondary")
        phead.addWidget(self.prov_head)
        provcard.box.addLayout(phead)
        self.prov_bars = BarList(name_width=150, value_width=260, row_height=24)
        provcard.box.addWidget(self.prov_bars)
        self.prov_legend = Legend()
        provcard.box.addWidget(self.prov_legend)
        root.addWidget(provcard)

        # -- tokens per hour
        tokcard = Card(margin=12, spacing=6)
        head = QHBoxLayout()
        head.addWidget(SectionTitle(f"Tokens per hour (last {HOURS_SHOWN}h)"))
        head.addStretch(1)
        self.tok_head = QLabel("-")
        self.tok_head.setObjectName("Secondary")
        head.addWidget(self.tok_head)
        tokcard.box.addLayout(head)
        self.tok_axis = charts.HourAxis(orientation="bottom")
        self.tok_plot = charts.make_plot(
            left_axis=charts.CompactAxis(orientation="left"),
            bottom_axis=self.tok_axis, height=168, y_label="tokens")
        self.tok_bars = charts.bars(self.tok_plot, theme.SERIES[0])
        tokcard.box.addWidget(self.tok_plot)
        root.addWidget(tokcard)
        self._tok_hover = charts.HoverReadout(self.tok_plot, self._on_tok_hover)

        # -- cost per hour (separate chart: different scale, never a 2nd axis)
        costcard = Card(margin=12, spacing=6)
        head2 = QHBoxLayout()
        head2.addWidget(SectionTitle(f"Cost per hour (last {HOURS_SHOWN}h)"))
        head2.addStretch(1)
        self.cost_head = QLabel("-")
        self.cost_head.setObjectName("Secondary")
        head2.addWidget(self.cost_head)
        costcard.box.addLayout(head2)
        self.cost_axis = charts.HourAxis(orientation="bottom")
        self.cost_plot = charts.make_plot(
            left_axis=charts.MoneyAxis(orientation="left"),
            bottom_axis=self.cost_axis, height=168, y_label="USD")
        self.cost_bars = charts.bars(self.cost_plot, theme.SERIES[1])
        costcard.box.addWidget(self.cost_plot)
        root.addWidget(costcard)
        self._cost_hover = charts.HoverReadout(self.cost_plot, self._on_cost_hover)

        # -- breakdowns side by side
        row = QHBoxLayout()
        row.setSpacing(10)

        modelcard = Card(margin=12, spacing=8)
        modelcard.box.addWidget(SectionTitle("By model (all time)"))
        self.model_bars = BarList(name_width=150, value_width=180, row_height=22)
        modelcard.box.addWidget(self.model_bars)
        self.model_note = QLabel("")
        self.model_note.setObjectName("Muted")
        self.model_note.setWordWrap(True)
        modelcard.box.addWidget(self.model_note)
        modelcard.box.addStretch(1)
        row.addWidget(modelcard, 1)

        projcard = Card(margin=12, spacing=8)
        projcard.box.addWidget(SectionTitle("By project (all time)"))
        self.proj_bars = BarList(name_width=170, value_width=180, row_height=22)
        projcard.box.addWidget(self.proj_bars)
        projcard.box.addStretch(1)
        row.addWidget(projcard, 1)
        root.addLayout(row)

        # -- bucket split, all-time
        bucketcard = Card(margin=12, spacing=8)
        bucketcard.box.addWidget(SectionTitle("Token buckets (all time)"))
        self.bucket_bars = BarList(name_width=150, value_width=210, row_height=22)
        bucketcard.box.addWidget(self.bucket_bars)
        self.bucket_note = QLabel("")
        self.bucket_note.setObjectName("Muted")
        self.bucket_note.setWordWrap(True)
        bucketcard.box.addWidget(self.bucket_note)
        root.addWidget(bucketcard)

        self._keys: list[str] = []
        self._tokens: list[float] = []
        self._costs: list[float] = []
        self._tok_summary = "-"
        self._cost_summary = "-"

        root.addStretch(1)

    # -- hover -------------------------------------------------------------
    def _bucket_at(self, x):
        if x is None or not self._keys:
            return None
        i = int(round(x))
        return i if 0 <= i < len(self._keys) else None

    def _on_tok_hover(self, x) -> None:
        i = self._bucket_at(x)
        if i is None:
            self.tok_head.setText(self._tok_summary)
            return
        self.tok_head.setText(
            f"{charts.weekday(self._keys[i])} {charts.hour_label(self._keys[i])}"
            f"   ·   {self._tokens[i]:,.0f} tokens")

    def _on_cost_hover(self, x) -> None:
        i = self._bucket_at(x)
        if i is None:
            self.cost_head.setText(self._cost_summary)
            return
        self.cost_head.setText(
            f"{charts.weekday(self._keys[i])} {charts.hour_label(self._keys[i])}"
            f"   ·   {fmt.money(self._costs[i])}")

    # -- updates -----------------------------------------------------------
    def update_view(self, agents: list[AgentRecord], hourly: dict,
                    models: dict, projects: dict,
                    providers: Optional[dict] = None,
                    credits: float = 0.0) -> None:
        self._update_providers(providers or {}, credits)
        self._update_hourly(hourly)
        self._update_models(models)
        self._update_projects(projects)
        self._update_buckets(agents)

    def _update_providers(self, providers: dict, credits: float) -> None:
        if not providers:
            self.prov_bars.set_rows([])
            self.prov_legend.set_items([])
            self.prov_head.setText("-")
            return
        grand_tokens = sum(v["tokens"] for v in providers.values()) or 1
        grand_cost = sum(v["cost"] for v in providers.values())
        top = max(v["tokens"] for v in providers.values()) or 1

        rows = []
        legend = []
        for provider, v in providers.items():
            color = theme.provider_color(provider)
            label = theme.provider_label(provider)
            share = v["tokens"] / grand_tokens * 100.0
            rows.append((
                label,
                v["tokens"] / top,
                f"{fmt.tokens(v['tokens'])}  ·  {fmt.money(v['cost'])}  ·  {share:4.1f}%",
                color,
            ))
            legend.append((f"{label} ({v['models']} models)", color))
        self.prov_bars.set_rows(rows)
        self.prov_legend.set_items(legend)
        head = f"{fmt.money(grand_cost)} total"
        if credits:
            head += f"   ·   Codex {credits:,.0f} credits"
        self.prov_head.setText(head)

    def _update_hourly(self, hourly: dict) -> None:
        keys = sorted(hourly.keys())[-HOURS_SHOWN:]
        xs = list(range(len(keys)))
        tokens = [float(hourly[k][0]) for k in keys]
        costs = [float(hourly[k][1]) for k in keys]

        self.tok_axis.set_keys(keys)
        self.cost_axis.set_keys(keys)
        self.tok_bars.setOpts(x=xs, height=tokens, width=0.62)
        self.cost_bars.setOpts(x=xs, height=costs, width=0.62)
        for plot, values in ((self.tok_plot, tokens), (self.cost_plot, costs)):
            plot.setXRange(-0.6, max(0.6, len(xs) - 0.4), padding=0.0)
            plot.setYRange(0, max(values or [1]) * 1.12, padding=0.0)

        self._keys, self._tokens, self._costs = keys, tokens, costs
        self._tok_summary = f"{sum(tokens):,.0f} tokens"
        self._cost_summary = f"{fmt.money(sum(costs))} total"
        self.tok_head.setText(self._tok_summary)
        self.cost_head.setText(self._cost_summary)

    def _update_models(self, models: dict) -> None:
        items = list(models.items())[:10]
        if not items:
            self.model_bars.set_rows([])
            return
        top = max(v["tokens"] for _, v in items) or 1
        # Colour by provider (a fixed slot per entity), so Claude and Codex
        # models read apart in a single list.
        self.model_bars.set_rows([
            (
                fmt.model_short(name),
                v["tokens"] / top,
                f"{fmt.tokens(v['tokens'])}  ·  {fmt.money(v['cost'])}",
                theme.provider_color(v.get("provider", "unknown")),
            )
            for name, v in items
        ])
        unknown = [n for n, _ in items if rates_for(n) is None]
        self.model_note.setText(
            "no published rate for: " + ", ".join(unknown) + " — excluded from cost"
            if unknown else ""
        )
        self.model_note.setVisible(bool(unknown))

    def _update_projects(self, projects: dict) -> None:
        items = list(projects.items())[:10]
        if not items:
            self.proj_bars.set_rows([])
            return
        top = max(v["tokens"] for _, v in items) or 1
        self.proj_bars.set_rows([
            (
                name[:26],
                v["tokens"] / top,
                f"{fmt.tokens(v['tokens'])}  ·  {fmt.money(v['cost'])}",
                theme.SEQ_BLUE[3],
            )
            for name, v in items
        ])

    def _update_buckets(self, agents: list[AgentRecord]) -> None:
        total = TokenUsage()
        for a in agents:
            total.add(a.tokens)
        buckets = [
            ("Cache read", total.cache_read),
            ("Cache write 1h", total.cache_write_1h),
            ("Cache write 5m", total.cache_write_5m),
            ("Output", total.output),
            ("Input", total.input),
        ]
        grand = total.total or 1
        top = max((v for _, v in buckets), default=1) or 1
        self.bucket_bars.set_rows([
            (name, val / top, f"{fmt.tokens(val)}  ·  {val / grand * 100:4.1f}%",
             theme.SEQ_BLUE[3])
            for name, val in buckets
        ])
        hit = total.cache_read / total.context_tokens * 100.0 if total.context_tokens else 0.0
        self.bucket_note.setText(
            f"{fmt.tokens(grand)} tokens all time · cache serves {hit:.1f}% of prompt tokens "
            f"· thinking {fmt.tokens(total.thinking)} of {fmt.tokens(total.output)} output"
        )
