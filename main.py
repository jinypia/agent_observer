"""Agent Observer -- a desktop monitor for AI agents running on this machine.

Usage:
    python main.py                 # launch the GUI
    python main.py --once          # print one snapshot to stdout and exit
    python main.py --watch         # headless live table (no Qt required)
"""
from __future__ import annotations

import argparse
import sys


def _cli_snapshot(watch: bool, interval: float) -> int:
    """Headless mode: useful over SSH, and for checking the collectors alone."""
    import time

    from observer.config import Config
    from observer.engine import Engine
    from observer.ui import fmt

    engine = Engine(Config())
    try:
        while True:
            snap = engine.poll()
            t = snap.totals
            print("\n" + "=" * 116)
            print(
                f"{t.live_agents} live / {t.total_agents} known   "
                f"CPU {fmt.pct(t.cpu_percent, 0)}   RAM {fmt.mb(t.rss_mb)}   "
                f"today {fmt.tokens(t.tokens_today)} tok / {fmt.money(t.cost_today)}   "
                f"all time {fmt.money(t.cost_all_time)}   poll {snap.scan_ms} ms"
                + (f"   indexing… {engine.pending_files} left" if snap.indexing else "")
            )
            print("-" * 116)
            print(f"{'STATE':<9} {'ACTIVITY':<22} {'KIND':<16} {'PROJECT':<22} "
                  f"{'MODEL':<10} {'TOKENS':>8} {'COST':>9} {'CPU':>6} {'RAM':>8}")
            for a in snap.agents:
                if not a.state.is_live:
                    continue
                print(
                    f"{a.state.value:<9} {(a.state_detail or '-')[:22]:<22} {a.kind:<16} "
                    f"{str(a.project or '-')[:22]:<22} {fmt.model_short(a.model):<10} "
                    f"{fmt.tokens(a.tokens.total):>8} {fmt.money(a.cost_usd):>9} "
                    f"{fmt.pct(a.resources.cpu_percent, 0) if a.pid else '-':>6} "
                    f"{fmt.mb(a.resources.rss_mb) if a.pid else '-':>8}"
                )
            if snap.errors:
                print("errors:", "; ".join(snap.errors[:3]))
            if not watch:
                return 0
            time.sleep(max(0.5, interval))
    except KeyboardInterrupt:
        return 0
    finally:
        engine.close()


def _selftest() -> int:
    """Prove a build actually works, then exit. Used as a gate in build.ps1.

    A frozen Qt app fails at *runtime*, not at build time: a missing hidden
    import or an over-eager exclude produces an installer that looks fine and
    then dies on launch. This exercises every risky path in one go -- Qt,
    QtNetwork (the instance lock), pyqtgraph and numpy (the chart tabs, which
    are lazily imported and so would otherwise not be touched at all), the
    Win32 process table, and one real poll.
    """
    import os
    import shutil
    import tempfile
    import traceback

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    # Redirect the cache/settings directory. Two reasons, both learned the hard
    # way: the shutdown path persists settings, so a self-test would otherwise
    # overwrite the user's real config.json with its own defaults; and building
    # a throwaway index keeps the real one untouched.
    sandbox = tempfile.mkdtemp(prefix="agent-observer-selftest-")
    os.environ["LOCALAPPDATA"] = sandbox
    checks: list[tuple[str, str]] = []

    def check(name, fn):
        try:
            detail = fn() or "ok"
            checks.append((name, f"ok   {detail}"))
            return True
        except Exception:                                  # noqa: BLE001
            checks.append((name, "FAIL " + traceback.format_exc(limit=2).strip()
                           .replace("\n", " | ")))
            return False

    from PySide6.QtWidgets import QApplication

    from observer.config import Config
    from observer.engine import Engine
    from observer.ui import theme
    from observer.ui.main_window import MainWindow
    from observer.version import __version__

    app = QApplication(sys.argv)
    app.setStyleSheet(theme.STYLESHEET)
    engine = Engine(Config(cold_budget_seconds=0.5))
    win = MainWindow(engine)

    ok = True
    ok &= check("qt", lambda: f"PySide6 window {win.width()}x{win.height()}")
    ok &= check("qtnetwork instance lock", lambda: __import__(
        "observer.ui.single_instance", fromlist=["SingleInstance"]).SingleInstance
        and "QLocalServer available")
    ok &= check("win32 process table", lambda: "%d processes" % len(
        __import__("observer.collectors.proctable", fromlist=["process_table"])
        .process_table()))
    ok &= check("poll", lambda: "%d agents in %d ms" % (
        len(engine.poll().agents), engine.poll().scan_ms))
    # These two build the lazily-imported chart tabs, which is what actually
    # pulls in pyqtgraph and numpy.
    ok &= check("resources tab (pyqtgraph)", lambda: type(win.resources_tab).__name__)
    ok &= check("tokens tab (pyqtgraph)", lambda: type(win.tokens_tab).__name__)
    ok &= check("mini strip", lambda: "%dx%d" % (
        win._ensure_mini().width(), win._ensure_mini().height()))
    ok &= check("icon", lambda: "%d sizes" % len(
        __import__("observer.ui.main_window", fromlist=["make_icon"])
        .make_icon().availableSizes()))

    # Shut down through the real path. Skipping it left the poll QThread
    # running at interpreter teardown, and Qt fast-fails on that
    # ("QThread: Destroyed while thread is still running", exit 0xC0000409) --
    # so the self-test printed PASS and then died, which would fail any build
    # gate that checks the exit code, correctly but confusingly.
    ok &= check("shutdown", lambda: (
        win._shutdown(), "thread joined: %s" % (not win.thread.isRunning()))[1])

    print(f"Agent Observer {__version__} self-test")
    for name, status in checks:
        print(f"  {name:<28} {status}")
    print("SELFTEST " + ("PASS" if ok else "FAIL"))
    shutil.rmtree(sandbox, ignore_errors=True)
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Monitor AI agents running on this machine.")
    ap.add_argument("--once", action="store_true", help="print one snapshot and exit")
    ap.add_argument("--watch", action="store_true", help="headless live table")
    ap.add_argument("--selftest", action="store_true",
                    help="verify this build can start, then exit")
    ap.add_argument("--interval", type=float, default=2.0, help="seconds between polls in --watch")
    ap.add_argument("--force-new", action="store_true",
                    help="start even if another instance is running")
    ap.add_argument("--demo", action="store_true",
                    help="run against invented agents in a throwaway workspace")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    if args.once or args.watch:
        return _cli_snapshot(args.watch, args.interval)

    from PySide6.QtWidgets import QApplication

    from observer.config import Config
    from observer.engine import Engine
    from observer.ui import theme
    from observer.ui.main_window import MainWindow
    from observer.ui.single_instance import SingleInstance
    from observer.version import APP_NAME, PUBLISHER, __version__

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(PUBLISHER)
    app.setStyleSheet(theme.STYLESHEET)
    # Closing to the tray must not terminate the process. NOTE: this also means
    # nothing ends the event loop implicitly -- MainWindow._shutdown() calls
    # QApplication.quit() explicitly, and must keep doing so.
    app.setQuitOnLastWindowClosed(False)

    # This app hides itself, so it is easy to launch twice without noticing.
    # A second launch surfaces the first rather than adding a second poller and
    # a second, indistinguishable tray icon.
    instance = SingleInstance()
    if args.demo:
        # A demo run is a second, deliberate instance: give it its own key so it
        # neither steals the lock from a real one nor gets refused by it.
        instance.key = instance.key + "-demo"
    if not args.force_new and not instance.acquire():
        instance.wake_existing()
        print("Agent Observer is already running — brought it to the front.")
        return 0

    demo = None
    if args.demo:
        # Real session logs in the real formats, written to a temp tree, so the
        # normal pipeline reads them and nothing is faked at the UI layer.
        from observer.demo import DemoWorkspace

        demo = DemoWorkspace()
        demo.activate()
        demo.populate()
        print(f"demo mode: synthetic workspace at {demo.root}")

    config = Config.load()
    engine = Engine(config)
    if demo is not None:
        engine.procs.scan = lambda: demo.processes
        app.aboutToQuit.connect(demo.cleanup)
    win = MainWindow(engine)
    instance.activated.connect(win.surface)
    app.aboutToQuit.connect(instance.release)

    if config.start_in_mini:
        # Open straight onto the taskbar strip; the full window is one
        # double-click (or Ctrl+M) away.
        win.enter_mini_mode()
    else:
        win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
