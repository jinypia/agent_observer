"""Send messages to a Slack incoming webhook, without ever blocking a poll.

An HTTP POST can take seconds, or hang. The poll loop is measured in tens of
milliseconds and drives the whole UI, so nothing here runs on it: ``send()``
drops a payload on a queue and returns, and a daemon thread does the talking.

Failures are logged into ``last_error`` and dropped. A monitoring app that
stopped monitoring because a chat service was down would be worse than useless,
so there is no retry storm and no exception path back into the caller -- only a
bounded queue that discards oldest-first if Slack is unreachable for a while.

The one retry that does exist is for corporate TLS interception; see
``_relaxed_context``.
"""
from __future__ import annotations

import json
import queue
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

TIMEOUT_S = 8.0
# Small on purpose: if we are this far behind, the messages are stale anyway.
MAX_QUEUED = 32
# After a failure, wait before trying the next message rather than hammering.
BACKOFF_S = 30.0

USER_AGENT = "AgentObserver (+https://github.com/jinypia/agent_observer)"


def looks_like_webhook(url: Optional[str]) -> bool:
    """Cheap sanity check, so a typo is caught before a send is attempted."""
    if not url:
        return False
    url = url.strip()
    return url.startswith("https://hooks.slack.com/") and len(url) > 40


def _relaxed_context() -> ssl.SSLContext:
    """A context that verifies everything except OpenSSL's RFC-5280 pedantry.

    Python 3.13 turned on ``VERIFY_X509_STRICT`` and ``VERIFY_X509_PARTIAL_CHAIN``
    by default (``ssl.py``, in ``create_default_context``); 3.12 turns on
    neither. The two flags are therefore set here explicitly instead of being
    inherited, so the retry does the same thing on both interpreters.

    On a network that inspects HTTPS, the re-signing CA is often an appliance
    certificate that predates that strictness -- typically its
    ``basicConstraints`` extension is not marked critical, which RFC 5280
    4.2.1.9 says a conforming CA MUST do. OpenSSL 3.x then refuses the chain
    and the user sees only ``CERTIFICATE_VERIFY_FAILED``, while every browser on
    the same machine works, because Windows CryptoAPI does not enforce that
    rule. ``VERIFY_X509_PARTIAL_CHAIN`` is the other half of the same problem:
    an appliance CA is usually installed in the trust store as an intermediate,
    not a self-signed root, and OpenSSL will only stop chain building at a
    trust-store certificate with that flag on.

    Changing those two flags is *not* disabling verification. The chain must
    still be trusted by the system store, the hostname must still match, and the
    dates must still be valid -- so this can only ever succeed for a CA the
    machine's administrator already installed. Anything genuinely untrusted,
    expired or for the wrong host still fails.

    ``getattr`` because both constants come from ``_ssl``: an interpreter built
    against an OpenSSL that does not define them would raise ``AttributeError``
    here instead of sending the message. 0 means "no such flag to set or clear".
    """
    ctx = ssl.create_default_context()
    strict = getattr(ssl, "VERIFY_X509_STRICT", 0)
    partial_chain = getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
    flags = ctx.verify_flags
    if strict:
        flags &= ~strict
    if partial_chain:
        flags |= partial_chain
    ctx.verify_flags = flags
    return ctx


class SlackSender:
    """Fire-and-forget webhook poster."""

    def __init__(self, url: str = "", timeout: float = TIMEOUT_S):
        self.url = url or ""
        self.timeout = timeout
        self.last_error: Optional[str] = None
        # Set once, if the strict TLS check had to be relaxed. Displayed rather
        # than swallowed: "your traffic is being inspected" is something the
        # user should know, not something the app should quietly work around.
        self.tls_note: str = ""
        self.sent = 0
        self.failed = 0
        self.dropped = 0
        self._relaxed: Optional[ssl.SSLContext] = None
        self._queue: "queue.Queue[Optional[dict]]" = queue.Queue(maxsize=MAX_QUEUED)
        self._thread: Optional[threading.Thread] = None
        self._blocked_until = 0.0
        self._lock = threading.Lock()

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="slack-sender",
                                        daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        if self._thread is None:
            return
        try:
            self._queue.put_nowait(None)        # sentinel
        except queue.Full:
            pass
        self._thread.join(timeout)
        self._thread = None

    # -- sending -----------------------------------------------------------
    def send(self, payload: dict) -> bool:
        """Enqueue a payload. Returns False if it could not be accepted."""
        if not looks_like_webhook(self.url):
            self.last_error = "webhook URL is not set or does not look like one"
            return False
        self.start()
        try:
            self._queue.put_nowait(payload)
            return True
        except queue.Full:
            # Discard the oldest so the newest (most relevant) still gets through.
            try:
                self._queue.get_nowait()
                self.dropped += 1
                self._queue.put_nowait(payload)
                return True
            except (queue.Empty, queue.Full):
                self.dropped += 1
                return False

    def send_now(self, payload: dict) -> tuple[bool, str]:
        """Post synchronously and report the outcome.

        Only for the Settings "send a test message" button, where the user is
        waiting for an answer and a silent queue would tell them nothing.
        """
        if not looks_like_webhook(self.url):
            return False, ("That does not look like a Slack webhook URL — it "
                           "should start with https://hooks.slack.com/")
        ok, error = self._post(payload)
        return ok, ("" if ok else error)

    # -- internals ---------------------------------------------------------
    def _run(self) -> None:
        while True:
            payload = self._queue.get()
            if payload is None:
                return
            with self._lock:
                blocked = time.monotonic() < self._blocked_until
            if blocked:
                self.dropped += 1
                continue
            ok, error = self._post(payload)
            if ok:
                self.sent += 1
                self.last_error = None
            else:
                self.failed += 1
                self.last_error = error
                with self._lock:
                    self._blocked_until = time.monotonic() + BACKOFF_S

    def _scrub(self, error: str) -> str:
        """Strip the webhook URL out of an error string.

        Every error this class builds today is assembled from an exception whose
        text does not contain the URL -- but that is a property of urllib's
        current messages, not something this code controls, and an error string
        ends up in the UI and in ``last_error``. So it is removed on the way out
        rather than assumed absent. The token alone is scrubbed too: it is the
        part that actually grants posting rights.
        """
        url = (self.url or "").strip()
        if not url:
            return error
        if url in error:
            error = error.replace(url, "<webhook>")
        token = url.rstrip("/").rsplit("/", 1)[-1]
        if len(token) >= 8 and token in error:
            error = error.replace(token, "<token>")
        return error

    def _post(self, payload: dict) -> tuple[bool, str]:
        """Post once, retrying only past an intercepting proxy's CA.

        The retry is safe against duplicate messages because a certificate
        verification failure happens during the handshake -- the payload has not
        been sent, and cannot have been delivered.
        """
        ok, error, exc = self._attempt(payload, None)
        if ok or not isinstance(exc, ssl.SSLCertVerificationError):
            return ok, error

        if self._relaxed is None:
            self._relaxed = _relaxed_context()
        ok, _error2, _exc2 = self._attempt(payload, self._relaxed)
        if not ok:
            # The strict error is the more informative of the two.
            return False, error
        self._note_interception()
        return True, ""

    def _attempt(self, payload: dict,
                 context: Optional[ssl.SSLContext]
                 ) -> tuple[bool, str, Optional[BaseException]]:
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.url, data=body,
            headers={"Content-Type": "application/json",
                     "User-Agent": USER_AGENT},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout,
                                        context=context) as response:
                status = response.status
                text = response.read(200).decode("utf-8", "replace").strip()
            if 200 <= status < 300:
                return True, "", None
            return False, self._scrub(
                f"Slack replied {status}: {text[:120]}"), None
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(200).decode("utf-8", "replace").strip()
            except Exception:                              # noqa: BLE001
                pass
            # Slack's own words are the most useful thing here: "no_service"
            # means the webhook was revoked, "invalid_payload" a formatting bug.
            return False, self._scrub(
                f"Slack replied {exc.code}: {detail[:120] or exc.reason}"), exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            # urllib buries the interesting exception in URLError.reason, and
            # that is where the certificate error the caller checks for lives.
            cause = getattr(exc, "reason", None)
            if not isinstance(cause, BaseException):
                cause = exc
            return False, self._scrub(f"could not reach Slack: {exc}"), cause
        except ValueError as exc:
            # http.client raises InvalidURL, and IDNA encoding raises
            # UnicodeError, for URLs that looks_like_webhook() lets through.
            # A monitoring app must not lose its sender thread over a typo.
            return False, self._scrub(f"bad webhook URL: {exc}"), exc

    def _note_interception(self) -> None:
        """Record, once, that the strict check had to be relaxed."""
        if self.tls_note:
            return
        issuer = self._peer_issuer()
        who = f' — re-signed by "{issuer}"' if issuer else ""
        self.tls_note = (
            f"Delivered, but TLS on this network is being inspected{who}. That "
            "CA certificate does not mark basicConstraints critical, which "
            "RFC 5280 requires, so the strict conformance check was relaxed for "
            "this send. The certificate chain, hostname and expiry are still "
            "verified. Whoever operates the proxy can read these messages."
        )

    def _peer_issuer(self) -> str:
        """Common name of whoever signed the certificate we were offered.

        Uses the same relaxed-but-verifying context, so this is a normal
        authenticated handshake -- opened only to read the issuer for display,
        with no payload sent over it.
        """
        host = urllib.parse.urlsplit(self.url).hostname
        if not host or self._relaxed is None:
            return ""
        try:
            with socket.create_connection((host, 443), timeout=5.0) as raw:
                with self._relaxed.wrap_socket(raw, server_hostname=host) as sock:
                    cert = sock.getpeercert() or {}
        except (OSError, ValueError):
            return ""
        for rdn in cert.get("issuer", ()):
            for key, value in rdn:
                if key == "commonName":
                    return str(value)
        return ""
