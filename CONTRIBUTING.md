# Contributing

Thanks for looking. This is a small, focused Windows desktop app; the bar for
changes is "does it stay honest about what it knows".

## Getting set up

```powershell
git clone https://github.com/jinypia/agent_observer.git
cd agent_observer
.\run.ps1 -Setup     # creates .venv and installs dependencies
.\run.ps1 -Demo      # see the UI immediately, no agents required
.\run.ps1 -Test      # run the suite
```

You do **not** need Claude Code or Codex installed to work on this — `-Demo`
writes synthetic session logs in the real formats and runs the whole pipeline
against them.

## What this project cares about

Three things run through every design decision here. A change that ignores one
of them is unlikely to be merged even if it works.

**1. Never invent a number.** If a model has no known rate, its cost is `$0.00`
and the UI says so — it is never estimated, extrapolated or silently folded into
a total. If a value cannot be measured (a subagent's CPU, which thread of a
shared Codex host is live), the code says it cannot and explains why, rather than
reporting a plausible guess. See `USER_MANUAL.md` §9 for the full list of things
the app deliberately refuses to claim.

**2. The observer must not disturb what it observes.** Steady-state cost is
around 0.5% of one machine, and there are tests
(`tests/test_performance.py`) that fail if the mechanisms keeping it there are
removed. Before adding per-poll work, measure it. Several obvious-looking
implementations here were 5–70× more expensive than the one that shipped, and
the comments say which and why.

The corollary, learned the hard way: **a cache added for speed must not change
what the app reports.** Caching the directory walk correctly also cached each
file's size along with it, and since `refresh()` decides whether to re-read a log
by comparing its size against the offset already consumed, every live agent's
state silently froze for up to 15 seconds. Every collector test passed, because
they all called `refresh_file(path)` — which stats afresh — and none went through
the cached path the engine actually uses. If you add a cache, add a test that
exercises the caller's path across a change.

**3. Explain the non-obvious in place.** Comments here answer "why is it like
this", not "what does this line do" — usually because the obvious version was
tried and broke something. Please keep that. If you fix a subtle bug, leave a
sentence about what it cost.

## Tests

```powershell
.\run.ps1 -Test                                    # everything
.\.venv\Scripts\python.exe -m pytest tests\test_codex.py -q
.\.venv\Scripts\python.exe -m pytest -k performance -q
```

The suite runs without a display. Eight tests in `tests/test_shutdown.py` drive
real Qt in a subprocess, because the thing they assert is "did the process
actually exit", which cannot be checked in-process.

If you change a parser, add a case with the **real shape** of the data — both
collectors have been bitten by fields that are a dict where a number was
expected, or cumulative where per-turn was assumed.

## Before opening a pull request

- `.\run.ps1 -Test` passes.
- New behaviour has a test. A parser change has a test with realistic data.
- No screenshots or logs containing real paths, project names, session ids or
  spend. `.gitignore` covers the usual cases; regenerate docs images with
  `--demo` if you need to update them.
- If you touched packaging, build it and let the self-test gate run:
  `powershell -ExecutionPolicy Bypass -File packaging\build.ps1`.

## Adding an agent runtime

Two separate pieces, and the first is much easier than the second:

- **Recognise its process** — add a `ProcSignature` to `DEFAULT_SIGNATURES` in
  `observer/collectors/processes.py`. That alone gets you CPU, memory and
  liveness.
- **Read its tokens** — needs a collector. If the runtime writes append-only
  JSONL, subclass `IncrementalJsonlCollector` (`observer/collectors/jsonl.py`)
  and supply `blank_agg()`, `fold()` and `build_record()`; `claude_code.py` and
  `codex.py` are both ~300 lines of exactly that. If it exposes no local
  telemetry, say so in the record's `note` rather than leaving zeros unexplained.

## Reporting bugs

Include the app version (title bar or `--selftest`), what the Agents tab showed,
and what you expected. **Do not paste session logs** — they contain your
conversations, file contents and anything ever pasted into a prompt. The
aggregate numbers are almost always enough.

For anything security-related, see [SECURITY.md](SECURITY.md).
