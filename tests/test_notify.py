"""Slack notifications: which events fire, what the message says, and delivery.

Delivery is tested against a real local HTTP server rather than a mocked
``urlopen`` -- the interesting failures here are HTTP ones (a revoked webhook
returning 404, a hang, a non-2xx body), and a mock would assert nothing about
them.
"""
from __future__ import annotations

import json
import ssl
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import FakeProc

from observer.config import Config
from observer.models import AgentRecord, AgentState, TokenUsage
from observer.notify import events as ev
from observer.notify import messages as msg
from observer.notify import slack as sl
from observer.registry import Snapshot, Totals


# -- helpers -----------------------------------------------------------------
def agent(key="claude-code:s1", state=AgentState.WAITING_INPUT, detail="",
          kind="claude-code", project="web-api", cwd=r"C:\work\web-api",
          branch="feat/orders", model="claude-opus-5", tokens=1_800_000,
          cost=3.20, session="30cbc97d-0fef-7928-6683-6886a260cd0b") -> AgentRecord:
    rec = AgentRecord(key=key, kind=kind, label="Add pagination", state=state,
                      state_detail=detail, cwd=cwd, project=project,
                      git_branch=branch, model=model, effort="xhigh",
                      session_id=session, tokens=TokenUsage(output=tokens),
                      cost_usd=cost, turns=12, tool_calls=34, pid=4242)
    return rec


def snapshot(*agents, indexing=False) -> Snapshot:
    totals = Totals()
    totals.live_agents = len(agents)
    totals.tokens_today = 76_900_000
    totals.cost_today = 56.04
    for a in agents:
        totals.by_state[a.state.value] = totals.by_state.get(a.state.value, 0) + 1
    return Snapshot(agents=list(agents), totals=totals, indexing=indexing)


# -- which events fire -------------------------------------------------------
def test_first_snapshot_never_notifies():
    """Launching must not announce hundreds of historical sessions."""
    watcher = ev.EventWatcher()
    assert watcher.primed is False
    out = watcher.observe(snapshot(
        agent(state=AgentState.BLOCKED, detail="permission denied"),
        agent(key="claude-code:s2", state=AgentState.WAITING_INPUT),
    ))
    assert out == []
    assert watcher.primed is True


def test_blocked_transition_fires_once():
    watcher = ev.EventWatcher()
    watcher.observe(snapshot(agent(state=AgentState.TOOL, detail="Bash")))
    out = watcher.observe(snapshot(
        agent(state=AgentState.BLOCKED, detail="permission denied")))
    assert [e.kind for e in out] == [ev.EventKind.NEEDS_ATTENTION]
    assert out[0].reason == "permission denied"
    # Still blocked next poll: not a new event.
    again = watcher.observe(snapshot(
        agent(state=AgentState.BLOCKED, detail="permission denied")))
    assert again == []


def test_stalled_counts_as_needing_attention():
    watcher = ev.EventWatcher()
    watcher.observe(snapshot(agent(state=AgentState.TOOL, detail="Bash")))
    out = watcher.observe(snapshot(
        agent(state=AgentState.IDLE, detail="Bash (stalled)")))
    assert [e.kind for e in out] == [ev.EventKind.NEEDS_ATTENTION]


def test_plain_idle_is_not_attention():
    watcher = ev.EventWatcher()
    watcher.observe(snapshot(agent(state=AgentState.TOOL, detail="Bash")))
    out = watcher.observe(snapshot(
        agent(state=AgentState.IDLE, detail="no response yet")))
    assert out == []


def test_finished_fires_when_work_becomes_waiting():
    watcher = ev.EventWatcher()
    watcher.observe(snapshot(agent(state=AgentState.THINKING)))
    out = watcher.observe(snapshot(
        agent(state=AgentState.WAITING_INPUT, detail="awaiting prompt")))
    assert [e.kind for e in out] == [ev.EventKind.FINISHED]


def test_waiting_all_along_does_not_fire():
    """Only a transition out of work counts; a session that was already idle
    when the app started is not news."""
    watcher = ev.EventWatcher()
    watcher.observe(snapshot(agent(state=AgentState.WAITING_INPUT)))
    assert watcher.observe(snapshot(agent(state=AgentState.WAITING_INPUT))) == []


def test_nothing_fires_while_indexing():
    """During cold start sessions appear in batches; their states are not
    transitions, they are just now visible."""
    watcher = ev.EventWatcher()
    watcher.observe(snapshot(agent(state=AgentState.TOOL)))
    out = watcher.observe(snapshot(
        agent(state=AgentState.BLOCKED, detail="permission denied"),
        indexing=True))
    assert out == []


def test_a_newly_seen_agent_waits_a_poll():
    """A session that has only just come into view has not transitioned."""
    watcher = ev.EventWatcher()
    watcher.observe(snapshot(agent(key="other", state=AgentState.WAITING_INPUT)))
    first = watcher.observe(snapshot(
        agent(key="other", state=AgentState.WAITING_INPUT),
        agent(key="new", state=AgentState.BLOCKED, detail="permission denied")))
    assert first == []
    # It is remembered, so a real transition afterwards does fire.
    second = watcher.observe(snapshot(
        agent(key="other", state=AgentState.WAITING_INPUT),
        agent(key="new", state=AgentState.TOOL, detail="Bash")))
    third = watcher.observe(snapshot(
        agent(key="other", state=AgentState.WAITING_INPUT),
        agent(key="new", state=AgentState.BLOCKED, detail="permission denied")))
    assert second == []
    assert [e.kind for e in third] == [ev.EventKind.NEEDS_ATTENTION]


def test_subagents_are_ignored():
    """A subagent has no permission prompt of its own, and its returning is an
    internal step of the parent's turn."""
    watcher = ev.EventWatcher()
    watcher.observe(snapshot(
        agent(key="claude-subagent:a", kind="claude-subagent",
              state=AgentState.THINKING)))
    out = watcher.observe(snapshot(
        agent(key="claude-subagent:a", kind="claude-subagent",
              state=AgentState.WAITING_INPUT)))
    assert out == []


def test_cooldown_suppresses_a_flapping_session():
    watcher = ev.EventWatcher(cooldown_seconds=300.0)
    watcher.observe(snapshot(agent(state=AgentState.TOOL)))
    t0 = 1000.0
    first = watcher.observe(snapshot(
        agent(state=AgentState.BLOCKED, detail="denied")), now=t0)
    assert len(first) == 1
    # unblocks, blocks again a minute later -> inside the cooldown
    watcher.observe(snapshot(agent(state=AgentState.TOOL)), now=t0 + 30)
    second = watcher.observe(snapshot(
        agent(state=AgentState.BLOCKED, detail="denied")), now=t0 + 60)
    assert second == []
    # ...and allowed again once the cooldown has passed
    watcher.observe(snapshot(agent(state=AgentState.TOOL)), now=t0 + 400)
    third = watcher.observe(snapshot(
        agent(state=AgentState.BLOCKED, detail="denied")), now=t0 + 500)
    assert len(third) == 1


# -- what the message says ---------------------------------------------------
def test_full_detail_includes_the_actionable_specifics():
    watcher = ev.EventWatcher()
    event = ev.AgentEvent(ev.EventKind.NEEDS_ATTENTION,
                          agent(state=AgentState.BLOCKED, detail="permission denied"),
                          reason="permission denied", totals=Totals())
    text = msg.build_text(event, "full")
    assert "needs attention" in text
    assert r"C:\work\web-api" in text
    assert "feat/orders" in text
    assert "30cbc97d" in text
    assert "Opus 5" in text
    assert "$3.20" in text
    assert text.startswith(":warning: *Agent needs attention* — permission denied")


def test_finished_heading_does_not_repeat_itself():
    """The state detail of a waiting session restates the heading's own tail."""
    event = ev.AgentEvent(ev.EventKind.FINISHED,
                          agent(state=AgentState.WAITING_INPUT,
                                detail="awaiting prompt"),
                          reason="awaiting prompt", totals=Totals())
    head = msg.build_text(event, "full").split("\n")[0]
    assert head == ":white_check_mark: *Agent finished a turn* — waiting for you"
    assert head.count("—") == 1


@pytest.mark.parametrize("detail", ["brief", "numbers"])
def test_reduced_detail_never_leaks_a_path_or_session_id(detail):
    event = ev.AgentEvent(ev.EventKind.FINISHED, agent(), totals=Totals())
    text = msg.build_text(event, detail)
    assert r"C:\work" not in text
    assert "30cbc97d" not in text
    assert "feat/orders" not in text


def test_brief_keeps_the_project_but_numbers_does_not():
    event = ev.AgentEvent(ev.EventKind.FINISHED, agent(), totals=Totals())
    assert "web-api" in msg.build_text(event, "brief")
    assert "web-api" not in msg.build_text(event, "numbers")


def test_unknown_detail_level_falls_back_to_full():
    event = ev.AgentEvent(ev.EventKind.FINISHED, agent(), totals=Totals())
    assert msg.build_text(event, "nonsense") == msg.build_text(event, "full")


def test_payload_has_both_text_and_blocks():
    event = ev.AgentEvent(ev.EventKind.FINISHED, agent(), totals=Totals())
    payload = msg.build_payload(event)
    assert payload["text"]
    assert payload["blocks"][0]["text"]["type"] == "mrkdwn"
    # Must be JSON-serialisable -- it goes on the wire as-is.
    json.dumps(payload)


def test_no_message_ever_carries_conversation_content():
    """The app never extracts message content; the notifier must not either."""
    rec = agent()
    rec.note = "runs inside the parent process"
    for detail in msg.DETAIL_LEVELS:
        for kind in (ev.EventKind.NEEDS_ATTENTION, ev.EventKind.FINISHED):
            text = msg.build_text(ev.AgentEvent(kind, rec, totals=Totals()), detail)
            assert "(demo prompt)" not in text
            assert "stdout" not in text


def test_webhook_url_is_redacted_for_display():
    url = "https://hooks.slack.com/services/T00000000/B00000000/abcdefghijklmnop"
    shown = msg.redact(url)
    assert "abcdefghijklmnop" not in shown
    assert "hooks.slack.com" not in shown
    assert msg.redact("") == "(not set)"


# -- delivery ----------------------------------------------------------------
class _Handler(BaseHTTPRequestHandler):
    received: list = []
    status = 200
    body = b"ok"
    delay = 0.0

    def do_POST(self):                                   # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        _Handler.received.append(json.loads(raw.decode("utf-8")))
        if _Handler.delay:
            time.sleep(_Handler.delay)
        self.send_response(_Handler.status)
        self.send_header("Content-Length", str(len(_Handler.body)))
        self.end_headers()
        self.wfile.write(_Handler.body)

    def log_message(self, *_args):                       # silence the test log
        return


@pytest.fixture
def webhook():
    _Handler.received = []
    _Handler.status = 200
    _Handler.body = b"ok"
    _Handler.delay = 0.0
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/services/T0/B0/token"
    yield url, _Handler
    server.shutdown()
    server.server_close()


def test_send_now_posts_and_reports_success(webhook, monkeypatch):
    url, handler = webhook
    # The real check requires hooks.slack.com; the local server stands in for it.
    monkeypatch.setattr(sl, "looks_like_webhook", lambda u: bool(u))
    sender = sl.SlackSender(url)
    ok, error = sender.send_now({"text": "hello"})
    assert ok, error
    assert handler.received == [{"text": "hello"}]


def test_send_now_reports_an_http_failure(webhook, monkeypatch):
    url, handler = webhook
    handler.status = 404
    handler.body = b"no_service"
    monkeypatch.setattr(sl, "looks_like_webhook", lambda u: bool(u))
    ok, error = sl.SlackSender(url).send_now({"text": "hi"})
    assert ok is False
    assert "404" in error
    # Slack's own words are the useful part of the message.
    assert "no_service" in error


# Deliberately not shaped like a real webhook: a plausible-looking one here
# would be flagged by every secret scanner that ever reads this repo.
FAKE_TOKEN = "not-a-real-token-only-for-this-test"
SECRET_URL = "https://hooks.slack.com/services/EXAMPLE/EXAMPLE/" + FAKE_TOKEN


def test_errors_never_contain_the_webhook_url(monkeypatch):
    """The URL is a credential; an error string reaches the UI and last_error.

    The exception is made to carry the URL in its own text -- the worst case,
    and the one thing this class cannot control, since the message comes from
    somewhere else. Scrubbing has to happen on the way out.
    """
    sender = sl.SlackSender(SECRET_URL)

    def leaky(*_a, **_kw):
        raise urllib.error.URLError(f"connection refused for {SECRET_URL}")

    monkeypatch.setattr(sl.urllib.request, "urlopen", leaky)
    ok, error = sender._post({"text": "x"})
    assert ok is False
    assert FAKE_TOKEN not in error
    assert SECRET_URL not in error
    assert "could not reach Slack" in error          # still says something useful


def test_a_leaked_url_is_scrubbed_from_last_error_too(webhook, monkeypatch):
    """last_error is displayed, so the queue path must scrub as well."""
    sender = sl.SlackSender(SECRET_URL)

    def leaky(*_a, **_kw):
        raise OSError(f"tls handshake failed: {SECRET_URL}")

    monkeypatch.setattr(sl.urllib.request, "urlopen", leaky)
    sender.start()
    assert sender.send({"text": "x"}) is True
    for _ in range(100):
        if sender.failed:
            break
        time.sleep(0.02)
    sender.stop()
    assert sender.failed == 1
    assert FAKE_TOKEN not in (sender.last_error or "")


def test_a_malformed_url_does_not_kill_the_sender(monkeypatch):
    """looks_like_webhook() lets a bad port through; ValueError must be caught."""
    sender = sl.SlackSender("https://hooks.slack.com/services/T0/B0/tok"
                            + "e" * 40)

    def bad(*_a, **_kw):
        raise ValueError("nonnumeric port: 'x'")

    monkeypatch.setattr(sl.urllib.request, "urlopen", bad)
    ok, error = sender._post({"text": "x"})
    assert ok is False
    assert "bad webhook URL" in error


def test_a_missing_url_is_refused_without_a_request():
    sender = sl.SlackSender("")
    assert sender.send({"text": "x"}) is False
    assert "webhook URL" in (sender.last_error or "")
    ok, error = sender.send_now({"text": "x"})
    assert ok is False and "hooks.slack.com" in error


def test_queued_send_delivers_on_the_background_thread(webhook, monkeypatch):
    url, handler = webhook
    monkeypatch.setattr(sl, "looks_like_webhook", lambda u: bool(u))
    sender = sl.SlackSender(url)
    assert sender.send({"text": "queued"}) is True
    deadline = time.time() + 10
    while time.time() < deadline and not handler.received:
        time.sleep(0.05)
    sender.stop()
    assert handler.received == [{"text": "queued"}]
    assert sender.sent == 1


def test_send_does_not_block_the_caller(webhook, monkeypatch):
    """A poll must never wait on Slack. The server here is deliberately slow."""
    url, handler = webhook
    handler.delay = 2.0
    monkeypatch.setattr(sl, "looks_like_webhook", lambda u: bool(u))
    sender = sl.SlackSender(url)
    started = time.perf_counter()
    for i in range(5):
        sender.send({"text": f"m{i}"})
    elapsed = time.perf_counter() - started
    sender.stop(timeout=0.1)
    assert elapsed < 0.5, f"send() blocked for {elapsed:.2f}s"


def test_queue_is_bounded_and_drops_oldest(monkeypatch):
    monkeypatch.setattr(sl, "looks_like_webhook", lambda u: bool(u))
    sender = sl.SlackSender("http://127.0.0.1:1/never")
    # Never start the worker, so nothing drains the queue.
    for i in range(sl.MAX_QUEUED + 10):
        sender._queue.put_nowait({"text": f"m{i}"}) if not sender._queue.full() \
            else sender.send({"text": f"m{i}"})
    assert sender._queue.qsize() <= sl.MAX_QUEUED
    assert sender.dropped > 0


def test_looks_like_webhook_rejects_obvious_mistakes():
    assert sl.looks_like_webhook(
        "https://hooks.slack.com/services/T00000000/B00000000/abcdefghijkl") is True
    for bad in ("", None, "hooks.slack.com/services/x",
                "http://hooks.slack.com/services/x",
                "https://example.com/webhook", "https://hooks.slack.com/"):
        assert sl.looks_like_webhook(bad) is False, bad


# -- engine integration ------------------------------------------------------
def _engine(tmp_path, store, **cfg_kwargs):
    from observer.engine import Engine

    cfg = Config(cold_budget_seconds=30.0, **cfg_kwargs)
    engine = Engine(cfg, store=store)
    engine.claude.projects_dir = tmp_path / "projects"
    engine.codex.sessions_dir = tmp_path / "codex"
    engine.procs.scan = lambda: []
    engine.procs.system_sample = lambda: {}
    return engine


def test_engine_runs_the_watcher_even_with_slack_off(tmp_path, store):
    """So that switching Slack on mid-session does not then replay a backlog of
    transitions nobody was listening for."""
    engine = _engine(tmp_path, store, slack_enabled=False)
    engine.poll()
    assert engine.events.primed is True
    sent = []
    engine.slack.send = lambda payload: sent.append(payload) or True
    engine.poll()
    assert sent == []
    engine.close()


def test_engine_sends_when_enabled(tmp_path, store):
    engine = _engine(tmp_path, store, slack_enabled=True,
                     slack_webhook_url="https://hooks.slack.com/services/T/B/tok")
    sent = []
    engine.slack.send = lambda payload: sent.append(payload) or True

    engine.poll()                                   # primes the watcher
    # Feed a transition directly: the collectors are empty in this fixture.
    working = agent(state=AgentState.TOOL, detail="Bash")
    blocked = agent(state=AgentState.BLOCKED, detail="permission denied")
    engine.events.observe(snapshot(working))
    engine._notify(snapshot(blocked))
    assert len(sent) == 1
    assert "needs attention" in sent[0]["text"]
    engine.close()


def test_engine_respects_the_per_event_switches(tmp_path, store):
    engine = _engine(tmp_path, store, slack_enabled=True,
                     slack_webhook_url="https://hooks.slack.com/services/T/B/tok",
                     slack_notify_attention=False, slack_notify_finished=True)
    sent = []
    engine.slack.send = lambda payload: sent.append(payload) or True
    engine.poll()
    engine.events.observe(snapshot(agent(state=AgentState.TOOL)))
    engine._notify(snapshot(agent(state=AgentState.BLOCKED, detail="denied")))
    assert sent == [], "attention was switched off"

    engine.events.observe(snapshot(agent(state=AgentState.THINKING)))
    engine._notify(snapshot(agent(state=AgentState.WAITING_INPUT)))
    assert len(sent) == 1
    assert "finished" in sent[0]["text"]
    engine.close()


def test_a_slack_failure_does_not_break_polling(tmp_path, store):
    """A monitoring app that stops monitoring because a chat service is down
    would be worse than useless."""
    engine = _engine(tmp_path, store, slack_enabled=True,
                     slack_webhook_url="https://hooks.slack.com/services/T/B/tok")

    def explode(_payload):
        raise OSError("slack is on fire")

    engine.slack.send = explode
    engine.poll()
    engine.events.observe(snapshot(agent(state=AgentState.TOOL)))
    with pytest.raises(OSError):
        engine._notify(snapshot(agent(state=AgentState.BLOCKED, detail="denied")))
    # The engine itself is unharmed and keeps polling.
    assert engine.poll().totals is not None
    engine.close()


def test_slack_settings_round_trip(tmp_path, monkeypatch):
    from observer import paths

    monkeypatch.setattr(paths, "cache_dir", lambda: tmp_path)
    Config(slack_enabled=True,
           slack_webhook_url="https://hooks.slack.com/services/T/B/tok",
           slack_notify_attention=False, slack_detail="brief",
           slack_cooldown_seconds=90.0).save()
    again = Config.load()
    assert again.slack_enabled is True
    assert again.slack_notify_attention is False
    assert again.slack_detail == "brief"
    assert again.slack_cooldown_seconds == 90.0


def test_slack_is_off_by_default():
    cfg = Config()
    assert cfg.slack_enabled is False
    assert cfg.slack_webhook_url == ""


# -- corporate TLS interception -----------------------------------------------
# A network that inspects HTTPS re-signs it with an appliance CA, and those CAs
# routinely fail the RFC-5280 conformance checks Python 3.13 enabled by default.
# The user sees only CERTIFICATE_VERIFY_FAILED while every browser on the same
# machine works. One retry gets the message through; hiding *why* would not be
# acceptable, so tls_note is asserted here too.
#
# The two verify flags are read through getattr: they are _ssl constants, so an
# interpreter built against an OpenSSL without them has no attribute at all,
# and a bare ssl.VERIFY_X509_STRICT would turn this into an AttributeError.
VERIFY_X509_STRICT = getattr(ssl, "VERIFY_X509_STRICT", 0)
VERIFY_X509_PARTIAL_CHAIN = getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
def cert_error() -> ssl.SSLCertVerificationError:
    exc = ssl.SSLCertVerificationError(
        1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Basic "
           "Constraints of CA cert not marked critical (_ssl.c:1032)")
    exc.verify_code = 79
    exc.verify_message = "Basic Constraints of CA cert not marked critical"
    return exc


class _Resp:
    status = 200

    def read(self, _n=None):
        return b"ok"

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def fake_urlopen(strict_fails=True, relaxed_fails=False):
    """Stand in for urlopen, distinguishing the strict call from the retry."""
    calls = []

    def opener(request, timeout=None, context=None):
        calls.append("relaxed" if context is not None else "strict")
        broken = relaxed_fails if context is not None else strict_fails
        if broken:
            raise urllib.error.URLError(cert_error())
        return _Resp()

    opener.calls = calls
    return opener


def test_relaxed_context_drops_only_the_conformance_check():
    # CI on 3.12 went red on this while 3.13 stayed green: create_default_context
    # sets neither flag before 3.13, so a bare "assert ctx.verify_flags & ..."
    # was really asserting the interpreter version. slack.py sets them itself now.
    ctx = sl._relaxed_context()
    if VERIFY_X509_STRICT:
        assert not (ctx.verify_flags & VERIFY_X509_STRICT)
    # Everything that actually authenticates the peer stays on.
    assert ctx.verify_mode is ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
    if VERIFY_X509_PARTIAL_CHAIN:
        # 3.13 sets this in create_default_context, 3.12 does not; the retry must
        # behave the same on both, so slack.py sets it itself.
        assert ctx.verify_flags & VERIFY_X509_PARTIAL_CHAIN


def test_a_cert_failure_is_retried_once_and_reported(monkeypatch):
    sender = sl.SlackSender(SECRET_URL)
    monkeypatch.setattr(sender, "_peer_issuer", lambda: "Example Proxy CA")
    opener = fake_urlopen()
    monkeypatch.setattr(sl.urllib.request, "urlopen", opener)

    ok, error = sender._post({"text": "x"})
    assert ok and error == ""
    assert opener.calls == ["strict", "relaxed"], "exactly one retry"
    assert "Example Proxy CA" in sender.tls_note
    assert "still verified" in sender.tls_note


def test_the_retry_does_not_deliver_twice(monkeypatch):
    """A handshake failure means the payload was never sent, so retrying is
    safe -- but only one delivery may reach the server."""
    delivered = []
    sender = sl.SlackSender(SECRET_URL)
    monkeypatch.setattr(sender, "_peer_issuer", lambda: "CA")

    def opener(request, timeout=None, context=None):
        if context is None:
            raise urllib.error.URLError(cert_error())
        delivered.append(request.data)
        return _Resp()

    monkeypatch.setattr(sl.urllib.request, "urlopen", opener)
    assert sender._post({"text": "once"})[0] is True
    assert len(delivered) == 1


def test_a_plain_connection_failure_is_not_retried(monkeypatch):
    """Only a certificate problem justifies relaxing anything."""
    sender = sl.SlackSender(SECRET_URL)
    calls = []

    def opener(request, timeout=None, context=None):
        calls.append(context)
        raise urllib.error.URLError(ConnectionRefusedError(61, "refused"))

    monkeypatch.setattr(sl.urllib.request, "urlopen", opener)
    ok, error = sender._post({"text": "x"})
    assert ok is False
    assert calls == [None], "a refused connection must not be retried"
    assert sender.tls_note == ""
    assert "could not reach Slack" in error


def test_if_the_retry_also_fails_the_strict_error_is_reported(monkeypatch):
    sender = sl.SlackSender(SECRET_URL)
    opener = fake_urlopen(strict_fails=True, relaxed_fails=True)
    monkeypatch.setattr(sl.urllib.request, "urlopen", opener)
    ok, error = sender._post({"text": "x"})
    assert ok is False
    assert "CERTIFICATE_VERIFY_FAILED" in error
    assert sender.tls_note == "", "nothing was delivered, so claim nothing"


def test_a_clean_network_never_mentions_interception(webhook, monkeypatch):
    url, _handler = webhook
    monkeypatch.setattr(sl, "looks_like_webhook", lambda u: bool(u))
    sender = sl.SlackSender(url)
    assert sender.send_now({"text": "x"})[0] is True
    assert sender.tls_note == ""
