# Security

## Reporting a vulnerability

Please report privately via
[GitHub security advisories](https://github.com/jinypia/agent_observer/security/advisories/new)
rather than opening a public issue. A first response should come within a week.

When reporting, describe the class of problem and how to reproduce it. **Do not
include real session logs** — see below for why.

## What this app touches

Worth knowing when judging the impact of a finding:

- **It reads your agent session logs.** `~/.claude/projects` and
  `~/.codex/sessions` contain complete conversations, the contents of files the
  agents read, shell output, and anything ever pasted into a prompt — including
  secrets. This is the most sensitive data the app comes near.
- **It only ever reads them.** Nothing here writes to, moves or deletes an agent
  log, and the uninstaller does not touch those directories either.
- **It extracts metadata only.** Token counts, model ids, timestamps, tool
  names, working directory paths, git branch. Message and tool-result *content*
  is never parsed out, cached, displayed or written anywhere. The index at
  `%LOCALAPPDATA%\agent_observer\index.db` holds aggregates and byte offsets.
- **It makes no network calls by default.** No telemetry, no update check, no
  model provider. There are exactly two exceptions, both opt-in and both off
  until you turn them on in Settings:
  - polling a local Ollama endpoint (`http://localhost:11434`) — stays on the
    machine;
  - **Slack notifications**, the only feature that sends anything off the
    machine. An HTTPS POST to the Incoming Webhook URL you supply, containing the
    metadata described above (at *Full* detail: working directory, git branch,
    session id, model, token counts and cost) and never message or tool-result
    content. Two triggers, both requiring a state change between polls. Three
    detail levels let you reduce what is included; see `USER_MANUAL.md` §8.1.
- **It relaxes one TLS conformance check, and only after a failure.** On a
  network that inspects HTTPS, the re-signing CA often fails the RFC-5280 checks
  Python 3.13 enabled by default. The sender retries once with
  `VERIFY_X509_STRICT` cleared and `VERIFY_X509_PARTIAL_CHAIN` set (so chain
  building may end at a trust-store certificate that is not a self-signed root,
  which is how most appliance CAs are installed) — chain trust, hostname and
  expiry all still enforced, so the retry can only succeed for a CA already in
  the machine's trust store — and reports that it did, naming the CA. A report
  that verification can be defeated by something *not* in the trust store is in
  scope; the deliberate relaxation of those conformance flags is not.
- **It stores one credential.** The Slack webhook URL is saved in plain text in
  `%LOCALAPPDATA%\agent_observer\config.json`, readable by your Windows account.
  It is masked in the UI, never written to a log, and deliberately excluded from
  every error message the app can produce — but anyone who can read that file can
  post to your channel. Revoke the webhook in Slack if it leaks. A finding that
  causes this URL to be logged, displayed or transmitted anywhere other than
  Slack is in scope.
- **It runs with your own privileges.** The installer is per-user and needs no
  administrator rights. The app never elevates.
- **It reads the OS process table** to attribute CPU and memory, via
  `psutil` and a `CreateToolhelp32Snapshot` call. It reads process names, parent
  ids, working directories and command lines; it does not inject, hook or modify
  any process, and it cannot stop or control an agent.

## Two things to be careful about yourself

**Screenshots are not neutral.** The Agents tab shows absolute paths, project
names, git branches and session ids; the header shows real spend. Regenerate
images with `--demo` before publishing them anywhere. The screenshots committed
in `docs/` are generated that way for exactly this reason.

**Session logs are not safe to attach to a bug report.** Aggregate numbers, a
description, and the version are almost always enough. If a maintainer genuinely
needs a log sample, they will ask for a redacted excerpt of the specific lines.

## Scope

In scope: anything that leaks session content, writes where it should only read,
escalates privileges, lets a crafted session log cause code execution, or exposes
the configured Slack webhook URL.

Out of scope: the app showing an inaccurate cost estimate (it is documented as an
estimate — see `USER_MANUAL.md` §9), and vulnerabilities in bundled third-party
components, which should go to those projects (see
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)).
