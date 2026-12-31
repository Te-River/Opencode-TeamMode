"""P1.5: human-yield gate, physical-input monitor, interruption, courtesy gates.

No real hooks are installed: fake monitors drive the server; the Win32 hook
failure path is exercised by monkeypatching the loader.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest
from PIL import Image

from computeruse import capture as capture_mod
from computeruse import capture_backend as cb
from computeruse import input as input_mod
from computeruse import native_input
from computeruse import safety as safety_mod
from computeruse import server as cu_server
from computeruse import uia as uia_mod
from computeruse.capture import Frame, ImageLedger
from computeruse.server import ComputerUseServer

HWND = 222
WIN = {
    "hwnd": HWND,
    "title": "Target - Notepad",
    "process": "notepad.exe",
    "pid": 42,
    "rect": [0, 0, 800, 600],
}
_TARGET_Z = {
    "hwnd": HWND,
    "rect": [0, 0, 800, 600],
    "visible": True,
    "minimized": False,
    "class": "App",
    "process": None,
}
HUMAN_ENV = (
    "CU_HUMAN_YIELD",
    "CU_HUMAN_YIELD_MS",
    "CU_YIELD_MAX_WAIT_MS",
    "CU_RESTORE_CURSOR",
    "CU_APP_ALLOWLIST",
    "CU_APP_DENYLIST",
)


class _FakeMonitor:
    """Controllable stand-in for native_input.PhysicalInputMonitor."""

    def __init__(self, *, armed=True, age_ms=None, buttons=0, seq=0):
        self.armed = bool(armed)
        self.age_ms = age_ms
        self.buttons = int(buttons)
        self.seq = int(seq)
        self.auto_idle_after_s: float | None = None
        self._created = time.monotonic()
        self.started = 0
        self.stopped = 0
        self.reset_calls = 0

    def start(self, wait_s=2.0):
        self.started += 1
        return {"armed": self.armed, "error": None if self.armed else "test-unavailable"}

    def stop(self, timeout_s=2.0):
        self.stopped += 1

    def reset_buttons(self):
        self.reset_calls += 1
        self.buttons = 0

    def bump(self, n=1):
        self.seq += n
        return self.seq

    def event_seq(self):
        return int(self.seq)

    def snapshot(self):
        age = self.age_ms
        buttons = self.buttons
        if (
            self.auto_idle_after_s is not None
            and time.monotonic() - self._created >= self.auto_idle_after_s
        ):
            age = 1000
            buttons = 0
        return {
            "armed": self.armed,
            "hook_armed": self.armed,
            "error": None if self.armed else "test-unavailable",
            "last_physical_input_age_ms": age,
            "physical_buttons_down": buttons,
            "last_event_seq": self.seq,
        }


class _FakeFilter:
    def start_session_filter(self):
        return {"ok": True, "enabled": False, "backend": "fake", "capture_mode": "off",
                "style": "aurora-tint", "affinity": None}

    def hide_session_filter(self):
        return {"ok": True, "hidden": True}

    def status(self):
        return {"enabled": False, "backend": "fake", "capture_mode": "off", "style": "aurora-tint",
                "affinity": None, "probe": None}


def _make_server(tmp_path, monkeypatch, *, monitor=None, env=None, budget=0):
    for key in HUMAN_ENV:
        monkeypatch.delenv(key, raising=False)
    for key, value in (env or {}).items():
        monkeypatch.setenv(key, str(value))
    srv = ComputerUseServer(
        budget=budget,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
        log=lambda _m: None,
        indicator=None,
        filter_backend=_FakeFilter(),
        shared=True,
        image_ledger=ImageLedger(),
        input_monitor=monitor,
    )
    srv._runtime_ready = True
    srv._monitor_attempted = True
    monkeypatch.setattr(cu_server, "DEFAULT_SET_VALUE_SETTLE_MS", 0)
    monkeypatch.setattr(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None},
    )
    monkeypatch.setattr(
        safety_mod, "target_elevation",
        lambda x, y, **kw: {"verdict": "ok", "detail": None, "target": None},
    )
    monkeypatch.setattr(safety_mod, "own_integrity_rid", lambda: 0x2000)
    monkeypatch.setattr(safety_mod, "integrity_rid_of_pid", lambda pid: 0x2000)
    monkeypatch.setattr(input_mod, "describe_window", lambda hwnd: dict(WIN, hwnd=int(hwnd)))
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WIN))
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [dict(WIN)])
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: True)
    monkeypatch.setattr(input_mod, "window_rect", lambda hwnd: [0, 0, 800, 600])
    monkeypatch.setattr(
        input_mod, "window_at_skip_own", lambda x, y, own=None: dict(WIN)
    )
    monkeypatch.setattr(input_mod, "root_window", lambda hwnd: int(hwnd or 0))
    monkeypatch.setattr(input_mod, "cursor_pos", lambda: {"x": 1, "y": 2})
    monkeypatch.setattr(input_mod, "move_to", lambda x, y: None)
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: None)
    monkeypatch.setattr(input_mod, "scroll", lambda *a, **k: None)
    monkeypatch.setattr(input_mod, "drag", lambda *a, **k: {"steps_sent": 1, "total_steps": 1,
                                                            "interrupted": False})
    monkeypatch.setattr(input_mod, "press", lambda *a, **k: {"keys_sent": 1, "total": 1,
                                                             "interrupted": False})
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: {"method": "wm-char", "control": 1, "control_class": "Edit",
                         "chars": len(a[0]) if a else 0, "failed_at": None, "error": None},
    )
    monkeypatch.setattr(cb, "visible_window_rect", lambda hwnd: [0, 0, 800, 600])
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [dict(_TARGET_Z)])
    monkeypatch.setattr(capture_mod, "virtual_screen", lambda: {"x": 0, "y": 0, "w": 800, "h": 600})
    monkeypatch.setattr(
        "computeruse.dpi.dpi_report",
        lambda: {"scale": 1.0, "dpi": 96, "dpi_aware": True, "method": "test"},
    )
    image = Image.new("RGB", (800, 600), (10, 20, 30))
    frame = Frame(
        raw=image.tobytes(), width=800, height=600, left=0, top=0,
        sha1=hashlib.sha1(image.tobytes()).hexdigest(), image=image,
    )
    srv._shot = lambda region=None, display=None: (frame, image.copy(), True, None)
    return srv


def _body(result):
    return json.loads(result["content"][0]["text"])


def _rows(srv):
    path = srv.audit.rows_file
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# =========================================================================
# Pure policy parsing + monitor state machine
# =========================================================================


def test_policy_parsing_defaults_and_invalid_values():
    defaults = native_input.read_policy({})
    assert defaults == {
        "human_yield": True,
        "yield_ms": 250,
        "yield_max_wait_ms": 1500,
        "restore_cursor": False,
        "app_allowlist": [],
        "app_denylist": [],
    }
    parsed = native_input.read_policy({
        "CU_HUMAN_YIELD": "0",
        "CU_HUMAN_YIELD_MS": "120",
        "CU_YIELD_MAX_WAIT_MS": "500",
        "CU_RESTORE_CURSOR": "1",
        "CU_APP_ALLOWLIST": " Notepad.exe , C:\\tools\\cmd.exe , notepad.exe ",
        "CU_APP_DENYLIST": "cmd.exe",
    })
    assert parsed["human_yield"] is False
    assert parsed["yield_ms"] == 120 and parsed["yield_max_wait_ms"] == 500
    assert parsed["restore_cursor"] is True
    assert parsed["app_allowlist"] == ["notepad.exe", "cmd.exe"]  # normalised + deduped
    assert parsed["app_denylist"] == ["cmd.exe"]
    bad = native_input.read_policy({
        "CU_HUMAN_YIELD": "maybe",
        "CU_HUMAN_YIELD_MS": "abc",
        "CU_YIELD_MAX_WAIT_MS": "-5",
        "CU_RESTORE_CURSOR": "sometimes",
    })
    assert bad["human_yield"] is True
    assert bad["yield_ms"] == 250 and bad["yield_max_wait_ms"] == 1500
    assert bad["restore_cursor"] is False
    assert native_input.normalise_process("C:\\Windows\\CMD.exe") == "cmd.exe"
    assert native_input.app_allowed("notepad.exe", ["notepad.exe"], []) == (True, None)
    assert native_input.app_allowed("other.exe", ["notepad.exe"], []) == (False, "allowlist")
    assert native_input.app_allowed("cmd.exe", [], ["cmd.exe"]) == (False, "denylist")
    assert native_input.app_allowed("unknown.exe", [], ["cmd.exe"]) == (True, None)


def test_physical_flag_predicates_and_button_counter():
    assert native_input.is_physical_keyboard_flags(0) is True
    assert native_input.is_physical_keyboard_flags(native_input.LLKHF_INJECTED) is False
    assert native_input.is_physical_keyboard_flags(native_input.LLKHF_LOWER_IL_INJECTED) is False
    assert (
        native_input.is_physical_keyboard_flags(
            native_input.LLKHF_INJECTED | native_input.LLKHF_LOWER_IL_INJECTED
        )
        is False
    )
    assert native_input.is_physical_mouse_flags(0) is True
    assert native_input.is_physical_mouse_flags(native_input.LLMHF_INJECTED) is False
    assert native_input.next_buttons_down(0, native_input.WM_LBUTTONDOWN) == 1
    assert native_input.next_buttons_down(1, native_input.WM_RBUTTONDOWN) == 2
    assert native_input.next_buttons_down(2, native_input.WM_LBUTTONUP) == 1
    assert native_input.next_buttons_down(1, native_input.WM_LBUTTONUP) == 0
    assert native_input.next_buttons_down(0, native_input.WM_LBUTTONUP) == 0, "clamped >= 0"
    assert native_input.next_buttons_down(1, native_input.WM_MOUSEMOVE) == 1


def test_monitor_records_only_physical_events_and_self_heals():
    now = [100.0]
    mon = native_input.PhysicalInputMonitor(clock=lambda: now[0])
    assert mon.snapshot()["armed"] is False

    assert mon._record_keyboard(native_input.WM_KEYDOWN, 0) is True
    snap = mon.snapshot()
    assert snap["last_physical_input_age_ms"] == 0 and snap["last_event_seq"] == 1
    now[0] += 0.5
    # injected key event: ignored completely
    assert mon._record_keyboard(native_input.WM_KEYDOWN, native_input.LLKHF_INJECTED) is False
    assert mon._record_keyboard(native_input.WM_KEYUP, 0x02) is False  # lower-IL injected
    snap = mon.snapshot()
    assert snap["last_physical_input_age_ms"] == 500 and snap["last_event_seq"] == 1
    # physical key-up updates the age but is not a down event
    assert mon._record_keyboard(native_input.WM_KEYUP, 0) is True
    snap = mon.snapshot()
    assert snap["last_physical_input_age_ms"] == 0 and snap["last_event_seq"] == 1

    # physical mouse down / up maintain buttons_down; injected events ignored
    assert mon._record_mouse(native_input.WM_LBUTTONDOWN, 0) is True
    snap = mon.snapshot()
    assert snap["physical_buttons_down"] == 1 and snap["last_event_seq"] == 2
    assert mon._record_mouse(native_input.WM_LBUTTONDOWN, native_input.LLMHF_INJECTED) is False
    assert mon.snapshot()["physical_buttons_down"] == 1
    assert mon._record_mouse(native_input.WM_MOUSEMOVE, 0) is True
    assert mon.snapshot()["physical_buttons_down"] == 1
    assert mon._record_mouse(native_input.WM_LBUTTONUP, 0) is True
    assert mon.snapshot()["physical_buttons_down"] == 0
    assert mon._record_mouse(native_input.WM_LBUTTONUP, 0) is True  # extra up
    assert mon.snapshot()["physical_buttons_down"] == 0, "counter clamps at >= 0"

    # self-heal: a missed button-up must not leave the gate busy forever
    mon._record_mouse(native_input.WM_LBUTTONDOWN, 0)
    assert mon.snapshot()["physical_buttons_down"] == 1
    now[0] += native_input.BUTTONS_SELF_HEAL_S + 0.1
    assert mon.snapshot()["physical_buttons_down"] == 0


def test_pump_early_exit_still_unhooks_both_hooks(monkeypatch):
    if not native_input.IS_WINDOWS:
        pytest.skip("ll hooks are Windows-only")
    unhooked, msg_calls = [], []

    class _U32:
        @staticmethod
        def PeekMessageW(*a):
            return 0

        @staticmethod
        def SetWindowsHookExW(kind, proc, hmod, tid):
            return 101 if kind == native_input.WH_KEYBOARD_LL else 202

        @staticmethod
        def UnhookWindowsHookEx(handle):
            unhooked.append(int(handle))
            return 1

        @staticmethod
        def GetMessageW(*a):
            msg_calls.append(1)
            return 0

        @staticmethod
        def CallNextHookEx(*a):
            return 0

    class _K32:
        @staticmethod
        def GetCurrentThreadId():
            return 77

        @staticmethod
        def GetModuleHandleW(_arg):
            return 0

    monkeypatch.setattr(native_input, "_win_libs", lambda: (_U32(), _K32()))
    mon = native_input.PhysicalInputMonitor()
    mon._stop.set()  # stop() raced start(): the pump must exit AND unhook
    mon._pump()
    assert sorted(unhooked) == [101, 202], "early exit leaked installed LL hooks"
    assert msg_calls == []
    assert mon.snapshot()["armed"] is False


def test_monitor_start_failure_reports_unarmed(monkeypatch):
    def boom():
        raise RuntimeError("user32 unavailable")

    monkeypatch.setattr(native_input, "_win_libs", boom)
    mon = native_input.PhysicalInputMonitor()
    res = mon.start(wait_s=0.5)
    assert res["armed"] is False and "user32 unavailable" in (res["error"] or "")
    snap = mon.snapshot()
    assert snap["armed"] is False and snap["error"]

    monkeypatch.setattr(native_input, "IS_WINDOWS", False)
    mon2 = native_input.PhysicalInputMonitor()
    res2 = mon2.start(wait_s=0.1)
    assert res2["armed"] is False and res2["error"] == "not-windows"


# =========================================================================
# Yield gate (server level)
# =========================================================================


def test_yield_gate_busy_refuses_zero_inject_zero_budget(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=10, buttons=0)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_YIELD_MAX_WAIT_MS": "60"})
    clicks = []
    srv.call_tool("start", {})
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))

    started = time.perf_counter()
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    elapsed = time.perf_counter() - started
    assert body["ok"] is False and body["refused"] == "user-input-busy"
    assert "verdict" not in body
    assert body["budget"]["used"] == 0 and srv.budget.used == 0
    assert clicks == [], "nothing injected while the human is typing"
    assert elapsed >= 0.04, "the gate actually waited before refusing"
    assert body["human_yield"]["reason"] == "recent-input"
    row = _rows(srv)[-1]
    assert row["action"] == "click" and row["refused"] == "user-input-busy"
    status = _body(srv.call_tool("control_status", {}))["human_yield"]
    assert status["armed"] is True
    assert status["waits"] >= 1 and status["busy_refusals"] >= 1
    assert status["total_waited_ms"] >= 30

    # physical button held down refuses even when the keyboard age looks idle
    mon.age_ms = 1000
    mon.buttons = 1
    down = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert down["refused"] == "user-input-busy"
    assert down["human_yield"]["reason"] == "buttons-down"

    # idle -> allowed, budget charged once
    mon.buttons = 0
    ok = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert ok["ok"] is True
    assert clicks == [(5, 6, "left", 1, [])]
    assert ok["budget"]["used"] == 1 and srv.budget.used == 1
    srv.call_tool("stop", {})


def test_yield_gate_waits_until_idle_within_budget(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=5, buttons=0)
    mon.auto_idle_after_s = 0.08
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_YIELD_MAX_WAIT_MS": "1000"})
    clicks = []
    srv.call_tool("start", {})
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is True
    assert clicks == [(5, 6, "left", 1, [])]
    assert body["budget"]["used"] == 1
    status = _body(srv.call_tool("control_status", {}))["human_yield"]
    assert status["waits"] >= 1 and status["total_waited_ms"] >= 40
    srv.call_tool("stop", {})


def test_yield_gate_disabled_by_env(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=0, buttons=1)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_HUMAN_YIELD": "0"})
    clicks = []
    srv.call_tool("start", {})
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is True
    assert clicks == [(5, 6, "left", 1, [])]
    status = _body(srv.call_tool("control_status", {}))["human_yield"]
    assert status["enabled"] is False and status["waits"] == 0
    assert status["armed"] is False and status["hook_armed"] is False
    srv.call_tool("stop", {})


def test_yield_gate_bounded_by_session_remaining_lease(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=0, buttons=0)
    srv = _make_server(
        tmp_path, monkeypatch, monitor=mon,
        env={"CU_YIELD_MAX_WAIT_MS": "1000", "CU_HUMAN_YIELD_MS": "250"},
    )
    srv.call_tool("start", {})
    srv.session.idle_timeout_s = 0.06  # short remaining lease
    srv.session.last_activity_mono = srv.session.clock()
    started = time.perf_counter()
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    elapsed = time.perf_counter() - started
    assert body["refused"] == "user-input-busy"
    assert elapsed < 0.5, "the wait must not exceed the remaining session lease"
    srv.call_tool("stop", {})


def test_get_last_input_info_is_reference_only_not_gate_input(tmp_path, monkeypatch):
    # system idle says "0 ms" (looks busy) but the physical monitor is idle -> allowed
    mon = _FakeMonitor(armed=True, age_ms=1000, buttons=0)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon)
    monkeypatch.setattr(native_input, "system_idle_ms", lambda: 0)
    clicks = []
    srv.call_tool("start", {})
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    ok = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert ok["ok"] is True and clicks
    status = _body(srv.call_tool("control_status", {}))["human_yield"]
    assert status["system_idle_ms"] == 0
    assert status["armed"] is True
    srv.call_tool("stop", {})

    # system idle says "very idle" but the physical monitor is busy -> refused
    mon2 = _FakeMonitor(armed=True, age_ms=0, buttons=0)
    srv2 = _make_server(tmp_path, monkeypatch, monitor=mon2,
                        env={"CU_YIELD_MAX_WAIT_MS": "20"})
    monkeypatch.setattr(native_input, "system_idle_ms", lambda: 99999)
    srv2.call_tool("start", {})
    busy = _body(srv2.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert busy["refused"] == "user-input-busy", "GetLastInputInfo must not override the hook"
    srv2.call_tool("stop", {})


def test_hook_unavailable_degrades_with_warning(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=False, age_ms=0, buttons=1)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon)
    start = _body(srv.call_tool("start", {}))
    assert any("human-yield hook unavailable" in w for w in start["warnings"])
    clicks = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is True, "degraded gate must not block the tool"
    assert clicks == [(5, 6, "left", 1, [])]
    assert "human-yield hook unavailable" in body["warnings"]
    status = _body(srv.call_tool("control_status", {}))["human_yield"]
    assert status["armed"] is False and status["hook_armed"] is False
    assert status["error"]
    srv.call_tool("stop", {})


def test_control_status_human_yield_block(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=123, buttons=1, seq=4)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon)
    srv.call_tool("start", {})
    mon.buttons = 1  # a physical button pressed during the session
    monkeypatch.setattr(native_input, "system_idle_ms", lambda: 4321)
    status = _body(srv.call_tool("control_status", {}))
    block = status["human_yield"]
    assert block["armed"] is True and block["hook_armed"] is True
    assert block["last_physical_input_age_ms"] == 123
    assert block["physical_buttons_down"] == 1
    assert block["last_event_seq"] == 4
    assert block["enabled"] is True
    assert block["yield_ms"] == 250 and block["max_wait_ms"] == 1500
    assert block["restore_cursor"] is False
    assert block["waits"] == 0 and block["busy_refusals"] == 0
    assert block["system_idle_ms"] == 4321
    assert "GetLastInputInfo" in block["note"]
    srv.call_tool("stop", {})


def test_uia_background_actions_bypass_yield_gate(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=0, buttons=0)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_YIELD_MAX_WAIT_MS": "20"})
    srv.call_tool("start", {})
    state = {
        "enabled": True, "control_type": 50000, "automation_id": "ok", "focused": False,
        "offscreen": False, "is_password": False, "rect": [100, 100, 120, 120], "class": "App",
    }
    monkeypatch.setattr(
        uia_mod, "prepare_click_element",
        lambda *a, **k: {
            "state": dict(state), "mode": "pattern", "pattern": {
                "pattern_used": "invoke", "delivery_method": "uia-invoke", "action": "invoke"},
            "center": None, "rect": [100, 100, 120, 120], "offscreen": False,
            "tree_changed": None, "target_identity_preserved": None,
        },
    )
    monkeypatch.setattr(
        uia_mod, "execute_pattern_click",
        lambda *a, **k: {"delivery": {"method": "uia-invoke", "pattern_used": "invoke",
                                       "pattern_action": "invoke"},
                          "element_after": {"enabled": True, "focused": False}},
    )
    monkeypatch.setattr(
        uia_mod, "prepare_set_value",
        lambda *a, **k: {"state": dict(state), "has_value_pattern": True, "readonly": False,
                          "tree_changed": None, "target_identity_preserved": None},
    )
    monkeypatch.setattr(
        uia_mod, "execute_set_value",
        lambda *a, **k: {"value_matches": True, "value_len": 2, "readback_available": True},
    )
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="ok")
    clicks = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))

    pattern = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert pattern["ok"] is True and pattern["delivery"]["method"] == "uia-invoke"
    assert pattern["budget"]["used"] == 1
    value = _body(srv.call_tool("set_value", {"ref": ref, "text": "hi"}))
    assert value["ok"] is True and value["value_matches"] is True
    assert value["budget"]["used"] == 2

    # the coordinate click (SendInput path) IS gated and stays at used=2
    refused = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert refused["refused"] == "user-input-busy"
    assert srv.budget.used == 2 and clicks == []
    srv.call_tool("stop", {})


def test_yield_gate_covers_every_sendinput_action(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=0, buttons=0)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_YIELD_MAX_WAIT_MS": "20"})
    srv.call_tool("start", {})
    calls = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: calls.append(("click", a)))
    monkeypatch.setattr(input_mod, "scroll", lambda *a, **k: calls.append(("scroll", a)))
    monkeypatch.setattr(input_mod, "drag", lambda *a, **k: calls.append(("drag", a)))
    monkeypatch.setattr(input_mod, "press", lambda *a, **k: calls.append(("press", a)))
    monkeypatch.setattr(input_mod, "move_to", lambda *a, **k: calls.append(("move_to", a)))
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: calls.append(("type_text", a)) or {"method": "wm-char", "chars": 2},
    )
    monkeypatch.setattr(input_mod, "focus_window", lambda *a, **k: calls.append(("focus", a)))
    actions = {
        "click": {"x": 5, "y": 6, "settle_ms": 0},
        "type_text": {"text": "hi", "expect_title": "Target"},
        "key": {"keys": "Return", "expect_title": "Target"},
        "scroll": {"x": 5, "y": 6, "delta": 120, "settle_ms": 0},
        "drag": {"from": [10, 10], "to": [100, 100], "duration_ms": 50, "settle_ms": 0},
        "focus_window": {"title": "Notepad", "settle_ms": 0},
        "move": {"x": 5, "y": 6},
    }
    for name, args in actions.items():
        body = _body(srv.call_tool(name, args))
        assert body["refused"] == "user-input-busy", name
        assert _rows(srv)[-1]["refused"] == "user-input-busy", name
    assert calls == [], "no SendInput helper may run while the human is active"
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_click_element_point_uses_yield_gate(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=0, buttons=0)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_YIELD_MAX_WAIT_MS": "20"})
    srv.call_tool("start", {})
    state = {
        "enabled": True, "control_type": 50000, "automation_id": "ok", "focused": False,
        "offscreen": False, "is_password": False, "rect": [100, 100, 200, 130], "class": "App",
    }
    monkeypatch.setattr(
        uia_mod, "prepare_click_element",
        lambda *a, **k: {
            "state": dict(state), "mode": "point", "pattern": None, "center": [150, 115],
            "rect": [100, 100, 200, 130], "offscreen": False, "would_scroll": False,
            "tree_changed": None, "target_identity_preserved": None,
        },
    )
    monkeypatch.setattr(
        uia_mod, "read_element_after",
        lambda *a, **k: {"enabled": True, "focused": False},
    )
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="ok")
    clicks = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    refused = _body(srv.call_tool("click_element", {"ref": ref, "method": "point", "settle_ms": 0}))
    assert refused["refused"] == "user-input-busy"
    assert srv.budget.used == 0 and clicks == []

    mon.age_ms = 1000
    ok = _body(srv.call_tool("click_element", {"ref": ref, "method": "point", "settle_ms": 0}))
    assert ok["ok"] is True and ok["delivery"]["method"] == "mouse"
    assert clicks == [(150, 115, "left", 1, [])]
    assert srv.budget.used == 1
    srv.call_tool("stop", {})


# =========================================================================
# Mid-action interruption
# =========================================================================


def test_type_text_interrupted_mid_action_server(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=1000, buttons=0, seq=0)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon)
    srv.call_tool("start", {})
    text = "A" * 100

    def fake_type(text_value, interval_ms=0, should_stop=None):
        assert should_stop is not None, "armed monitor must pass the interruption checker"
        assert should_stop() is False
        mon.bump()
        assert should_stop() is True
        return {"method": "wm-char-interrupted", "control": 1, "control_class": "Edit",
                "chars": 20, "failed_at": None, "error": None, "interrupted": True}

    monkeypatch.setattr(input_mod, "type_text_focused", fake_type)
    body = _body(srv.call_tool("type_text", {"text": text, "expect_title": "Target"}))
    assert body["ok"] is False
    assert body["interrupted"] == "user-input"
    assert body["chars_sent_before_interrupt"] == 20
    assert body["delivery"]["chars"] == 20 and body["delivery"]["interrupted"] is True
    assert "interrupted" in body["hint"]
    assert body["budget"]["used"] == 1, "an interrupted action still happened"
    row = _rows(srv)[-1]
    assert row["chars_sent"] == 20 and row["interrupted"] == "user-input"
    assert row["args_echo"]["text_len"] == 100
    assert text not in json.dumps(_rows(srv), ensure_ascii=False)
    srv.call_tool("stop", {})

    # armed but no human input: full length recorded, no interrupted flag
    mon2 = _FakeMonitor(armed=True, age_ms=1000, buttons=0, seq=0)
    srv2 = _make_server(tmp_path, monkeypatch, monitor=mon2)
    srv2.call_tool("start", {})

    def fake_type_full(text_value, interval_ms=0, should_stop=None):
        assert should_stop is not None and should_stop() is False
        return {"method": "wm-char", "control": 1, "control_class": "Edit",
                "chars": len(text_value), "failed_at": None, "error": None,
                "interrupted": False}

    monkeypatch.setattr(input_mod, "type_text_focused", fake_type_full)
    ok = _body(srv2.call_tool("type_text", {"text": "hello", "expect_title": "Target"}))
    assert ok["ok"] is True and "interrupted" not in ok
    row2 = _rows(srv2)[-1]
    assert row2["chars_sent"] == 5 and "interrupted" not in row2
    srv2.call_tool("stop", {})


def test_key_repeat_and_drag_interrupted_server(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=1000, buttons=0, seq=0)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon)
    srv.call_tool("start", {})

    def fake_press(combo, repeat=1, should_stop=None):
        assert should_stop is not None
        assert should_stop() is False
        mon.bump()
        assert should_stop() is True
        return {"keys_sent": 1, "total": repeat, "interrupted": True}

    monkeypatch.setattr(input_mod, "press", fake_press)
    key_body = _body(srv.call_tool("key", {"keys": "ctrl+s", "expect_title": "Target",
                                           "repeat": 3}))
    assert key_body["ok"] is False
    assert key_body["interrupted"] == "user-input"
    assert key_body["keys_sent_before_interrupt"] == 1
    assert _rows(srv)[-1]["keys_sent"] == 1
    assert _rows(srv)[-1]["interrupted"] == "user-input"

    mon.seq = 0

    def fake_drag(frm, to, duration_ms=300, button="left", path=None, should_stop=None):
        assert should_stop is not None
        assert should_stop() is False
        mon.bump()
        assert should_stop() is True
        return {"steps_sent": 0, "total_steps": 4, "interrupted": True}

    monkeypatch.setattr(input_mod, "drag", fake_drag)
    drag_body = _body(srv.call_tool("drag", {"from": [10, 10], "to": [100, 100],
                                             "duration_ms": 50, "settle_ms": 0}))
    assert drag_body["ok"] is False
    assert drag_body["interrupted"] == "user-input"
    assert drag_body["steps_sent_before_interrupt"] == 0
    row = _rows(srv)[-1]
    assert row["action"] == "drag" and row["steps_sent"] == 0
    assert row["interrupted"] == "user-input"
    assert srv.budget.used == 2
    srv.call_tool("stop", {})


def test_input_level_type_unicode_press_and_drag_interruption(monkeypatch):
    sent = []
    monkeypatch.setattr(input_mod, "_send", lambda *events: sent.append(events))
    monkeypatch.setattr(input_mod.time, "sleep", lambda _s: None)

    checks = {"n": 0}

    def stop_third():
        checks["n"] += 1
        return checks["n"] >= 3

    result = input_mod.type_unicode("a" * 100, should_stop=stop_third)
    assert result == {"chars": 40, "interrupted": True}
    assert len(sent) == 40, "units after the interruption point are never sent"

    sent.clear()
    calls = {"n": 0}

    def stop_second():
        calls["n"] += 1
        return calls["n"] >= 2

    pressed = input_mod.press("ctrl+s", repeat=3, should_stop=stop_second)
    assert pressed == {"keys_sent": 1, "total": 3, "interrupted": True}
    assert len(sent) == 1

    sent.clear()
    steps = {"n": 0}

    def stop_after_first():
        steps["n"] += 1
        return steps["n"] >= 2

    dragged = input_mod.drag((0, 0), (40, 0), duration_ms=50, should_stop=stop_after_first)
    assert dragged == {"steps_sent": 1, "total_steps": 4, "interrupted": True}
    release_batch = sent[-1]
    assert release_batch[-1].type == input_mod.INPUT_MOUSE
    assert release_batch[-1].mi.dwFlags == input_mod.MOUSEEVENTF_LEFTUP, (
        "the mouse button must still be released after an interruption"
    )
    # The release happens where the drag stopped — never by dragging on to to_xy.
    first_step_move = sent[1][0]
    assert release_batch[0].mi.dx == first_step_move.mi.dx
    assert release_batch[0].mi.dy == first_step_move.mi.dy
    assert (release_batch[0].mi.dx, release_batch[0].mi.dy) != (
        input_mod._abs_move(40, 0).mi.dx, input_mod._abs_move(40, 0).mi.dy
    )

    # normal completion still releases at to_xy (the final step's position)
    sent.clear()
    normal = input_mod.drag((0, 0), (40, 0), duration_ms=50)
    assert normal == {"steps_sent": 4, "total_steps": 4, "interrupted": False}
    normal_release = sent[-1]
    last_step = sent[-2][0]
    assert normal_release[0].mi.dx == last_step.mi.dx
    assert normal_release[0].mi.dy == last_step.mi.dy

    # WM_CHAR path stops before the first char when should_stop is already True
    immediate = input_mod.type_text_into(0, "hello", timeout_ms=50, should_stop=lambda: True)
    assert immediate["chars"] == 0 and immediate["interrupted"] is True


# =========================================================================
# Focus / cursor courtesy
# =========================================================================


def test_focus_restore_skipped_when_human_switched_away(tmp_path, monkeypatch):
    fg = {"hwnd": 111, "title": "User window", "process": "explorer.exe", "pid": 7}
    focused = []

    def fake_focus(hwnd):
        focused.append(int(hwnd))
        fg["hwnd"] = int(hwnd)
        return True

    srv = _make_server(tmp_path, monkeypatch, monitor=_FakeMonitor(armed=True, age_ms=1000))
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(fg))
    monkeypatch.setattr(input_mod, "focus_window", fake_focus)
    monkeypatch.setattr(
        input_mod, "find_windows",
        lambda pattern, limit=8: [{"hwnd": HWND, "title": "Target - Notepad",
                                   "process": "notepad.exe", "pid": 42, "rect": [0, 0, 800, 600]}],
    )
    srv.call_tool("start", {})

    # human switched to a third window during the action -> never pull them back
    def dispatch_switched(name, args):
        fg["hwnd"] = 999
        return {"content": [{"type": "text", "text": "{}"}], "isError": False}

    monkeypatch.setattr(srv, "_dispatch_tool", dispatch_switched)
    srv.call_tool("click", {"x": 5, "y": 5, "window": "Notepad"})
    assert focused == [HWND], "focus was not pulled back from the user's new window"

    # human switched back to the previous window themselves -> no extra focus call
    focused.clear()
    fg["hwnd"] = 111

    def dispatch_human_restored(name, args):
        fg["hwnd"] = 111
        return {"content": [{"type": "text", "text": "{}"}], "isError": False}

    monkeypatch.setattr(srv, "_dispatch_tool", dispatch_human_restored)
    srv.call_tool("click", {"x": 5, "y": 5, "window": "Notepad"})
    assert focused == [HWND]

    # normal case: focus stays on the target -> restore the previous window
    focused.clear()

    def dispatch_normal(name, args):
        return {"content": [{"type": "text", "text": "{}"}], "isError": False}

    monkeypatch.setattr(srv, "_dispatch_tool", dispatch_normal)
    srv.call_tool("click", {"x": 5, "y": 5, "window": "Notepad"})
    assert focused == [HWND, 111]
    srv.call_tool("stop", {})


def test_cursor_default_not_restored_and_opt_in_restores(tmp_path, monkeypatch):
    def cursor_server(env=None, before=(10, 20), after=(100, 100)):
        srv = _make_server(tmp_path, monkeypatch, monitor=_FakeMonitor(armed=True, age_ms=1000),
                           env=env)
        positions = iter([{"x": before[0], "y": before[1]}, {"x": after[0], "y": after[1]}])
        moves = []
        monkeypatch.setattr(input_mod, "cursor_pos", lambda: next(positions))
        monkeypatch.setattr(input_mod, "move_to", lambda x, y: moves.append((x, y)))
        srv.call_tool("start", {})
        return srv, moves

    srv, moves = cursor_server()
    body = _body(srv.call_tool("click", {"x": 100, "y": 100, "settle_ms": 0}))
    assert body["ok"] is True
    assert body["cursor_before"] == {"x": 10, "y": 20}
    assert body["cursor_after"] == {"x": 100, "y": 100}
    assert body["cursor_restored"] is False
    assert moves == [], "cursor is NOT snapped back by default"
    row = _rows(srv)[-1]
    assert row["cursor_restored"] is False and row["cursor_before"]["x"] == 10
    srv.call_tool("stop", {})

    # CU_RESTORE_CURSOR=1 + cursor untouched by the human -> restore
    srv2, moves2 = cursor_server(env={"CU_RESTORE_CURSOR": "1"})
    body2 = _body(srv2.call_tool("click", {"x": 100, "y": 100, "settle_ms": 0}))
    assert body2["cursor_restored"] is True
    assert moves2 == [(10, 20)]
    assert _rows(srv2)[-1]["cursor_restored"] is True
    srv2.call_tool("stop", {})

    # CU_RESTORE_CURSOR=1 but the human moved the cursor during the action -> no restore
    srv3, moves3 = cursor_server(env={"CU_RESTORE_CURSOR": "1"}, after=(777, 888))
    body3 = _body(srv3.call_tool("click", {"x": 100, "y": 100, "settle_ms": 0}))
    assert body3["cursor_restored"] is False
    assert moves3 == [], "a human-moved cursor wins over CU_RESTORE_CURSOR"
    srv3.call_tool("stop", {})

    # drag: restore is measured against the drag END point
    srv4, moves4 = cursor_server(env={"CU_RESTORE_CURSOR": "1"}, after=(300, 400))
    body4 = _body(srv4.call_tool("drag", {"from": [100, 100], "to": [300, 400],
                                          "duration_ms": 50, "settle_ms": 0}))
    assert body4["cursor_restored"] is True and moves4 == [(10, 20)]
    srv4.call_tool("stop", {})


# =========================================================================
# App allowlist / denylist
# =========================================================================


def test_app_allowlist_and_denylist_refuse_sensitive_target(tmp_path, monkeypatch):
    srv = _make_server(
        tmp_path, monkeypatch, monitor=_FakeMonitor(armed=True, age_ms=1000),
        env={"CU_APP_ALLOWLIST": "notepad.exe"},
    )
    srv.call_tool("start", {})
    clicks = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    monkeypatch.setattr(
        input_mod, "window_at_skip_own",
        lambda x, y, own=None: {"hwnd": 333, "title": "Other", "process": "other.exe",
                                "pid": 7, "rect": [0, 0, 800, 600]},
    )
    refused = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert refused["ok"] is False and refused["refused"] == "sensitive-target"
    assert refused["detail"]["reason"] == "app-not-allowed"
    assert refused["detail"]["process"] == "other.exe"
    assert refused["detail"]["policy"] == "allowlist"
    assert "app-not-allowed" in refused["hint"]
    assert srv.budget.used == 0 and clicks == []
    assert _rows(srv)[-1]["refused"] == "sensitive-target"

    # allowlisted process -> allowed
    monkeypatch.setattr(input_mod, "window_at_skip_own", lambda x, y, own=None: dict(WIN))
    ok = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert ok["ok"] is True and clicks

    # UIA target process is gated too (before any UIA work, zero budget)
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="ok")
    monkeypatch.setattr(
        input_mod, "describe_window",
        lambda hwnd: dict(WIN, hwnd=int(hwnd), process="other.exe"),
    )
    uia_refused = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert uia_refused["ok"] is False and uia_refused["refused"] == "sensitive-target"
    assert uia_refused["detail"]["reason"] == "app-not-allowed"
    assert srv.budget.used == 1  # unchanged by the refusal
    srv.call_tool("stop", {})

    # denylist: foreground notepad process is refused for type_text
    monkeypatch.setattr(
        input_mod, "describe_window", lambda hwnd: dict(WIN, hwnd=int(hwnd))
    )
    srv2 = _make_server(
        tmp_path, monkeypatch, monitor=_FakeMonitor(armed=True, age_ms=1000),
        env={"CU_APP_DENYLIST": "notepad.exe"},
    )
    srv2.call_tool("start", {})
    typed = []
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 1},
    )
    denied = _body(srv2.call_tool("type_text", {"text": "x", "expect_title": "Target"}))
    assert denied["ok"] is False and denied["refused"] == "sensitive-target"
    assert denied["detail"]["reason"] == "app-not-allowed"
    assert denied["detail"]["policy"] == "denylist"
    assert typed == [] and srv2.budget.used == 0
    srv2.call_tool("stop", {})

    # allowlist fails closed when the target process cannot be resolved
    srv_unknown = _make_server(
        tmp_path, monkeypatch, monitor=_FakeMonitor(armed=True, age_ms=1000),
        env={"CU_APP_ALLOWLIST": "notepad.exe"},
    )
    srv_unknown.call_tool("start", {})
    monkeypatch.setattr(input_mod, "window_at_skip_own", lambda x, y, own=None: None)
    monkeypatch.setattr(input_mod, "foreground_window", lambda: None)
    unknown = _body(srv_unknown.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert unknown["refused"] == "sensitive-target"
    assert unknown["detail"]["reason"] == "app-not-allowed"
    assert unknown["detail"]["process"] == "unknown"
    assert unknown["detail"]["policy"] == "allowlist"
    assert srv_unknown.budget.used == 0
    srv_unknown.call_tool("stop", {})
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WIN))
    monkeypatch.setattr(input_mod, "window_at_skip_own", lambda x, y, own=None: dict(WIN))

    # empty lists (default) never block
    srv3 = _make_server(tmp_path, monkeypatch, monitor=_FakeMonitor(armed=True, age_ms=1000))
    srv3.call_tool("start", {})
    monkeypatch.setattr(
        input_mod, "window_at_skip_own",
        lambda x, y, own=None: {"hwnd": 333, "title": "Other", "process": "other.exe",
                                "pid": 7, "rect": [0, 0, 800, 600]},
    )
    allowed = _body(srv3.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert allowed["ok"] is True
    srv3.call_tool("stop", {})


# =========================================================================
# P1.5 fix pack: app-policy window target, pre-focus yield, hardening
# =========================================================================


def test_app_policy_type_text_window_target_cannot_bypass_lists(tmp_path, monkeypatch):
    cmd_win = {"hwnd": 444, "title": "cmd - Command Prompt", "process": "cmd.exe",
               "pid": 9, "rect": [0, 0, 500, 400]}
    other_win = {"hwnd": 555, "title": "Other", "process": "other.exe",
                 "pid": 8, "rect": [0, 0, 500, 400]}

    def resolver_for(target_win):
        def find(pattern, limit=8):
            if str(pattern).casefold() in str(target_win["title"]).casefold():
                return [dict(target_win)]
            return [dict(WIN)]
        return find

    # denylist: foreground notepad, window: resolves to cmd.exe -> refused
    srv = _make_server(tmp_path, monkeypatch, monitor=_FakeMonitor(armed=True, age_ms=1000),
                       env={"CU_APP_DENYLIST": "cmd.exe"})
    srv.call_tool("start", {})
    focused, typed = [], []
    monkeypatch.setattr(input_mod, "focus_window",
                        lambda hwnd: focused.append(int(hwnd)) or True)
    monkeypatch.setattr(input_mod, "type_text_focused",
                        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 1})
    monkeypatch.setattr(input_mod, "find_windows", resolver_for(cmd_win))
    denied = _body(srv.call_tool("type_text", {
        "text": "whoami", "window": "cmd", "expect_title": "cmd"}))
    assert denied["ok"] is False and denied["refused"] == "sensitive-target"
    assert denied["detail"]["reason"] == "app-not-allowed"
    assert denied["detail"]["process"] == "cmd.exe"
    assert denied["detail"]["policy"] == "denylist"
    assert focused == [] and typed == [] and srv.budget.used == 0
    srv.call_tool("stop", {})

    # allowlist: foreground notepad allowed, window: resolves to other.exe -> refused
    srv2 = _make_server(tmp_path, monkeypatch, monitor=_FakeMonitor(armed=True, age_ms=1000),
                        env={"CU_APP_ALLOWLIST": "notepad.exe"})
    srv2.call_tool("start", {})
    monkeypatch.setattr(input_mod, "find_windows", resolver_for(other_win))
    denied2 = _body(srv2.call_tool("type_text", {
        "text": "x", "window": "Other", "expect_title": "Other"}))
    assert denied2["refused"] == "sensitive-target"
    assert denied2["detail"]["reason"] == "app-not-allowed"
    assert denied2["detail"]["process"] == "other.exe"
    assert denied2["detail"]["policy"] == "allowlist"
    assert srv2.budget.used == 0
    srv2.call_tool("stop", {})

    # window: resolves to an allowlisted app -> allowed and typed
    srv3 = _make_server(tmp_path, monkeypatch, monitor=_FakeMonitor(armed=True, age_ms=1000),
                        env={"CU_APP_ALLOWLIST": "notepad.exe"})
    srv3.call_tool("start", {})
    typed.clear()
    monkeypatch.setattr(input_mod, "type_text_focused",
                        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 2})
    monkeypatch.setattr(input_mod, "find_windows", resolver_for(WIN))
    ok = _body(srv3.call_tool("type_text", {
        "text": "hi", "window": "Notepad", "expect_title": "Target"}))
    assert ok["ok"] is True and len(typed) == 1
    srv3.call_tool("stop", {})


def test_window_action_yield_gate_runs_before_focus(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=0, buttons=0)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_YIELD_MAX_WAIT_MS": "20"})
    srv.call_tool("start", {})
    focused, typed = [], []
    monkeypatch.setattr(input_mod, "focus_window",
                        lambda hwnd: focused.append(int(hwnd)) or True)
    monkeypatch.setattr(input_mod, "type_text_focused",
                        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 2})
    body = _body(srv.call_tool("type_text", {
        "text": "hi", "window": "Notepad", "expect_title": "Target"}))
    assert body["ok"] is False and body["refused"] == "user-input-busy"
    assert focused == [], "target must not be focused while the human is typing"
    assert typed == [] and srv.budget.used == 0
    assert _rows(srv)[-1]["refused"] == "user-input-busy"
    body2 = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "window": "Notepad", "settle_ms": 0}))
    assert body2["refused"] == "user-input-busy"
    assert focused == [] and srv.budget.used == 0
    srv.call_tool("stop", {})


def test_ensure_runtime_monitor_start_guard_and_disabled_skip(tmp_path, monkeypatch):
    monkeypatch.setattr(
        cu_server.dpi, "ensure_dpi_aware",
        lambda: {"dpi_aware": True, "method": "test", "error": None},
    )
    mon = _FakeMonitor(armed=True)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_HUMAN_YIELD": "0"})
    srv._runtime_ready = False
    srv._monitor_attempted = False
    monkeypatch.setattr(srv.panic, "start", lambda: {"armed": True, "error": None})
    srv._ensure_runtime()
    assert srv._runtime_ready is True
    assert mon.started == 0, "CU_HUMAN_YIELD=0 must not install system hooks"
    assert srv._monitor_attempted is False
    block = srv._human_yield_block()
    assert block["enabled"] is False
    assert block["armed"] is False and block["hook_armed"] is False

    class _RaisingMonitor:
        def start(self, wait_s=2.0):
            raise RuntimeError("hook exploded")

        def snapshot(self):
            return {"armed": False, "hook_armed": False, "error": "hook exploded",
                    "last_physical_input_age_ms": None, "physical_buttons_down": 0,
                    "last_event_seq": 0}

        def stop(self, timeout_s=2.0):
            return None

    guard_dir = tmp_path / "guard"
    guard_dir.mkdir()
    srv2 = _make_server(guard_dir, monkeypatch, monitor=_RaisingMonitor())
    srv2._runtime_ready = False
    srv2._monitor_attempted = False
    monkeypatch.setattr(srv2.panic, "start", lambda: {"armed": True, "error": None})
    srv2._ensure_runtime()  # must not raise out of runtime init
    assert srv2._runtime_ready is True
    assert srv2._monitor_attempted is True
    assert srv2._human_yield_warnings() == [cu_server.HUMAN_YIELD_HOOK_WARNING]

    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()
    mon_ok = _FakeMonitor(armed=True)
    srv3 = _make_server(ok_dir, monkeypatch, monitor=mon_ok)
    srv3._runtime_ready = False
    srv3._monitor_attempted = False
    monkeypatch.setattr(srv3.panic, "start", lambda: {"armed": True, "error": None})
    srv3._ensure_runtime()
    assert mon_ok.started == 1
    assert srv3._monitor_attempted is True
    assert srv3._human_yield_warnings() == []


def test_human_yield_warning_requires_attempted_monitor(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=False, age_ms=1000)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon)
    srv._monitor_attempted = False
    start = _body(srv.call_tool("start", {}))
    assert not any(
        "human-yield hook unavailable" in w for w in (start.get("warnings") or [])
    )
    assert srv._human_yield_warnings() == []
    srv._monitor_attempted = True
    assert srv._human_yield_warnings() == [cu_server.HUMAN_YIELD_HOOK_WARNING]
    status = _body(srv.call_tool("control_status", {}))["human_yield"]
    assert status["armed"] is False and status["hook_armed"] is False
    srv.call_tool("stop", {})


def test_app_policy_gate_runs_after_session_gates(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch, monitor=_FakeMonitor(armed=True, age_ms=1000),
                       env={"CU_APP_DENYLIST": "notepad.exe"})
    srv.call_tool("start", {})
    click_args = {"x": 5, "y": 6, "settle_ms": 0}

    srv.session.session_mode = "human-handoff"
    handoff = _body(srv.call_tool("click", dict(click_args)))
    assert handoff["refused"] == "user-took-control"
    assert handoff.get("session", {}).get("handoff") is True
    srv.session.session_mode = "running"

    srv.session.role = "observer"
    observer = _body(srv.call_tool("click", dict(click_args)))
    assert observer["refused"] == "controller-busy"
    srv.session.role = "controller"

    srv.panic.state = "user"
    panic = _body(srv.call_tool("click", dict(click_args)))
    assert panic["refused"] == "user-took-control"
    srv.panic.state = "ai"

    dry = _body(srv.call_tool("click", dict(click_args, dry_run=True)))
    assert dry["dry_run"] is True and "refused" not in dry
    assert srv.budget.used == 0

    blocked = _body(srv.call_tool("click", dict(click_args)))
    assert blocked["refused"] == "sensitive-target"
    assert blocked["detail"]["reason"] == "app-not-allowed"
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_start_tool_resets_physical_buttons(tmp_path, monkeypatch):
    mon = _FakeMonitor(armed=True, age_ms=1000, buttons=2)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon)
    body = _body(srv.call_tool("start", {}))
    assert body["session_seq"] >= 1
    assert mon.reset_calls == 1 and mon.buttons == 0
    mon.buttons = 1
    srv.call_tool("start", {})
    assert mon.reset_calls == 2 and mon.buttons == 0
    srv.call_tool("stop", {})


def test_monitor_stop_reposts_wm_quit_without_raising(monkeypatch):
    posts = []

    class _U32:
        @staticmethod
        def PostThreadMessageW(tid, msg, wp, lp):
            posts.append((int(tid), int(msg), int(wp), int(lp)))
            return 1

    monkeypatch.setattr(native_input, "_win_libs", lambda: (_U32(), object()))
    mon = native_input.PhysicalInputMonitor()
    mon._thread_id = 4321
    mon.stop(timeout_s=0.0)
    assert posts and posts[0] == (4321, native_input.WM_QUIT, 0, 0)
    snap = mon.snapshot()
    assert snap["armed"] is False and snap["hook_armed"] is False
