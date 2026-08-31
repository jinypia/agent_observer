"""Mini mode: taskbar docking geometry and the shell guard.

No display required -- ``QRect``/``QSize``/``QPoint`` are QtCore value types, and
the Win32 lookups are stubbed so the placement arithmetic can be exercised for
taskbar layouts this machine does not have.
"""
from __future__ import annotations

import time

import pytest
from PySide6.QtCore import QPoint, QRect, QSize

from observer.ui import taskbar_slot
from observer.ui.shellguard import (
    SLOW_MS,
    TRIP_AFTER,
    ShellGuard,
)


class FakeScreen:
    """Stands in for QScreen: only these two members are used."""

    def __init__(self, geometry: QRect, dpr: float = 1.0):
        self._geometry = geometry
        self._dpr = dpr

    def geometry(self) -> QRect:
        return self._geometry

    def devicePixelRatio(self) -> float:                     # noqa: N802 (Qt)
        return self._dpr


@pytest.fixture
def taskbar(monkeypatch):
    """Install fake taskbar / tray-cluster rects, in physical pixels."""
    state: dict = {"bar": None, "cluster": None}

    monkeypatch.setattr(taskbar_slot, "_available", True)
    monkeypatch.setattr(taskbar_slot, "taskbar_rect", lambda: state["bar"])
    monkeypatch.setattr(taskbar_slot, "tray_cluster_rect", lambda: state["cluster"])
    return state


STRIP = QSize(460, 32)


# -- docking geometry ---------------------------------------------------------
def test_docks_centred_in_the_band_left_of_the_tray_cluster(taskbar):
    """The real geometry from the development machine: a 3840x48 taskbar with
    the notification area starting at x=3606."""
    taskbar["bar"] = QRect(0, 2112, 3840, 48)
    taskbar["cluster"] = QRect(3606, 2112, 234, 48)
    screen = FakeScreen(QRect(0, 0, 3840, 2160))

    pos = taskbar_slot.dock_position(STRIP, screen)
    assert pos is not None
    # Vertically centred in the 48px band.
    assert pos.y() == 2112 + (48 - 32) // 2
    # Exactly GAP_PX to the left of the cluster.
    assert pos.x() + STRIP.width() + taskbar_slot.GAP_PX == 3606


def test_high_dpi_positions_are_in_logical_pixels(taskbar):
    """Win32 reports physical pixels; Qt moves windows in logical ones."""
    taskbar["bar"] = QRect(0, 2000, 3840, 96)          # 96 physical = 48 logical
    taskbar["cluster"] = QRect(3400, 2000, 440, 96)
    screen = FakeScreen(QRect(0, 0, 1920, 1080), dpr=2.0)

    pos = taskbar_slot.dock_position(STRIP, screen)
    assert pos is not None
    assert pos.y() == 1000 + (48 - 32) // 2
    assert pos.x() + STRIP.width() + taskbar_slot.GAP_PX == 3400 / 2


def test_no_cluster_falls_back_to_the_right_end_of_the_band(taskbar):
    taskbar["bar"] = QRect(0, 1000, 1920, 40)
    taskbar["cluster"] = None
    screen = FakeScreen(QRect(0, 0, 1920, 1040))

    pos = taskbar_slot.dock_position(STRIP, screen)
    assert pos is not None
    assert pos.x() + STRIP.width() + taskbar_slot.GAP_PX == 1920


def test_vertical_taskbar_has_no_slot(taskbar):
    """A side-docked taskbar is too narrow for a wide strip."""
    taskbar["bar"] = QRect(0, 0, 62, 1080)
    taskbar["cluster"] = QRect(0, 1000, 62, 80)
    screen = FakeScreen(QRect(0, 0, 1920, 1080))
    assert taskbar_slot.dock_position(STRIP, screen) is None


def test_autohidden_taskbar_has_no_slot(taskbar):
    """While hidden, only a couple of pixels remain on screen."""
    taskbar["bar"] = QRect(0, 1078, 1920, 2)
    taskbar["cluster"] = None
    screen = FakeScreen(QRect(0, 0, 1920, 1080))
    assert taskbar_slot.dock_position(STRIP, screen) is None


def test_band_shorter_than_the_strip_has_no_slot(taskbar):
    taskbar["bar"] = QRect(0, 1050, 1920, 28)          # 28px < 32px strip
    taskbar["cluster"] = None
    screen = FakeScreen(QRect(0, 0, 1920, 1080))
    assert taskbar_slot.dock_position(STRIP, screen) is None


def test_refuses_to_run_off_the_left_end(taskbar):
    """A tiny screen where the strip would overhang the start of the bar."""
    taskbar["bar"] = QRect(0, 700, 500, 40)
    taskbar["cluster"] = QRect(430, 700, 70, 40)
    screen = FakeScreen(QRect(0, 0, 500, 740))
    assert taskbar_slot.dock_position(STRIP, screen) is None


def test_offscreen_portion_of_the_bar_is_ignored(taskbar):
    """The taskbar rect can extend past the screen; following it would take the
    strip with it."""
    taskbar["bar"] = QRect(0, 1040, 3840, 40)          # wider than the screen
    taskbar["cluster"] = None
    screen = FakeScreen(QRect(0, 0, 1920, 1080))
    pos = taskbar_slot.dock_position(STRIP, screen)
    assert pos is not None
    assert pos.x() + STRIP.width() <= 1920


def test_missing_taskbar_or_screen_yields_no_slot(taskbar):
    taskbar["bar"] = None
    assert taskbar_slot.dock_position(STRIP, FakeScreen(QRect(0, 0, 800, 600))) is None
    taskbar["bar"] = QRect(0, 560, 800, 40)
    assert taskbar_slot.dock_position(STRIP, None) is None


def test_unavailable_platform_yields_no_slot(monkeypatch):
    monkeypatch.setattr(taskbar_slot, "_available", False)
    assert taskbar_slot.dock_position(STRIP, FakeScreen(QRect(0, 0, 800, 600))) is None
    assert taskbar_slot.taskbar_rect() is None
    assert taskbar_slot.tray_cluster_rect() is None


def test_dock_position_returns_a_qpoint(taskbar):
    taskbar["bar"] = QRect(0, 1000, 1920, 40)
    taskbar["cluster"] = None
    pos = taskbar_slot.dock_position(STRIP, FakeScreen(QRect(0, 0, 1920, 1040)))
    assert isinstance(pos, QPoint)


# -- shell guard --------------------------------------------------------------
def test_fast_calls_never_degrade():
    g = ShellGuard()
    for _ in range(TRIP_AFTER * 3):
        assert g.call("fast", lambda: "ok") == "ok"
    assert g.degraded is False


def test_repeated_slow_calls_degrade():
    """A blocked shell call freezes the GUI thread, and an always-on-top strip
    over the taskbar makes that look like the taskbar itself has died."""
    g = ShellGuard()
    seen: list[tuple] = []
    g.set_listener(lambda degraded, reason: seen.append((degraded, reason)))

    def slow():
        time.sleep(SLOW_MS / 1000.0 + 0.02)

    for _ in range(TRIP_AFTER - 1):
        g.call("slow", slow)
    assert g.degraded is False, "should tolerate a couple of slow calls"

    g.call("slow", slow)
    assert g.degraded is True
    assert seen and seen[-1][0] is True
    assert "slowly" in g.reason


def test_degrade_is_idempotent_and_counts_one_episode():
    g = ShellGuard()
    g.degrade("first")
    g.degrade("second")
    assert g.episodes == 1
    assert g.reason == "first"


def test_restore_clears_and_notifies():
    g = ShellGuard()
    seen: list[tuple] = []
    g.set_listener(lambda degraded, reason: seen.append((degraded, reason)))
    g.degrade("busy shell")
    g.restore()
    assert g.degraded is False
    assert g.reason == ""
    assert seen[-1] == (False, "")
    g.restore()                     # a second restore is a no-op
    assert len(seen) == 2


def test_due_for_retry_only_after_the_cooldown(monkeypatch):
    from observer.ui import shellguard as sg

    g = ShellGuard()
    assert g.due_for_retry() is False        # not degraded at all
    g.degrade("busy")
    assert g.due_for_retry() is False
    monkeypatch.setattr(sg, "RECOVER_AFTER_S", 0.0)
    assert g.due_for_retry() is True


def test_call_propagates_the_return_value_and_exceptions():
    g = ShellGuard()
    assert g.call("x", lambda a, b: a + b, 2, 3) == 5
    with pytest.raises(ValueError):
        g.call("boom", lambda: (_ for _ in ()).throw(ValueError("no")))
    assert g.degraded is False


# -- config persistence -------------------------------------------------------
def test_mini_state_round_trips(tmp_path, monkeypatch):
    from observer import paths
    from observer.config import Config

    monkeypatch.setattr(paths, "cache_dir", lambda: tmp_path)
    cfg = Config(mini_docked=False, mini_pos=[1234, 900], mini_interval_ms=5500)
    cfg.save()

    again = Config.load()
    assert again.mini_docked is False
    assert again.mini_pos == [1234, 900]
    assert again.mini_interval_ms == 5500


def test_mini_defaults_to_docked():
    from observer.config import Config

    cfg = Config()
    assert cfg.mini_docked is True
    assert cfg.mini_pos is None
    # The strip is live but cheaper than the dashboard, and cheaper still hidden.
    assert cfg.poll_interval_ms <= cfg.mini_interval_ms <= cfg.hidden_interval_ms


# -- settings that used to be dead ---------------------------------------------
def test_every_config_field_is_read_somewhere():
    """Guard against a setting that exists but does nothing.

    ``show_ended`` and ``start_in_mini`` were both declared and never read, so
    the UI silently ignored them. A knob that does nothing is worse than no
    knob, because it looks like it works.
    """
    import pathlib
    from dataclasses import fields

    from observer.config import Config

    root = pathlib.Path(__file__).resolve().parent.parent
    sources = [p for p in root.rglob("*.py")
               if ".venv" not in p.parts and "tests" not in p.parts]
    blob = "\n".join(p.read_text(encoding="utf-8") for p in sources)

    unread = []
    for f in fields(Config):
        # The declaration in config.py itself does not count as a read.
        if blob.count(f.name) < 2:
            unread.append(f.name)
    assert not unread, f"config fields declared but never read: {unread}"


def test_show_ended_round_trips(tmp_path, monkeypatch):
    from observer import paths
    from observer.config import Config

    monkeypatch.setattr(paths, "cache_dir", lambda: tmp_path)
    Config(show_ended=True).save()
    assert Config.load().show_ended is True


def test_start_in_mini_round_trips(tmp_path, monkeypatch):
    from observer import paths
    from observer.config import Config

    monkeypatch.setattr(paths, "cache_dir", lambda: tmp_path)
    Config(start_in_mini=True).save()
    assert Config.load().start_in_mini is True
