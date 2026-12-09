# Agent Observer

[![CI](https://github.com/jinypia/agent_observer/actions/workflows/ci.yml/badge.svg)](https://github.com/jinypia/agent_observer/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)
![Platform: Windows](https://img.shields.io/badge/platform-Windows-lightgrey.svg)

A Windows desktop app that shows every AI coding agent running on this machine:
which ones are alive, what each one is doing right now, how many tokens it has
burned and what that cost, and how much CPU and memory it is taking.

**Claude Code and Codex are both first-class sources.** Both write a complete
session log locally, so their token counts are *read*, not sampled or estimated —
which also makes the two directly comparable in one place.

Built for the case where several agents run at once across different projects and
it stops being obvious which one is working, which one is stuck, and which one is
quietly spending money.

📖 **[USER_MANUAL.md](USER_MANUAL.md)** — how to use it, what every number means,
and [where the data stops being trustworthy](USER_MANUAL.md#9-limitations--how-far-to-trust-each-number).
This README covers how it is built; the manual covers how to read it.

**Try it without installing an agent:** `.\run.ps1 -Demo` writes synthetic
session logs in the real formats and runs the whole app against them. The
screenshots below are generated that way, which is why they contain no real
paths, project names or spend.

![Agents tab](docs/agents-tab.png)

## Install

Grab `AgentObserver-<version>-setup.exe` from `dist/installer/` and run it.

- **Per-user, no administrator rights** — installs under
  `%LOCALAPPDATA%\Programs\Agent Observer`, which matters on locked-down
  machines.
- Optional **desktop shortcut** and **start at sign-in** (unticked by default);
  the latter is the point of a tray app.
- Registers a normal uninstaller, visible in *Settings > Apps*. Uninstalling
  removes the parsed-session index and the settings file, and **never touches
  `~/.claude` or `~/.codex`** — the app only ever reads those.
- A **portable ZIP** is built alongside it if you would rather not install.

The installed bundle carries two executables: `AgentObserver.exe` (windowed) and
`agent-observer-cli.exe` for `--once` / `--watch` / `--selftest`, because a
windowed executable has nowhere to print.

### Building the installer

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Setup   # once
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

Needs [Inno Setup 6](https://jrsoftware.org/isdl.php). Produces a ~38 MB
installer and a ~59 MB portable ZIP from a ~141 MB bundle.

Five steps: icon -> PyInstaller -> **self-test** -> Inno Setup -> ZIP. The build
happens on local disk by default, because this project usually lives on a
redirected network drive where writing ~141 MB of Qt binaries takes minutes.

The self-test step is the important one. A frozen Qt app fails at *runtime*, so
`build.ps1` runs the executable it just built and refuses to package it unless it
starts, polls, builds **both chart tabs** and shuts down cleanly. That gate
immediately earned its place: excluding `PySide6.QtOpenGL` produced a bundle that
built without a warning and raised `ModuleNotFoundError` the moment either chart
tab was opened, because pyqtgraph imports it even for 2D plots.

`observer/version.py` is the single source of truth for the version; the build
verifies `packaging/version_info.txt` against it and refuses to ship a mismatch.

## Quick start (from source)

```powershell
.\run.ps1 -Setup     # once: creates .venv and installs dependencies
.\run.ps1            # launch the GUI
```

Other modes:

```powershell
.\run.ps1 -Once      # print one snapshot to the console and exit
.\run.ps1 -Watch     # headless live table, no Qt needed (~35 MB, no GUI)
.\run.ps1 -Test      # run the test suite (218 tests)
```

Shortcuts: `Ctrl+M` toggles mini mode, `F5` polls immediately, `Ctrl+F` focuses
the filter, `Ctrl+Q` quits. `Ctrl+M` and `Ctrl+Q` are application-scoped, so they
work while only the strip or the tray icon is on screen. Closing the window hides
it to the tray; quit from the tray menu, the strip's menu, or `Ctrl+Q`.

**One instance only.** A second launch surfaces the running one and exits, rather
than adding a second poller and a second identical tray icon (`--force-new`
overrides).

## Mini mode

`Ctrl+M`, the **Mini mode** button top-right, or the tray menu shrinks the app to
a strip that **docks into the Windows taskbar**, just left of the tray icons and
clock:

![Mini strip](docs/mini-strip.png)

State dot, live agent count, the attention slot, agent CPU and memory, token rate
and today's cost. Double-click it (or the `▣` button) to bring the full window
back; right-click for dock / hide / quit. Drag it anywhere to undock, and both
the docked state and a free position are remembered.

### It shrinks itself when you cannot see it

If the full window ends up buried behind other windows, it moves to the strip on
its own. Precisely: when **less than 20% of the window is actually visible** and
it **does not have focus**, sustained for **4 seconds**. All three numbers are
adjustable in Settings, and the whole behaviour can be switched off.

Windows has no "how much of my window can the user see" API, so
`observer/ui/occlusion.py` samples it: an 8x6 grid of points over the window
rect, asking `WindowFromPoint` who owns each one. Points owned by us are visible,
points owned by something else are covered, points on no monitor are off screen.
Sampling beats subtracting the rects of every window above ours in Z-order,
which has to special-case layered windows, per-window regions, rounded corners
and windows cloaked onto another virtual desktop — and over-reports coverage for
every one it gets wrong. `WindowFromPoint` already accounts for all of them,
because it answers the same question the mouse does. Measured at ~2 ms, and it
only runs while the window is visible *and* unfocused, which is the only time the
answer could change anything.

Three rules keep it from being irritating:

- **A focused window is never buried**, however much overlaps it. If you are
  typing into it, it stays.
- **The grace period** means alt-tabbing past it, or a dialog briefly covering
  it, does not shrink it out from under you.
- **Restoring suppresses it for five seconds**, so coming back from the strip
  cannot bounce straight into it — which would read as the restore having failed.

When it shrinks by itself the strip's tooltip says so for a minute; a window that
vanishes with no explanation looks like a crash.

The **attention slot** is the reason the strip exists: an agent blocked on a
permission prompt, or stalled mid-tool, is something you want to notice without
opening anything. It stays a muted grey `⚠ 0` and turns amber the moment an agent
needs you.

Windows has offered no supported way to put custom UI *inside* the taskbar since
deskbands were removed after Windows 10, so the strip is an always-on-top
frameless window positioned over the taskbar band — visually it reads as part of
it. Some consequences that are handled rather than ignored:

- **It follows the taskbar.** The notification area grows and shrinks as icons
  appear, and the whole bar can move between edges or screens, so the position is
  re-checked every 10 s.
- **A missing slot is temporary, not permanent.** The taskbar is absent while
  auto-hidden, while a fullscreen app covers it, and during an Explorer restart.
  Giving up at the first such moment would strand the strip at a stale position
  for the rest of the session, so the intent is kept and retried; only dragging
  it away or unticking the menu item actually undocks it.
- **It can never end up somewhere unreachable.** The strip has no taskbar button
  and no alt-tab entry, so an off-screen position would leave the tray icon as
  the only way back in. It parks itself bottom-right if that ever threatens, and
  re-clamps when the display layout changes.
- **Every value slot is a fixed width** — sized to the widest value it could ever
  hold, verified in the tests — so the strip never changes width as the numbers
  move, which would otherwise make it jitter and re-dock on every update.
- **Vertical and auto-hidden taskbars have no slot**, and the strip floats
  bottom-right instead.

Talking to the taskbar and the tray means synchronous calls into `explorer.exe`.
When the shell is busy those block the calling thread, and a GUI thread stuck in
one stops pumping messages — which for a strip parked over the taskbar makes that
whole area look dead. So every shell call is timed by a guard
(`observer/ui/shellguard.py`); after three slow calls it stops re-docking and
stops rewriting the tray tooltip, then retries and resumes on its own.

## What it shows

**Agents** — one row per agent, busiest first, with a detail panel for the
selected one.

| | |
|---|---|
| **State** | `Thinking` (model generating), `Tool` (a tool call is in flight, named), `Blocked` (a permission prompt is waiting on you), `Waiting` (turn finished, your move), `Idle`, `Ended` |
| **Tokens & cost** | Split across the buckets each provider actually bills — input, output, cache writes (5-minute and 1-hour for Claude), cache reads. Codex rows also show credits. |
| **Context** | Prompt size on the most recent turn, against the model's window where the runtime reports it (Codex does) |
| **CPU / RAM** | The process *tree*, so the shells, compilers and test runners an agent spawns are attributed to it |
| **Detail panel** | Model and effort, cwd and branch, cache hit rate, tool-call histogram, and a timeline of recent turns |

**Resources** — system CPU and memory over time, CPU per agent, and resident
memory per agent.

**Tokens & Cost** — **by provider** (the Claude vs Codex headline), tokens per
hour and cost per hour over the last 48 h, then all-time breakdowns by model, by
project, and by token bucket.

![Tokens tab](docs/tokens-tab.png)

**Settings** — the four poll cadences (see [Footprint](#footprint)), chart
window, the one optional data source, and Slack notifications.

![Settings tab](docs/settings-tab.png)

## Slack notifications

Off by default, and the only thing this app sends anywhere. The point is to let
you stop watching the window: an agent that is thinking does not need you, an
agent that has *stopped* does. So there are two triggers, both moments where work
has halted pending a human.

| trigger | fires when |
|---|---|
| **An agent needs you** | it hit a permission prompt, or went quiet mid-tool for 3 minutes |
| **An agent finished a turn** | it stopped and is waiting for your next prompt |

"An agent started working" was deliberately left out: with several agents it
fires many times an hour, and a muted channel costs you the two above as well.

![Slack settings](docs/settings-slack.png)

Paste an [Incoming Webhook](https://api.slack.com/messaging/webhooks) URL into
Settings and press **Send a test message** — it posts synchronously and reports
Slack's own error text if it fails.

Three detail levels, because a Slack message stays in that channel's history:

```
:warning: *Agent needs attention* — permission denied          full
`C:\work\web-api` (main)
"Add pagination to the orders endpoint"
Opus 5 · xhigh · session 6513270e · pid 4100
1.8M tokens · $3.20 · 6 turns · 12 tools
_5 live · today 90.9M tokens · $62.47_

*web-api* · Opus 5                                             brief
1.8M tokens · $3.20 · 6 turns · 12 tools

2 tool · 1 waiting                                             numbers only
_5 live · today 90.9M tokens · $62.47_
```

Never message text, tool inputs or tool results at any level — only metadata
already on screen. Nothing is sent for history: the first poll establishes a
baseline, the cold-start backlog is skipped, and a per-agent quiet period stops a
flapping session messaging repeatedly. Sending happens on a background thread
with a bounded queue, so a slow or unreachable Slack cannot stall a poll — and
messages are dropped rather than retried, because a monitor that stopped
monitoring because a chat service was down would be worse than useless.

The webhook URL is a credential: masked in the UI, never logged, never in an
error string, and stored in `config.json` under `%LOCALAPPDATA%`.

**Corporate TLS interception is handled explicitly.** Python 3.13 turned on
OpenSSL's `VERIFY_X509_STRICT` by default, and appliance CAs that re-sign HTTPS
routinely fail it — most often because `basicConstraints` is not marked critical,
which RFC 5280 §4.2.1.9 requires. The result is a bare `CERTIFICATE_VERIFY_FAILED`
on a machine whose browsers all work. So the sender tries strictly, and retries
**once** with only that conformance check cleared and `VERIFY_X509_PARTIAL_CHAIN`
set (3.13 sets the second flag by default, 3.12 does not, so the retry sets both
itself and behaves the same on either interpreter); chain trust, hostname and
expiry stay verified, so the retry can only succeed for a CA already in the
machine's trust store. Retrying is safe against duplicate messages because the
failure happens during the handshake, before the payload is sent. When the
fallback fires the UI says so and names the signing CA, since the practical
consequence — someone in the middle can read the notifications — is the user's
to weigh, not the app's to hide.

## Where the data comes from

Everything is read locally. There are no network calls to any model provider, and
none at all unless you turn on Slack notifications.

### Claude Code

Each session appends one JSON object per line to
`%USERPROFILE%\.claude\projects\<project>\<session-id>.jsonl`, with subagent
transcripts under `<session-id>\subagents\`. Every assistant entry carries a full
`usage` block: input, output, both cache-write tiers, cache reads, thinking
tokens and server-tool calls, alongside the model id, effort level, `cwd`, git
branch and per-turn duration. State is derived from the tail of the file.

### Codex

Each session appends to
`%USERPROFILE%\.codex\sessions\YYYY\MM\DD\rollout-<iso>-<uuid>.jsonl`. Two things
differ from Claude's format and shape the parser:

- **`total_token_usage` is cumulative for the session**, not per-turn, so usage
  is folded in as *deltas* against the previous reading. Summing the readings
  instead would multiply usage by the number of turns.
- **`input_tokens` includes `cached_input_tokens`**, and
  `total_tokens == input_tokens + output_tokens`. The non-cached remainder goes
  in the `input` bucket and the cached part in `cache_read`, so the total
  reproduces Codex's own `total_tokens` exactly instead of double-counting cache.

State comes from `task_started` / `task_complete` / `turn_aborted` plus
outstanding `function_call` / `custom_tool_call` pairs, so an in-flight
`shell_command` or `apply_patch` is named in the Activity column.

### Processes

`psutil` supplies CPU, memory, threads and IO, rolled up over each agent's
process tree. Matching a session to a live process is what distinguishes
"running" from "there is an old log file here":

- **Claude Code** and a **Codex CLI** launched inside a project are matched by
  working directory (case-insensitively), with ties broken by which session was
  active most recently.
- **Codex in VS Code** runs a *single shared `app-server`* whose cwd is the VS
  Code install directory. It cannot tell us which thread is active, only that a
  Codex runtime is alive — so its CPU and memory are reported once on its own
  row, and per-thread liveness is inferred from transcript recency (15 minutes)
  with the record saying so. Without that rule, one running host would report
  every historical thread as live.

### Optional

**Ollama** (`/api/ps`) is off by default and enabled in Settings. It polls a
local HTTP endpoint rather than reading a file an agent already wrote, and
exposes no token telemetry, so those rows are resource-only.

## Cost estimation

Two rate tables, each traceable to its own source (`observer/pricing.py`):

- **Claude** — Anthropic first-party API rates in USD per million tokens, from
  the bundled `claude-api` reference. Cache multipliers on the input rate: a
  5-minute cache write at 1.25x, a 1-hour write at 2x, a cache read at 0.1x.
  Claude Opus 5 / 4.8 fast-mode turns are repriced automatically when the
  transcript reports `speed: "fast"`.
- **Codex** — Codex publishes its rates in *credits* per million tokens rather than dollars, at **25 credits per USD**,
  so the table is transcribed and converted. The cached-input rate there is
  exactly one tenth of the input rate for every model — the same ratio as
  Claude's cache-read multiplier — so both providers share one cost function.
  Codex rows report credits as well as USD.

Deliberate choices worth knowing:

- **An unrecognised model contributes `$0.00`, never a guess.** Your data
  contains `gpt-5.6-luna`, `gpt-5.6-sol` and `codex-auto-review`, none of which
  are in the credit table, plus Claude Code's internal `<synthetic>` messages.
  Their tokens are still counted; their cost is not invented, and the by-model
  panel names them so the gap is visible rather than silent. Adding a rate is a
  one-line change in `CODEX_CREDIT_RATES`.
- **Claude rates are first-party.** A session that actually ran on Bedrock or
  Vertex is priced approximately, since those are partner-operated.
- **Reasoning / thinking tokens are reported but not billed twice** — they are a
  subset of output tokens in both formats.
- If a Claude response omits the cache-write tier split, the whole write is
  attributed to the cheaper 5-minute bucket, so the estimate errs low.

Treat the totals as a close estimate for engineering decisions, not as an invoice.

## Footprint

A monitor that perturbs what it measures is worthless, so this is measured
rather than assumed. On the machine it was built on (8 cores, ~340 running
processes, 310 indexed session logs, three live Claude sessions and two Codex
hosts):

| state | cadence | CPU | memory | disk |
|---|---|---|---|---|
| window open, an agent working | 2 s | **0.59% of the machine** (4.7% of one core) | 144 MB | ~5 KB/s read, no writes |
| window open, nothing working | 8 s | lower still | 144 MB | negligible |
| mini strip in the taskbar | 4 s | between the two | 139 MB | negligible |
| hidden to the tray | 20 s | **0.075% of the machine** (0.6% of one core) | 139 MB | ~1 KB/s |
| headless `--watch` | 2 s | ~2.7% of one core | 35 MB | ~2 KB/poll |

Steady-state poll: **~50 ms**. First launch indexes history in ~6 s; later
launches start in ~0.3 s.

Six things make that possible, and each is covered by a test in
`tests/test_performance.py` so it cannot quietly regress:

1. **Four cadences, chosen automatically.** Fast only when an agent is actually
   thinking or running a tool *and* the full window is on screen. The mini strip
   sits in between -- still live, but it is six labels rather than a table and
   four charts. Hidden to the tray it polls every 20 s and performs no repaints
   at all. All four are adjustable in Settings.
2. **The directory tree is not re-walked every poll.** The walk costs ~54 ms
   across both sources, and is cached for 15 s; size and mtime come from each
   `os.scandir` entry, which is free on Windows. A steady-state poll then
   re-stats only the files touched in the last hour -- a couple of dozen out of
   several hundred, ~2.5 ms -- because a live session keeps its own mtime current
   and so stays in that set for as long as it stays live. That is the corrected
   version of this optimisation: caching the stat data along with the walk
   removed every one of those `stat` calls (~256 us each on a redirected home
   directory, so ~99 ms per poll), and also froze every live agent's state for up
   to 15 s, because `refresh()` decides whether to re-read a log by comparing its
   size against the offset already consumed.
3. **Unchanged, settled sessions are not rebuilt.** Every time-based transition
   fires within three minutes; past that an untouched session's verdict is
   fixed, so its record is memoised and handed out as a fast clone. Rebuilding
   all 310 every poll was the single largest cost.
4. **One OS call for the process table.** `CreateToolhelp32Snapshot` returns
   pid/ppid/name for every process in ~11 ms, against ~40 ms for the equivalent
   psutil walk. psutil remains the fallback, and is still used for the
   per-agent resource samples.
5. **Thread counts are on a slow cadence.** `num_threads()` costs ~5 ms *per
   process* on Windows -- ~74 ms per poll for a handful of agent trees, more
   than everything else combined. It is refreshed every 10 s from a single
   system-wide snapshot, so the figure can lag by that much.
6. **The chart tabs load on demand.** pyqtgraph, numpy and their plot widgets
   measured ~90 MB of RSS; none of it is imported until you open Resources or
   Tokens & Cost. The detail panel also skips its rebuild when nothing about the
   selected agent changed.

Nothing is written except the index cache, and only when a session log has
actually grown: measured at **0 write operations per poll** in a steady state.

## How it stays fast

A developer machine accumulates a lot of history — on the machine this was built
on, ~300 session logs totalling nearly 500 MB, the largest single Claude session
57 MB. Reparsing that per launch would make the app useless, so:

- Each session log's parse result is cached in SQLite under
  `%LOCALAPPDATA%\agent_observer\index.db`, keyed by size and mtime, with the
  byte offset of the last complete line consumed. Only appended bytes are ever
  re-read. (The cache lives on local disk on purpose: this project sits on a
  redirected network share, and SQLite over SMB is slow and lock-prone.)
- The first run indexes history in **time-boxed slices** (1.5 s per poll by
  default, newest first), taking cold files **round-robin from each source** so a
  large Claude backlog cannot starve Codex. Live agents appear immediately.
- The directory *walk* is cached for 15 s (it costs ~54 ms), but the size and
  mtime of files touched within the last hour are re-read every poll — a live
  session keeps its own mtime current, so it stays in that set for as long as it
  stays live. That is ~12 stat calls instead of ~385, and caching the stat data
  along with the walk instead was a real bug: `refresh()` decides whether to
  re-read a log by comparing its size against the offset already consumed, so a
  stale size froze every live agent's state for up to 15 seconds. Unchanged,
  settled records are memoised. See **Footprint** above.
- Reads are capped per file per poll, and a partial trailing line — a log caught
  mid-write — is left unconsumed until complete.
- All of it runs on a worker thread; the UI thread never touches the filesystem.

Measured: first index ~6 s, subsequent launches ~0.3 s, steady-state poll ~50 ms.

Both parsers are verified byte-exact against a full single-pass parse, including
the multi-poll catch-up path for oversized files and the cache-restore path
(which for Codex must also restore the cumulative baseline, or the next delta
would re-count the whole session).

## Reading the numbers correctly

- **Subagents run inside their parent's process**, so their CPU and memory are
  not separately measurable. They show their parent's pid for context but report
  zero resources, and only the record that *owns* a process contributes to
  resource totals — otherwise one process would be counted many times.
- **A subagent that stopped with `end_turn` has returned**, and is reported as
  `Ended`, not waiting for input. A subagent never receives a user prompt.
- **A Codex host process is never reported as "Thinking"**, however busy it is —
  a running server tells us it is busy, not that a model is generating.
- **CPU is summed across cores**, so an agent driving four cores reads ~400%.
  The header tile shows the machine-wide figure beside it for scale.
- **Thread counts may lag by up to 10 s** -- sampling them more often would cost
  more than the rest of a poll put together (see Footprint).
- **Token totals are all-time per session** and dominated by cache reads — a 95%
  cache hit rate is normal and is why token counts look enormous relative to cost.

## Layout

```
main.py                        entry point; --once / --watch run without Qt
observer/
  models.py                    AgentRecord, TokenUsage, ResourceSample, AgentState
  pricing.py                   both rate tables, provider routing, cost/credits
  paths.py                     where data and the cache live
  index_store.py               SQLite offset/aggregate cache
  config.py                    persisted settings
  demo.py                      synthetic sessions for --demo and the docs shots
  registry.py                  session <-> process correlation, roll-ups, history
  engine.py                    one poll() -> one Snapshot (Qt-free, testable)
  collectors/
    jsonl.py                   shared incremental append-only JSONL reader
    claude_code.py             Claude transcript parser and state machine
    codex.py                   Codex rollout parser and state machine
    processes.py               psutil sampling, single-pass process tree
    proctable.py               one-call Win32 process/thread enumeration
    extra.py                   Ollama (optional)
  notify/
    events.py                  snapshot diff -> the two events worth sending
    messages.py                event -> Slack text, at three detail levels
    slack.py                   webhook POST on a background thread
  ui/
    theme.py                   validated colour tokens + Qt stylesheet
    charts.py                  pyqtgraph plumbing, hover readouts
    widgets.py                 cards, stat tiles, bar lists, sparklines
    agents_tab.py              table model, filter proxy, detail panel
    single_instance.py         one instance; a second launch surfaces it
    mini_window.py             the docked taskbar strip
    taskbar_slot.py            where to dock it (Win32 geometry)
    occlusion.py               how much of a window the user can actually see
    shellguard.py              backs off when explorer.exe is slow
    resources_tab.py           resource charts
    tokens_tab.py              provider / token / cost charts
    main_window.py             header KPIs, tabs, tray
    workers.py                 polling thread
tests/                         218 tests (8 drive real Qt in a subprocess)
.github/workflows/ci.yml       tests + self-test + bundle build on Windows
```

`collectors/jsonl.py` holds the incremental read loop both parsers share. That
loop is the most delicate code here — a wrong offset double-counts tokens on
every poll, and consuming a partial line corrupts an aggregate that then gets
cached — so it exists once rather than twice.

The engine and every collector are Qt-free and independently testable; `main.py
--once` exercises the whole data path with no GUI.

## Colour

Chart and state colours come from a validated dark palette: eight categorical
slots assigned in fixed order and never cycled (a ninth series folds into a muted
"Other"), a reserved status colour used only for "this agent needs you", and a
single-hue sequential ramp for magnitude-only bars. The categorical set passes
lightness-band, chroma, colour-vision-deficiency separation and contrast checks
against the dark surface.

Each **provider owns a fixed slot** (Claude blue, Codex orange) so a provider
never changes hue between renders or when a filter changes the row count. State
is always rendered as icon + colour + text label, never colour alone. Tokens and
cost are plotted as two separate charts rather than one frame with two y-axes.

## Requirements

Python 3.13, Windows. `PySide6-Essentials`, `pyqtgraph`, `psutil` (`pytest` to run
the tests). `psutil` is optional at runtime — without it the app still shows
session-derived state, tokens and cost, and reports that resource data is
unavailable.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Short version: `.\run.ps1 -Setup`, then
`.\run.ps1 -Demo` to see it work and `.\run.ps1 -Test` to check you have not
broken anything. You do not need Claude Code or Codex installed to develop on it.

Security reports: [SECURITY.md](SECURITY.md) — please do not attach session
logs, they contain your conversations.

## Licence

MIT — see [LICENSE](LICENSE).

Bundled third-party components keep their own licences, listed in
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). The one with real obligations
is **Qt/PySide6 (LGPL v3)**: it is used unmodified as a dynamically linked shared
library, and the `onedir` bundle layout keeps the Qt DLLs beside the executable
as ordinary replaceable files, which is what LGPL requires.
