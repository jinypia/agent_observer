"""Colour tokens and the Qt stylesheet.

Values come from the bundled data-visualisation reference palette (dark
column), validated against the dark chart surface ``#1a1a19``:

    validate_palette.js "<the 8 categorical slots>" --mode dark  ->  ALL PASS
    (worst adjacent CVD dE 8.4, worst adjacent normal-vision dE 19.3, all >= 3:1)

Two rules from that reference are load-bearing here and should survive edits:

* **Categorical hues are assigned in fixed slot order and never cycled.** The
  9th series folds into "Other" rather than getting a generated hue.
* **Status colours are reserved.** ``WARNING`` marks an agent that needs a human
  and is never reused as a series colour, and it always ships next to its text
  label (and an icon) so meaning is never carried by colour alone.
"""
from __future__ import annotations

from ..models import AgentState

# -- surfaces & ink -----------------------------------------------------------
PAGE = "#0d0d0d"            # window plane
SURFACE = "#1a1a19"         # chart / card surface
SURFACE_RAISED = "#232322"
INK = "#ffffff"
INK_SECONDARY = "#c3c2b7"
INK_MUTED = "#898781"
GRID = "#2c2c2a"
AXIS = "#383835"
BORDER = "rgba(255,255,255,0.10)"
BORDER_SOLID = "#2c2c2a"

# -- categorical series slots (dark column, fixed order) ----------------------
SERIES = [
    "#3987e5",   # 1 blue
    "#d95926",   # 2 orange
    "#199e70",   # 3 aqua
    "#c98500",   # 4 yellow
    "#d55181",   # 5 magenta
    "#008300",   # 6 green
    "#9085e9",   # 7 violet
    "#e66767",   # 8 red
]
SERIES_OTHER = INK_MUTED     # the "Other" fold, never a 9th hue

# -- reserved status palette (never themed, never a series colour) -------------
STATUS_GOOD = "#0ca30c"
STATUS_WARNING = "#fab219"
STATUS_SERIOUS = "#ec835a"
STATUS_CRITICAL = "#d03b3b"

# Sequential single hue (blue), for magnitude-only encodings.
SEQ_BLUE = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95"]


# -- agent state presentation -------------------------------------------------
# Active states take categorical hues; the one state that genuinely needs a
# human takes the reserved warning status; resting states are ink tones so they
# do not shout. Every one is rendered beside its text label.
STATE_COLORS: dict[AgentState, str] = {
    AgentState.THINKING: SERIES[0],        # blue - generating
    AgentState.TOOL: SERIES[2],            # aqua - tool in flight
    AgentState.BLOCKED: STATUS_WARNING,    # reserved: needs a human
    AgentState.WAITING_INPUT: INK_SECONDARY,
    AgentState.IDLE: INK_MUTED,
    AgentState.ENDED: "#5a5954",
    AgentState.UNKNOWN: INK_MUTED,
}

STATE_ICONS: dict[AgentState, str] = {
    AgentState.THINKING: "●",         # filled circle
    AgentState.TOOL: "▶",             # play
    AgentState.BLOCKED: "⚠",          # warning sign
    AgentState.WAITING_INPUT: "○",    # hollow circle
    AgentState.IDLE: "○",
    AgentState.ENDED: "·",
    AgentState.UNKNOWN: "?",
}

STATE_LABELS: dict[AgentState, str] = {
    AgentState.THINKING: "Thinking",
    AgentState.TOOL: "Tool",
    AgentState.BLOCKED: "Blocked",
    AgentState.WAITING_INPUT: "Waiting",
    AgentState.IDLE: "Idle",
    AgentState.ENDED: "Ended",
    AgentState.UNKNOWN: "Unknown",
}


# Colour follows the entity, never its rank: each provider owns a fixed
# categorical slot so filtering or reordering never repaints the survivors.
PROVIDER_COLORS: dict[str, str] = {
    "anthropic": SERIES[0],
    "openai": SERIES[1],
    "unknown": INK_MUTED,
}

PROVIDER_LABELS: dict[str, str] = {
    "anthropic": "Claude",
    "openai": "Codex / GPT",
    "unknown": "Other",
}


def provider_color(provider: str) -> str:
    return PROVIDER_COLORS.get(provider, INK_MUTED)


def provider_label(provider: str) -> str:
    return PROVIDER_LABELS.get(provider, provider)


def state_color(state: AgentState) -> str:
    return STATE_COLORS.get(state, INK_MUTED)


def series_color(index: int) -> str:
    """Fixed-order categorical slot; anything past slot 8 is the 'Other' fold."""
    if 0 <= index < len(SERIES):
        return SERIES[index]
    return SERIES_OTHER


FONT_STACK = '"Segoe UI", system-ui, -apple-system, sans-serif'

STYLESHEET = f"""
QWidget {{
    background: {PAGE};
    color: {INK};
    font-family: {FONT_STACK};
    font-size: 12px;
}}
QMainWindow, QDialog {{ background: {PAGE}; }}

/* Labels and checkboxes must not paint the page colour over a card surface --
   otherwise every caption sits in a faintly darker box. */
QLabel, QCheckBox {{ background: transparent; }}

#HeaderBar {{ background: {PAGE}; }}

QFrame#Card {{
    background: {SURFACE};
    border: 1px solid {BORDER_SOLID};
    border-radius: 8px;
}}

QLabel#TileLabel {{ color: {INK_MUTED}; font-size: 11px; }}
QLabel#TileValue {{ color: {INK}; font-size: 21px; font-weight: 600; }}
QLabel#TileSub   {{ color: {INK_SECONDARY}; font-size: 11px; }}
QLabel#SectionTitle {{ color: {INK}; font-size: 13px; font-weight: 600; }}
QLabel#Muted {{ color: {INK_MUTED}; }}
QLabel#Secondary {{ color: {INK_SECONDARY}; }}

QTabWidget::pane {{ border: none; background: {PAGE}; }}
QTabBar::tab {{
    background: transparent;
    color: {INK_MUTED};
    padding: 7px 16px;
    border: none;
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:selected {{ color: {INK}; border-bottom: 2px solid {SERIES[0]}; }}
QTabBar::tab:hover:!selected {{ color: {INK_SECONDARY}; }}

QTableView {{
    background: {SURFACE};
    alternate-background-color: {SURFACE_RAISED};
    gridline-color: {GRID};
    border: 1px solid {BORDER_SOLID};
    border-radius: 8px;
    selection-background-color: #1c3f68;
    selection-color: {INK};
    outline: none;
}}
QTableView::item {{ padding: 3px 6px; border: none; outline: none; }}
/* Keep the selected row readable when the table does not have focus -- the
   default inactive palette renders it almost invisibly. */
QTableView::item:selected, QTableView::item:selected:!active {{
    background: #1c3f68;
    color: {INK};
}}
QHeaderView::section {{
    background: {PAGE};
    color: {INK_MUTED};
    padding: 6px;
    border: none;
    border-bottom: 1px solid {AXIS};
    font-weight: 600;
}}
QHeaderView::section:hover {{ color: {INK_SECONDARY}; }}
QTableCornerButton::section {{ background: {PAGE}; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {AXIS}; border-radius: 5px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {INK_MUTED}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {AXIS}; border-radius: 5px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QPushButton {{
    background: {SURFACE_RAISED};
    border: 1px solid {AXIS};
    border-radius: 6px;
    padding: 5px 12px;
    color: {INK_SECONDARY};
}}
QPushButton:hover {{ border-color: {INK_MUTED}; color: {INK}; }}
QPushButton:pressed {{ background: {SURFACE}; }}
QPushButton:checked {{ border-color: {SERIES[0]}; color: {INK}; }}

QCheckBox {{ color: {INK_SECONDARY}; spacing: 6px; }}
QCheckBox::indicator {{
    width: 13px; height: 13px;
    border: 1px solid {AXIS}; border-radius: 3px; background: {SURFACE};
}}
QCheckBox::indicator:checked {{ background: {SERIES[0]}; border-color: {SERIES[0]}; }}

QLineEdit {{
    background: {SURFACE};
    border: 1px solid {AXIS};
    border-radius: 6px;
    padding: 5px 8px;
    color: {INK};
    selection-background-color: #1c3f68;
}}
QLineEdit:focus {{ border-color: {SERIES[0]}; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 6px; }}
QSplitter::handle:vertical {{ height: 6px; }}

QToolTip {{
    background: {SURFACE_RAISED};
    color: {INK};
    border: 1px solid {AXIS};
    padding: 5px;
}}

QProgressBar {{
    background: {SURFACE};
    border: 1px solid {AXIS};
    border-radius: 4px;
    height: 6px;
    text-align: center;
    color: {INK_MUTED};
}}
QProgressBar::chunk {{ background: {SERIES[0]}; border-radius: 3px; }}

/* -- mini strip ---------------------------------------------------------
   Its own surface with a visible ring: the strip floats over the taskbar,
   so it needs an edge to read as a distinct object rather than smearing
   into whatever is behind it. */
QFrame#miniCard {{
    background: {SURFACE};
    border: 1px solid {AXIS};
    border-radius: 6px;
}}
QLabel#miniDot   {{ font-size: 12px; }}
QLabel#miniKey   {{ font-size: 9px; font-weight: 600; letter-spacing: 0.5px; }}
QLabel#miniValue {{ color: {INK}; font-size: 11px; font-weight: 600; }}
QPushButton#miniButton {{
    background: transparent;
    border: none;
    border-radius: 4px;
    color: {INK_MUTED};
    padding: 0;
    font-size: 11px;
}}
QPushButton#miniButton:hover {{ background: {SURFACE_RAISED}; color: {INK}; }}
QPushButton#miniToggle {{
    background: transparent;
    border: none;
    color: {INK_MUTED};
    padding: 4px 10px;
}}
QPushButton#miniToggle:hover {{ color: {INK}; background: {SURFACE_RAISED}; }}

QMenu {{ background: {SURFACE_RAISED}; border: 1px solid {AXIS}; padding: 4px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 4px; }}
QMenu::item:selected {{ background: #1c3f68; }}
"""
