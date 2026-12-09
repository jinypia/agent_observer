# Agent Observer — user manual

What every number means, and — just as important — what it does **not** mean.

Jump to: [Getting started](#1-getting-started) · [Views](#2-three-views) ·
[Agents tab](#3-the-agents-tab) · [Detail panel](#4-the-detail-panel) ·
[Resources](#5-the-resources-tab) · [Tokens & Cost](#6-the-tokens--cost-tab) ·
[Mini mode](#7-mini-mode) · [Settings](#8-settings) ·
[Slack](#81-slack-notifications) ·
[**Limitations**](#9-limitations--how-far-to-trust-each-number) ·
[Troubleshooting](#10-troubleshooting) · [FAQ](#11-faq)

---

## 1. Getting started

```powershell
git clone https://github.com/jinypia/agent_observer.git
cd agent_observer
.\run.ps1 -Setup     # once: creates .venv and installs dependencies
.\run.ps1            # launch
.\run.ps1 -Demo      # or: see the UI with invented agents, no setup needed
```

Nothing needs configuring. On launch it finds your Claude Code and Codex session
logs, indexes them, and starts polling.

**First launch takes about 6 seconds** to read the history you already have.
Live agents appear immediately; the historical totals climb for a few seconds as
indexing catches up. Later launches start in about a third of a second, because
the parse is cached.

Other ways to run it:

| command | what it does |
|---|---|
| `.\run.ps1` | the full window |
| `.\run.ps1 -Watch` | live table in the console — no GUI, ~35 MB |
| `.\run.ps1 -Once` | print one snapshot and exit (handy in scripts) |
| `.\run.ps1 -Test` | run the 218 tests |

### Keyboard

| key | action |
|---|---|
| `Ctrl+M` | toggle mini mode (taskbar strip) |
| `Ctrl+F` | jump to the filter box |
| `F5` | poll right now, don't wait for the next tick |
| `Ctrl+Q` | quit |

Clicking the window's **✕ hides to the tray** — it does not quit. Quit from the
tray menu, the mini strip's right-click menu, or with `Ctrl+Q`. `Ctrl+Q` and
`Ctrl+M` work application-wide, so they still respond while the full window is
hidden and only the strip is on screen.

**Only one instance runs at a time.** Because the app hides itself, it is easy to
start twice without noticing — which would double the polling and put two
identical tray icons side by side. A second launch instead brings the running one
to the front and exits:

```
> .\run.ps1
Agent Observer is already running — brought it to the front.
```

Pass `--force-new` if you genuinely want a second instance
(`.\.venv\Scripts\python.exe main.py --force-new`).

---

## 2. Three views

The app is always in one of three states, and it polls at a different rate in
each (see [Settings](#8-settings)):

| view | how to get there | poll rate |
|---|---|---|
| **Full window** | default | 2 s while an agent works, 8 s when nothing does |
| **Mini strip** | `Ctrl+M`, the *Mini mode* button, the tray menu, or automatically when the window is buried | 4 s |
| **Tray only** | close the window, or *Hide to tray* | 20 s, no repaints at all |

This is deliberate: the app watches your machine, so it should be nearly free
when you are not looking at it.

---

## 3. The Agents tab

![Agents tab](docs/agents-tab.png)

One row per agent, **busiest first**. Click any column header to re-sort, drag
the divider to resize the detail panel, and type in the filter box to narrow by
agent, project, model, state or path.

**"Show ended sessions"** reveals finished history — normally hidden so the list
shows only what is current. The choice is remembered between launches.

### The header tiles

| tile | meaning |
|---|---|
| **Live agents** | agents not in the `Ended` state; sub-line shows total known and how many are inside a tool call |
| **Needs attention** | blocked + stalled agents. Turns amber when non-zero — this is the one to watch |
| **Agent CPU** | CPU of all agent process trees, summed. Sub-line gives the machine-wide figure for scale |
| **Agent memory** | resident memory of those trees, and the process count |
| **Token rate** | tokens per second, averaged over the current clock hour |
| **Tokens today** | tokens since local midnight, and the all-time total |
| **Cost today** | estimated spend since local midnight, and all-time |

### States

| state | means | colour |
|---|---|---|
| **Thinking** | the model is generating | blue |
| **Tool** | a tool call is in flight — the tool is named in *Activity* | aqua |
| **Blocked** | a permission prompt is waiting on **you** | amber ⚠ |
| **Waiting** | the turn finished; it is your move | light grey |
| **Idle** | alive but nothing happening, or stalled mid-turn | grey |
| **Ended** | the session is over. Still counted in all-time totals | dark grey |

State always shows an icon **and** a word, never colour alone.

### Columns

| column | meaning |
|---|---|
| **Activity** | detail for the state: the in-flight tool name, `awaiting prompt`, `stalled`, `returned`, … |
| **Agent** | the session's AI-generated title if it has one, else a short session id |
| **Kind** | `claude-code`, `claude-subagent`, `codex`, or a bare runtime process |
| **Project** | the last path segment of the session's working directory |
| **Model / Effort** | the model on the most recent turn, and its effort level |
| **Tokens** | every billed token this session: input + output + cache writes + cache reads |
| **Cost** | estimated USD — see [Cost](#62-how-cost-is-calculated) |
| **Context** | prompt size on the **most recent turn** (not the total). Hover a row for the model's window |
| **CPU** | the process *tree*, summed across cores — so 400% means four cores busy |
| **RAM** | resident memory of that tree |
| **Proc** | processes in the tree: the agent plus the shells and tools it spawned |
| **Turns** | human prompts in this session |
| **Tools** | tool calls made |
| **Last seen** | how long since the session log was last written |
| **PID** | the process serving it, if one could be identified |

Hover any row for a tooltip with the full cwd, model, exact token count, context
window, and any caveat that applies to that row.

---

## 4. The detail panel

Select a row to see everything known about that agent.

- **Identity** — kind, model and effort with the per-million-token rates being
  applied, cwd, git branch, permission mode, session id, CLI version, pid, how
  long it has run, turns, tool calls, and total model time.
- **Token breakdown** — one bar per billing bucket (input, output, 5-minute
  cache write, 1-hour cache write, cache read) with the cache hit rate, thinking
  tokens, and context used against the window. Codex sessions also show credits.
- **Resources** — CPU, RAM, threads, process count, IO, with sparklines.
- **Tool usage** — which tools this agent actually used, ranked.
- **Recent activity** — the last 14 events, newest first.

A **cache hit rate of 90–98% is normal and good**. It is why token counts look
enormous relative to cost: a cache read costs a tenth of a fresh input token.

---

## 5. The Resources tab

![Resources](docs/resources-tab.png)

- **System utilisation** — machine CPU and memory over time. Hover for the value
  at that moment.
- **CPU by agent** — one line per agent process. Colours are fixed per agent, so
  a line does not change colour when the set changes. Past eight agents the rest
  fold into a single muted "Other" line.
- **Memory by agent** — resident memory per process tree, right now.

The charts show the last 10 minutes by default (*Chart window* in Settings) and
build up from the moment you open the app — history is not retained across
launches.

---

## 6. The Tokens & Cost tab

![Tokens & Cost](docs/tokens-tab.png)

### 6.1 What you get

- **By provider** — the headline: Claude vs Codex, tokens, cost and share, plus
  the Codex credit total.
- **Tokens per hour** and **Cost per hour** over the last 48 hours. These are two
  separate charts on purpose: tokens and dollars are different scales, and
  putting them on one frame with two y-axes would make the comparison misleading.
  Hover either for the exact hour and value.
- **By model** — all-time, coloured by provider.
- **By project** — where the spend went.
- **Token buckets** — the all-time split, with the cache hit rate.

### 6.2 How cost is calculated

Two rate tables, each traceable to a source:

**Claude** — Anthropic first-party API rates per million tokens. Cache
multipliers on the input rate: 5-minute cache write **×1.25**, 1-hour cache write
**×2.0**, cache read **×0.1**. Fast-mode turns are repriced automatically when
the log records them.

**Codex** — Codex bills in **credits, at 25 credits per USD**, so the rate table
is transcribed in those units and converted; the conversion is checked in the
tests. Codex rows show credits as well as dollars. The rates live in
`observer/pricing.py` (`CODEX_CREDIT_RATES`) and are a point-in-time snapshot —
check them against current pricing before trusting a figure.

**An unrecognised model contributes $0.00 — never a guess.** See the next
section for which of your models that currently affects.

---

## 7. Mini mode

![Mini strip](docs/mini-strip.png)

`Ctrl+M` shrinks the app to a strip **docked in the taskbar**, left of the tray
icons and clock. From left to right: state dot, live agents, the attention slot,
agent CPU, agent memory, token rate, today's cost, restore button.

- **Double-click** it, or press `▣`, to bring the full window back.
- **Right-click** for *Open full window* / *Dock to taskbar* / *Hide to tray* /
  *Quit*.
- **Drag** it anywhere to undock. Both the docked state and a free position are
  remembered.
- **Hover** for a breakdown: agents by state, the busiest agent and what it is
  doing, and today's totals.

The **attention slot** is the point of the strip. It sits at a muted grey `⚠ 0`
and turns amber the moment an agent is blocked on a permission prompt or has
stalled — so you notice without opening anything.

To start this way every time, tick *Start in mini mode* in Settings.

### It shrinks itself when buried

If the window ends up hidden behind other windows, it moves to the strip on its
own — this is a glance-at-it app, and a full window nobody can see is worse than
a strip you can. The rule is: **less than 20% of the window visible**, **not
focused**, for **4 seconds running**.

- A **focused** window is never treated as buried, however much overlaps it.
- Alt-tabbing past it, or a dialog covering it for a moment, will not shrink it —
  that is what the 4 seconds are for.
- After you restore it, the check pauses for 5 seconds, so it cannot bounce
  straight back to the strip.
- It also triggers when the window is on another virtual desktop or off screen
  entirely, since in both cases you genuinely cannot see it.

When it shrinks on its own the strip's tooltip says so for a minute, so a window
disappearing does not look like a crash.

All of it is adjustable under *Shrink when buried* in Settings — the visibility
threshold, how long it must hold, or off altogether.

---

## 8. Settings

![Settings](docs/settings-tab.png)

| setting | default | what it does |
|---|---|---|
| **Active** | 2000 ms | poll rate while an agent is thinking or running a tool |
| **Idle** | 8000 ms | window open, nothing working |
| **Mini strip** | 4000 ms | poll rate in mini mode |
| **Hidden** | 20000 ms | in the tray. No repaints happen at all |
| **Cold index budget** | 1.5 s | time per poll spent reading history not yet seen. Raise it to index faster, lower it to stay smoother on first launch |
| **Chart window** | 10 min | span of the live resource charts |
| **Recent window** | 24 h | sessions untouched for longer are treated as history and hidden unless *Show ended* is on |
| **Include child processes** | on | attribute spawned shells, compilers and test runners to the agent that started them. Turn off to see the agent process alone |
| **Shrink when buried** | on | move to the taskbar strip when the window is hidden behind others |
| **Visible below** | 20 % | how little of the window must be showing to count as buried |
| **For at least** | 4 s | how long that must hold — stops a quick alt-tab from shrinking it |
| **Start in mini mode** | off | open onto the taskbar strip instead of the full window |
| **Poll Ollama** | off | see below |
| **Send Slack messages** | off | see [8.1](#81-slack-notifications) |

**Data sources.** Claude Code and Codex are always collected — each writes a
complete session log locally. **Ollama is opt-in** because it polls a local HTTP
endpoint rather than reading a file an agent already wrote; it reports resident
models and their memory, and exposes no token data.

Settings live in `%LOCALAPPDATA%\agent_observer\config.json`; the parse cache in
`index.db` beside it. Deleting either is safe — the cache rebuilds.

### 8.1 Slack notifications

![Slack settings](docs/settings-slack.png)

**This is the only feature that sends anything off your machine.** It is off by
default, and does nothing at all until you paste a webhook URL.

The point is to let you stop watching. An agent that is thinking does not need
you; an agent that has *stopped* does. So there are exactly two triggers, and
both are moments where work has halted pending a human:

| trigger | fires when | setting |
|---|---|---|
| **An agent needs me** | it hit a permission prompt, or went quiet mid-tool for 3 minutes (state **blocked**, or **idle — stalled**) | on |
| **An agent finished a turn** | it stopped and is waiting for your next prompt (**waiting**) | on |

"An agent started working" was deliberately left out: with several agents it
fires many times an hour, and a muted channel costs you the two above as well.

**Setup.** In Slack, *Apps → Incoming WebHooks → Add to Slack*, pick a channel,
copy the URL it gives you. Paste it into **Webhook URL**, tick **Send Slack
messages**, then press **Send a test message** — it posts synchronously and tells
you what happened, including Slack's own error text if it fails.

**How much leaves your machine** is yours to choose. This matters more than it
looks: a Slack message lands on Slack's servers and stays in that channel's
history, searchable, for as long as the workspace keeps it.

| detail | example content | includes |
|---|---|---|
| **Full** (default) | `` `C:\work\web-api` (main) ``, `"Add pagination…"`, `Opus 5 · xhigh · session 6513270e · pid 4100`, `1.8M tokens · $3.20 · 6 turns · 12 tools` | working directory, git branch, first line of your prompt as the label, model, effort, session id, pid, usage, plus a one-line total |
| **Brief** | `*web-api* · Opus 5`, then the usage line | project name and model. No path, no branch, no session id, no label |
| **Numbers only** | `2 tool · 1 waiting`, then the totals line | counts and totals. Identifies nothing |

Choose **Brief** or **Numbers only** if the channel is shared, or if a directory
name would say more about a client than you want it to.

**What it never sends,** at any detail level: message text, tool inputs, tool
results, file contents, or anything else from inside a transcript. Only the
metadata already on screen in the Agents tab. The one exception worth naming is
the **label** at Full detail — that is the first line of your own prompt, which
Claude Code stores as the session summary, and it is the only string in a message
that came from something you typed.

**Quiet period** (default 300 s) is per agent, per trigger. A session that
stalls, resumes and stalls again messages you once, not five times. Set it to 0
to be told every time.

**Behaviour worth knowing:**

- **Nothing is sent for history.** The first poll after launch only establishes a
  baseline, and nothing is sent while the cold-start backlog is still indexing —
  otherwise starting the app would announce several hundred old sessions at once.
- **A session that merely comes into view is not an event.** It has to be seen in
  one state and then change.
- **Claude subagents are ignored.** A subagent has no permission prompt of its
  own (its parent gets those) and its returning is an internal step, not
  something you act on.
- **Sending never blocks the app.** Messages go onto a small queue and a
  background thread does the talking. If Slack is unreachable the messages are
  dropped after a 30-second pause rather than retried — a monitor that stopped
  monitoring because a chat service was down would be worse than useless.
- **The webhook URL is a credential.** Anyone holding it can post to that
  channel. It is masked in the Settings field (press **show** when pasting),
  never written to a log, and never included in an error message. It is stored in
  plain text in `config.json` under `%LOCALAPPDATA%`, which is readable by your
  Windows account — so treat that file as a secret, and revoke the webhook in
  Slack if it leaks.

---

## 9. Limitations — how far to trust each number

The honest part. Nothing here is hidden in the code; it is all consequence of
what the underlying data does and does not contain.

### 9.1 Cost is an estimate, not an invoice

- **Rates are first-party.** A session that actually ran on Bedrock, Vertex or
  another partner platform is priced approximately, because those are billed
  separately.
- **Unpriced models show $0.00.** Their tokens are still counted. In your data
  this currently affects `gpt-5.6-luna`, `gpt-5.6-sol` and `codex-auto-review`
  (newer than the credit table), plus Claude Code's internal `<synthetic>`
  messages. The *By model* panel names them so the gap is visible rather than
  silent. Adding a rate is a one-line change in `CODEX_CREDIT_RATES` /
  `ANTHROPIC_PRICES` in `observer/pricing.py`.
- **Discounts, plan allowances, subscriptions and free tiers are not modelled.**
  If your Codex usage is covered by a business plan, the dollar figure is a
  notional list price, not what you were charged.
- If a Claude response omits the cache-write tier split, the whole write is
  priced in the cheaper 5-minute bucket — so the estimate errs **low**.

Use it to compare sessions, projects and models, and to spot a runaway. Do not
reconcile it against a bill.

### 9.2 It only sees these two CLIs, on this machine

Everything comes from local files. It therefore does **not** know about:

- Claude or ChatGPT usage in a browser, desktop app, or on another machine
- API calls your own code makes
- agents running in a container, VM, WSL or on a remote host
- anything a runtime does not write to disk

"All-time" means *all the session logs present on this machine now*. Clearing
`~/.claude/projects` or `~/.codex/sessions` erases history from this view too.

### 9.3 Resource numbers have real gaps

- **Subagents have no separately measurable footprint.** They run inside their
  parent's process. They show the parent's pid for context but report **zero**
  CPU and memory, and only the record that owns a process contributes to totals
  — otherwise one process would be counted many times.
- **Codex in VS Code runs one shared `app-server`** for every Codex thread. Its
  CPU and memory appear once on its own row and cannot be attributed to a
  specific thread. Per-thread liveness is therefore **inferred from log recency
  (15 minutes)**, not measured — a thread quiet for longer reads as `Ended` even
  if its host is running.
- **CPU is summed across cores.** 400% means four cores busy. The header tile
  shows the machine-wide figure beside it.
- **The first CPU reading after launch is 0%** — a percentage needs two samples.
- **Thread counts can lag up to 10 seconds.** Sampling them more often cost more
  than everything else in a poll put together, so they are refreshed on a slow
  cadence.
- **A process you cannot query shows an unknown working directory**, which means
  it may not be matched to its session.

### 9.4 Matching a session to a process is a heuristic

The join key is the **working directory**. It is not unique: two sessions in the
same folder are separated by which was active most recently, and the youngest
matching process wins. This is right almost always, and can attach the wrong pid
in the unusual case of several sessions started in one directory.

A session with no matching process is declared `Ended` after 30 seconds of quiet
— the grace period exists because a process can briefly vanish from one scan
while its log is still being written.

### 9.5 Timing and freshness

| thing | granularity |
|---|---|
| new session appears | up to 15 s (the directory listing is cached) |
| state of a live session | one poll (2 s active) |
| a session resuming after more than an hour idle | up to 15 s for the first update, then one poll |
| a finished session's row | frozen once quiet for 3 minutes — its verdict cannot change from time alone |
| thread counts | up to 10 s stale |
| taskbar re-dock | every 10 s |
| an append larger than 32 MB | folded in across several polls |

The odd one out is the third row. Finding session files means walking a few
hundred paths, which costs ~54 ms, so that walk is cached for 15 seconds. Files
touched in the last hour are re-checked on *every* poll — a live session keeps
its own timestamp current, so it stays in that set for as long as it stays
live — but a session that has been idle for hours is not re-checked until the
walk refreshes. Resume one and its first update can be 15 seconds late; after
that it is live like any other.

**"Last seen" is the log file's modification time**, which is the most reliable
signal available — but it means an agent whose runtime buffers writes looks
quieter than it is.

**"Today" and "this hour"** are computed from hourly buckets kept in UTC and
mapped to your local calendar day. A session spanning midnight is split
correctly, but a bucket is the smallest unit — sub-hour precision is not
available for historical data.

### 9.6 Token rate

The **Token rate** tile is an average over the current clock hour, not an
instantaneous reading. It is derived from the logs' own hour buckets so it
survives a restart and is not distorted by indexing progress. Expect it to move
slowly, and to read low early in a new hour.

### 9.7 State is inferred from the tail of a log

There is no API that reports "this agent is thinking". State is derived from the
last entries written:

- `Tool` means the last thing recorded was a tool call with no result yet. If the
  tool is genuinely slow, that is accurate; if the agent died mid-call, the row
  becomes `Idle (stalled)` after 3 minutes rather than noticing immediately.
- `Blocked` is detected from a recorded permission denial. A prompt still waiting
  on screen may not be recorded until you answer it, so **Blocked can lag** —
  treat it as "was blocked", not a live doorbell.
- A **subagent** that stopped with `end_turn` is reported `Ended`, because a
  subagent never waits for a human. It has returned its result.

### 9.8 Charts and history

Resource charts start empty at launch and build up — there is no persisted
resource history. Token and cost history *is* persisted, but only at hourly
granularity and only for sessions whose logs still exist.

The **CPU by agent** chart shows at most 8 agents individually; the rest fold
into one "Other" line.

### 9.9 Platform

Windows only in practice. The fast process enumeration and the taskbar docking
use Win32; both fall back gracefully (psutil, and a floating strip), but mini
mode has no taskbar slot on a **vertical or auto-hidden taskbar** and will float
bottom-right instead. Without `psutil` the app still shows state, tokens and
cost, and reports that resource data is unavailable.

### 9.10 Privacy

The app reads session logs but **only stores metadata** — token counts, model
ids, paths, timestamps, tool names. Conversation content is never extracted,
cached or displayed.

One thing to know: **screenshots of this app are not neutral.** The Agents tab
shows absolute paths, project names, git branches and session ids, and the header
shows real spend. The committed `docs/*.png` were generated from synthetic demo
data (`.\run.ps1 -Demo`) for exactly that reason — yours will not be. Check
before sharing them or pushing to a public remote.

Nothing is sent anywhere unless you turn on **Slack notifications** ([8.1](#81-slack-notifications))
and paste a webhook URL. There is no telemetry, no update check, and no other
outbound connection.

### 9.11 Notifications are best-effort

They are derived from the same polled data as everything else, so they inherit
its limits:

- **A transition between two polls is invisible.** If an agent hits a permission
  prompt and you answer it within one poll interval, no message is sent — the app
  never saw the blocked state. Nothing is queued retroactively.
- **"Finished" means the log says the turn ended**, which is the same inference
  the Agents tab makes ([9.7](#97-state-is-inferred-from-the-tail-of-a-log)). An
  agent that exited mid-turn, or whose runtime buffers writes, can be misread.
- **A stalled agent is a guess.** Three minutes of silence mid-tool is treated as
  stalled, but a genuinely long `npm install` looks identical to a hung one.
- **Messages can be dropped, silently by design.** If Slack is unreachable, the
  queue is discarded rather than retried. Do not build a workflow that assumes
  every event produces a message.
- **Restarting the app resets the baseline.** Whatever changed while it was
  closed is not announced.

---

## 10. Troubleshooting

**"No agents at all."** Check the paths in Settings → Data sources exist. If
you use a non-default `CLAUDE_CONFIG_DIR` or `CODEX_HOME`, the app follows those
environment variables — make sure they are set for the account running it.

**"An agent I'm using isn't listed."** New sessions can take up to 15 seconds to
appear. Press `F5` to force a poll.

**"CPU and RAM show `-` for a row."** No process could be attributed to it. That
is expected for subagents, for Codex threads (their host has its own row), and
for ended sessions.

**"Cost looks too low."** Some model in play has no published rate — check the
*By model* panel for a named exception.

**"First launch felt slow."** It was indexing history. Lower *Cold index budget*
to spread the work over more polls, or just wait a few seconds.

**"The window shrank on its own."**  That is *Shrink when buried*: less than 20%
of it was visible and it did not have focus for 4 seconds. Double-click the strip
to restore it, or turn the setting off.

**"The strip vanished."** It has no taskbar button and no alt-tab entry by
design. Use the tray icon → *Show window*, or `Ctrl+M`. It also re-parks itself
bottom-right rather than staying somewhere unreachable.

**"The strip is in the wrong place."** It follows the taskbar every 10 seconds.
If the taskbar is auto-hidden or covered by a fullscreen app there is no slot;
the strip keeps its intent and re-docks when the bar comes back.

**"The taskbar feels sluggish."** The app times its own calls into
`explorer.exe`; after three slow ones it stops re-docking and stops rewriting the
tray tooltip, then resumes on its own once the shell is responsive.

**"The Slack test message worked but I never get real ones."** The two triggers
only fire on a *change* between polls. Nothing is sent for sessions that were
already in that state when the app started, nothing while the first-launch
indexing is still running, and nothing for Claude subagents. If an agent blocks
and you answer the prompt within a poll interval, there was no transition to see.
Also check **Quiet period** — the same agent will not message twice for the same
trigger inside it.

**"The test message failed."** The status line next to the button reports Slack's
own words. `404 no_service` means the webhook was deleted or the app was removed
from the workspace — create a new one. `invalid_payload` is a bug; please report
it. `could not reach Slack` is a network problem: the app makes a plain HTTPS
POST, honouring `HTTPS_PROXY`/`HTTP_PROXY` if set and otherwise the proxy in
Windows Internet Settings. On a corporate network, `hooks.slack.com` may simply
be blocked.

**"It says `CERTIFICATE_VERIFY_FAILED ... not marked critical`"** — or it says
*"Delivered, but TLS on this network is being inspected"*. Your network decrypts
and re-signs HTTPS with a corporate CA, and that CA's certificate does not mark
its `basicConstraints` extension critical, which RFC 5280 §4.2.1.9 requires.
Python 3.13 enabled OpenSSL's strict conformance checking by default, so it
refuses the chain — while browsers on the same machine work fine, because Windows
CryptoAPI does not enforce that rule.

The app handles this: it tries strictly first, and only if that fails with a
certificate error does it retry with **that one conformance check** relaxed and
chain building allowed to stop at a certificate in your trust store that is not
a self-signed root (`VERIFY_X509_PARTIAL_CHAIN`, which is how most corporate
appliances install their CA). The chain must still be trusted by your machine's
certificate store, the hostname must still match, and the dates must still be
valid — so the retry can only ever succeed for a CA your administrator already
installed. Nothing untrusted, expired or misnamed gets through either way.

It tells you when this happens, and names the CA, because the consequence is
real: **whoever operates that proxy can read your notifications.** If that
matters for the content you are sending, drop the detail level to *Numbers only*
([§8.1](#81-slack-notifications)), or ask whoever runs the appliance to reissue
its CA with `basicConstraints` marked critical — which fixes it for every Python
3.13 tool on the network, not just this one.

**Starting over.** Delete `%LOCALAPPDATA%\agent_observer\` — settings and cache
both rebuild. Nothing in your agent logs is touched. Note that this deletes your
saved webhook URL too.

---

## 11. FAQ

**Does it slow my machine down?** Measured at **0.55% of an 8-core machine** with
the window open and an agent working, and **0.075%** in the tray, with zero disk
writes in a steady state. Full figures in [README → Footprint](README.md#footprint).

**Does it send anything anywhere?** Not unless you ask it to. There is no
telemetry and no update check, and it never calls a model provider. Two features
make network calls, both off by default: polling Ollama on localhost, and
[Slack notifications](#81-slack-notifications) — the only one that leaves the
machine, and only to the webhook URL you supply.

**What exactly goes into a Slack message?** Metadata only — the same fields the
Agents tab shows. At *Full* detail: working directory, git branch, session label,
model, session id, pid, tokens, cost. Never message text, tool inputs, tool
results or file contents. Two lower detail levels drop the path, branch and
session id, or identify nothing at all. See [§8.1](#81-slack-notifications).

**Can it stop or control an agent?** No. It is read-only by design.

**Why are token counts in the billions?** They are dominated by cache reads,
which are re-counted every turn and cost a tenth of a fresh input token. A high
cache hit rate is the system working properly.

**Why is one agent showing 300% CPU?** CPU is summed across cores, and includes
the shells and test runners it spawned. Turn off *Include child processes* to see
the agent alone.

**Can I add another agent runtime?** Yes — add a signature to
`DEFAULT_SIGNATURES` in `observer/collectors/processes.py` to have its process
recognised. Reading its tokens needs a collector, like `claude_code.py` and
`codex.py`.
