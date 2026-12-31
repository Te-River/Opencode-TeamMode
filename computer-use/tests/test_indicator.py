"""The desktop indicator's pure half — no real window, no real desktop.

What can be pure is pinned here: the env/flag resolvers, the inert ``off`` mode,
the non-Windows no-op, the generated WAV, the border detector the CLI probe uses,
and the server wiring through an injected fake.  The genuinely visual half (a
layered window excluded from capture) is what ``--selftest --indicator-probe`` is
for; a unit test cannot see a screen, and pretending it did would be the
overstated claim this package exists to avoid.
"""

import itertools
import os
import time
import wave

import pytest

from computeruse import indicator as indicator_mod
from computeruse import server as cu_server
from computeruse.capture import Frame
from computeruse.server import ComputerUseServer


# =========================================================================
# Configuration resolvers
# =========================================================================

def test_mode_defaults_to_auto_and_a_typo_never_disables_it():
    assert indicator_mod.resolve_mode(None, {}) == "auto"
    assert indicator_mod.resolve_mode(None, {"CU_INDICATOR": "ON"}) == "on"
    assert indicator_mod.resolve_mode(None, {"CU_INDICATOR": "wat"}) == "auto"


def test_flag_overrides_env():
    env = {"CU_INDICATOR": "on", "CU_INDICATOR_SOUND": "both", "CU_INDICATOR_IDLE_S": "20"}
    assert indicator_mod.resolve_mode("off", env) == "off"
    assert indicator_mod.resolve_sound("off", env) == "off"
    assert indicator_mod.resolve_idle_s("5", env) == 5.0


def test_sound_choices_and_fallbacks():
    assert indicator_mod.resolve_sound(None, {}) == "both"
    assert indicator_mod.resolve_sound(None, {"CU_INDICATOR_SOUND": "start"}) == "start"
    assert indicator_mod.resolve_sound(None, {"CU_INDICATOR_SOUND": "nope"}) == "both"


def test_idle_is_clamped_to_the_documented_range():
    assert indicator_mod.resolve_idle_s(None, {}) == indicator_mod.DEFAULT_IDLE_S
    assert indicator_mod.resolve_idle_s("1", {}) == indicator_mod.IDLE_MIN_S
    assert indicator_mod.resolve_idle_s("999", {}) == indicator_mod.IDLE_MAX_S
    assert indicator_mod.resolve_idle_s("abc", {}) == indicator_mod.DEFAULT_IDLE_S
    assert indicator_mod.resolve_idle_s("12.5", {}) == 12.5


# =========================================================================
# Inert modes: off / non-Windows
# =========================================================================

def test_off_mode_starts_no_thread_and_touches_nothing():
    ind = indicator_mod.Indicator(mode="off", sound="off")
    snap = ind.start()
    assert snap["enabled"] is False
    assert snap["mode"] == "off"
    assert snap["running"] is False
    assert snap["capture_mode"] == "off"
    assert snap["error"] is None
    ind.pulse(10, 20)
    assert ind.snapshot()["pulses"] == 0, "off means zero work, not a hidden pulse"
    ind.stop()
    assert ind.snapshot()["error"] is None


def test_non_windows_is_a_named_noop(monkeypatch):
    monkeypatch.setattr(indicator_mod, "IS_WINDOWS", False)
    ind = indicator_mod.Indicator(mode="on", sound="off")
    snap = ind.start()
    assert snap["enabled"] is False
    assert snap["error"] == "not-windows"
    ind.pulse()
    ind.stop()
    assert ind.snapshot()["error"] == "not-windows"


def test_snapshot_carries_the_documented_contract():
    snap = indicator_mod.Indicator(mode="off", sound="off").snapshot()
    expected = {
        "enabled", "mode", "running", "visible", "state", "capture_mode",
        "capture_excluded", "affinity", "affinity_readbacks", "hotkey", "panic_armed", "idle_s",
        "sound", "sound_error", "font", "font_error", "paint_error",
        "pulses", "shows", "hides", "capture_suspends", "capture_timeouts", "hide_failures",
        "target", "monitor", "work_area", "overlaps_taskbar", "frame_mode",
        "taskbar_edge_px", "taskbar_band_touched", "taskbar_state",
        "flow_phase", "ambient_windows", "ambient_alpha_max", "ambient_fps",
        "ambient_fps_target", "ambient_fps_actual", "frame_ms_avg", "frame_ms_p95",
        "dropped_frames",
        "taskbar_lit", "window_count", "error",
    }
    assert expected <= set(snap)
    assert snap["capture_excluded"] == "unknown"


def test_hotkey_falls_back_and_callables_are_read_not_copied():
    ind = indicator_mod.Indicator(mode="off", hotkey=lambda: "Ctrl+Alt+Shift+F11")
    assert ind.snapshot()["hotkey"] == "Ctrl+Alt+Shift+F11"
    bad = indicator_mod.Indicator(mode="off", hotkey=lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert bad.snapshot()["hotkey"] == indicator_mod.HOTKEY_FALLBACK


# =========================================================================
# Sound: a real generated WAV
# =========================================================================

def test_generated_wav_is_playable_and_has_the_documented_length(tmp_path):
    path = tmp_path / "tone.wav"
    info = indicator_mod.write_tone_wav(str(path), [(660.0, 60.0), (880.0, 60.0)])
    assert path.exists()
    with wave.open(str(path)) as handle:
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        assert handle.getframerate() == 44100
        assert handle.getnframes() == info["samples"]
    assert abs(info["samples"] - int(44100 * 0.120)) <= 2


def test_stop_tone_is_fifty_milliseconds(tmp_path):
    path = tmp_path / "stop.wav"
    info = indicator_mod.write_tone_wav(str(path), [(520.0, 50.0)])
    assert abs(info["samples"] - int(44100 * 0.050)) <= 2


# =========================================================================
# Border detector (what the CLI probe decides with)
# =========================================================================

def _bgra(width, height, colour=(20, 20, 20, 255)):
    return bytes(colour) * (width * height)


def test_border_diff_is_zero_for_identical_frames():
    raw = _bgra(40, 30)
    diff = indicator_mod.border_diff(raw, raw, 40, 30)
    assert diff["changed"] == 0
    assert diff["blue_delta"] == 0
    assert diff["band_pixels"] > 0
    assert indicator_mod.border_was_captured(diff) is False


def test_border_diff_ignores_a_change_inside_the_frame():
    width, height, band = 40, 30, 4
    before = bytearray(_bgra(width, height))
    after = bytearray(before)
    inside = ((height // 2) * width + width // 2) * 4
    after[inside : inside + 3] = bytes((255, 255, 255))
    diff = indicator_mod.border_diff(bytes(before), bytes(after), width, height, band)
    assert diff["changed"] == 0, "only the perimeter band is evidence"
    assert diff["blue_delta"] == 0


def test_border_diff_sees_a_painted_edge():
    width, height, band = 40, 30, 4
    before = bytearray(_bgra(width, height))
    painted = bytearray(before)
    blue_bgra = bytes((252, 169, 61, 255))  # #3DA9FC in BGRA order
    for y in range(band):
        for x in range(width):
            offset = (y * width + x) * 4
            painted[offset : offset + 4] = blue_bgra
    diff = indicator_mod.border_diff(bytes(before), bytes(painted), width, height, band)
    assert diff["changed"] == band * width  # only the top band was painted
    assert diff["blue_delta"] == band * width
    assert indicator_mod.border_was_captured(diff, min_changed=1, min_ratio=0.0, min_blue=1) is True


def test_border_diff_rejects_any_change_if_it_is_not_blue():
    """A desktop animation in the band is not a captured border: the verdict uses
    the blue delta, not the raw change count (measured: the hide fallback still
    shows ~3% ambient change in the band over half a second)."""
    width, height, band = 40, 30, 4
    before = bytearray(_bgra(width, height))
    after = bytearray(_bgra(width, height, colour=(200, 200, 200, 255)))
    diff = indicator_mod.border_diff(bytes(before), bytes(after), width, height, band)
    assert diff["changed"] == diff["band_pixels"]
    assert diff["blue_delta"] == 0
    assert indicator_mod.border_was_captured(diff) is False


def test_border_diff_rejects_mismatched_geometry():
    diff = indicator_mod.border_diff(b"\x00" * 4, b"\x00" * 8, 1, 1)
    assert diff == {
        "band_pixels": 0, "changed": 0, "ratio": 0.0,
        "blue_before": 0, "blue_after": 0, "blue_delta": 0,
    }


# =========================================================================
# The affinity readback decides affinity vs the hide fallback
# =========================================================================
#
# The hide fallback is the load-bearing branch behind "the border never appears
# in a screenshot", and it is decided by the readback ALONE.  A fake user32 lets
# the decision matrix be pinned without opening a window (the live proof needs a
# screen and is what `--selftest --indicator-probe` is for).

def _fake_user32(get_returns, get_value=None):
    class FakeUser32:
        pass

    fake = FakeUser32()

    def denied_set(hwnd, affinity):
        return 0

    fake.SetWindowDisplayAffinity = denied_set

    def get(hwnd, ptr):
        if get_value is not None and ptr:
            import ctypes

            ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint))[0] = int(get_value)
        return get_returns

    fake.GetWindowDisplayAffinity = get
    return fake


def _apply_with(fake_user32):
    indicator = indicator_mod.Indicator(mode="on", sound="off")
    indicator._user32 = fake_user32
    indicator._hwnd = 1
    indicator._apply_display_affinity()
    return indicator.snapshot()


def test_affinity_readback_unavailable_selects_the_hide_fallback():
    snap = _apply_with(_fake_user32(get_returns=0))
    assert snap["capture_mode"] == "hide"
    assert snap["capture_excluded"] == "unknown"
    assert snap["affinity"] is None


def test_a_readback_of_wda_excludefromcapture_is_the_affinity_mode():
    snap = _apply_with(
        _fake_user32(get_returns=1, get_value=indicator_mod.WDA_EXCLUDEFROMCAPTURE)
    )
    assert snap["capture_mode"] == "affinity"
    assert snap["capture_excluded"] is True
    assert snap["affinity"] == indicator_mod.WDA_EXCLUDEFROMCAPTURE


def test_a_readback_other_than_wda_excludefromcapture_falls_back_to_hide():
    snap = _apply_with(_fake_user32(get_returns=1, get_value=1))  # WDA_MONITOR
    assert snap["capture_mode"] == "hide"
    assert snap["capture_excluded"] is False
    assert snap["affinity"] == 1


# =========================================================================
# Server wiring, through an injected fake
# =========================================================================

class FakeIndicator:
    """Records the order of calls; never opens a window."""

    def __init__(self):
        self.calls = []
        self._snap = {
            "enabled": True,
            "mode": "on",
            "running": True,
            "visible": False,
            "state": "hidden",
            "capture_mode": "hide",
            "capture_excluded": False,
            "affinity": 0,
            "hotkey": "Ctrl+Alt+Shift+F12",
            "idle_s": 8.0,
            "sound": "off",
            "sound_error": None,
            "pulses": 0,
            "shows": 0,
            "hides": 0,
            "capture_suspends": 0,
            "capture_timeouts": 0,
            "target": None,
            "monitor": None,
            "error": None,
        }

    def start(self):
        self.calls.append(("start",))
        return self.snapshot()

    def pulse(self, x=None, y=None):
        self.calls.append(("pulse", x, y))

    def snapshot(self):
        return dict(self._snap)

    def suspend_capture(self):
        self.calls.append(("suspend",))
        return True

    def resume_capture(self):
        self.calls.append(("resume",))
        return True

    def stop(self):
        self.calls.append(("stop",))


def _server(tmp_path, indicator):
    srv = ComputerUseServer(
        budget=5, ttl_days=1, audit_root=str(tmp_path), log=lambda _m: None, indicator=indicator
    )
    # The session gate reads state only; a live session needs no desktop here.
    srv.session.state = "ACTIVE"
    return srv


def test_control_status_carries_the_indicator_snapshot(tmp_path):
    fake = FakeIndicator()
    srv = _server(tmp_path, fake)
    payload = srv._control_status({})["content"][0]["text"]
    import json

    status = json.loads(payload)
    assert status["indicator"] == fake.snapshot()


def test_panic_refusal_pulses_at_the_action_point_and_injects_nothing(tmp_path):
    fake = FakeIndicator()
    srv = _server(tmp_path, fake)
    srv.panic.state = "user"
    envelope = srv.call_tool("click", {"x": 10, "y": 20})["content"][0]["text"]
    import json

    body = json.loads(envelope)
    assert body["refused"] == "user-took-control"
    assert body["budget"]["used"] == 0
    assert ("pulse", 10, 20) in fake.calls
    assert not any(call[0] in ("suspend", "resume") for call in fake.calls)


def test_indicate_falls_back_to_the_live_cursor(tmp_path, monkeypatch):
    fake = FakeIndicator()
    srv = _server(tmp_path, fake)
    monkeypatch.setattr(cu_server.input_mod, "cursor_pos", lambda: {"x": 77, "y": 88})
    srv._indicate(None)
    assert ("pulse", 77, 88) in fake.calls


def test_indicate_never_raises(tmp_path):
    fake = FakeIndicator()
    fake.pulse = lambda x=None, y=None: (_ for _ in ()).throw(RuntimeError("boom"))
    srv = _server(tmp_path, fake)
    srv._indicate((3, 4))  # must not raise: the indicator is never a reason a click fails


def test_shot_gates_the_capture_with_suspend_then_resume(tmp_path, monkeypatch):
    fake = FakeIndicator()
    srv = _server(tmp_path, fake)

    def fake_grab(region=None, display=None):
        fake.calls.append(("grab", region, display))
        raw = bytes((10, 20, 30, 255))
        return Frame(raw=raw, width=1, height=1, left=0, top=0, sha1="x")

    monkeypatch.setattr(cu_server.capture, "grab", fake_grab)
    _frame, _image, clean, reason = srv._shot()
    sequence = [call[0] for call in fake.calls]
    assert sequence == ["suspend", "grab", "resume"]
    assert clean is True
    assert reason is None


def test_shot_resumes_even_when_the_grab_fails(tmp_path, monkeypatch):
    fake = FakeIndicator()
    srv = _server(tmp_path, fake)

    def boom(region=None, display=None):
        fake.calls.append(("grab", region, display))
        raise RuntimeError("no display")

    monkeypatch.setattr(cu_server.capture, "grab", boom)
    with pytest.raises(RuntimeError):
        srv._shot()
    assert ("resume",) in fake.calls, "a failed grab must not leave the window hidden"


def test_none_disables_the_indicator_without_breaking_status_or_refusals(tmp_path):
    srv = _server(tmp_path, None)
    import json

    status = json.loads(srv._control_status({})["content"][0]["text"])
    assert status["indicator"] is None
    srv.panic.state = "user"
    body = json.loads(srv.call_tool("click", {"x": 1, "y": 2})["content"][0]["text"])
    assert body["refused"] == "user-took-control"


# =========================================================================
# Review fixes: capture race, thread lifecycle, panic feedback, font, modes
# =========================================================================

def _one_pixel_grab(region=None, display=None):
    return Frame(raw=bytes((1, 2, 3, 255)), width=1, height=1, left=0, top=0, sha1="x")


def test_shot_is_clean_in_affinity_mode_and_never_hides(tmp_path, monkeypatch):
    class AffinityFake(FakeIndicator):
        def __init__(self):
            super().__init__()
            self._snap["capture_mode"] = "affinity"

        def suspend_capture(self):
            raise AssertionError("affinity mode must not hide the window")

    srv = _server(tmp_path, AffinityFake())
    monkeypatch.setattr(cu_server.capture, "grab", _one_pixel_grab)
    _frame, _image, clean, reason = srv._shot()
    assert clean is True
    assert reason is None


def test_shot_retries_once_then_marks_the_frame_unclean(tmp_path, monkeypatch):
    class NoAck(FakeIndicator):
        def __init__(self):
            super().__init__()
            self.suspends = 0

        def suspend_capture(self):
            self.suspends += 1
            return False

    fake = NoAck()
    srv = _server(tmp_path, fake)
    monkeypatch.setattr(cu_server.capture, "grab", _one_pixel_grab)
    _frame, _image, clean, reason = srv._shot()
    assert fake.suspends == 2, "one retry"
    assert clean is False
    assert reason == "timeout"


def test_shot_recovers_when_the_retry_acks(tmp_path, monkeypatch):
    class Flaky(FakeIndicator):
        def __init__(self):
            super().__init__()
            self.suspends = 0

        def suspend_capture(self):
            self.suspends += 1
            return self.suspends >= 2

    fake = Flaky()
    srv = _server(tmp_path, fake)
    monkeypatch.setattr(cu_server.capture, "grab", _one_pixel_grab)
    _frame, _image, clean, reason = srv._shot()
    assert fake.suspends == 2
    assert clean is True
    assert reason is None


def test_suspend_intent_is_set_before_waiting_for_the_ack():
    indicator = indicator_mod.Indicator(mode="on", sound="off")
    indicator._enabled = True
    indicator._running = True
    indicator._capture_mode = "hide"
    indicator._visible_evt.set()
    indicator._thread_id = 0  # _post is a no-op without a message queue
    seen = {}

    class Ack:
        def clear(self):
            pass

        def wait(self, _timeout):
            seen["suspended"] = indicator._suspended
            return True

    indicator._hide_ack = Ack()
    assert indicator.suspend_capture() is True
    assert seen["suspended"] is True


def test_suspend_when_not_visible_returns_true_immediately():
    indicator = indicator_mod.Indicator(mode="on", sound="off")
    indicator._enabled = True
    indicator._running = True
    indicator._capture_mode = "hide"
    indicator._thread_id = 0
    assert indicator.suspend_capture() is True
    assert indicator._suspended is True
    indicator.stop()  # reset the intent (n1)
    assert indicator._suspended is False


def test_stop_keeps_the_reference_of_a_thread_that_did_not_exit():
    indicator = indicator_mod.Indicator(mode="off", sound="off")

    class Alive:
        def is_alive(self):
            return True

        def join(self, _timeout):
            pass

    alive = Alive()
    indicator._thread = alive
    indicator.stop()
    assert indicator._thread is alive, "a timed-out join must not clear a live thread"
    assert indicator._stop_requested is True


def test_primary_monitor_rect_was_removed_without_a_caller():
    assert not hasattr(indicator_mod, "primary_monitor_rect")


def test_auto_noninteractive_desktop_names_the_reason(monkeypatch):
    monkeypatch.setattr(indicator_mod, "interactive_desktop", lambda: False)
    snap = indicator_mod.Indicator(mode="auto", sound="off").snapshot()
    assert snap["enabled"] is False
    assert snap["error"] == "not-interactive-desktop"


def test_armed_state_is_a_callback_and_reaches_the_snapshot():
    indicator = indicator_mod.Indicator(mode="off", panic_armed=lambda: False)
    assert indicator.snapshot()["panic_armed"] is False
    assert indicator.snapshot()["font"] is None  # resolved only by start()


def test_unarmed_status_bar_does_not_promise_a_stop_key():
    armed = indicator_mod._rounded_bar(240, 120, False, "Ctrl+Alt+Shift+F12", True, None)
    unarmed = indicator_mod._rounded_bar(240, 120, False, "Ctrl+Alt+Shift+F12", False, None)
    assert armed.tobytes() != unarmed.tobytes(), "the unarmed bar must say the hotkey is dead"


def test_font_resolution_names_a_cjk_fallback_and_reports_itself():
    assert any(path.lower().endswith("simhei.ttf") for path in indicator_mod.FONT_CANDIDATES)
    _font, path, error = indicator_mod._resolve_font(12)
    assert path in indicator_mod.FONT_CANDIDATES or path == "default"
    assert error is None or isinstance(error, str)


def test_watch_forces_amber_then_schedules_a_fade_on_release():
    calls = []
    indicator = indicator_mod.Indicator(mode="off", sound="off")
    indicator._panic_state = lambda: "user"
    indicator._tick = lambda: calls.append("tick")
    indicator._watch()
    assert indicator._panic_deadline is not None
    assert calls == ["tick"]
    indicator._panic_state = lambda: "ai"
    indicator._visible_evt.set()
    indicator._watch()
    assert indicator._forced_hide_at is not None
    assert calls == ["tick", "tick"]


# =========================================================================
# #61 visual refactor: work-area geometry, flow, preview export
# =========================================================================

def test_window_rects_are_four_without_strips_or_fullscreen():
    monitor = (0, 0, 1920, 1080)
    work = (0, 0, 1920, 1020)
    rects = indicator_mod.window_rects(work, monitor=monitor)
    assert set(rects) == set(indicator_mod.WINDOW_KEYS)
    assert set(rects) == {
        indicator_mod.AMBIENT_WORK_KEY,
        indicator_mod.AMBIENT_TASKBAR_KEY,
        indicator_mod.BANNER_KEY,
        indicator_mod.CURSOR_GLOW_KEY,
    }
    assert not any(key in rects for key in ("top", "left", "right", "bottom", "pill"))
    assert rects[indicator_mod.AMBIENT_WORK_KEY] == work
    assert rects[indicator_mod.AMBIENT_TASKBAR_KEY] == (0, 1020, 1920, 1080)
    assert all(tuple(rect) != monitor for rect in rects.values()), "never a monitor-sized window"
    assert rects[indicator_mod.BANNER_KEY][1] <= 1020, "the banner is at the top"
    cursor_rect = rects[indicator_mod.CURSOR_GLOW_KEY]
    assert cursor_rect[2] - cursor_rect[0] == indicator_mod.CURSOR_SIZE
    assert cursor_rect[3] - cursor_rect[1] == indicator_mod.CURSOR_SIZE
    assert indicator_mod.overlaps_taskbar(rects.values(), monitor, work) is True
    assert indicator_mod.taskbar_band_touched(rects, monitor, work) == "ambient-full"
    assert indicator_mod.ambient_taskbar_keys(rects) == [indicator_mod.AMBIENT_TASKBAR_KEY]


def test_live_geometry_is_three_windows():
    if not indicator_mod.IS_WINDOWS:
        pytest.skip("Windows-only geometry")
    geometry = indicator_mod.monitor_geometry_at()
    assert geometry is not None
    monitor, work = geometry["monitor"], geometry["work"]
    assert work[0] >= monitor[0] and work[1] >= monitor[1]
    assert work[2] <= monitor[2] and work[3] <= monitor[3]
    rects = indicator_mod.window_rects(work, monitor=monitor)
    assert all(tuple(rect) != tuple(monitor) for rect in rects.values())
    if work == monitor:  # auto-hidden taskbar: inset ambient_work, no taskbar window
        assert indicator_mod.overlaps_taskbar(rects.values(), monitor, work) is False
        assert indicator_mod.taskbar_band_touched(rects, monitor, work) == "none"
        assert indicator_mod.ambient_taskbar_keys(rects) == []
    else:
        assert indicator_mod.overlaps_taskbar(rects.values(), monitor, work) is True
        assert indicator_mod.taskbar_band_touched(rects, monitor, work) == "ambient-full"
        assert indicator_mod.ambient_taskbar_keys(rects), "the band gets its own bloom slice"


def test_bloom_profile_is_smooth_and_monotonic():
    samples = [indicator_mod.bloom_alpha(d) for d in (0, 20, 40, 80, 120, 200, 400)]
    assert abs(samples[0] - 0.24) < 0.01, "edge alpha is ~0.24"
    assert all(samples[index] > samples[index + 1] for index in range(len(samples) - 1))
    assert all(samples[index] - samples[index + 1] < 0.055 for index in range(len(samples) - 1))
    assert 0.01 <= samples[-1] <= 0.03, "the centre floor stays ~0.02"


def test_aurora_perimeter_has_standing_lobes_across_36_phases():
    monitor = (0, 0, 240, 135)
    perimeter = 2 * (240 + 135)

    def smooth(values, window=11):
        out = []
        for index in range(len(values)):
            low = max(0, index - window)
            high = min(len(values), index + window + 1)
            out.append(sum(values[low:high]) / (high - low))
        return out

    profiles = [
        smooth(
            indicator_mod.aurora_perimeter_profile(
                monitor, index / 36.0 * indicator_mod.FLOW_PERIOD_S, 20261211
            )
        )
        for index in range(36)
    ]
    for index, profile in enumerate(profiles):
        peaks = [
            position
            for position in range(1, len(profile) - 1)
            if profile[position] > profile[position - 1]
            and profile[position] >= profile[position + 1]
        ]
        assert len(peaks) >= 2, f"phase {index / 36.0:.3f} has no local lobes"
    global_peaks = [max(range(len(profile)), key=profile.__getitem__) for profile in profiles]
    lobes = {position // 25 for position in global_peaks}
    assert len(lobes) <= 6, "the peak jumps between fixed lobes, it does not slide"
    steps = [global_peaks[index + 1] - global_peaks[index] for index in range(35)]
    longest_run = max(
        len(list(group)) for _sign, group in itertools.groupby([step > 0 for step in steps])
    )
    assert longest_run <= 8, f"the peak walks monotonically like a marquee: {global_peaks}"
    assert abs(global_peaks[-1] - global_peaks[0]) != perimeter / 2


def test_aurora_alpha_band_and_two_phases_differ():
    first = indicator_mod.ambient_rgba(96, 54, 0.0, 9)
    later = indicator_mod.ambient_rgba(96, 54, 5.0, 9)
    low, high = first.getchannel("A").getextrema()
    assert low >= int(round(255 * indicator_mod.BLOOM_BASE_ALPHA)) - 8
    assert high <= int(round(255 * indicator_mod.AMBIENT_ALPHA_MAX)) + 1
    assert high > low, "the bloom must vary inside the clamp"
    changed = sum(1 for a, b in zip(first.tobytes(), later.tobytes()) if a != b)
    assert changed > 1000, "two moments must move the aurora"
    colors = first.convert("RGB").getcolors(maxcolors=1 << 20) or []
    assert len(colors) > 40, "the palette is a gradient, not one flat blue"
    reds = [color[1][0] for color in colors]
    greens = [color[1][1] for color in colors]
    blues = [color[1][2] for color in colors]
    assert max(reds) > 100 and max(greens) > 150 and max(blues) > 200


def test_panic_bloom_is_static_amber():
    first = indicator_mod.ambient_rgba(96, 54, 0.0, 9, panic=True)
    later = indicator_mod.ambient_rgba(96, 54, 7.0, 9, panic=True)
    assert first.tobytes() == later.tobytes(), "panic is a still amber bloom"
    colors = first.convert("RGB").getcolors(maxcolors=1 << 20) or []
    reds = [color[1][0] for color in colors]
    blues = [color[1][2] for color in colors]
    assert max(reds) > 200 and max(blues) < 170, "panic uses the amber palette"


def test_export_previews_writes_aurora_views(tmp_path):
    from PIL import Image

    info = indicator_mod.export_previews(str(tmp_path))
    user = info["user"]
    assert user["frame_mode"] == "aurora"
    assert user["taskbar_state"] in ("visible", "autohide", "unknown")
    if user["taskbar_lit"]:
        assert user["window_count"] == 4
        assert user["ambient_windows"] == 2
        assert user["taskbar_band_touched"] == "ambient-full"
    else:
        assert user["window_count"] == 3
        assert user["ambient_windows"] == 1
        assert user["taskbar_band_touched"] == "none"
    assert os.path.basename(user["path"]) == "cu-indicator-preview-aurora-user.png"
    assert os.path.basename(user["user_late_path"]) == "cu-indicator-preview-aurora-user-12.png"
    assert user["user_view_blue_pixels"] > 0
    assert user["user_late_changed"] > 1000, "the second phase must visibly differ"
    assert user["bloom_alpha"][0] > user["bloom_alpha"][-1], "bloom fades inward"
    assert user["bloom_alpha"] != user["bloom_alpha_late"], "the bloom breathes over time"
    assert user["edge_peak_shift"] is not None
    assert user["ambient_boundary_delta"] <= 2, "work and taskbar are one field"
    assert user["gold_rgba"] == [230, 180, 80, 217]
    with Image.open(user["path"]) as image:
        assert image.size == (1280, 720)
        rgba = image.convert("RGBA")
        band = rgba.crop((2, 662, 1278, 718)).convert("RGB").tobytes()
        tinted = sum(1 for i in range(0, len(band), 3) if band[i + 2] > band[i] + 8)
        assert tinted > 1000, "the taskbar is tinted by the same bloom"
        assert indicator_mod._blue_pixel_count(rgba.crop((0, 0, 1280, 80))) > 0
    with Image.open(user["user_late_path"]) as image:
        assert image.size == (1280, 720)
    ai = info["ai"]
    assert os.path.basename(ai["path"]) == "cu-indicator-preview-aurora-ai.png"
    assert ai["ai_view_blue_pixels"] == 0, "the AI view captures zero blue overlay"
    with Image.open(ai["path"]) as image:
        assert image.size == (1280, 720)
    banner = info["banner"]
    assert os.path.basename(banner["path"]) == "cu-indicator-preview-codex-banner.png"
    assert banner["size"] == [720, 110]
    assert len(banner["text_bbox"]) == 4
    assert banner["text_x"] >= 30, "dot + 10 px gap before the text"
    assert banner["dot"][0] == banner["text_x"] - indicator_mod.DOT_TEXT_GAP - indicator_mod.DOT_SIZE
    assert banner["dot"][1] == 14 and banner["dot"][2] == 7
    assert os.path.basename(str(banner["font"])).lower() in ("msyh.ttc", "simhei.ttf", "segoeui.ttf")
    with Image.open(banner["path"]) as image:
        assert image.size == (720, 110)
    cursor = info["cursor"]
    assert os.path.basename(cursor["path"]) == "cu-indicator-preview-codex-cursor.png"
    assert cursor["size"] == [168, 168]
    with Image.open(cursor["path"]) as image:
        assert image.size == (168, 168)


# =========================================================================
# v4 ambient plasma: one continuous monitor field cut into window slices
# =========================================================================

def test_ambient_field_is_deterministic_normalized_and_seeded():
    same_a = indicator_mod.ambient_field(160, 90, 2.5, 42)
    same_b = indicator_mod.ambient_field(160, 90, 2.5, 42)
    assert same_a.tobytes() == same_b.tobytes(), "seed+t is the whole state"
    low, high = same_a.getextrema()
    assert low == 0
    assert high > 60, "the rim still reaches a visible strength"
    other_seed = indicator_mod.ambient_field(160, 90, 2.5, 43)
    assert other_seed.tobytes() != same_a.tobytes()
    edge_mean = sum(same_a.getpixel((0, y)) for y in range(90)) / 90.0
    centre_mean = sum(same_a.getpixel((80, y)) for y in range(90)) / 90.0
    assert edge_mean > centre_mean * 1.5, "the plasma is strongest at the rim"


def test_ambient_boundary_is_continuous_between_the_two_slices():
    monitor = (0, 0, 1920, 1080)
    work = (0, 0, 1920, 1020)
    rects = indicator_mod.window_rects(work, monitor=monitor)
    delta = indicator_mod.ambient_boundary_delta(monitor, work, 3.0, indicator_mod.PREVIEW_AMBIENT_SEED)
    assert delta <= 2, f"the shared edge must not step by more than 2/255 (got {delta})"
    # The two slices tile the monitor: no gap, no overlap at the seam.
    assert rects[indicator_mod.AMBIENT_WORK_KEY][3] == rects[indicator_mod.AMBIENT_TASKBAR_KEY][1]
    assert rects[indicator_mod.AMBIENT_WORK_KEY][0] == rects[indicator_mod.AMBIENT_TASKBAR_KEY][0]


def test_banner_dot_and_cursor_glow_colors():
    font = indicator_mod._resolve_font(13)[0]
    active_text = "Computer Use 正在操作 · Esc 停止"
    paused_text = "已暂停：你已接管 · 再按 Esc 交还"
    active_layout = indicator_mod.banner_text_metrics(360, 36, active_text, font)
    paused_layout = indicator_mod.banner_text_metrics(360, 36, paused_text, font)
    left = active_layout["dot"][0]
    right = 360 - (active_layout["text_x"] + active_layout["text_w"])
    assert abs(left - right) <= 2, "the dot+text group is centred in the capsule"
    active = indicator_mod._rounded_bar(360, 36, False, indicator_mod.HOTKEY_FALLBACK, True)
    paused = indicator_mod._rounded_bar(360, 36, True, indicator_mod.HOTKEY_FALLBACK, True)
    blue = active.getpixel((active_layout["dot"][0] + 3, active_layout["dot"][1] + 3))
    amber = paused.getpixel((paused_layout["dot"][0] + 3, paused_layout["dot"][1] + 3))
    assert blue[2] > blue[0] + 30, "active dot is blue"
    assert amber[0] > amber[2] + 30, "paused dot is amber"
    glow = indicator_mod._cursor_glow_image()
    alpha = glow.getchannel("A")
    centre = glow.size[0] // 2
    assert alpha.getpixel((centre, centre)) >= 82, "cursor glow centre ~0.35"
    assert alpha.getpixel((0, 0)) == 0, "cursor glow fades to zero at the edge"


def test_blue_stable_introduced_needs_a_blob_in_both_frames():
    width, height = 40, 40
    before = bytes([10, 10, 10, 255]) * (width * height)
    block = bytearray(before)
    for y in range(0, 20):
        for x in range(0, 20):
            offset = (y * width + x) * 4
            block[offset : offset + 4] = bytes([61, 47, 25, 255])
    icon = bytearray(before)
    for y in range(0, 5):
        for x in range(0, 5):
            offset = (y * width + x) * 4
            icon[offset : offset + 4] = bytes([61, 47, 25, 255])
    assert indicator_mod.blue_stable_introduced(
        before, bytes(block), bytes(block), width, height
    ) == 400
    assert indicator_mod.blue_stable_introduced(
        before, bytes(icon), bytes(icon), width, height
    ) == 0, "a taskbar icon-sized patch is not our overlay"
    assert indicator_mod.blue_stable_introduced(
        before, bytes(block), before, width, height
    ) == 0, "a one-frame desktop blip is not our overlay"
    not_blue = bytes([30, 60, 40, 255]) * (width * height)  # changed, not blue-shifted
    assert indicator_mod.blue_stable_introduced(
        before, not_blue, not_blue, width, height
    ) == 0


def test_ambient_affinity_is_applied_to_every_window():
    calls = []

    class FakeUser32:
        def SetWindowDisplayAffinity(self, hwnd, affinity):
            calls.append((int(hwnd), int(affinity)))
            return 1

        def GetWindowDisplayAffinity(self, hwnd, ptr):
            import ctypes

            ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint))[0] = indicator_mod.WDA_EXCLUDEFROMCAPTURE
            return 1

    indicator = indicator_mod.Indicator(mode="on", sound="off")
    rects = indicator_mod.window_rects((0, 0, 1920, 1020), monitor=(0, 0, 1920, 1080))
    indicator._windows = {key: 200 + index for index, key in enumerate(rects)}
    indicator._user32 = FakeUser32()
    indicator._apply_display_affinity()
    snap = indicator.snapshot()
    assert snap["capture_mode"] == "affinity"
    assert snap["capture_excluded"] is True
    assert len(snap["affinity_readbacks"]) == len(rects)
    assert {hwnd for hwnd, _affinity in calls} == set(indicator._windows.values())
    assert all(affinity == indicator_mod.WDA_EXCLUDEFROMCAPTURE for _hwnd, affinity in calls)


# =========================================================================
# Round-2 review fixes: start deadlock, verified hide/show, monitor change
# =========================================================================

def test_second_start_returns_and_does_not_deadlock():
    import threading

    indicator = indicator_mod.Indicator(mode="on", sound="off")
    indicator.start()
    box = {}

    def second():
        box["snap"] = indicator.start()

    thread = threading.Thread(target=second, daemon=True)
    thread.start()
    thread.join(8)
    try:
        assert not thread.is_alive(), "second start() deadlocked on the non-reentrant lock"
        assert box["snap"]["enabled"] is True
    finally:
        indicator.stop()


def test_server_start_with_an_already_started_indicator_does_not_hang(tmp_path):
    import threading

    indicator = indicator_mod.Indicator(mode="on", sound="off")
    indicator.start()
    server = ComputerUseServer(
        budget=5, ttl_days=1, audit_root=str(tmp_path), log=lambda _m: None, indicator=indicator
    )
    box = {}

    def run():
        server._ensure_runtime()
        box["ok"] = True

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(10)
    try:
        assert not thread.is_alive(), "server._ensure_runtime() hung on the second indicator.start()"
        assert box.get("ok") is True
    finally:
        indicator.stop()


class _FakeUser32:
    def __init__(self, visible: int = 0, on_show=None):
        self.shown: list[int] = []
        self.hidden: list[int] = []
        self.visible = visible
        self.on_show = on_show

    def ShowWindow(self, hwnd, command):
        if command == indicator_mod.SW_SHOWNOACTIVATE:
            self.shown.append(int(hwnd))
            if self.on_show:
                self.on_show()
        else:
            self.hidden.append(int(hwnd))
        return True

    def SetWindowPos(self, *args, **kwargs):
        return True

    def IsWindowVisible(self, hwnd):
        return self.visible


def _all_window_indicator(fake):
    indicator = indicator_mod.Indicator(mode="off", sound="off")
    rects = indicator_mod.window_rects((0, 0, 1920, 1020), monitor=(0, 0, 1920, 1080))
    indicator._windows = {key: 100 + index for index, key in enumerate(rects)}
    indicator._user32 = fake
    return indicator


def test_show_and_hide_cover_all_three_windows():
    fake = _FakeUser32(visible=0)
    indicator = _all_window_indicator(fake)
    assert len(indicator._windows) == len(indicator_mod.WINDOW_KEYS)
    indicator._show_windows()
    assert set(fake.shown) == set(indicator._windows.values())
    assert indicator._visible_evt.is_set()
    assert indicator._hide_windows(play_stop=False) is True
    assert set(fake.hidden) == set(indicator._windows.values())
    assert indicator.snapshot()["hide_failures"] == 0


def test_hide_failure_is_counted_and_not_acked():
    fake = _FakeUser32(visible=1)  # IsWindowVisible still says "shown"
    indicator = _all_window_indicator(fake)
    assert indicator._hide_windows(play_stop=False) is False
    assert indicator.snapshot()["hide_failures"] == 1


def test_show_racing_a_suspend_does_not_claim_visible():
    indicator = _all_window_indicator(_FakeUser32(visible=0))
    indicator._suspended = False
    fake = _FakeUser32(visible=0, on_show=lambda: setattr(indicator, "_suspended", True))
    indicator._user32 = fake
    indicator._show_windows()
    assert indicator._suspended is True
    assert not indicator._visible_evt.is_set(), "a show raced by suspend must be undone"


def test_on_pulse_hides_before_rerender_and_shows_after(monkeypatch):
    indicator = indicator_mod.Indicator(mode="on", sound="off")
    indicator._windows = {"top": 1}
    indicator._monitor_rect = (0, 0, 100, 100)
    indicator._work_rect = (0, 0, 100, 80)
    indicator._visible_evt.set()
    prepared = []
    indicator._prepare_surface = lambda geom: prepared.append(indicator._visible_evt.is_set())
    indicator._show_windows = lambda: indicator._visible_evt.set()
    indicator._hide_windows = lambda play_stop=False: indicator._visible_evt.clear() or True
    indicator._ensure_timer = lambda: None
    indicator._tick = lambda: None
    monkeypatch.setattr(
        indicator_mod,
        "monitor_geometry_at",
        lambda *args: {"monitor": (0, 0, 200, 200), "work": (0, 0, 200, 180)},
    )
    indicator._on_pulse()
    assert prepared == [False], "re-render must run while every window is hidden"
    assert indicator._visible_evt.is_set()


def test_esc_toggle_is_visible_only_single_shot_and_never_swallowed():
    assert indicator_mod.esc_toggle_requested(
        0, indicator_mod.WM_KEYDOWN, indicator_mod.VK_ESCAPE, True, False, False
    ) is True
    assert indicator_mod.esc_toggle_requested(
        0, indicator_mod.WM_KEYDOWN, indicator_mod.VK_ESCAPE, True, True, False
    ) is False, "auto-repeat must not re-toggle a held key"
    assert indicator_mod.esc_toggle_requested(
        0, indicator_mod.WM_KEYDOWN, indicator_mod.VK_ESCAPE, False, False, False
    ) is False
    assert indicator_mod.esc_toggle_requested(
        0, indicator_mod.WM_KEYDOWN, 0x41, True, False, False
    ) is False
    assert indicator_mod.esc_toggle_requested(
        0, 0x0101, indicator_mod.VK_ESCAPE, True, False, False
    ) is False
    assert indicator_mod.esc_toggle_requested(
        1, indicator_mod.WM_KEYDOWN, indicator_mod.VK_ESCAPE, True, False, False
    ) is False


def test_esc_toggle_rejects_injected_keys():
    assert indicator_mod.esc_toggle_requested(
        0, indicator_mod.WM_KEYDOWN, indicator_mod.VK_ESCAPE, True, False, True
    ) is False, "a synthesized Esc is never a human press"
    counter = indicator_mod.KBDLLHOOKSTRUCT(
        vkCode=indicator_mod.VK_ESCAPE,
        scanCode=0,
        flags=indicator_mod.LLKHF_INJECTED,
        time=0,
        dwExtraInfo=0,
    )
    counter_il = indicator_mod.KBDLLHOOKSTRUCT(
        vkCode=indicator_mod.VK_ESCAPE,
        scanCode=0,
        flags=indicator_mod.LLKHF_LOWER_IL_INJECTED,
        time=0,
        dwExtraInfo=0,
    )
    toggles = []

    class FakeUser32:
        def CallNextHookEx(self, *args):
            return 0

    ind = indicator_mod.Indicator(
        mode="off", sound="off", panic_state=lambda: "ai", panic_toggle=lambda: toggles.append(1)
    )
    ind._user32 = FakeUser32()
    ind._visible_evt.set()
    import ctypes as _ctypes

    ind._esc_callback(0, indicator_mod.WM_KEYDOWN, _ctypes.addressof(counter))
    assert toggles == [] and ind._esc_down is False
    ind._esc_callback(0, indicator_mod.WM_KEYDOWN, _ctypes.addressof(counter_il))
    assert toggles == [] and ind._esc_down is False
    # an injected Esc must not clear a physical press's already_down latch either
    ind._esc_down = True
    ind._esc_callback(0, 0x0101, _ctypes.addressof(counter))
    assert ind._esc_down is True


def test_esc_callback_toggles_each_press_and_always_passes_through():
    import ctypes as _ctypes

    class FakeUser32:
        def __init__(self):
            self.next_calls = 0

        def CallNextHookEx(self, *args):
            self.next_calls += 1
            return 0

    toggles = []
    indicator = indicator_mod.Indicator(
        mode="off", sound="off", panic_state=lambda: "ai", panic_toggle=lambda: toggles.append(1)
    )
    fake = FakeUser32()
    indicator._user32 = fake
    indicator._visible_evt.set()
    esc_down = indicator_mod.KBDLLHOOKSTRUCT(
        vkCode=indicator_mod.VK_ESCAPE, scanCode=0, flags=0, time=0, dwExtraInfo=0
    )
    esc_up = indicator_mod.KBDLLHOOKSTRUCT(
        vkCode=indicator_mod.VK_ESCAPE,
        scanCode=0,
        flags=indicator_mod.LLKHF_UP,
        time=0,
        dwExtraInfo=0,
    )
    indicator._esc_callback(0, indicator_mod.WM_KEYDOWN, _ctypes.addressof(esc_down))
    assert toggles == [1] and fake.next_calls == 1, "visible Esc toggles AND passes through"
    indicator._esc_callback(0, indicator_mod.WM_KEYDOWN, _ctypes.addressof(esc_down))
    assert toggles == [1] and fake.next_calls == 2, "auto-repeat is passed through, not re-toggled"
    indicator._esc_callback(0, 0x0101, _ctypes.addressof(esc_up))
    assert toggles == [1] and fake.next_calls == 3
    indicator._esc_callback(0, indicator_mod.WM_KEYDOWN, _ctypes.addressof(esc_down))
    assert toggles == [1, 1] and fake.next_calls == 4, "a fresh press hands control back"
    indicator._esc_callback(0, 0x0101, _ctypes.addressof(esc_up))
    other = indicator_mod.KBDLLHOOKSTRUCT(
        vkCode=0x41, scanCode=0, flags=0, time=0, dwExtraInfo=0
    )
    indicator._esc_callback(0, indicator_mod.WM_KEYDOWN, _ctypes.addressof(other))
    assert toggles == [1, 1] and fake.next_calls == 6, "other keys only pass through"
    indicator._visible_evt.clear()
    indicator._esc_callback(0, indicator_mod.WM_KEYDOWN, _ctypes.addressof(esc_down))
    assert toggles == [1, 1] and fake.next_calls == 7, "hidden Esc does nothing"


def test_probe_band_present_handles_a_blue_background():
    blue = {"band_pixels": 1000, "changed": 500, "blue_delta": 0}
    assert indicator_mod.border_visible(blue) is False
    assert indicator_mod.band_changed(blue) is True
    assert indicator_mod.probe_band_present(blue) is True
    quiet = {"band_pixels": 1000, "changed": 20, "blue_delta": 0}
    assert indicator_mod.probe_band_present(quiet, control=blue) is False
    leak = {"band_pixels": 1000, "changed": 480, "blue_delta": 0}
    assert indicator_mod.probe_band_present(leak, control=blue) is True


def test_probe_decision_names_all_four_outcomes():
    seen = {"band_pixels": 1000, "changed": 500, "blue_delta": 0}
    quiet = {"band_pixels": 1000, "changed": 20, "blue_delta": 0}
    assert indicator_mod.probe_decision(quiet, quiet) == "not-painted"
    assert indicator_mod.probe_decision(seen, seen, suspend_ok=False) == "suspend-timeout"
    assert indicator_mod.probe_decision(seen, seen) == "leaked"
    assert indicator_mod.probe_decision(seen, quiet) == "excluded"


class _RejectingUser32:
    """ShowWindow(SW_HIDE) is refused and IsWindowVisible still says 1."""

    def ShowWindow(self, hwnd, command):
        return False

    def IsWindowVisible(self, hwnd):
        return 1


def test_unverified_hide_does_not_claim_invisible_or_clean(tmp_path, monkeypatch):
    indicator = _all_window_indicator(_RejectingUser32())
    indicator._enabled = True
    indicator._running = True
    indicator._capture_mode = "hide"
    indicator._thread_id = 0  # _post is a no-op
    indicator._visible_evt.set()
    assert indicator._hide_windows(play_stop=False) is False
    assert indicator._visible_evt.is_set(), "an unverified hide must not clear visibility (B3)"
    assert not indicator._hide_ack.is_set()
    assert indicator.suspend_capture() is False
    assert not indicator._hide_ack.is_set()
    server = ComputerUseServer(
        budget=5, ttl_days=1, audit_root=str(tmp_path), log=lambda _m: None, indicator=indicator
    )
    server._runtime_ready = True
    monkeypatch.setattr(cu_server.capture, "grab", _one_pixel_grab)
    _frame, _image, clean, reason = server._shot()
    assert clean is False
    assert reason == "timeout"


def test_stop_waits_for_thread_id_then_posts():
    import threading

    indicator = indicator_mod.Indicator(mode="off", sound="off")

    class Alive:
        def __init__(self):
            self.joined = False

        def is_alive(self):
            return True

        def join(self, timeout):
            self.joined = True

    alive = Alive()
    indicator._thread = alive
    indicator._thread_id = None
    indicator._ready = threading.Event()
    posts = []
    indicator._post = lambda message: posts.append(message)
    timer = threading.Timer(0.05, indicator._ready.set)
    timer.start()
    try:
        indicator.stop(timeout_s=0.1)
    finally:
        timer.cancel()
    assert posts == [indicator_mod.WM_APP_STOP], "stop must wait for the thread id before posting"
    assert alive.joined is True
    assert indicator._thread is alive, "a fake thread that never exits must keep its reference"


def test_shot_reason_distinguishes_not_running_and_error(tmp_path, monkeypatch):
    class NotRunning(FakeIndicator):
        def __init__(self):
            super().__init__()
            self._snap["running"] = False

        def suspend_capture(self):
            return False

    monkeypatch.setattr(cu_server.capture, "grab", _one_pixel_grab)
    _frame, _image, clean, reason = _server(tmp_path, NotRunning())._shot()
    assert clean is False
    assert reason == "not-running"

    class Raising(FakeIndicator):
        def suspend_capture(self):
            raise RuntimeError("boom")

    _frame, _image, clean, reason = _server(tmp_path, Raising())._shot()
    assert clean is False
    assert reason == "error"


def test_parse_taskbar_state_maps_the_shell_flags():
    assert indicator_mod.parse_taskbar_state(0) == "visible"
    assert indicator_mod.parse_taskbar_state(1) == "autohide"
    assert indicator_mod.parse_taskbar_state(3) == "autohide"
    assert indicator_mod.parse_taskbar_state(None) == "unknown"
    assert indicator_mod.parse_taskbar_state("nope") == "unknown"


def test_window_rects_support_taskbar_edges_and_negative_work_areas():
    monitor = (0, 0, 1920, 1080)
    for work in ((0, 48, 1920, 1080), (60, 0, 1920, 1080), (0, 0, 1860, 1080)):
        rects = indicator_mod.window_rects(work, monitor=monitor)
        assert set(rects) == set(indicator_mod.WINDOW_KEYS)
        assert all(tuple(rect) != monitor for rect in rects.values())
        assert indicator_mod.overlaps_taskbar(rects.values(), monitor, work) is True
        assert indicator_mod.taskbar_band_touched(rects, monitor, work) == "ambient-full"
        banner = rects[indicator_mod.BANNER_KEY]
        assert banner[0] >= work[0] and banner[1] >= work[1]
        assert banner[2] <= work[2] and banner[3] <= work[3]
    negative = (-1920, 0, 0, 1080)
    rects = indicator_mod.window_rects(negative, monitor=negative)
    assert set(rects) == {
        indicator_mod.AMBIENT_WORK_KEY,
        indicator_mod.BANNER_KEY,
        indicator_mod.CURSOR_GLOW_KEY,
    }
    assert all(tuple(rect) != negative for rect in rects.values())
    assert indicator_mod.overlaps_taskbar(rects.values(), negative, negative) is False


# =========================================================================
# v4 fix round: ambient rendering must not block the window thread
# =========================================================================

def test_ambient_frames_are_rendered_off_the_window_thread():
    indicator = indicator_mod.Indicator(mode="off", sound="off")
    monitor = (0, 0, 320, 180)
    indicator._monitor_rect = monitor
    indicator._visible_evt.set()
    indicator._start_ambient_thread()
    try:
        started = time.perf_counter()
        frames = None
        deadline = time.monotonic() + 5.0
        while frames is None and time.monotonic() < deadline:
            frames = indicator._take_ambient_frame()
            time.sleep(0.01)
        assert frames is not None
        stamp, data, size, render_ms = frames
        assert time.perf_counter() - started < 2.0
        assert len(data) == size[0] * size[1] * 4
        assert render_ms >= 0
    finally:
        indicator._visible_evt.clear()
        indicator._stop_ambient_thread()
    assert indicator._ambient_thread is None


def _interactive_indicator():
    if not (indicator_mod.IS_WINDOWS and indicator_mod.interactive_desktop()):
        pytest.skip("needs an interactive Windows desktop")
    indicator = indicator_mod.Indicator(mode="on", sound="off")
    started = indicator.start()
    if not started.get("running"):
        indicator.stop()
        pytest.skip(f"indicator did not start: {started.get('error')}")
    return indicator


def test_ten_suspends_with_ambient_running_are_verified_within_50ms():
    indicator = _interactive_indicator()
    try:
        indicator.pulse(100, 100)
        time.sleep(0.45)
        snap = indicator.snapshot()
        if snap["window_count"] != 4:
            pytest.skip(f"needs the 4-window layout, saw {snap['window_count']}")
        indicator._capture_mode = "hide"
        for _ in range(10):
            started = time.perf_counter()
            ok = indicator.suspend_capture()
            elapsed = time.perf_counter() - started
            assert ok is True, "a healthy window thread must verify the hide"
            assert elapsed < 0.05, f"suspend took {elapsed * 1000:.1f} ms"
            indicator.resume_capture()
            time.sleep(0.02)
    finally:
        indicator.stop()


def test_thirty_shots_in_hide_mode_are_clean_without_timeouts(tmp_path):
    indicator = _interactive_indicator()
    server = ComputerUseServer(
        budget=100, ttl_days=1, audit_root=str(tmp_path), log=lambda _m: None, indicator=indicator
    )
    server._runtime_ready = True
    try:
        indicator.pulse(100, 100)
        time.sleep(0.45)
        indicator._capture_mode = "hide"
        before = indicator.snapshot()
        for _ in range(30):
            _frame, _image, clean, reason = server._shot()
            assert clean is True
            assert reason is None
        after = indicator.snapshot()
        assert after["capture_timeouts"] == before["capture_timeouts"]
        assert after["hide_failures"] == before["hide_failures"]
    finally:
        indicator.stop()

