"""Shrink-to-strip-when-buried: the visibility probe and the decision rules.

The probe is exercised against **real overlapping windows** in a subprocess,
because that is the only way to know it measures what it claims. The decision
rules around it are tested directly, since their edge cases (focused, minimised,
just restored, feature off) are what stop the feature being infuriating.
"""
from __future__ import annotations

import subprocess
import sys
import textwrap

import pytest

from observer.config import Config
from observer.ui import occlusion

TIMEOUT_S = 120


def _run_driver(body: str, tmp_path) -> subprocess.CompletedProcess:
    import pathlib

    root = str(pathlib.Path(__file__).resolve().parent.parent)
    script = textwrap.dedent(f"""
        import os, sys, time
        sys.path.insert(0, {root!r})
        os.environ["QT_QPA_PLATFORM"] = "windows"
        os.environ["LOCALAPPDATA"] = {str(tmp_path)!r}
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtWidgets import QApplication, QWidget
        from observer.ui import occlusion
        app = QApplication(sys.argv)
    """) + textwrap.dedent(body)
    path = tmp_path / "driver.py"
    path.write_text(script, encoding="utf-8")
    return subprocess.run([sys.executable, "-u", str(path)],
                          capture_output=True, text=True, timeout=TIMEOUT_S)


# -- the probe, against real windows -----------------------------------------
@pytest.mark.skipif(not occlusion.available(), reason="Windows only")
def test_probe_measures_real_occlusion(tmp_path):
    """Uncovered ~100%, fully covered ~0%, half covered ~50%."""
    result = _run_driver("""
        # Both windows are always-on-top. A window merely shown from a
        # subprocess does not reach the front -- Windows denies foreground
        # activation to a process the user did not interact with -- so an
        # ordinary "target" would sit behind the test runner's own console and
        # measure as covered before the test even starts.
        target = QWidget(); target.setWindowTitle("target")
        target.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        target.setGeometry(240, 240, 800, 600)
        target.show()
        target.raise_()

        cover = QWidget()
        cover.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        def settle():
            for _ in range(4):
                app.processEvents()
            time.sleep(0.35)
            for _ in range(4):
                app.processEvents()

        def frac():
            settle()
            return occlusion.visible_fraction(int(target.winId()))

        def go():
            print("UNCOVERED", frac(), flush=True)
            cover.setGeometry(240, 240, 800, 600); cover.show(); cover.raise_()
            print("COVERED", frac(), flush=True)
            cover.setGeometry(240, 240, 800, 300); cover.raise_()
            print("HALF", frac(), flush=True)
            cover.hide(); target.raise_()
            print("AGAIN", frac(), flush=True)
            target.showMinimized()
            print("MINIMISED", frac(), flush=True)
            app.quit()

        QTimer.singleShot(900, go)
        sys.exit(app.exec())
    """, tmp_path)

    out = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2:
            out[parts[0]] = None if parts[1] == "None" else float(parts[1])
    assert out, result.stdout + result.stderr

    assert out["UNCOVERED"] is not None and out["UNCOVERED"] > 0.8, out
    assert out["COVERED"] is not None and out["COVERED"] < 0.05, out
    assert out["HALF"] is not None and 0.25 < out["HALF"] < 0.75, out
    assert out["AGAIN"] is not None and out["AGAIN"] > 0.8, out
    # A minimised window has no meaningful geometry: None, not 0.0. Returning
    # 0.0 would make the caller shrink an already-minimised window.
    assert out["MINIMISED"] is None, out


@pytest.mark.skipif(not occlusion.available(), reason="Windows only")
def test_probe_rejects_a_bogus_handle():
    assert occlusion.visible_fraction(0) is None
    assert occlusion.visible_fraction(1) is None


def test_probe_is_a_no_op_off_windows(monkeypatch):
    monkeypatch.setattr(occlusion, "_available", False)
    assert occlusion.visible_fraction(12345) is None
    assert occlusion.available() is False


def test_grid_is_fine_enough_for_the_default_threshold():
    """The probe must be able to resolve the configured threshold at all."""
    probes = occlusion.GRID_X * occlusion.GRID_Y
    granularity = 1.0 / probes
    assert granularity < Config().auto_mini_visible_fraction / 4, (
        f"{probes} probes cannot resolve a "
        f"{Config().auto_mini_visible_fraction:.0%} threshold usefully")


# -- the decision rules ------------------------------------------------------
@pytest.mark.skipif(not occlusion.available(), reason="needs a real window")
def test_buried_window_shrinks_to_the_strip_after_the_grace_period(tmp_path):
    result = _run_driver("""
        from observer.config import Config
        from observer.engine import Engine
        from observer.ui import theme
        from observer.ui.main_window import MainWindow

        app.setStyleSheet(theme.STYLESHEET)
        app.setQuitOnLastWindowClosed(False)
        cfg = Config(cold_budget_seconds=0.2)
        cfg.auto_mini_grace_seconds = 1.0
        cfg.auto_mini_check_ms = 300
        engine = Engine(cfg)
        engine.procs.scan = lambda: []
        win = MainWindow(engine)
        win.show()
        # The startup grace exists so launching does not shrink; skip it here.
        win._auto_mini_suppressed_until = 0.0

        cover = QWidget()
        cover.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        def bury():
            g = win.frameGeometry()
            cover.setGeometry(g)
            cover.show(); cover.raise_(); cover.activateWindow()
            QTimer.singleShot(6000, verdict)

        def verdict():
            print("MODE", win.view_mode(), flush=True)
            print("STRIP_VISIBLE", win._mini is not None and win._mini.isVisible(), flush=True)
            win._quit()

        QTimer.singleShot(2500, bury)
        rc = app.exec()
        print("EXITED", rc, flush=True)
    """, tmp_path)

    out = result.stdout
    assert "MODE mini" in out, out + result.stderr
    assert "STRIP_VISIBLE True" in out, out
    assert "EXITED 0" in out, out


@pytest.mark.skipif(not occlusion.available(), reason="needs a real window")
def test_a_focused_window_is_never_considered_buried(tmp_path):
    """However much overlaps a window, if it has focus the user is using it."""
    result = _run_driver("""
        from observer.config import Config
        from observer.engine import Engine
        from observer.ui import theme
        from observer.ui.main_window import MainWindow

        app.setStyleSheet(theme.STYLESHEET)
        app.setQuitOnLastWindowClosed(False)
        cfg = Config(cold_budget_seconds=0.2)
        cfg.auto_mini_grace_seconds = 0.5
        cfg.auto_mini_check_ms = 250
        engine = Engine(cfg)
        engine.procs.scan = lambda: []
        win = MainWindow(engine)
        win.show()
        win._auto_mini_suppressed_until = 0.0

        # Force the "buried" measurement, but keep the window active.
        import observer.ui.main_window as mw
        mw.visible_fraction = lambda hwnd: 0.0

        def verdict():
            win.activateWindow(); win.raise_()
            for _ in range(4):
                app.processEvents()
            print("ACTIVE", win.isActiveWindow(), flush=True)
            print("MODE", win.view_mode(), flush=True)
            win._quit()

        QTimer.singleShot(4000, verdict)
        rc = app.exec()
        print("EXITED", rc, flush=True)
    """, tmp_path)

    out = result.stdout
    if "ACTIVE True" not in out:
        pytest.skip("could not take focus in this session")
    assert "MODE dashboard" in out, out + result.stderr


@pytest.mark.skipif(not occlusion.available(), reason="needs a real window")
def test_disabled_setting_never_shrinks(tmp_path):
    result = _run_driver("""
        from observer.config import Config
        from observer.engine import Engine
        from observer.ui import theme
        from observer.ui.main_window import MainWindow
        import observer.ui.main_window as mw

        app.setStyleSheet(theme.STYLESHEET)
        app.setQuitOnLastWindowClosed(False)
        cfg = Config(cold_budget_seconds=0.2)
        cfg.auto_mini_when_obscured = False      # the feature is off
        cfg.auto_mini_grace_seconds = 0.3
        cfg.auto_mini_check_ms = 200
        engine = Engine(cfg)
        engine.procs.scan = lambda: []
        win = MainWindow(engine)
        win.show()
        win._auto_mini_suppressed_until = 0.0
        mw.visible_fraction = lambda hwnd: 0.0   # as buried as it gets

        def verdict():
            print("MODE", win.view_mode(), flush=True)
            win._quit()

        QTimer.singleShot(4000, verdict)
        rc = app.exec()
        print("EXITED", rc, flush=True)
    """, tmp_path)

    assert "MODE dashboard" in result.stdout, result.stdout + result.stderr


@pytest.mark.skipif(not occlusion.available(), reason="needs a real window")
def test_restoring_suppresses_an_immediate_re_shrink(tmp_path):
    """Coming back from the strip must not bounce straight back into it -- that
    reads as the restore having failed."""
    result = _run_driver("""
        from observer.config import Config
        from observer.engine import Engine
        from observer.ui import theme
        from observer.ui.main_window import MainWindow
        import observer.ui.main_window as mw

        app.setStyleSheet(theme.STYLESHEET)
        app.setQuitOnLastWindowClosed(False)
        cfg = Config(cold_budget_seconds=0.2)
        cfg.auto_mini_grace_seconds = 0.3
        cfg.auto_mini_check_ms = 200
        engine = Engine(cfg)
        engine.procs.scan = lambda: []
        win = MainWindow(engine)
        win.show()
        mw.visible_fraction = lambda hwnd: 0.0   # permanently "buried"

        def restore():
            win.enter_mini_mode(automatic=True)
            for _ in range(3):
                app.processEvents()
            win.exit_mini_mode()
            print("AFTER_RESTORE", win.view_mode(), flush=True)
            QTimer.singleShot(2000, verdict)

        def verdict():
            # Still the dashboard 2s later: the suppression window holds.
            print("LATER", win.view_mode(), flush=True)
            win._quit()

        QTimer.singleShot(1500, restore)
        rc = app.exec()
        print("EXITED", rc, flush=True)
    """, tmp_path)

    out = result.stdout
    assert "AFTER_RESTORE dashboard" in out, out + result.stderr
    assert "LATER dashboard" in out, out


# -- configuration -----------------------------------------------------------
def test_defaults_are_sane():
    cfg = Config()
    assert cfg.auto_mini_when_obscured is True
    assert 0.0 < cfg.auto_mini_visible_fraction < 1.0
    assert cfg.auto_mini_grace_seconds >= 1.0, "too twitchy to be pleasant"
    assert cfg.auto_mini_check_ms >= 250


def test_settings_round_trip(tmp_path, monkeypatch):
    from observer import paths

    monkeypatch.setattr(paths, "cache_dir", lambda: tmp_path)
    Config(auto_mini_when_obscured=False, auto_mini_visible_fraction=0.35,
           auto_mini_grace_seconds=9.5, auto_mini_check_ms=3000).save()
    again = Config.load()
    assert again.auto_mini_when_obscured is False
    assert again.auto_mini_visible_fraction == 0.35
    assert again.auto_mini_grace_seconds == 9.5
    assert again.auto_mini_check_ms == 3000
