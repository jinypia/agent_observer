"""Quitting must actually end the process, and a second launch must not stack.

These run the real Qt objects in a **subprocess**, because that is the only way
to assert the thing that was broken: not "did a function get called" but "did
the process exit". The bug was that ``Quit`` hid the window and left the event
loop running forever -- no window, no strip, still polling, killable only from
Task Manager.

Each driver carries its own watchdog and exits 99 if it hangs, so a regression
fails the test instead of wedging the suite.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

# Generous: a cold Qt import plus a window build takes a few seconds on Windows,
# and this may run while agents are busy.
TIMEOUT_S = 120

PREAMBLE = """
    import os, sys, threading, time
    sys.path.insert(0, {root!r})
    os.environ["QT_QPA_PLATFORM"] = {platform!r}
    # Point every path at throwaway dirs: this test must not read the real
    # session history (slow) or touch the real index cache.
    os.environ["CLAUDE_CONFIG_DIR"] = {claude!r}
    os.environ["CODEX_HOME"] = {codex!r}
    os.environ["LOCALAPPDATA"] = {appdata!r}

    def watchdog():
        time.sleep(45)
        print("HUNG", flush=True)
        os._exit(99)
    threading.Thread(target=watchdog, daemon=True).start()

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon
    from observer.config import Config
    from observer.engine import Engine
    from observer.ui import theme
    from observer.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setStyleSheet(theme.STYLESHEET)
    # The setting that made the bug possible: closing hides to the tray, so
    # nothing ends the loop implicitly.
    app.setQuitOnLastWindowClosed(False)
    engine = Engine(Config(cold_budget_seconds=0.2))
    win = MainWindow(engine)
    win.show()
    print("TRAY_AVAILABLE", QSystemTrayIcon.isSystemTrayAvailable(), flush=True)
"""


def _run(body: str, tmp_path, platform: str) -> subprocess.CompletedProcess:
    root = str(__import__("pathlib").Path(__file__).resolve().parent.parent)
    claude = tmp_path / "claude"
    codex = tmp_path / "codex"
    appdata = tmp_path / "appdata"
    for d in (claude, codex, appdata):
        d.mkdir(parents=True, exist_ok=True)

    script = textwrap.dedent(PREAMBLE).format(
        root=root, platform=platform, claude=str(claude),
        codex=str(codex), appdata=str(appdata),
    ) + textwrap.dedent(body)
    path = tmp_path / "driver.py"
    path.write_text(script, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-u", str(path)],
        capture_output=True, text=True, timeout=TIMEOUT_S,
    )


@pytest.mark.parametrize("platform", ["windows", "offscreen"])
def test_quit_ends_the_process(tmp_path, platform):
    """The regression: Quit left the event loop running forever."""
    if platform == "windows" and not sys.platform.startswith("win"):
        pytest.skip("windows platform plugin only on Windows")

    result = _run("""
        def ask_quit():
            win._quit()
            # If the loop is still alive a moment later, quit did not work.
            QTimer.singleShot(1500, still_running)

        def still_running():
            print("STILL_RUNNING", flush=True)
            os._exit(98)

        QTimer.singleShot(2500, ask_quit)
        rc = app.exec()
        print("EXITED", rc, flush=True)
    """, tmp_path, platform)

    assert "HUNG" not in result.stdout, "the app hung on quit"
    assert "STILL_RUNNING" not in result.stdout, (
        "quit hid the window but never ended the event loop"
    )
    assert "EXITED 0" in result.stdout, result.stdout + result.stderr
    assert result.returncode == 0


def test_closing_without_a_tray_icon_quits(tmp_path):
    """With no tray there is nowhere to hide to, so closing must quit --
    otherwise the window vanishes and the app becomes unreachable."""
    result = _run("""
        # Force the no-tray path regardless of what the platform offers.
        win._tray = None

        def do_close():
            win.close()
            QTimer.singleShot(1500, still_running)

        def still_running():
            print("STILL_RUNNING", flush=True)
            os._exit(98)

        QTimer.singleShot(2500, do_close)
        rc = app.exec()
        print("EXITED", rc, flush=True)
    """, tmp_path, "offscreen")

    assert "STILL_RUNNING" not in result.stdout, result.stdout
    assert "EXITED 0" in result.stdout, result.stdout + result.stderr


def test_closing_with_a_tray_icon_hides_instead_of_quitting(tmp_path):
    """The other half of the contract: an ordinary close must NOT quit."""
    if not sys.platform.startswith("win"):
        pytest.skip("needs a real tray")

    result = _run("""
        def do_close():
            if win._tray is None:
                print("NO_TRAY_SKIP", flush=True)
                os._exit(0)
            win.close()
            QTimer.singleShot(1200, check)

        def check():
            # Still running, window hidden: hidden to the tray, as intended.
            print("HIDDEN", win.isVisible(), flush=True)
            win._quit()

        QTimer.singleShot(2500, do_close)
        rc = app.exec()
        print("EXITED", rc, flush=True)
    """, tmp_path, "windows")

    out = result.stdout
    if "NO_TRAY_SKIP" in out:
        pytest.skip("no system tray on this session")
    assert "HIDDEN False" in out, out + result.stderr
    assert "EXITED 0" in out, out + result.stderr


def test_shutdown_is_safe_to_run_twice(tmp_path):
    """closeEvent can arrive more than once; the second must be a no-op."""
    result = _run("""
        def go():
            win._shutdown()
            win._shutdown()          # must not raise or double-close anything
            print("DOUBLE_OK", flush=True)

        QTimer.singleShot(2500, go)
        rc = app.exec()
        print("EXITED", rc, flush=True)
    """, tmp_path, "offscreen")

    assert "DOUBLE_OK" in result.stdout, result.stdout + result.stderr
    assert "EXITED 0" in result.stdout, result.stdout + result.stderr


def test_worker_thread_is_stopped_and_joined(tmp_path):
    """A still-running QThread can keep the interpreter alive after exec()."""
    result = _run("""
        def go():
            win._quit()
            print("THREAD_RUNNING", win.thread.isRunning(), flush=True)

        QTimer.singleShot(2500, go)
        rc = app.exec()
        print("EXITED", rc, flush=True)
    """, tmp_path, "offscreen")

    assert "THREAD_RUNNING False" in result.stdout, result.stdout + result.stderr
    assert "EXITED 0" in result.stdout


# -- single instance ----------------------------------------------------------
def test_single_instance_lock_semantics(tmp_path):
    """Acquire / refuse / release, all within one process.

    The wake round-trip is deliberately *not* tested here: the sender blocks
    until the owner hangs up, so with both ends on one event loop neither can
    make progress. That path is covered across two processes below, which is
    the only shape it takes in reality.
    """
    result = _run("""
        from observer.ui.single_instance import SingleInstance

        key = "agent-observer-test-" + str(os.getpid())
        first = SingleInstance(key)
        second = SingleInstance(key)

        def go():
            print("FIRST_ACQUIRED", first.acquire(), flush=True)
            print("SECOND_ACQUIRED", second.acquire(), flush=True)
            print("SECOND_SEES_OWNER", second.already_running(), flush=True)
            first.release()
            print("AFTER_RELEASE_FREE", not second.already_running(), flush=True)
            print("REACQUIRABLE", second.acquire(), flush=True)
            second.release()
            win._quit()

        QTimer.singleShot(1500, go)
        rc = app.exec()
        print("EXITED", rc, flush=True)
    """, tmp_path, "offscreen")

    out = result.stdout
    assert "FIRST_ACQUIRED True" in out, out + result.stderr
    assert "SECOND_ACQUIRED False" in out, out
    assert "SECOND_SEES_OWNER True" in out, out
    assert "AFTER_RELEASE_FREE True" in out, out
    assert "REACQUIRABLE True" in out, out
    assert "EXITED 0" in out, out


def test_second_launch_is_refused_and_wakes_the_owner(tmp_path):
    """The real shape: two processes.

    Regression guard for a subtle one — the sender used to disconnect straight
    after writing, and on a Windows named pipe closing the handle discards data
    the peer has not read yet. The owner saw a connection carrying zero bytes
    and never surfaced, so a second launch looked like it did nothing at all.
    """
    root = str(__import__("pathlib").Path(__file__).resolve().parent.parent)
    second = tmp_path / "second.py"
    second.write_text(textwrap.dedent(f"""
        import os, sys
        sys.path.insert(0, {root!r})
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        from observer.ui.single_instance import SingleInstance
        app = QApplication([])
        inst = SingleInstance(sys.argv[1])
        print("acquired", inst.acquire())
        print("woke", inst.wake_existing())
    """), encoding="utf-8")

    result = _run(f"""
        import subprocess as sp
        from observer.ui.single_instance import SingleInstance

        key = "agent-observer-e2e-" + str(os.getpid())
        owner = SingleInstance(key)
        print("OWNER_ACQUIRED", owner.acquire(), flush=True)
        woken = {{"n": 0}}
        owner.activated.connect(lambda: woken.__setitem__("n", woken["n"] + 1))
        # MainWindow.surface() is what main.py connects this to.
        owner.activated.connect(win.surface)
        state = {{}}

        def spawn():
            # Popen, not run(): the owner has to keep pumping its event loop
            # while the second process talks to it.
            state["p"] = sp.Popen([sys.executable, "-u", {str(second)!r}, key],
                                  stdout=sp.PIPE, stderr=sp.STDOUT, text=True)
            state["waited"] = 0
            QTimer.singleShot(400, poll_child)

        def poll_child():
            # Poll for the child to finish rather than assuming a fixed wait.
            # A fixed 5s was enough alone and occasionally not enough with the
            # rest of the suite competing for the machine.
            state["waited"] += 1
            if state["p"].poll() is None and state["waited"] < 75:
                QTimer.singleShot(400, poll_child)
                return
            check()

        def check():
            out, _ = state["p"].communicate(timeout=25)
            print("CHILD:", (out or "").strip().replace(chr(10), " | "), flush=True)
            print("WOKEN", woken["n"], flush=True)
            win._quit()

        QTimer.singleShot(1200, spawn)
        rc = app.exec()
        print("EXITED", rc, flush=True)
    """, tmp_path, "offscreen")

    out = result.stdout
    assert "OWNER_ACQUIRED True" in out, out + result.stderr
    assert "acquired False" in out, out + result.stderr
    assert "woke True" in out, out + result.stderr
    assert "WOKEN 1" in out, out + result.stderr
    assert "EXITED 0" in out, out
