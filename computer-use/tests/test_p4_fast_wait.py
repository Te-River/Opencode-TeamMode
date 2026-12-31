"""P4: `--fast` rolling baseline reuse + event-driven `wait` + cancel-aware sleeps."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from pathlib import Path

import pytest
from PIL import Image

from computeruse import capture as capture_mod
from computeruse import diff as diff_mod
from computeruse import dpi as dpi_mod
from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse import server as cu_server
from computeruse import session as session_mod
from computeruse import winevent as winevent_mod
from computeruse.capture import Frame, ImageLedger
from computeruse.server import ComputerUseServer

WINDOW = {
    "hwnd": 4242,
    "title": "Target - Notepad",
    "process": "notepad.exe",
    "pid": 77,
    "rect": [0, 0, 800, 600],
}
OTHER = {
    "hwnd": 999,
    "title": "Other App",
    "process": "other.exe",
    "pid": 9,
    "rect": [0, 0, 800, 600],
}
CLEAN_ENV = (
    "CU_CONFIRM_RISK",
    "CU_CONFIRM_TIMEOUT_S",
    "CU_RISK_PATTERNS",
    "CU_APP_ALLOWLIST",
    "CU_APP_DENYLIST",
    "CU_ALLOW_TERMINAL_TYPING",
    "CU_HUMAN_YIELD",
    "CU_SHARED",
    "CU_SESSION_IDLE_S",
    "CU_SESSION_MAX_S",
)


# =========================================================================
# Test doubles
# =========================================================================


class _FakeFilter:
    def __init__(self):
        self.enabled = True
        self.backend = "fake"
        self.capture_mode = "affinity"
        self.style = "aurora-tint"
        self.affinity = "excluded"

    def start_session_filter(self):
        return {
            "ok": True, "enabled": self.enabled, "backend": self.backend,
            "capture_mode": self.capture_mode, "style": self.style,
            "affinity": self.affinity,
        }

    def hide_session_filter(self):
        return {"ok": True, "hidden": True}

    def status(self):
        return {
            "enabled": self.enabled, "backend": self.backend,
            "capture_mode": self.capture_mode, "style": self.style,
            "affinity": self.affinity,
        }


class _FakeIndicator:
    def __init__(self):
        self.capture_mode = "off"
        self.pulses = 0

    def snapshot(self):
        return {
            "enabled": False,
            "capture_mode": self.capture_mode,
            "capture_timeouts": 0,
        }

    def pulse(self, x=None, y=None):
        self.pulses += 1

    def start(self):
        return {"enabled": False, "mode": "off"}

    def stop(self):
        return None


def _variant(n, size=64):
    """Deterministic distinct frames (a growing bright block) for real diffs."""
    img = Image.new("RGB", (size, size), (100, 120, 140))
    px = img.load()
    w = 8 + (int(n) % 4) * 8
    for y in range(w):
        for x in range(w):
            px[x, y] = (250, 250, 250)
    return img


class _ShotScript:
    def __init__(self, factory=None):
        self.calls = 0
        self.regions = []
        self.factory = factory or (lambda n: _variant(n))
        self.clean_schedule = []

    def __call__(self, region=None, display=None):
        self.calls += 1
        self.regions.append((region, display))
        img = self.factory(self.calls)
        clean = self.clean_schedule.pop(0) if self.clean_schedule else True
        raw = img.tobytes()
        frame = Frame(
            raw=raw, width=img.width, height=img.height, left=0, top=0,
            sha1=hashlib.sha1(raw).hexdigest(),
        )
        return frame, img.copy(), clean, None if clean else "timeout"


@pytest.fixture
def isolated_lease(monkeypatch):
    name = f"Local\\computeruse-p4fast-{uuid.uuid4().hex}"
    monkeypatch.setattr(session_mod, "controller_mutex_name", lambda sid=None: name)
    return name


def _make_server(
    tmp_path, monkeypatch, *, fast=False, shot=None, indicator=None,
    filter_backend=None, auto_start=True,
):
    for key in CLEAN_ENV:
        monkeypatch.delenv(key, raising=False)
    logs = []
    srv = ComputerUseServer(
        budget=0,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
        log=logs.append,
        indicator=indicator,
        filter_backend=filter_backend or _FakeFilter(),
        image_ledger=ImageLedger(),
        fast=fast,
    )
    srv._runtime_ready = True
    monkeypatch.setattr(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {
            "active": False, "reason": None,
            "input_desktop": "Default", "thread_desktop": "Default",
        },
    )
    monkeypatch.setattr(
        safety_mod, "target_elevation",
        lambda x, y, **kw: {"verdict": "ok", "detail": None, "target": None},
    )
    monkeypatch.setattr(safety_mod, "window_class_of", lambda hwnd: "")
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WINDOW))
    monkeypatch.setattr(input_mod, "cursor_pos", lambda: {"x": 1, "y": 1})
    monkeypatch.setattr(
        input_mod, "window_at_skip_own", lambda x, y, own=None: dict(WINDOW)
    )
    monkeypatch.setattr(
        input_mod, "click", lambda *a, **k: None
    )
    monkeypatch.setattr(
        capture_mod, "virtual_screen", lambda: {"x": 0, "y": 0, "w": 800, "h": 600}
    )
    monkeypatch.setattr(
        dpi_mod, "dpi_report",
        lambda: {"scale": 1.0, "dpi": 96, "dpi_aware": True, "method": "test"},
    )
    srv._shot = shot if shot is not None else _ShotScript()
    srv._logs = logs
    if auto_start:
        srv.call_tool("start", {})
    return srv


def _body(result):
    return json.loads(result["content"][0]["text"])


def _run_action(srv, **kwargs):
    base = dict(
        action="click",
        args_echo={"x": 1, "y": 2},
        inject=lambda: None,
        settle_ms=0,
    )
    base.update(kwargs)
    return srv._mutate(**base)


def _audit_rows(srv):
    return [
        json.loads(line)
        for path in Path(srv.audit.root).rglob("actions.jsonl")
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# =========================================================================
# --fast rolling baseline reuse
# =========================================================================


def test_fast_baseline_reused_when_all_conditions_match(
    tmp_path, monkeypatch, isolated_lease
):
    shot = _ShotScript()
    srv = _make_server(tmp_path, monkeypatch, fast=True, shot=shot)
    try:
        env1 = _run_action(srv)
        assert shot.calls == 3, "no baseline yet: first + before + after"
        assert env1["fast_reused"] is False
        assert srv._fast_last_reused is False
        assert srv._fast_baseline is not None
        # The stored after frame is raw lossless RGB, kept in memory only.
        assert srv._fast_baseline["frame"].raw == _variant(3).tobytes()
        assert srv._fast_baseline["image"].tobytes() == _variant(3).tobytes()
        assert srv._fast_baseline["clean"] is True
        assert srv._fast_baseline["at_mono"] > 0.0

        env2 = _run_action(srv)
        assert shot.calls - 3 == 2, (
            "fast reuse skips first+before; it captures after + ONE live noise frame"
        )
        assert env2["fast_reused"] is True
        assert srv._fast_last_reused is True
        assert env2["before_sha1"] == env1["after_sha1"], (
            "the previous after frame IS this action's before baseline"
        )

        # noise floor is measured LIVE (after vs one consecutive fresh grab),
        # never from the stale reused pair (which would report baseline 0.0)
        expected = diff_mod.compare(_variant(4), _variant(5))
        assert env2["baseline_pct"] == expected["changed_pixels_pct"]
        assert env2["baseline_pct"] != 0
        assert env2["noise_floor_pct"] == diff_mod.noise_floor(
            expected["changed_pixels_pct"]
        )

        row = _audit_rows(srv)[-1]
        assert row["fast_reused"] is True
        assert row["before_sha1"] == env1["after_sha1"]
    finally:
        srv.call_tool("stop", {})


def test_fast_not_used_when_flag_is_off(tmp_path, monkeypatch, isolated_lease):
    shot = _ShotScript()
    srv = _make_server(tmp_path, monkeypatch, fast=False, shot=shot)
    try:
        e1 = _run_action(srv)
        e2 = _run_action(srv)
        assert shot.calls == 6, "default off: every action grabs first + before + after"
        assert e1["fast_reused"] is False and e2["fast_reused"] is False
        assert srv._fast_baseline is None
        assert srv._fast_last_reused is False
    finally:
        srv.call_tool("stop", {})


def test_fast_signature_lists_every_reuse_condition(tmp_path, monkeypatch, isolated_lease):
    srv = _make_server(tmp_path, monkeypatch, fast=True, auto_start=False)
    sig = srv._fast_signature(None, None)
    assert set(sig) == {
        "capture_backend", "rect", "display", "virtual_screen", "dpi",
        "filter_version", "desktop_id", "indicator_capture_mode", "session_seq",
    }
    assert sig["capture_backend"] == "screen-crop"
    assert sig["rect"] is None and sig["display"] is None
    assert isinstance(sig["session_seq"], int)


def test_fast_condition_rect_and_display(tmp_path, monkeypatch, isolated_lease):
    shot = _ShotScript()
    srv = _make_server(tmp_path, monkeypatch, fast=True, shot=shot)
    try:
        e1 = _run_action(srv, region=[0, 0, 64, 64])
        assert e1["fast_reused"] is False
        e2 = _run_action(srv, region=[0, 0, 48, 48])   # rect differs -> miss
        assert e2["fast_reused"] is False
        e3 = _run_action(srv, region=[0, 0, 48, 48])   # same rect -> hit
        assert e3["fast_reused"] is True
        e4 = _run_action(srv, region=[0, 0, 48, 48], display=1)  # display differs -> miss
        assert e4["fast_reused"] is False
    finally:
        srv.call_tool("stop", {})


def test_fast_condition_virtual_screen_geometry(tmp_path, monkeypatch, isolated_lease):
    shot = _ShotScript()
    srv = _make_server(tmp_path, monkeypatch, fast=True, shot=shot)
    try:
        e1 = _run_action(srv)
        assert e1["fast_reused"] is False
        monkeypatch.setattr(
            capture_mod, "virtual_screen",
            lambda: {"x": 0, "y": 0, "w": 1024, "h": 768},
        )
        e2 = _run_action(srv)
        assert e2["fast_reused"] is False
        e3 = _run_action(srv)
        assert e3["fast_reused"] is True
    finally:
        srv.call_tool("stop", {})


def test_fast_condition_dpi_change(tmp_path, monkeypatch, isolated_lease):
    shot = _ShotScript()
    srv = _make_server(tmp_path, monkeypatch, fast=True, shot=shot)
    try:
        assert _run_action(srv)["fast_reused"] is False
        monkeypatch.setattr(
            dpi_mod, "dpi_report",
            lambda: {"scale": 1.25, "dpi": 120, "dpi_aware": True, "method": "test"},
        )
        assert _run_action(srv)["fast_reused"] is False
        assert _run_action(srv)["fast_reused"] is True
    finally:
        srv.call_tool("stop", {})


def test_fast_condition_desktop_id_change(tmp_path, monkeypatch, isolated_lease):
    state = {"desktop": "Default"}
    shot = _ShotScript()
    srv = _make_server(tmp_path, monkeypatch, fast=True, shot=shot)
    monkeypatch.setattr(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {
            "active": False, "reason": None,
            "input_desktop": state["desktop"], "thread_desktop": state["desktop"],
        },
    )
    try:
        assert _run_action(srv)["fast_reused"] is False
        assert _run_action(srv)["fast_reused"] is True
        state["desktop"] = "Winlogon"
        assert _run_action(srv)["fast_reused"] is False
        assert _run_action(srv)["fast_reused"] is True
    finally:
        srv.call_tool("stop", {})


def test_fast_condition_filter_version_and_indicator_capture_mode(
    tmp_path, monkeypatch, isolated_lease
):
    filt = _FakeFilter()
    ind = _FakeIndicator()
    shot = _ShotScript()
    srv = _make_server(
        tmp_path, monkeypatch, fast=True, shot=shot,
        indicator=ind, filter_backend=filt,
    )
    try:
        assert _run_action(srv)["fast_reused"] is False
        assert _run_action(srv)["fast_reused"] is True
        filt.capture_mode = "hide"        # filter_version changed -> miss
        assert _run_action(srv)["fast_reused"] is False
        assert _run_action(srv)["fast_reused"] is True
        ind.capture_mode = "hide"         # indicator.capture_mode changed -> miss
        assert _run_action(srv)["fast_reused"] is False
        assert _run_action(srv)["fast_reused"] is True
    finally:
        srv.call_tool("stop", {})


def test_fast_baseline_expires_after_max_age(tmp_path, monkeypatch, isolated_lease):
    assert cu_server.FAST_BASELINE_MAX_AGE_S == 2.0
    monkeypatch.setattr(cu_server, "FAST_BASELINE_MAX_AGE_S", 0.05)
    shot = _ShotScript()
    srv = _make_server(tmp_path, monkeypatch, fast=True, shot=shot)
    try:
        assert _run_action(srv)["fast_reused"] is False
        assert _run_action(srv)["fast_reused"] is True
        time.sleep(0.09)
        assert _run_action(srv)["fast_reused"] is False, "> max age must refetch"
    finally:
        srv.call_tool("stop", {})


def test_fast_requires_clean_after_frame(tmp_path, monkeypatch, isolated_lease):
    shot = _ShotScript()
    shot.clean_schedule = [True, True, False]   # 3rd grab = this action's after frame
    srv = _make_server(tmp_path, monkeypatch, fast=True, shot=shot)
    try:
        e1 = _run_action(srv)
        assert e1["fast_reused"] is False
        assert e1["pixel_evidence_valid"] is False
        assert e1["capture_reason"] == "timeout"
        assert srv._fast_baseline is None, "an unclean after frame is never stored"
        before = shot.calls
        e2 = _run_action(srv)
        assert e2["fast_reused"] is False
        assert shot.calls - before == 3
        assert srv._fast_baseline is not None
    finally:
        srv.call_tool("stop", {})


def test_fast_reuse_with_unclean_noise_frame_contaminates_evidence(
    tmp_path, monkeypatch, isolated_lease
):
    """A fast hit whose live noise frame is unclean must NOT issue a verdict."""
    shot = _ShotScript()
    srv = _make_server(tmp_path, monkeypatch, fast=True, shot=shot)
    try:
        e1 = _run_action(srv)
        assert e1["fast_reused"] is False
        assert srv._fast_baseline is not None
        # fast hit: call 4 = after (clean), call 5 = live noise frame (unclean)
        shot.clean_schedule = [True, False]
        e2 = _run_action(srv)
        assert e2["fast_reused"] is True
        assert e2["noise_floor_pct"] is None
        assert e2["pixel_evidence_valid"] is False
        assert e2["capture_contaminated"] is True
        assert e2["verdict"] == "capture-contaminated"
        assert e2["capture_reason"] == "timeout"
        assert "settle_interrupted" not in e2
    finally:
        srv.call_tool("stop", {})


def test_fast_baseline_resets_across_sessions(tmp_path, monkeypatch, isolated_lease):
    shot = _ShotScript()
    srv = _make_server(tmp_path, monkeypatch, fast=True, shot=shot)
    try:
        assert _run_action(srv)["fast_reused"] is False
        assert srv._fast_baseline is not None
        srv.call_tool("stop", {})
        assert srv._fast_baseline is None, "stop clears the rolling baseline"
        srv.call_tool("start", {})
        before = shot.calls
        e2 = _run_action(srv)
        assert e2["fast_reused"] is False
        assert shot.calls - before == 3
    finally:
        srv.call_tool("stop", {})


# =========================================================================
# wait: SetWinEventHook wakeups + 150 ms fallback + stop cancellation
# =========================================================================


class _FakeWatcher:
    def __init__(self, *, armed=True, script=None):
        self.armed = bool(armed)
        self.script = list(script or [])
        self.wait_calls = []
        self._seq = 0
        self.error = None if armed else "fake-unarmed"

    def seq(self):
        return self._seq

    def snapshot(self):
        return {
            "armed": self.armed, "error": self.error, "events": self._seq,
            "waiters": 0, "seq": self._seq, "hooks": 0, "watched": [],
        }

    def wake(self):
        self._seq += 1

    def wait(self, timeout_s, stop_event=None, since=None):
        self.wait_calls.append(float(timeout_s))
        if stop_event is not None and stop_event.is_set():
            return "cancelled"
        if since is not None and self._seq != int(since):
            return "event"
        item = self.script.pop(0) if self.script else "tick"
        if item == "event":
            self._seq += 1
            return "event"
        if item == "cancel":
            if stop_event is not None:
                stop_event.set()
            return "cancelled"
        return item


def test_wait_window_wakes_on_event_instead_of_polling(
    tmp_path, monkeypatch, isolated_lease
):
    calls = []

    def find(pattern, limit=8):
        calls.append(pattern)
        return [] if len(calls) == 1 else [dict(WINDOW)]

    monkeypatch.setattr(input_mod, "find_windows", find)
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    srv = _make_server(tmp_path, monkeypatch)
    watcher = _FakeWatcher(armed=True, script=["event"])
    srv._win_events = watcher
    try:
        body = _body(srv.call_tool("wait", {"window": "Note", "timeout_ms": 5000}))
        assert body["found"] is True
        assert body["polls"] == 2
        assert body["wake"] == "event"
        assert body["events"] == 1
        assert watcher.wait_calls and watcher.wait_calls[0] > 1.0, (
            "an armed watcher waits for the event, not a 150 ms poll tick"
        )
        assert body["waited_ms"] < 1000
        assert body["window"]["hwnd"] == WINDOW["hwnd"]
    finally:
        srv.call_tool("stop", {})


def test_wait_window_falls_back_to_150ms_polling_when_unarmed(
    tmp_path, monkeypatch, isolated_lease
):
    monkeypatch.setattr(winevent_mod, "DEFAULT_POLL_S", 0.03)
    calls = []

    def find(pattern, limit=8):
        calls.append(pattern)
        return [] if len(calls) < 3 else [dict(WINDOW)]

    monkeypatch.setattr(input_mod, "find_windows", find)
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    srv = _make_server(tmp_path, monkeypatch)
    srv._win_events = _FakeWatcher(armed=False)
    try:
        body = _body(srv.call_tool("wait", {"window": "Note", "timeout_ms": 5000}))
        assert body["found"] is True
        assert body["polls"] == 3
        assert body["wake"] == "poll"
        assert body["events"] == 0
        assert body["waited_ms"] >= 40, "two fallback ticks before the third scan"
    finally:
        srv.call_tool("stop", {})


class _FailWatcher:
    def __init__(self):
        self.armed = False
        self.start_called = 0
        self.stop_called = 0

    def start(self):
        self.start_called += 1
        return {"armed": False, "error": "SetWinEventHook failed err=5"}

    def stop(self):
        self.stop_called += 1

    def seq(self):
        return 0

    def snapshot(self):
        return {"armed": False, "error": "SetWinEventHook failed err=5"}

    def wait(self, timeout_s, stop_event=None, since=None):
        return "poll"


def test_wait_window_hook_failure_degrades_to_polling_and_is_reported(
    tmp_path, monkeypatch, isolated_lease
):
    monkeypatch.setattr(winevent_mod, "DEFAULT_POLL_S", 0.02)
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [dict(WINDOW)])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    created = []

    def factory():
        watcher = _FailWatcher()
        created.append(watcher)
        return watcher

    monkeypatch.setattr(winevent_mod, "WinEventWatcher", factory)
    srv = _make_server(tmp_path, monkeypatch)
    try:
        body = _body(srv.call_tool("wait", {"window": "Note", "timeout_ms": 1000}))
        assert body["found"] is True
        assert body["wake"] == "poll"
        assert srv._win_events is created[0]
        assert created[0].start_called == 1
        assert any(
            "WinEvent hook not armed" in line and "150ms polling" in line
            for line in srv._logs
        ), srv._logs
        # cached: a second wait does not reinstall hooks
        srv.call_tool("wait", {"window": "Note", "timeout_ms": 1000})
        assert created[0].start_called == 1
    finally:
        srv.call_tool("stop", {})


def test_wait_window_is_cancelled_promptly_by_stop_event(
    tmp_path, monkeypatch, isolated_lease
):
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    srv = _make_server(tmp_path, monkeypatch)
    srv._win_events = _FakeWatcher(armed=False)
    stop_event = srv.session.stop_event
    assert stop_event is not None
    timer = threading.Timer(0.05, stop_event.set)
    timer.start()
    try:
        started = time.monotonic()
        body = _body(srv.call_tool("wait", {"window": "Ghost", "timeout_ms": 10000}))
        elapsed = time.monotonic() - started
        assert body["found"] is False
        assert body["interrupted"] is True
        assert "stop_event" in body["hint"]
        assert elapsed < 2.0, f"stop must wake the wait, not sit out 10s (took {elapsed:.2f}s)"
        assert body["waited_ms"] < 2000
    finally:
        timer.cancel()
        srv.session.stop_event = threading.Event()
        srv.call_tool("stop", {})


def test_wait_window_armed_cancel_outcome_breaks_immediately(
    tmp_path, monkeypatch, isolated_lease
):
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    srv = _make_server(tmp_path, monkeypatch)
    srv._win_events = _FakeWatcher(armed=True, script=["cancel"])
    try:
        body = _body(srv.call_tool("wait", {"window": "Ghost", "timeout_ms": 5000}))
        assert body["found"] is False
        assert body["interrupted"] is True
        assert body["wake"] == "event"
        assert body["polls"] == 1
    finally:
        srv.session.stop_event = threading.Event()
        srv.call_tool("stop", {})


def test_wait_ms_sleep_is_cancelled_by_stop_event(tmp_path, monkeypatch, isolated_lease):
    srv = _make_server(tmp_path, monkeypatch)
    stop_event = srv.session.stop_event
    timer = threading.Timer(0.05, stop_event.set)
    timer.start()
    try:
        started = time.monotonic()
        body = _body(srv.call_tool("wait", {"ms": 5000}))
        elapsed = time.monotonic() - started
        assert body["mode"] == "sleep"
        assert body["requested_ms"] == 5000
        assert body["interrupted"] is True
        assert "stop_event" in body["hint"]
        assert body["waited_ms"] < 2000
        assert elapsed < 2.0
    finally:
        timer.cancel()
        srv.session.stop_event = threading.Event()
        srv.call_tool("stop", {})


def test_mutate_settle_sleep_is_cancelled_by_stop_event(
    tmp_path, monkeypatch, isolated_lease
):
    srv = _make_server(tmp_path, monkeypatch)
    stop_event = srv.session.stop_event
    timer = threading.Timer(0.05, stop_event.set)
    timer.start()
    try:
        started = time.monotonic()
        body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 2000}))
        elapsed = time.monotonic() - started
        assert body["ok"] is True, body
        assert body["duration_ms"] < 1500, (
            "stop() wakes the settle sleep instead of sitting out settle_ms=2000"
        )
        assert elapsed < 1.0
        # An interrupted settle is not a clean measurement: no pixel verdict.
        assert body["settle_interrupted"] is True
        assert body["verdict"] == "capture-contaminated"
        assert body["capture_contaminated"] is True
        assert body["pixel_evidence_valid"] is False
        assert "settle" in body["hint"]
        row = _audit_rows(srv)[-1]
        assert row["settle_interrupted"] is True
        assert row["verdict"] == "capture-contaminated"
    finally:
        timer.cancel()
        srv.session.stop_event = threading.Event()
        srv.call_tool("stop", {})


# =========================================================================
# winevent.WinEventWatcher unit contract
# =========================================================================


def test_winevent_watcher_unarmed_falls_back_to_poll_tick():
    watcher = winevent_mod.WinEventWatcher()
    assert watcher.armed is False
    started = time.monotonic()
    assert watcher.wait(0.05) == "poll"
    assert time.monotonic() - started < 0.5
    cancel = threading.Event()
    threading.Timer(0.02, cancel.set).start()
    t0 = time.monotonic()
    assert watcher.wait(5.0, stop_event=cancel) == "cancelled"
    assert time.monotonic() - t0 < 1.0


def test_winevent_watcher_armed_wakes_on_event_tick_timeout_and_cancel():
    watcher = winevent_mod.WinEventWatcher()
    watcher._armed = True  # simulate a successfully installed hook
    seq = watcher.seq()
    threading.Timer(
        0.03, lambda: watcher._on_event(None, 0, None, 0, 0, 0, 0)
    ).start()
    t0 = time.monotonic()
    assert watcher.wait(5.0, since=seq) == "event"
    assert time.monotonic() - t0 < 1.0
    assert watcher.seq() == seq + 1
    assert watcher.snapshot()["events"] == 1

    # no event: one 150 ms slice tick (the polling backstop)
    t0 = time.monotonic()
    assert watcher.wait(5.0, since=watcher.seq()) == "tick"
    elapsed = time.monotonic() - t0
    assert 0.10 <= elapsed < 1.0

    assert watcher.wait(0.01, since=watcher.seq()) == "timeout"

    cancel = threading.Event()
    threading.Timer(0.02, cancel.set).start()
    t0 = time.monotonic()
    assert watcher.wait(5.0, stop_event=cancel, since=watcher.seq()) == "cancelled"
    assert time.monotonic() - t0 < 1.0

    # an event that fired BEFORE wait() is not lost (seq already moved)
    watcher._on_event(None, 0, None, 0, 0, 0, 0)
    assert watcher.wait(5.0, since=seq) == "event"
    watcher._armed = False


def test_winevent_watcher_start_arms_or_reports_an_error_honestly():
    watcher = winevent_mod.WinEventWatcher()
    state = watcher.start()
    try:
        assert isinstance(state["armed"], bool)
        snap = watcher.snapshot()
        assert snap["armed"] == state["armed"]
        assert snap["started"] is True
        if state["armed"]:
            assert snap["hooks"] == 3
        else:
            assert state["error"]
    finally:
        watcher.stop()
    assert watcher.armed is False


def test_winevent_snapshot_shape_matches_the_empty_snapshot():
    assert set(winevent_mod.empty_snapshot()) == set(
        winevent_mod.WinEventWatcher().snapshot()
    )
    empty = winevent_mod.empty_snapshot()
    assert empty["armed"] is False and empty["started"] is False
    assert empty["error"] is None and empty["hooks"] == 0


def test_winevent_stop_race_never_leaves_the_pump_or_hooks_behind():
    for _ in range(4):
        watcher = winevent_mod.WinEventWatcher()
        watcher.start()
        watcher.stop(timeout_s=1.0)   # may race the thread publishing _thread_id
        assert watcher.armed is False
        assert watcher._thread is None
        snap = watcher.snapshot()
        assert snap["armed"] is False and snap["hooks"] == 0


def test_winevent_run_finally_unhooks_even_on_self_exit():
    watcher = winevent_mod.WinEventWatcher()
    watcher._stop_requested.set()   # stop requested BEFORE the run published an id
    calls = []
    watcher._unhook_all = lambda: calls.append("unhook")
    watcher._run()
    assert calls == ["unhook"]
    assert watcher.armed is False


def test_winevent_unhook_all_is_idempotent(monkeypatch):
    watcher = winevent_mod.WinEventWatcher()
    unhooked = []

    class _FakeUser32:
        def UnhookWinEvent(self, hook):
            unhooked.append(int(hook))
            return True

    monkeypatch.setattr(winevent_mod, "_load_user32", lambda: _FakeUser32())
    watcher._hooks = [111, 222]
    watcher._unhook_all()
    watcher._unhook_all()
    assert unhooked == [111, 222]
    assert watcher._hooks == []


def test_cancel_sleep_wakes_on_cancel_event_and_handles_zero_delay():
    ev = threading.Event()

    def checker():
        return ev.is_set()

    checker.cancel_event = ev
    threading.Timer(0.02, ev.set).start()
    t0 = time.monotonic()
    assert input_mod._cancel_sleep(5.0, checker) is True
    assert time.monotonic() - t0 < 1.0
    assert input_mod._cancel_sleep(0.01, None) is False
    assert input_mod._cancel_sleep(0.0, lambda: True) is True


def test_type_text_stop_event_wakes_interval_sleep_and_reports_stop(
    tmp_path, monkeypatch, isolated_lease
):
    srv = _make_server(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(input_mod, "_send", lambda *events: sent.append(events))
    monkeypatch.setattr(
        input_mod, "focused_control",
        lambda thread_id=0: {
            "hwnd": 0, "active": 0, "class": "", "available": False, "thread": int(thread_id),
        },
    )
    stop_event = srv.session.stop_event
    timer = threading.Timer(0.05, stop_event.set)
    timer.start()
    try:
        started = time.monotonic()
        body = _body(srv.call_tool("type_text", {
            "text": "abcdefghij", "expect_title": "Target", "interval_ms": 200,
        }))
        elapsed = time.monotonic() - started
        assert body["ok"] is False
        assert body["interrupted"] == "stop", "stop() is not a human key press"
        assert "interrupted:'stop'" in body["hint"]
        assert body["chars_sent_before_interrupt"] < 10
        assert body["delivery"]["interrupted"] is True
        assert elapsed < 1.5, "stop() must wake the 200 ms interval sleep immediately"
        assert len(sent) < 20, "the remaining characters were never sent"
    finally:
        timer.cancel()
        srv.session.stop_event = threading.Event()
        srv.call_tool("stop", {})
