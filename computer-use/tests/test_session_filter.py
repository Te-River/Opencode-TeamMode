"""Session screen-filter layer: pure pieces, the filter-only pump, backend + wiring."""

from __future__ import annotations

import ctypes
import json
import threading
import time

import pytest
from PIL import Image

from computeruse import capture as capture_mod
from computeruse import cli as cli_mod
from computeruse import indicator as indicator_mod
from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse.capture import Frame
from computeruse.server import ComputerUseServer, ToolFailure


# =========================================================================
# Pure configuration / rendering / decisions
# =========================================================================

def test_filter_mode_resolver_defaults_to_auto_and_never_disables_on_a_typo():
    assert indicator_mod.resolve_filter_mode(None, {}) == "auto"
    assert indicator_mod.resolve_filter_mode(None, {"CU_SCREEN_FILTER": "ON"}) == "on"
    assert indicator_mod.resolve_filter_mode(None, {"CU_SCREEN_FILTER": "off"}) == "off"
    assert indicator_mod.resolve_filter_mode(None, {"CU_SCREEN_FILTER": "wat"}) == "auto"
    assert indicator_mod.resolve_filter_mode("off", {"CU_SCREEN_FILTER": "on"}) == "off"


def test_filter_style_resolver_defaults_to_aurora_tint():
    assert indicator_mod.resolve_filter_style(None, {}) == "aurora-tint"
    assert indicator_mod.resolve_filter_style(None, {"CU_SCREEN_FILTER_STYLE": "minimal-edge"}) == "minimal-edge"
    assert indicator_mod.resolve_filter_style(None, {"CU_SCREEN_FILTER_STYLE": "high-visibility"}) == "high-visibility"
    assert indicator_mod.resolve_filter_style(None, {"CU_SCREEN_FILTER_STYLE": "neon"}) == "aurora-tint"


def test_filter_mode_enabled_matrix():
    assert indicator_mod.filter_mode_enabled("off", interactive=True) is False
    assert indicator_mod.filter_mode_enabled("on", interactive=False) is True
    assert indicator_mod.filter_mode_enabled("auto", interactive=True) is True
    assert indicator_mod.filter_mode_enabled("auto", interactive=False) is False


def test_filter_monitor_rects_handles_negative_origins_and_skips_bad_entries():
    monitors = [
        {"x": 0, "y": 0, "w": 1920, "h": 1080},
        {"x": -1280, "y": -200, "w": 1280, "h": 1024},
        {"x": 0, "y": 0, "w": 0, "h": 0},
    ]
    assert indicator_mod.filter_monitor_rects(monitors) == [
        (0, 0, 1920, 1080),
        (-1280, -200, 0, 824),
    ]


def _alpha_at(image, x, y):
    return image.getpixel((x, y))[3]


def test_render_filter_image_styles_and_paused_palette():
    aurora = indicator_mod.render_filter_image(240, 160, "aurora-tint", paused=False)
    minimal = indicator_mod.render_filter_image(240, 160, "minimal-edge", paused=False)
    high = indicator_mod.render_filter_image(240, 160, "high-visibility", paused=False)
    paused = indicator_mod.render_filter_image(240, 160, "aurora-tint", paused=True)

    # centre tint: aurora low alpha, minimal none, high-visibility stronger
    assert _alpha_at(aurora, 120, 120) == indicator_mod.FILTER_TINT_RGBA["aurora-tint"][3] > 0
    assert _alpha_at(minimal, 120, 120) == 0
    assert _alpha_at(high, 120, 120) > _alpha_at(aurora, 120, 120)
    assert _alpha_at(paused, 120, 120) == 0, "paused drops the full-screen tint"

    # 2px edge: warm gold active, amber paused
    assert aurora.getpixel((0, 80)) == indicator_mod.FILTER_EDGE_ACTIVE_RGBA
    assert minimal.getpixel((0, 80)) == indicator_mod.FILTER_EDGE_ACTIVE_RGBA
    assert paused.getpixel((0, 80)) == indicator_mod.FILTER_EDGE_PAUSED_RGBA

    # the permanent top-centre banner exists in every style
    for image in (aurora, minimal, high, paused):
        assert _alpha_at(image, 120, 16 + 20) > 0, "banner band missing"

    # an unknown style falls back to aurora-tint bytes
    assert indicator_mod.render_filter_image(64, 48, "bogus").tobytes() == indicator_mod.render_filter_image(
        64, 48, "aurora-tint"
    ).tobytes()


def test_filter_frame_bytes_is_premultiplied_bgra_of_the_right_size():
    data = indicator_mod.filter_frame_bytes(32, 24, "aurora-tint", paused=False)
    assert len(data) == 32 * 24 * 4
    paused = indicator_mod.filter_frame_bytes(32, 24, "aurora-tint", paused=True)
    assert data != paused


def test_filter_probe_decision_names_all_three_outcomes():
    seen = {"band_pixels": 256, "changed": 200, "blue_delta": 0}
    quiet = {"band_pixels": 256, "changed": 0, "blue_delta": 0}
    assert indicator_mod.filter_probe_decision(quiet, quiet) == "not-painted"
    assert indicator_mod.filter_probe_decision(seen, seen) == "leaked"
    assert indicator_mod.filter_probe_decision(seen, quiet) == "excluded"
    # a ticking clock (~50 px) is not a leak beside a 200-px control
    small = {"band_pixels": 256, "changed": 50, "blue_delta": 0}
    assert indicator_mod.filter_probe_decision(seen, small) == "excluded"
    # a noisy desktop raises the bar above the noise floor
    noisy = {"band_pixels": 256, "changed": 100, "blue_delta": 0}
    assert indicator_mod.filter_probe_decision(noisy, quiet, baseline_changed=40) == "not-painted"


# =========================================================================
# Own-overlay exclusion helpers (pure + target gate)
# =========================================================================

def test_skip_own_target_picks_the_first_non_own_visible_window_containing_the_point():
    own = {900}
    candidates = [
        (900, (0, 0, 1920, 1080)),   # own full-screen filter: skipped
        (111, (0, 0, 100, 100)),     # does not contain (50, 150)
        (222, (10, 20, 410, 320)),   # the real window under the point
        (333, (0, 0, 1920, 1080)),
    ]
    assert input_mod.skip_own_target(50, 150, candidates, own) == 222
    assert input_mod.skip_own_target(500, 500, candidates, own) == 333
    assert input_mod.skip_own_target(50, 150, candidates[:1], own) is None


def test_window_at_skip_own_walks_z_order_when_window_from_point_hits_our_overlay(monkeypatch):
    class FakeUser32:
        def __init__(self):
            self.order = {900: 111, 111: 222, 222: 0}

        def GetWindow(self, hwnd, cmd):
            return self.order.get(int(hwnd), 0)

        def IsWindowVisible(self, hwnd):
            return int(hwnd) in (111, 222, 900)

    rects = {
        900: [0, 0, 1920, 1080],
        111: [0, 0, 100, 100],
        222: [10, 20, 410, 320],
    }
    names = {900: "filter", 111: "other", 222: "Target - Notepad"}
    monkeypatch.setattr(
        input_mod, "window_at",
        lambda x, y: {"hwnd": 900, "title": "filter", "process": "python.exe", "pid": 1, "rect": rects[900]},
    )
    monkeypatch.setattr(input_mod, "window_rect", lambda hwnd: rects.get(int(hwnd)))
    monkeypatch.setattr(
        input_mod, "describe_window",
        lambda hwnd: {"hwnd": int(hwnd), "title": names.get(int(hwnd), ""), "process": "x", "pid": 1,
                      "rect": rects.get(int(hwnd))},
    )
    monkeypatch.setattr(input_mod, "_libs", lambda: (FakeUser32(), None))
    found = input_mod.window_at_skip_own(50, 150, {900})
    assert found["hwnd"] == 222
    assert input_mod.window_at_skip_own(50, 150, set())["hwnd"] == 900


def test_target_elevation_uses_skip_own_when_overlay_hwnds_are_given(monkeypatch):
    calls = []

    def fake_window_at_skip_own(x, y, own):
        calls.append((x, y, set(own)))
        return None

    monkeypatch.setattr(input_mod, "window_at_skip_own", fake_window_at_skip_own)
    monkeypatch.setattr(input_mod, "window_at", lambda x, y: pytest.fail("window_at must not be used"))
    out = safety_mod.target_elevation(10, 20, skip_hwnds={900})
    assert calls == [(10, 20, {900})]
    assert out["verdict"] == "unknown" and out["detail"] == "no window under the point"


# =========================================================================
# Indicator filter-only pump (fake Win32, no real overlay)
# =========================================================================

class FakeGdi32:
    def __init__(self):
        self._buffers = {}
        self._next = 100

    def CreateDIBSection(self, hdc, info, typ, bits, section, offset):
        obj = info._obj if hasattr(info, "_obj") else info
        header = obj.bmiHeader
        width = max(1, int(header.biWidth))
        height = max(1, -int(header.biHeight))
        buf = ctypes.create_string_buffer(width * height * 4)
        handle = self._next
        self._next += 1
        self._buffers[handle] = buf
        bits._obj.value = ctypes.addressof(buf)
        return handle

    def CreateCompatibleDC(self, hdc):
        return 1

    def SelectObject(self, dc, obj):
        return 1

    def DeleteDC(self, dc):
        return 1

    def DeleteObject(self, obj):
        return 1


class _Fn:
    """A ctypes-like callable: accepts argtypes/restype assignment."""

    def __init__(self, fn):
        self._fn = fn
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self._fn(*args)


class FakeUser32:
    def __init__(self):
        self.created = []
        self.positions = []
        self.show_calls = []
        self.visible = {}
        self.affinity = {}
        self.layered = []
        self.destroyed = []
        self.timers = {}
        self._next_hwnd = 5000
        self._next_timer = 1
        self.SetTimer = _Fn(self._set_timer)
        self.KillTimer = _Fn(self._kill_timer)
        self.SetWindowDisplayAffinity = _Fn(self._set_affinity)
        self.GetWindowDisplayAffinity = _Fn(self._get_affinity)

    def CreateWindowExW(self, ex, cls, title, style, x, y, w, h, parent, menu, hinst, param):
        hwnd = self._next_hwnd
        self._next_hwnd += 1
        self.created.append((hwnd, title, x, y, w, h, ex, style))
        self.visible[hwnd] = False
        self.affinity[hwnd] = 0
        return hwnd

    def DestroyWindow(self, hwnd):
        self.destroyed.append(int(hwnd))
        return True

    def SetWindowPos(self, hwnd, after, x, y, cx, cy, flags):
        after_val = after.value if isinstance(after, ctypes.c_void_p) else after
        self.positions.append((int(hwnd), after_val, int(cx), int(cy), int(flags)))
        return True

    def ShowWindow(self, hwnd, cmd):
        self.show_calls.append((int(hwnd), int(cmd)))
        self.visible[int(hwnd)] = int(cmd) != indicator_mod.SW_HIDE
        return True

    def IsWindowVisible(self, hwnd):
        return bool(self.visible.get(int(hwnd), False))

    def _set_affinity(self, hwnd, value):
        self.affinity[int(hwnd)] = int(value)
        return True

    def _get_affinity(self, hwnd, ptr):
        ptr._obj.value = int(self.affinity.get(int(hwnd), 0))
        return True

    def UpdateLayeredWindow(self, hwnd, dc, pt_dst, size, mem_dc, pt_src, color, blend, flags):
        self.layered.append(int(hwnd))
        return True

    def GetDC(self, hwnd):
        return 1

    def ReleaseDC(self, hwnd, dc):
        return 1

    def _set_timer(self, hwnd, timer_id, elapse, proc):
        tid = self._next_timer
        self._next_timer += 1
        self.timers[tid] = int(elapse)
        return tid

    def _kill_timer(self, hwnd, tid):
        self.timers.pop(int(tid), None)
        return True


def make_filter_pump(
    monkeypatch, rects=((0, 0, 200, 100),), *, style="aurora-tint", state=None, below_hwnd=None
):
    state = state if state is not None else {"active": False, "paused": False}
    ind = indicator_mod.Indicator(
        mode="filter-only",
        filter_mode="on",
        filter_style=style,
        session_active=lambda: state["active"],
        filter_paused=lambda: state["paused"],
        below_hwnd=below_hwnd,
    )
    fake_user = FakeUser32()
    ind._user32 = fake_user
    ind._gdi32 = FakeGdi32()
    ind._kernel32 = None
    ind._hinst = 1
    ind._ex_style = (
        indicator_mod.WS_EX_LAYERED | indicator_mod.WS_EX_TRANSPARENT | indicator_mod.WS_EX_TOPMOST
        | indicator_mod.WS_EX_TOOLWINDOW | indicator_mod.WS_EX_NOACTIVATE
    )
    ind._screen_dc = 1
    ind._running = True
    monkeypatch.setattr(indicator_mod, "filter_monitor_rects", lambda *a, **k: [tuple(r) for r in rects])
    ind._prepare_filter_surfaces()
    return ind, fake_user, state


def test_filter_pump_creates_one_layered_window_per_monitor_and_excludes_from_capture(monkeypatch):
    rects = ((0, 0, 200, 100), (-150, 0, 0, 100))
    ind, fake, _state = make_filter_pump(monkeypatch, rects=rects)
    assert len(ind._filter_windows) == 2
    assert len(ind.filter_window_handles) == 2
    assert ind.filter_topology() == ((0, (0, 0, 200, 100)), (1, (-150, 0, 0, 100)))
    created = {title: (x, y, w, h, ex) for _h, title, x, y, w, h, ex, _style in fake.created}
    assert created["filter_monitor_0"][:4] == (0, 0, 200, 100)
    assert created["filter_monitor_1"][:4] == (-150, 0, 150, 100)
    assert created["filter_monitor_0"][4] & indicator_mod.WS_EX_TRANSPARENT
    assert created["filter_monitor_0"][4] & indicator_mod.WS_EX_LAYERED
    # affinity readback succeeded on every window -> capture_mode affinity
    assert ind._filter_capture_mode == "affinity"
    assert ind._filter_capture_excluded is True
    assert ind._capture_gate_mode() == "affinity"


def test_filter_tick_shows_only_while_the_session_is_active_and_paints_below_banner(monkeypatch):
    ind, fake, state = make_filter_pump(monkeypatch)
    hwnds = list(ind._filter_windows.values())
    ind._windows[indicator_mod.BANNER_KEY] = 555  # an indicator banner is on screen

    ind._filter_tick()
    assert ind._filter_visible is False
    assert all(not fake.visible[h] for h in hwnds), "IDLE: the filter layer is hidden"

    state["active"] = True
    ind.filter_session_on()
    ind._filter_tick()
    assert ind._filter_visible is True
    assert all(fake.visible[h] for h in hwnds)
    assert set(fake.layered) >= set(hwnds)
    below_banner = {pos[1] for pos in fake.positions if pos[0] in hwnds}
    assert 555 in below_banner, "filter window must be Z-ordered below the banner"

    layered_before = len(fake.layered)
    state["paused"] = True
    ind._filter_tick()
    assert len(fake.layered) > layered_before, "paused palette repaints (amber border)"
    assert ind._filter_painted_paused is True

    state["active"] = False
    ind._filter_tick()
    assert ind._filter_visible is False
    assert all(not fake.visible[h] for h in hwnds)


def test_filter_hide_now_is_immediate_and_blocks_the_tick_from_resurfacing(monkeypatch):
    ind, fake, state = make_filter_pump(monkeypatch)
    state["active"] = True
    ind.filter_session_on()
    ind._filter_tick()
    assert ind._filter_visible is True
    assert ind.filter_hide_now() is True
    assert ind._filter_visible is False
    assert all(not fake.visible[h] for h in ind._filter_windows.values())
    ind._filter_tick()
    assert ind._filter_visible is False, "filter_session_off keeps the tick from showing again"


def test_suspend_message_hides_both_indicator_and_filter_windows(monkeypatch):
    ind, fake, state = make_filter_pump(monkeypatch)
    state["active"] = True
    ind.filter_session_on()
    ind._filter_tick()
    assert ind._filter_visible is True
    # The hide gate must consider the filter's capture_mode too.
    ind._filter_capture_mode = "hide"
    assert ind._capture_gate_mode() == "hide"
    ind._on_message(indicator_mod.WM_APP_SUSPEND, 0)
    assert ind._hide_ack.is_set()
    assert ind._filter_visible is False
    assert all(not fake.visible[h] for h in ind._filter_windows.values())
    ind._on_message(indicator_mod.WM_APP_RESUME, 0)
    ind._filter_tick()
    assert ind._filter_visible is True
    assert all(fake.visible[h] for h in ind._filter_windows.values())


def test_probe_affinity_toggle_turns_exclusion_off_then_back_on(monkeypatch):
    ind, fake, _state = make_filter_pump(monkeypatch)
    hwnds = list(ind._filter_windows.values())
    off = ind.filter_set_affinity_enabled(False)
    assert off == [0] * len(hwnds)
    assert all(fake.affinity[h] == 0 for h in hwnds)
    back = ind.filter_set_affinity_enabled(True)
    assert back == [indicator_mod.WDA_EXCLUDEFROMCAPTURE] * len(hwnds)
    assert ind._filter_capture_mode == "affinity"


# =========================================================================
# SessionFilterBackend: probe orchestration + cache + fail-closed
# =========================================================================

def make_frame(width=16, height=16, pixel=(0, 0, 0, 255), changed=None):
    pixels = [pixel] * (width * height)
    if changed is not None:
        for index in range(len(pixels)):
            pixels[index] = changed
    raw = b"".join(bytes(p) for p in pixels)
    return Frame(raw=raw, width=width, height=height, left=0, top=0, sha1="x")


class FakePump:
    def __init__(self):
        self.started = 0
        self.stopped = 0
        self.running = True
        self.probe_begins = 0
        self.probe_ends = 0
        self.affinity_calls = []
        self.capture_mode = "affinity"
        self.session_on_calls = 0
        self.hide_now_calls = 0
        self._handles = [7001, 7002]
        self._topology = ((0, (0, 0, 16, 16)),)
        self._visible = False

    @property
    def filter_window_handles(self):
        return list(self._handles)

    def start(self):
        self.started += 1
        return {"running": self.running, "enabled": False, "error": None if self.running else "boom"}

    def stop(self):
        self.stopped += 1
        self.running = False

    def snapshot(self):
        return {
            "running": self.running,
            "filter_enabled": True,
            "filter_visible": self._visible,
            "filter_capture_mode": self.capture_mode,
            "filter_affinity": 17,
            "capture_mode": self.capture_mode if self.running else "off",
        }

    def filter_topology(self):
        return self._topology

    def filter_probe_begin(self):
        self.probe_begins += 1
        self._visible = True

    def filter_probe_end(self):
        self.probe_ends += 1
        self._visible = False

    def filter_set_affinity_enabled(self, enabled):
        self.affinity_calls.append(bool(enabled))
        return []

    def filter_set_capture_mode(self, mode):
        self.capture_mode = mode

    def filter_session_on(self):
        self.session_on_calls += 1
        self._visible = True

    def filter_hide_now(self):
        self.hide_now_calls += 1
        self._visible = False
        return True


def make_backend(frames, **kwargs):
    pump = FakePump()
    queue = list(frames)
    calls = {"grab": 0}

    def grab(region=None):
        calls["grab"] += 1
        if not queue:
            raise AssertionError("probe grabbed more frames than scripted")
        return queue.pop(0)

    backend = indicator_mod.SessionFilterBackend(
        mode=kwargs.pop("mode", "on"),
        style=kwargs.pop("style", "aurora-tint"),
        pump_factory=lambda: pump,
        grab=grab,
        sleep=lambda _s: None,
        interactive=True,
        **kwargs,
    )
    backend._test_queue = queue
    return backend, pump, calls


def test_backend_probe_passes_in_affinity_mode_and_caches_by_topology():
    black = make_frame()
    lit = make_frame(changed=(10, 20, 30, 255))
    backend, pump, calls = make_backend([black, black, lit, black, black])
    result = backend.start_session_filter()
    assert result["ok"] is True and result["enabled"] is True
    assert result["backend"] == "indicator-overlay"
    assert result["capture_mode"] == "affinity"
    assert result["style"] == "aurora-tint"
    assert result["affinity"] == 17
    probe = result["probe"]
    assert probe["verdict"] == "true" and probe["capture_mode"] == "affinity"
    assert probe["cached"] is False and probe["at"]
    assert calls["grab"] == 5
    assert pump.affinity_calls == [False, True]
    assert pump.probe_begins == 1 and pump.probe_ends == 1
    assert pump.session_on_calls == 1
    assert pump.capture_mode == "affinity"
    assert backend.window_handles() == [7001, 7002]
    assert backend.capture_guard() is None

    # second start (same topology+style) reuses the cached probe: no new grabs
    again = backend.start_session_filter()
    assert again["ok"] is True and again["probe"]["cached"] is True
    assert calls["grab"] == 5
    assert pump.started == 2 and pump.session_on_calls == 2
    # a monitor topology change invalidates the cache and re-runs the probe
    pump._topology = ((0, (0, 0, 32, 32)),)
    backend._test_queue.extend([black, black, lit, black, black])
    moved = backend.start_session_filter()
    assert moved["probe"]["cached"] is False
    assert calls["grab"] == 10
    status = backend.status()
    assert status["enabled"] is True
    assert status["probe"]["verdict"] == "true"
    assert set(status) >= {"enabled", "backend", "capture_mode", "style", "affinity"}
    assert backend.hide_session_filter() == {"ok": True, "hidden": True}
    backend.close()
    assert pump.stopped == 1


def test_backend_probe_not_painted_fails_as_filter_unavailable():
    black = make_frame()
    backend, pump, _calls = make_backend([black, black, black, black, black])
    result = backend.start_session_filter()
    assert result["ok"] is False and result["enabled"] is False
    assert result["error"] == "filter-unavailable"
    assert not result.get("leak")
    assert result["probe"]["verdict"] == "false"
    assert pump.hide_now_calls == 1


def test_backend_probe_leak_falls_back_to_hide_mode_and_passes():
    black = make_frame()
    lit = make_frame(changed=(10, 20, 30, 255))
    # noise pair; attempt1 (leaked, retried); attempt2 (leaked); hidden pair clean
    frames = [black, black] + [lit] * 6 + [black, black]
    backend, pump, _calls = make_backend(frames)
    result = backend.start_session_filter()
    assert result["ok"] is True and result["enabled"] is True
    assert result["capture_mode"] == "hide"
    assert result["probe"]["verdict"] == "true"
    assert pump.capture_mode == "hide"
    assert pump.hide_now_calls == 1


def test_backend_probe_leak_that_survives_hide_is_filter_capture_leak():
    black = make_frame()
    lit = make_frame(changed=(10, 20, 30, 255))
    # noise pair; two leaked samples; both hidden attempts still show the filter
    frames = [black, black] + [lit] * 10
    backend, _pump, _calls = make_backend(frames)
    result = backend.start_session_filter()
    assert result["ok"] is False and result["enabled"] is False
    assert result["leak"] is True
    assert result["error"] == "filter-capture-leak"
    assert result["probe"]["verdict"] == "false"


def test_backend_filter_off_is_a_no_op_and_never_builds_a_pump():
    def boom():
        raise AssertionError("filter off must not start a pump")

    backend = indicator_mod.SessionFilterBackend(mode="off", pump_factory=boom, grab=boom, sleep=lambda _s: None)
    result = backend.start_session_filter()
    assert result == {
        "ok": True, "enabled": False, "backend": "indicator-overlay", "capture_mode": "off",
        "style": "aurora-tint", "affinity": None, "reason": "filter-off", "probe": None,
    }
    assert backend.window_handles() == []
    assert backend.hide_session_filter() == {"ok": True, "hidden": True}
    status = backend.status()
    assert status["enabled"] is False and status["capture_mode"] == "off"
    backend.close()


def test_backend_auto_noninteractive_desktop_reports_disabled():
    backend = indicator_mod.SessionFilterBackend(
        mode="auto", interactive=False, pump_factory=lambda: pytest.fail("no pump"), sleep=lambda _s: None
    )
    result = backend.start_session_filter()
    assert result["ok"] is True and result["enabled"] is False
    assert result["reason"] == "not-interactive-desktop"
    assert result["capture_mode"] == "off"


# =========================================================================
# Server wiring
# =========================================================================

class FakeIndicator:
    window_handles = [11, 12, 13, 14]

    def start(self):
        return self.snapshot()

    def stop(self):
        pass

    def pulse(self, x=None, y=None):
        pass

    def resume_capture(self):
        return False

    def snapshot(self):
        return {"enabled": True, "running": True, "capture_mode": "affinity", "visible": False}


class FakeFilterBackend:
    def __init__(self, enabled=True, probe=None, window_handles=None, status_extra=None):
        self.enabled = enabled
        self.probe = probe
        self._handles = list(window_handles or [])
        self.start_calls = 0
        self.hide_calls = 0
        self.started = False
        self.guard = None
        self.order = []
        self._status_extra = status_extra or {}

    def start_session_filter(self):
        self.start_calls += 1
        self.started = True
        return {
            "ok": True, "enabled": self.enabled, "backend": "fake", "capture_mode": "affinity",
            "style": "aurora-tint", "affinity": 17, "probe": self.probe,
        }

    def hide_session_filter(self):
        self.hide_calls += 1
        self.order.append("hide")
        self.started = False
        return {"ok": True, "hidden": True}

    def status(self):
        out = {
            "enabled": bool(self.started),
            "backend": "fake",
            "capture_mode": "affinity" if self.started else "off",
            "style": "aurora-tint",
            "affinity": 17,
            "active": bool(self.started),
            "probe": self.probe,
        }
        out.update(self._status_extra)
        return out

    def window_handles(self):
        return list(self._handles)

    def capture_guard(self):
        return self.guard if self.started else None

    def close(self):
        self.order.append("close")


class FakeGuard:
    def __init__(self, mode="hide", suspend_ok=True):
        self.mode = mode
        self.suspend_ok = suspend_ok
        self.suspends = 0
        self.resumes = 0

    def snapshot(self):
        return {"running": True, "capture_mode": self.mode}

    def suspend_capture(self):
        self.suspends += 1
        return self.suspend_ok

    def resume_capture(self):
        self.resumes += 1
        return True


def make_server(tmp_path, monkeypatch, *, indicator=None, filter_backend=None):
    srv = ComputerUseServer(
        budget=0, ttl_days=1, audit_root=str(tmp_path / "audit"), log=lambda _m: None,
        indicator=indicator, filter_backend=filter_backend, shared=True,
    )
    srv._runtime_ready = True
    monkeypatch.setattr(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None},
    )
    monkeypatch.setattr(
        safety_mod, "target_elevation",
        lambda x, y, **kw: {"verdict": "ok", "detail": None, "target": None},
    )
    monkeypatch.setattr(input_mod, "foreground_window", lambda: {"hwnd": 222, "title": "Target - Notepad",
                                                                 "process": "notepad.exe", "pid": 42,
                                                                 "rect": [10, 20, 410, 320]})
    image = Image.new("RGB", (2, 2), (50, 50, 50))
    frame = Frame(raw=bytes((30, 30, 30, 255)), width=1, height=1, left=0, top=0, sha1="sha")
    srv._shot = lambda region=None, display=None: (frame, image.copy(), True, None)
    return srv


def body_of(result):
    return json.loads(result["content"][0]["text"])


def test_own_overlay_hwnds_unions_indicator_and_filter_windows(tmp_path, monkeypatch):
    backend = FakeFilterBackend(window_handles=[900, 901])
    srv = make_server(tmp_path, monkeypatch, indicator=FakeIndicator(), filter_backend=backend)
    assert srv._own_overlay_hwnds() == {11, 12, 13, 14, 900, 901}
    assert not hasattr(srv, "_own_indicator_hwnds"), "the alias was removed"


def test_list_windows_and_focus_ignore_filter_windows(tmp_path, monkeypatch):
    backend = FakeFilterBackend(window_handles=[900])
    filter_row = {"hwnd": 900, "title": "Target - filter overlay", "process": "python.exe", "pid": 1,
                  "rect": [0, 0, 1920, 1080]}
    real = {"hwnd": 222, "title": "Target - Notepad", "process": "notepad.exe", "pid": 42,
            "rect": [10, 20, 410, 320]}
    srv = make_server(tmp_path, monkeypatch, indicator=FakeIndicator(), filter_backend=backend)
    srv.call_tool("start", {})
    monkeypatch.setattr(input_mod, "visible_windows", lambda limit=20: [dict(filter_row), dict(real)])

    def fake_find(pattern, limit=8):
        needle = pattern.lower()
        return [dict(row) for row in (filter_row, real) if needle in row["title"].lower()]

    monkeypatch.setattr(input_mod, "find_windows", fake_find)
    body = body_of(srv.call_tool("list_windows", {}))
    assert [row["hwnd"] for row in body["windows"]] == [222]

    # window: resolution never lands on the filter window
    assert computeruse_resolve_window("Target", srv)["hwnd"] == 222
    with pytest.raises(ToolFailure):
        computeruse_resolve_window("filter overlay", srv)

    # focus_window ignores a filter window even when it is the "foreground" match
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(filter_row))
    srv._mutate = lambda **kwargs: {"ok": True}
    envelope = body_of(srv.call_tool("focus_window", {"title": "Target", "settle_ms": 0}))
    assert envelope["window"]["hwnd"] == 222


def computeruse_resolve_window(name, srv):
    from computeruse.server import _resolve_window
    return _resolve_window(name, exclude_hwnds=srv._own_overlay_hwnds())


def test_shot_suspends_and_resumes_the_filter_guard_in_hide_mode(tmp_path, monkeypatch):
    guard = FakeGuard(mode="hide")
    backend = FakeFilterBackend()
    backend.guard = guard
    srv = make_server(tmp_path, monkeypatch, indicator=None, filter_backend=backend)
    import types

    srv._shot = types.MethodType(ComputerUseServer._shot, srv)
    srv.call_tool("start", {})
    monkeypatch.setattr(capture_mod, "grab", lambda region=None, display=None: Frame(
        raw=bytes((1, 2, 3, 255)), width=1, height=1, left=0, top=0, sha1="x"
    ))
    _frame, _image, clean, reason = srv._shot()
    assert clean is True and reason is None
    assert guard.suspends == 1 and guard.resumes == 1

    # with the pulse indicator ALSO in hide mode both overlays are suspended
    ind_guard = FakeGuard(mode="hide")
    monkeypatch.setattr(srv, "indicator", ind_guard)
    _frame, _image, clean, _reason = srv._shot()
    assert clean is True
    assert ind_guard.suspends == 1 and ind_guard.resumes == 1
    assert guard.suspends == 2 and guard.resumes == 2

    # a suspend that never acks retries once and marks the frame unclean
    stuck = FakeGuard(mode="hide", suspend_ok=False)
    monkeypatch.setattr(srv, "indicator", stuck)
    _frame, _image, clean, reason = srv._shot()
    assert clean is False and reason == "timeout"
    assert stuck.suspends == 2
    srv.call_tool("stop", {})


def test_control_status_filter_block_carries_the_probe(tmp_path, monkeypatch):
    probe = {"verdict": "true", "capture_mode": "affinity", "at": "2026-01-01T00:00:00", "cached": False}
    backend = FakeFilterBackend(probe=probe)
    srv = make_server(tmp_path, monkeypatch, indicator=FakeIndicator(), filter_backend=backend)
    srv.call_tool("start", {})
    status = body_of(srv.call_tool("control_status", {}))
    block = status["filter"]
    assert block["enabled"] is True
    assert block["backend"] == "fake"
    assert block["capture_mode"] == "affinity"
    assert block["style"] == "aurora-tint"
    assert block["probe"] == probe
    assert set(status["session"]["filter"]) >= {"enabled", "backend", "capture_mode", "style", "affinity"}
    srv.call_tool("stop", {})


def test_server_wires_the_real_filter_backend_without_doubling_the_pulse_indicator(tmp_path, monkeypatch):
    monkeypatch.setenv("CU_SCREEN_FILTER", "on")
    srv = ComputerUseServer(
        budget=0, ttl_days=1, audit_root=str(tmp_path / "audit"), log=lambda _m: None
    )
    try:
        assert isinstance(srv.session.filter_backend, indicator_mod.SessionFilterBackend)
        assert srv.session.filter_backend._mode == "on"
        # the pulse Indicator never grows its own filter layer
        assert srv.indicator.snapshot()["filter_enabled"] is False
    finally:
        srv.session.filter_backend.close()


def test_cu_screen_filter_off_still_enforces_the_start_stop_gate(tmp_path, monkeypatch):
    pump_calls = []

    def no_pump():
        pump_calls.append(1)
        raise AssertionError("filter off must not start a pump")

    backend = indicator_mod.SessionFilterBackend(mode="off", pump_factory=no_pump, grab=no_pump, sleep=lambda _s: None)
    srv = make_server(tmp_path, monkeypatch, indicator=None, filter_backend=backend)
    refused = body_of(srv.call_tool("click", {"x": 1, "y": 2}))
    assert refused["refused"] == "session-not-started"
    started = body_of(srv.call_tool("start", {}))
    assert started["ok"] is True and started["state"] == "ACTIVE"
    assert started["filter"]["enabled"] is False
    assert started["filter"]["capture_mode"] == "off"
    assert pump_calls == []
    status = body_of(srv.call_tool("control_status", {}))
    assert status["filter"]["enabled"] is False
    assert status["session"]["state"] == "ACTIVE"
    stopped = body_of(srv.call_tool("stop", {}))
    assert stopped["ok"] is True
    after = body_of(srv.call_tool("click", {"x": 1, "y": 2}))
    assert after["refused"] == "session-not-started", "the bracket gate is still mandatory"


def test_teardown_releases_held_inputs_before_hiding_the_filter(tmp_path, monkeypatch):
    order = []
    backend = FakeFilterBackend()
    backend.order = order
    srv = make_server(tmp_path, monkeypatch, indicator=None, filter_backend=backend)

    def fake_send(*events):
        order.append(("send", list(events)))
        return None

    monkeypatch.setattr(input_mod, "_send", fake_send)
    input_mod._HELD_KEYS.clear()
    input_mod._HELD_BUTTONS.clear()
    try:
        srv.call_tool("start", {})
        input_mod._track_events([
            input_mod._key_event(0x11),
            input_mod._mouse_event(input_mod.MOUSEEVENTF_LEFTDOWN),
        ])
        assert input_mod._HELD_KEYS == {0x11} and input_mod._HELD_BUTTONS == {"left"}
        srv.call_tool("stop", {})
        kinds = [entry[0] if isinstance(entry, tuple) else entry for entry in order[-2:]]
        assert kinds == ["send", "hide"], "cleanup step a releases held inputs BEFORE the filter goes"
        _tag, events = order[-2]
        assert {ev.type for ev in events} == {input_mod.INPUT_KEYBOARD, input_mod.INPUT_MOUSE}
        keyboard = [ev for ev in events if ev.type == input_mod.INPUT_KEYBOARD]
        mouse = [ev for ev in events if ev.type == input_mod.INPUT_MOUSE]
        assert keyboard == [] or all(ev.ki.dwFlags & input_mod.KEYEVENTF_KEYUP for ev in keyboard)
        assert all(ev.mi.dwFlags in (input_mod.MOUSEEVENTF_LEFTUP, input_mod.MOUSEEVENTF_RIGHTUP,
                                     input_mod.MOUSEEVENTF_MIDDLEUP) for ev in mouse)
        assert not input_mod._HELD_KEYS and not input_mod._HELD_BUTTONS
    finally:
        input_mod._HELD_KEYS.clear()
        input_mod._HELD_BUTTONS.clear()


def test_held_input_release_never_moves_or_clicks(monkeypatch):
    sent = []
    monkeypatch.setattr(input_mod, "_send", lambda *events: sent.append(list(events)))
    input_mod._HELD_KEYS.clear()
    input_mod._HELD_BUTTONS.clear()
    try:
        input_mod._track_events([input_mod._key_event(0x10), input_mod._mouse_event(input_mod.MOUSEEVENTF_RIGHTDOWN)])
        result = input_mod.release_held_inputs()
        assert result["error"] is None and result["keys"] == [0x10] and result["buttons"] == ["right"]
        flat = [ev for batch in sent for ev in batch]
        assert all(
            (ev.type == input_mod.INPUT_KEYBOARD and ev.ki.dwFlags & input_mod.KEYEVENTF_KEYUP)
            or (ev.type == input_mod.INPUT_MOUSE and ev.mi.dwFlags == input_mod.MOUSEEVENTF_RIGHTUP)
            for ev in flat
        )
        assert not any(ev.type == input_mod.INPUT_MOUSE and ev.mi.dwFlags & input_mod.MOUSEEVENTF_MOVE for ev in flat)
        assert not input_mod._HELD_KEYS and not input_mod._HELD_BUTTONS
        # empty cleanup sends nothing
        before = len(sent)
        assert input_mod.release_held_inputs()["events"] == 0
        assert len(sent) == before
    finally:
        input_mod._HELD_KEYS.clear()
        input_mod._HELD_BUTTONS.clear()


def test_release_held_inputs_partial_failure_keeps_only_undelivered(monkeypatch):
    input_mod._HELD_KEYS.clear()
    input_mod._HELD_BUTTONS.clear()

    def partial_send(*events):
        input_mod._track_events(events[:1])  # only the first KEYUP reached SendInput
        raise input_mod.InputError("SendInput delivered 1/2 events (GetLastError=0)")

    monkeypatch.setattr(input_mod, "_send", partial_send)
    try:
        input_mod._track_events([
            input_mod._key_event(0x11),
            input_mod._mouse_event(input_mod.MOUSEEVENTF_LEFTDOWN),
        ])
        result = input_mod.release_held_inputs()
        assert result["error"]
        assert result["remaining"] == {"keys": [], "buttons": ["left"]}
        assert 0x11 not in input_mod._HELD_KEYS
        assert input_mod._HELD_BUTTONS == {"left"}
    finally:
        input_mod._HELD_KEYS.clear()
        input_mod._HELD_BUTTONS.clear()


def test_start_resets_the_image_ledger_for_each_session(tmp_path, monkeypatch):
    backend = FakeFilterBackend(enabled=False)
    srv = make_server(tmp_path, monkeypatch, indicator=None, filter_backend=backend)
    srv.images.note_attached("key", "sha1", 500)
    srv.images.note_deduped()
    srv.images.note_budget_skip()
    first = body_of(srv.call_tool("start", {}))
    snap = srv.images.snapshot()
    assert snap["attached"] == 0 and snap["bytes_sent"] == 0
    assert snap["deduped"] == 0 and snap["skipped_budget"] == 0
    assert snap["tracked_targets"] == 0
    assert snap["session_seq"] == first["session_seq"] == 1
    status = body_of(srv.call_tool("control_status", {}))
    assert status["image_attachments"]["session_seq"] == 1
    srv.call_tool("stop", {})
    srv.call_tool("start", {})
    assert srv.images.snapshot()["session_seq"] == 2
    srv.call_tool("stop", {})


def test_run_filter_probe_maps_backend_outcomes(monkeypatch):
    class Backend:
        def __init__(self, result, fail=False):
            self.result = result
            self.fail = fail
            self.closed = 0

        def start_session_filter(self):
            if self.fail:
                raise RuntimeError("boom")
            return self.result

        def status(self):
            return {}

        def close(self):
            self.closed += 1

    holders = {}

    def fake_backend(*args, **kwargs):
        holder = holders["next"]
        return holder

    monkeypatch.setattr(indicator_mod, "SessionFilterBackend", fake_backend)
    holders["next"] = Backend({"ok": True, "enabled": True, "capture_mode": "affinity",
                               "probe": {"verdict": "true", "capture_mode": "affinity"}})
    out = cli_mod.run_filter_probe(env={"CU_SCREEN_FILTER": "on"})
    assert out["verdict"] == "true" and out["capture_mode"] == "affinity"
    assert holders["next"].closed == 1

    holders["next"] = Backend({"ok": False, "enabled": False, "capture_mode": "hide",
                               "error": "filter-capture-leak",
                               "probe": {"verdict": "false", "reason": "filter-capture-leak"}})
    out = cli_mod.run_filter_probe(env={"CU_SCREEN_FILTER": "on"})
    assert out["verdict"] == "false"
    assert out["reason"] == "filter-capture-leak"

    holders["next"] = Backend({}, fail=True)
    out = cli_mod.run_filter_probe(env={"CU_SCREEN_FILTER": "on"})
    assert out["verdict"] == "false", "a crash on an interactive desktop is a failure, not n/a"

    assert cli_mod.run_filter_probe(env={"CU_SCREEN_FILTER": "off"})["verdict"] == "n/a"


def test_run_filter_probe_noninteractive_is_na_for_any_non_off_mode(monkeypatch):
    monkeypatch.setattr(indicator_mod, "interactive_desktop", lambda: False)
    monkeypatch.setattr(
        indicator_mod, "SessionFilterBackend", lambda *a, **k: pytest.fail("must not build a backend")
    )
    for mode in ("on", "auto"):
        out = cli_mod.run_filter_probe(env={"CU_SCREEN_FILTER": mode})
        assert out["verdict"] == "n/a", mode
        assert out["reason"] == "not-interactive-desktop"


def test_run_selftest_exit_code_priority_and_exception_mapping(monkeypatch):
    assert cli_mod._combine_exit(0, "true") == 0
    assert cli_mod._combine_exit(0, "n/a") == 2
    assert cli_mod._combine_exit(0, "false") == 1
    assert cli_mod._combine_exit(1, "n/a") == 1, "a hard failure must never be downgraded to n/a"
    assert cli_mod._combine_exit(1, "true") == 1
    assert cli_mod._combine_exit(2, "false") == 1
    assert cli_mod._combine_exit(2, "true") == 2

    def boom(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli_mod, "run_filter_probe", boom)
    payload, code = cli_mod.run_selftest(filter_probe=True)
    assert payload["filter"]["verdict"] == "false"
    assert "boom" in payload["filter"]["reason"]
    assert code == 1


def test_indicator_snapshot_has_one_filter_surface_not_two(monkeypatch):
    snap = indicator_mod.Indicator(mode="off", sound="off").snapshot()
    assert "filter" not in snap, "no nested filter block (control_status.filter is the one block)"
    assert {"filter_enabled", "filter_style", "filter_visible", "filter_capture_mode", "filter_affinity"} <= set(snap)


def test_filter_windows_are_z_ordered_below_the_pulse_banner(monkeypatch):
    ind, fake, state = make_filter_pump(monkeypatch, below_hwnd=lambda: 777)
    assert ind._windows == {}
    state["active"] = True
    ind.filter_session_on()
    ind._filter_tick()
    hwnds = set(ind._filter_windows.values())
    assert hwnds
    below = {pos[1] for pos in fake.positions if pos[0] in hwnds}
    assert 777 in below, "filter must be placed below the OTHER indicator's banner hwnd"
    # hwnd 0 (e.g. banner not started yet) is a safe skip, not a crash
    ind2, fake2, state2 = make_filter_pump(monkeypatch, below_hwnd=lambda: 0)
    state2["active"] = True
    ind2.filter_session_on()
    ind2._filter_tick()
    assert ind2._filter_visible is True
    assert fake2.positions, "the topmost placement still happened"
    assert all(pos[1] != 777 for pos in fake2.positions)


def test_filter_hide_now_cannot_be_undone_by_a_concurrent_tick(monkeypatch):
    ind, fake, state = make_filter_pump(monkeypatch)
    state["active"] = True
    ind.filter_session_on()
    inside = threading.Event()
    release = threading.Event()
    real_show = ind._show_filter_windows

    def slow_show():
        inside.set()
        release.wait(2.0)
        return real_show()

    ind._show_filter_windows = slow_show
    ticker = threading.Thread(target=ind._filter_tick, daemon=True)
    ticker.start()
    assert inside.wait(1.0)
    hide_box = {}
    hider = threading.Thread(target=lambda: hide_box.setdefault("ok", ind.filter_hide_now()), daemon=True)
    hider.start()
    time.sleep(0.05)
    release.set()
    ticker.join(3.0)
    hider.join(3.0)
    assert hide_box.get("ok") is True
    assert ind._filter_visible is False
    assert all(not fake.visible[h] for h in ind._filter_windows.values())


def test_hide_stops_the_filter_timer_and_session_on_rearms_it(monkeypatch):
    ind, fake, state = make_filter_pump(monkeypatch)
    state["active"] = True
    ind._ensure_filter_timer()
    assert ind._filter_timer_id and len(fake.timers) == 1
    ind.filter_session_on()
    ind._filter_tick()
    assert ind._filter_visible is True
    ind.filter_hide_now()
    assert ind._filter_timer_id == 0 and fake.timers == {}, "hide kills the 200 ms timer"
    assert ind._filter_visible is False
    ind.filter_session_on()
    ind._on_message(indicator_mod.WM_APP_FILTER_ON, 0)
    assert ind._filter_timer_id != 0 and len(fake.timers) == 1, "on re-arms the timer on the window thread"
    assert ind._filter_visible is True


def test_backend_retries_a_transient_leak_once_before_failing():
    black = make_frame()
    lit = make_frame(changed=(10, 20, 30, 255))
    # noise pair; sample1 leaks; retry sample2 is clean -> probe passes as affinity
    frames = [black, black, lit, lit, lit, lit, black, black]
    backend, pump, calls = make_backend(frames)
    result = backend.start_session_filter()
    assert result["ok"] is True and result["capture_mode"] == "affinity"
    assert result["probe"]["verdict"] == "true"
    assert pump.probe_begins == 2, "the leak sample was retried once"
    assert calls["grab"] == 8
