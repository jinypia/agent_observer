"""Keep one instance of the app, and let a second launch surface the first.

A tray app that hides itself is easy to start twice by accident -- you cannot
see that it is already running. Two instances are not harmless here: they double
the polling this app works hard to keep cheap, and they put two identical icons
in the notification area, so neither can be told apart.

Implemented with ``QLocalServer``/``QLocalSocket`` (a named pipe on Windows), so
there is no lock file to go stale and no extra dependency.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from ..version import APP_SLUG

DEFAULT_KEY = f"{APP_SLUG}-single-instance"
CONNECT_TIMEOUT_MS = 400
WRITE_TIMEOUT_MS = 400
READ_TIMEOUT_MS = 500
PING = b"show\n"


class SingleInstance(QObject):
    """Owns the instance lock, and reports when another launch pokes it."""

    activated = Signal()          # another process asked us to come forward

    def __init__(self, key: str = DEFAULT_KEY, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.key = key
        self._server: Optional[QLocalServer] = None

    # -- acquiring ---------------------------------------------------------
    def already_running(self) -> bool:
        """True if another instance is listening on our key."""
        probe = QLocalSocket()
        probe.connectToServer(self.key)
        connected = probe.waitForConnected(CONNECT_TIMEOUT_MS)
        probe.abort()
        return connected

    def acquire(self) -> bool:
        """Become the single instance. False if one is already running."""
        if self.already_running():
            return False

        # A crashed instance can leave the name bound on some platforms; nothing
        # is listening, so reclaiming it is safe (we only get here after the
        # probe above failed to connect).
        QLocalServer.removeServer(self.key)

        server = QLocalServer(self)
        if not server.listen(self.key):
            return False
        server.newConnection.connect(self._on_connection)
        self._server = server
        return True

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            QLocalServer.removeServer(self.key)
            self._server = None

    # -- signalling the running instance ------------------------------------
    def wake_existing(self) -> bool:
        """Ask the instance that holds the lock to show itself."""
        sock = QLocalSocket()
        sock.connectToServer(self.key)
        if not sock.waitForConnected(CONNECT_TIMEOUT_MS):
            return False
        written = sock.write(PING)
        sock.flush()
        # Do NOT trust waitForBytesWritten's return value: on a local socket the
        # write usually completes synchronously, leaving nothing pending, and it
        # then reports False even though the send succeeded.
        sock.waitForBytesWritten(WRITE_TIMEOUT_MS)
        # Then wait for the owner to close its end. Disconnecting straight after
        # writing looked correct but silently lost the payload -- on a Windows
        # named pipe, closing the handle discards whatever the peer has not read
        # yet, so the owner saw a connection carrying zero bytes. Letting the
        # owner hang up first guarantees it has read.
        sock.waitForDisconnected(READ_TIMEOUT_MS)
        sock.abort()
        return written == len(PING)

    def _on_connection(self) -> None:
        if self._server is None:
            return
        conn = self._server.nextPendingConnection()
        if conn is None:
            return
        # Stay asynchronous: the peer blocks in waitForDisconnected until we
        # hang up, so blocking here as well would have both sides waiting.
        if conn.bytesAvailable():
            self._consume(conn)
        else:
            conn.readyRead.connect(lambda: self._consume(conn))
        conn.disconnected.connect(conn.deleteLater)

    def _consume(self, conn: QLocalSocket) -> None:
        payload = bytes(conn.readAll().data())
        # Hanging up is what releases the peer from waitForDisconnected.
        conn.disconnectFromServer()
        if PING.strip() in payload:
            self.activated.emit()
