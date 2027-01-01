"""P0.5 virtual desktop workspace: pure logic, fake driver, gates, start/stop.

Nothing here switches the developer's real virtual desktop: every driver is a
fake (`FakeDesktopDriver`), the COM path is only touched through the pure
build/whitelist helpers, and the server tests run with an injected workspace.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid

import pytest
from PIL import Image

from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse import session as session_mod
from computeruse import workspace as workspace_mod
from computeruse.capture import Frame
from computeruse.server import TOOL_SPECS, ComputerUseServer, validate
from computeruse.workspace import (
    VirtualDesktopWorkspace,
    WorkspaceError,
    WorkspaceSwitchFailed,
    WorkspaceUnavailable,
    WorkspaceUnverified,
)

USER = "user-desk"
AGENT = "agent-desk"


class FakeDesktopDriver:
    """An in-memory two-desktop world: no COM, no hotkeys, no real desktop."""

    method = "hotkey"

    def __init__(self, current=USER):
        self.current = current
        self.hotkeys: list[str] = []
        self.new_count = 0
        self.moved: list[tuple[int, str]] = []
        self.reads = 0
        self.fail_new = False
        self.sequence: list | None = None

    def current_desktop_id(self):
        self.reads += 1
        if self.sequence is not None:
            if self.sequence:
                return self.sequence.pop(0)
            return self.current
        return self.current

    def new_desktop(self):
        if self.fail_new:
            raise RuntimeError("new desktop hotkey blocked")
        self.hotkeys.append("win+ctrl+d")
        self.new_count += 1
        self.current = AGENT if self.new_count == 1 else f"agent-{self.new_count}"

    def switch_right(self):
        self.hotkeys.append("win+ctrl+right")
        self.current = USER if self.current == AGENT else AGENT

    def move_window_to_desktop(self, hwnd, desktop_id):
        self.moved.append((int(hwnd), desktop_id))


class StuckDriver(FakeDesktopDriver):
    """Win+Ctrl+Right does nothing: the target desktop is never reached."""

    def switch_right(self):
        self.hotkeys.append("win+ctrl+right")
        self.current = "other-desk"


class CountingDriver(FakeDesktopDriver):
    """Every read returns a new id: two consecutive reads never agree."""

    def current_desktop_id(self):
        self.reads += 1
        return f"d{self.reads}"


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def make_workspace(driver, *, allow_move=False, idle_s=0.0, clock=None):
    if clock is None:
        return VirtualDesktopWorkspace(
            driver=driver, allow_move=allow_move, idle_s=idle_s, sleep=lambda _s: None
        )
    return VirtualDesktopWorkspace(
        driver=driver, allow_move=allow_move, idle_s=idle_s,
        sleep=clock.sleep, clock=clock.now,
    )


class FakeFilter:
    def __init__(self, fail_start=False):
        self.active = False
        self.start_calls = 0
        self.hide_calls = 0
        self.fail_start = fail_start

    def start_session_filter(self):
        self.start_calls += 1
        if self.fail_start:
            return {"ok": False, "enabled": False, "error": "backend refused"}
        self.active = True
        return {
            "ok": True, "enabled": True, "backend": "fake", "capture_mode": "affinity",
            "style": "aurora-tint", "affinity": "excluded",
        }

    def hide_session_filter(self):
        self.hide_calls += 1
        self.active = False
        return {"ok": True, "hidden": True}

    def status(self):
        return {
            "enabled": self.active, "backend": "fake", "capture_mode": "affinity",
            "style": "aurora-tint", "affinity": "excluded",
        }


@pytest.fixture
def isolated_lease(monkeypatch):
    name = f"Local\\computeruse-test-{os.getpid()}-{uuid.uuid4().hex}"
    monkeypatch.setattr(session_mod, "controller_mutex_name", lambda sid=None: name)
    return name


def make_server(
    tmp_path, monkeypatch, *, budget=0, env=None, driver=None, filter_backend=None,
    workspace=None,
):
    if env:
        for key, value in env.items():
            monkeypatch.setenv(key, value)
    if workspace is None:
        if driver is None:
            driver = FakeDesktopDriver()
        # Policy (CU_WORKSPACE_* env) is read here, AFTER the env is applied.
        workspace = VirtualDesktopWorkspace(driver=driver, sleep=lambda _s: None)
    srv = ComputerUseServer(
        budget=budget,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
        log=lambda _m: None,
        indicator=None,
        filter_backend=filter_backend,
        workspace=workspace,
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
    monkeypatch.setattr(
        input_mod, "foreground_window",
        lambda: {"hwnd": 222, "title": "Target - Notepad", "process": "notepad.exe",
                 "pid": 42, "rect": [10, 20, 410, 320]},
    )
    image = Image.new("RGB", (2, 2), (50, 50, 50))
    frame = Frame(raw=bytes((30, 30, 30, 255)), width=1, height=1, left=0, top=0, sha1="sha")
    srv._shot = lambda region=None, display=None: (frame, image.copy(), True, None)
    return srv


def body_of(result):
    return json.loads(result["content"][0]["text"])


def install_input_sentinels(monkeypatch):
    calls = []

    def recorder(name):
        return lambda *a, **k: calls.append((name, a, k))

    monkeypatch.setattr(input_mod, "click", recorder("click"))
    monkeypatch.setattr(input_mod, "press", recorder("press"))
    monkeypatch.setattr(input_mod, "scroll", recorder("scroll"))
    monkeypatch.setattr(input_mod, "drag", recorder("drag"))
    monkeypatch.setattr(input_mod, "move_to", recorder("move"))
    monkeypatch.setattr(input_mod, "type_text_focused", recorder("type_text"))
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: calls.append(("focus", hwnd)) or True)
    return calls


# =========================================================================
# Tool schema + contract placement
# =========================================================================

def test_workspace_tool_schema_is_closed_and_has_no_window_or_dry_run():
    spec = next(t for t in TOOL_SPECS if t["name"] == "workspace")
    schema = spec["inputSchema"]
    props = schema["properties"]
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["action"]
    assert props["action"]["enum"] == ["enter", "leave", "status"]
    assert "name" in props
    assert "window" not in props
    assert "dry_run" not in props
    assert validate(schema, {"action": "status"}) == []
    assert validate(schema, {"action": "enter", "name": "task"}) == []
    assert validate(schema, {"action": "nope"})
    assert validate(schema, {"action": "status", "bogus": 1})


def test_workspace_description_names_the_virtual_desktop_requirement():
    spec = next(t for t in TOOL_SPECS if t["name"] == "workspace")
    description = spec["description"]
    assert "virtual-desktop" in description
    assert "coexist" in description
    assert "workspace-unavailable" in description
    assert "leave" in description and "status" in description


# =========================================================================
# VirtualDesktopWorkspace pure logic (fake driver)
# =========================================================================

def test_enter_creates_a_new_desktop_with_win_ctrl_d():
    driver = FakeDesktopDriver()
    ws = make_workspace(driver)
    result = ws.enter("task")
    assert driver.hotkeys == ["win+ctrl+d"]
    assert result["reused"] is False
    assert result["desktop_id"] == AGENT
    assert result["user_desktop_id"] == USER
    assert result["method"] == "hotkey"
    assert ws.entered is True
    assert ws.name == "task"
    assert ws.bound_desktop_id == AGENT
    assert ws.user_desktop_id == USER


def test_enter_reuses_the_bound_desktop_without_a_new_hotkey():
    driver = FakeDesktopDriver()
    ws = make_workspace(driver)
    ws.enter("task")
    again = ws.enter("task")
    assert again["reused"] is True
    assert again["steps"] == 0
    assert driver.hotkeys == ["win+ctrl+d"]
    assert again["desktop_id"] == AGENT


def test_enter_returns_to_the_bound_desktop_from_another_desktop():
    driver = FakeDesktopDriver()
    ws = make_workspace(driver)
    ws.enter("task")
    driver.current = USER  # the human switched away
    back = ws.enter("task")
    assert back["reused"] is True
    assert back["steps"] == 1
    assert driver.hotkeys == ["win+ctrl+d", "win+ctrl+right"]
    assert driver.current == AGENT
    assert ws.bound_desktop_id == AGENT


def test_enter_with_a_different_name_creates_another_desktop():
    driver = FakeDesktopDriver()
    ws = make_workspace(driver)
    ws.enter("one")
    second = ws.enter("two")
    assert second["reused"] is False
    assert driver.new_count == 2
    assert ws.bound_desktop_id == "agent-2"
    assert ws.name == "two"
    assert ws.user_desktop_id == USER, "the original user desktop stays the leave target"


def test_leave_switches_back_to_the_user_desktop():
    driver = FakeDesktopDriver()
    ws = make_workspace(driver)
    ws.enter("task")
    result = ws.leave()
    assert result["left"] is True and result["noop"] is False
    assert result["steps"] == 1
    assert driver.current == USER
    assert driver.hotkeys == ["win+ctrl+d", "win+ctrl+right"]
    assert ws.entered is False and ws.bound_desktop_id is None
    # Idempotent second leave: no extra hotkey.
    again = ws.leave()
    assert again["left"] is False and again["noop"] is True
    assert driver.hotkeys == ["win+ctrl+d", "win+ctrl+right"]


def test_leave_is_idempotent_when_no_workspace_was_entered():
    driver = FakeDesktopDriver()
    ws = make_workspace(driver)
    result = ws.leave()
    assert result["left"] is False and result["noop"] is True
    assert driver.hotkeys == []


def test_leave_without_a_recorded_user_desktop_is_unverified():
    driver = FakeDesktopDriver()
    ws = make_workspace(driver)
    ws.entered = True
    ws.bound_desktop_id = AGENT
    ws.user_desktop_id = None
    with pytest.raises(WorkspaceUnverified) as exc:
        ws.leave()
    assert exc.value.code == "workspace-unverified"


def test_switch_fails_after_twelve_hotkey_steps():
    driver = StuckDriver(current="other-desk")
    ws = make_workspace(driver)
    ws.entered = True
    ws.bound_desktop_id = AGENT
    ws.user_desktop_id = USER
    with pytest.raises(WorkspaceSwitchFailed) as exc:
        ws.leave()
    assert exc.value.code == "workspace-switch-failed"
    assert len(driver.hotkeys) == 12
    assert ws.entered is True, "a failed leave must not claim the workspace was left"


def test_enter_fails_when_win_ctrl_d_does_not_create_a_desktop():
    class NoOpNewDriver(FakeDesktopDriver):
        def new_desktop(self):
            self.hotkeys.append("win+ctrl+d")  # hotkey swallowed by a conflict

    driver = NoOpNewDriver()
    ws = make_workspace(driver)
    with pytest.raises(WorkspaceSwitchFailed) as exc:
        ws.enter("task")
    assert exc.value.code == "workspace-switch-failed"
    assert ws.entered is False and ws.bound_desktop_id is None


def test_settle_needs_two_consecutive_equal_reads():
    driver = FakeDesktopDriver()
    driver.sequence = ["a", "b", "b"]
    clock = FakeClock()
    ws = make_workspace(driver, clock=clock)
    assert ws._settled_desktop_id(driver) == "b"
    assert driver.reads == 3
    assert clock.t == pytest.approx(0.1)


def test_unverified_when_current_desktop_cannot_be_read():
    driver = FakeDesktopDriver(current=None)
    ws = make_workspace(driver)
    with pytest.raises(WorkspaceUnverified) as exc:
        ws.status()
    assert exc.value.code == "workspace-unverified"


def test_unverified_when_the_switch_never_settles():
    driver = CountingDriver()
    clock = FakeClock()
    ws = make_workspace(driver, clock=clock)
    with pytest.raises(WorkspaceUnverified) as exc:
        ws._settled_desktop_id(driver)
    assert exc.value.code == "workspace-unverified"
    assert clock.t >= workspace_mod.SETTLE_TIMEOUT_S


def test_status_reports_active_and_bound_desktop_ids():
    driver = FakeDesktopDriver()
    ws = make_workspace(driver)
    ws.enter("task")
    status = ws.status()
    assert status["entered"] is True
    assert status["name"] == "task"
    assert status["active_desktop_id"] == AGENT
    assert status["bound_desktop_id"] == AGENT
    assert status["user_desktop_id"] == USER
    assert status["active_matches_bound"] is True
    assert status["method"] == "hotkey"
    assert status["allow_move"] is False
    assert status["idle_s"] == 0.0


def test_move_window_is_refused_unless_allow_move_is_set():
    driver = FakeDesktopDriver()
    ws = make_workspace(driver, allow_move=False)
    ws.enter("task")
    with pytest.raises(WorkspaceError):
        ws.move_window_to_desktop(1234)
    assert driver.moved == []

    driver2 = FakeDesktopDriver()
    ws2 = make_workspace(driver2, allow_move=True)
    ws2.enter("task")
    moved = ws2.move_window_to_desktop(1234)
    assert moved == {"hwnd": 1234, "desktop_id": AGENT}
    assert driver2.moved == [(1234, AGENT)]


def test_policy_defaults_and_env_parsing():
    assert workspace_mod.read_policy({}) == {"idle_s": 0.0, "allow_move": False}
    assert workspace_mod.read_policy({
        "CU_WORKSPACE_IDLE_S": "30", "CU_WORKSPACE_ALLOW_MOVE": "1",
    }) == {"idle_s": 30.0, "allow_move": True}
    assert workspace_mod.read_policy({
        "CU_WORKSPACE_IDLE_S": "-5", "CU_WORKSPACE_ALLOW_MOVE": "bogus",
    }) == {"idle_s": 0.0, "allow_move": False}
    assert workspace_mod.read_policy({"CU_WORKSPACE_IDLE_S": "abc"})["idle_s"] == 0.0


def test_internal_vtable_seam_is_whitelist_only_and_hotkey_by_default():
    assert set(workspace_mod.INTERNAL_WHITELIST_BUILDS) == {22631, 26100, 26200}
    for build in (22631, 26100, 26200, 26320, None):
        assert workspace_mod.internal_method_for_build(build) == "hotkey"
    info = workspace_mod.InternalSeam.info(26320)
    assert info["whitelisted"] is False
    assert info["calibrated"] is False
    assert info["method"] == "hotkey"
    info2 = workspace_mod.InternalSeam.info(26100)
    assert info2["whitelisted"] is True
    assert info2["calibrated"] is False
    assert info2["method"] == "hotkey"


@pytest.mark.skipif(not workspace_mod.IS_WINDOWS, reason="RtlGetVersion is Windows-only")
def test_read_windows_build_asks_rtlgetversion():
    build = workspace_mod.read_windows_build()
    assert isinstance(build, int) and build > 0
    assert workspace_mod.InternalSeam.info()["build"] == build


def test_unavailable_off_windows(monkeypatch):
    monkeypatch.setattr(workspace_mod, "IS_WINDOWS", False)
    with pytest.raises(WorkspaceUnavailable) as exc:
        workspace_mod.ComDesktopDriver()
    assert exc.value.code == "workspace-unavailable"
    ws = VirtualDesktopWorkspace()
    with pytest.raises(WorkspaceUnavailable):
        ws.status()


# =========================================================================
# Panic hotkey -> queued leave (never COM on the hotkey thread)
# =========================================================================

def test_panic_hotkey_queues_a_leave_request_and_never_touches_com():
    driver = FakeDesktopDriver()
    ws = make_workspace(driver)
    ws.enter("task")
    assert ws.take_leave_request() is False
    panic = safety_mod.PanicHotkey(on_user_takeover=ws.request_leave)
    panic.toggle()
    assert panic.state == "user"
    assert ws.take_leave_request() is True
    assert ws.entered is True, "the toggle only queues; no COM/hotkey switch on the hotkey thread"
    assert driver.hotkeys == ["win+ctrl+d"]
    panic.toggle()
    assert ws.take_leave_request() is False


def test_server_drains_a_queued_leave_request_on_the_next_call(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    ws = make_workspace(driver)
    srv = make_server(tmp_path, monkeypatch, workspace=ws)
    srv.call_tool("start", {})
    ws.enter("task")
    srv.session.workspace_entered_by_session = True
    assert driver.current == AGENT
    # Same workspace instance: the panic callback was wired at construction.
    srv.panic.toggle()
    assert srv.panic.state == "user"
    assert ws.entered is True, "queued only until the server thread drains it"
    status = body_of(srv.call_tool("control_status", {}))
    assert status["ok"] is True
    assert ws.entered is False
    assert driver.current == USER
    assert srv.session.workspace_entered_by_session is False
    srv.panic.toggle()
    srv.call_tool("stop", {})


# =========================================================================
# Server: workspace tool semantics, budget, gates
# =========================================================================

def test_workspace_tool_enter_charges_budget_and_leave_status_do_not(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch, budget=5,
        env={"CU_EXECUTION_MODE": "virtual-desktop"}, driver=driver,
    )
    srv.call_tool("start", {})  # vd start auto-enters (no model budget charge)
    assert driver.hotkeys == ["win+ctrl+d"]
    leave0 = body_of(srv.call_tool("workspace", {"action": "leave"}))
    assert leave0["ok"] is True and leave0["left"] is True
    assert driver.current == USER
    before = srv.budget.used
    status = body_of(srv.call_tool("workspace", {"action": "status"}))
    assert status["ok"] is True and status["workspace_action"] == "status"
    assert status["active_desktop_id"] == USER
    assert srv.budget.used == before
    enter = body_of(srv.call_tool("workspace", {"action": "enter", "name": "task"}))
    assert enter["ok"] is True and enter["workspace_action"] == "enter"
    assert enter["reused"] is False and enter["desktop_id"] != USER
    assert enter["workspace"]["entered"] is True
    assert enter["workspace"]["bound_desktop_id"] == enter["desktop_id"]
    assert srv.budget.used == before + 1
    assert srv.session.workspace_entered_by_session is True
    leave = body_of(srv.call_tool("workspace", {"action": "leave"}))
    assert leave["ok"] is True and leave["left"] is True
    assert srv.budget.used == before + 1
    assert srv.session.workspace_entered_by_session is False
    assert driver.current == USER
    srv.call_tool("stop", {})


def test_workspace_enter_is_refused_in_coexist_mode(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(tmp_path, monkeypatch, budget=5, driver=driver)
    start = body_of(srv.call_tool("start", {}))
    assert start["execution_mode"] == "coexist"
    used = srv.budget.used
    body = body_of(srv.call_tool("workspace", {"action": "enter", "name": "task"}))
    assert body["ok"] is False
    assert body["refused"] == "workspace-unavailable"
    assert "verdict" not in body
    assert "virtual-desktop" in body["detail"]
    assert srv.budget.used == used, "refused before any budget charge"
    assert driver.hotkeys == []
    assert srv.session.workspace_entered_by_session is False
    # status and leave stay available in coexist.
    status = body_of(srv.call_tool("workspace", {"action": "status"}))
    assert status["ok"] is True
    leave = body_of(srv.call_tool("workspace", {"action": "leave"}))
    assert leave["ok"] is True and leave["noop"] is True
    srv.call_tool("stop", {})


def test_leave_is_never_refused_by_the_budget_while_enter_is(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch, budget=1,
        env={"CU_EXECUTION_MODE": "virtual-desktop"}, driver=driver,
    )
    srv.call_tool("start", {})  # auto-entered, zero budget used
    assert srv.budget.used == 0
    enter = body_of(srv.call_tool("workspace", {"action": "enter"}))
    assert enter["ok"] is True and enter["reused"] is True
    assert srv.budget.used == 1
    refused = body_of(srv.call_tool("workspace", {"action": "enter"}))
    assert refused["ok"] is False
    assert refused["refused"] == "budget-exhausted"
    assert "verdict" not in refused
    assert srv.budget.used == 1
    assert driver.hotkeys == ["win+ctrl+d"], "a refused enter injects nothing"
    leave = body_of(srv.call_tool("workspace", {"action": "leave"}))
    assert leave["ok"] is True and leave["left"] is True
    assert driver.current == USER
    srv.call_tool("stop", {})


def test_enter_refused_by_budget_refunds_nothing_and_leaves_state_alone(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch, budget=1,
        env={"CU_EXECUTION_MODE": "virtual-desktop"}, driver=driver,
    )
    srv.call_tool("start", {})
    leave = body_of(srv.call_tool("workspace", {"action": "leave"}))
    assert leave["ok"] is True and leave["left"] is True
    assert srv.session.workspace_entered_by_session is False
    srv.budget.try_consume()  # exhaust the single action
    hotkeys_before = list(driver.hotkeys)
    refused = body_of(srv.call_tool("workspace", {"action": "enter"}))
    assert refused["refused"] == "budget-exhausted"
    assert srv.budget.used == 1
    assert srv.session.workspace_entered_by_session is False
    assert driver.hotkeys == hotkeys_before
    srv.call_tool("stop", {})


def test_workspace_gate_blocks_calls_when_the_agent_desktop_is_not_active(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch, env={"CU_EXECUTION_MODE": "virtual-desktop"}, driver=driver
    )
    start = body_of(srv.call_tool("start", {}))
    assert start["ok"] is True and start["execution_mode"] == "virtual-desktop"
    assert srv.session.workspace_entered_by_session is True
    assert start["workspace"]["bound_desktop_id"] == AGENT
    calls = install_input_sentinels(monkeypatch)
    used = srv.budget.used
    driver.current = USER  # the human pressed Win+Ctrl+Left
    for name, args in (
        ("click", {"x": 5, "y": 6}),
        ("control_status", {}),
        ("list_windows", {}),
    ):
        body = body_of(srv.call_tool(name, args))
        assert body["ok"] is False, (name, body)
        assert body["refused"] == "workspace-not-active", (name, body)
        assert "verdict" not in body
    assert calls == [], "a refused call never focuses or injects"
    assert srv.budget.used == used
    # workspace(status) is a pure read and is exempt from the gate.
    status = body_of(srv.call_tool("workspace", {"action": "status"}))
    assert status["ok"] is True
    assert status["active_desktop_id"] == USER
    assert status["bound_desktop_id"] == AGENT
    assert status["active_matches_bound"] is False
    assert srv.budget.used == used
    # workspace(enter) with a bound desktop switches back to it (the way back).
    back = body_of(srv.call_tool("workspace", {"action": "enter"}))
    assert back["ok"] is True and back["reused"] is True
    assert back["steps"] >= 1
    assert driver.current == AGENT
    assert srv.budget.used == used + 1
    # workspace(leave) is exempt from the gate too.
    driver.current = USER
    leave = body_of(srv.call_tool("workspace", {"action": "leave"}))
    assert leave["ok"] is True and leave["left"] is True
    assert srv.session.workspace_entered_by_session is False
    # stop is never blocked by the gate.
    stopped = body_of(srv.call_tool("stop", {}))
    assert stopped["ok"] is True and stopped["was_active"] is True
    assert srv.session.state == "IDLE"


def test_workspace_gate_allows_calls_on_the_bound_desktop(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch, env={"CU_EXECUTION_MODE": "virtual-desktop"}, driver=driver
    )
    srv.call_tool("start", {})
    calls = install_input_sentinels(monkeypatch)
    body = body_of(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is True
    assert [entry[0] for entry in calls if entry[0] == "click"] == ["click"]
    srv.call_tool("stop", {})


def test_workspace_gate_does_not_run_in_coexist_mode(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(tmp_path, monkeypatch, driver=driver)
    start = body_of(srv.call_tool("start", {}))
    assert start["execution_mode"] == "coexist"
    # A stale bound id with a different active desktop must not gate coexist sessions.
    ws = srv.workspace
    ws.entered = True
    ws.bound_desktop_id = AGENT
    ws.user_desktop_id = USER
    driver.current = USER
    install_input_sentinels(monkeypatch)
    body = body_of(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is True
    srv.call_tool("stop", {})


def test_pre_inject_desktop_recheck_refuses_when_the_desktop_changed(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch, env={"CU_EXECUTION_MODE": "virtual-desktop"}, driver=driver
    )
    srv.call_tool("start", {})
    assert srv._pre_inject_refusal("click", {"x": 1, "y": 2}, None) is None
    driver.current = USER  # switched between the preflight gate and SendInput
    refusal = srv._pre_inject_refusal("click", {"x": 1, "y": 2}, None)
    assert refusal is not None and refusal["refused"] == "workspace-not-active"
    assert "verdict" not in refusal
    srv.call_tool("stop", {})


def test_observer_refuses_enter_and_leave_but_allows_status(
    tmp_path, monkeypatch, isolated_lease
):
    class BrokenLease:
        def __init__(self):
            self.shared = False
            self.owned = False
            self.error = "WaitForSingleObject returned 5 err=0"
            self.recovered_from_crash = False

        def acquire(self, shared=False):
            return self

        def release(self):
            return False

    monkeypatch.setattr(session_mod, "ControllerLease", lambda: BrokenLease())
    driver = FakeDesktopDriver()
    srv = make_server(tmp_path, monkeypatch, driver=driver)
    start = body_of(srv.call_tool("start", {}))
    assert start["role"] == "observer"
    used = srv.budget.used
    for action in ("enter", "leave"):
        body = body_of(srv.call_tool("workspace", {"action": action}))
        assert body["refused"] == "controller-busy", (action, body)
        assert "verdict" not in body
    assert driver.hotkeys == []
    assert srv.budget.used == used
    status = body_of(srv.call_tool("workspace", {"action": "status"}))
    assert status["ok"] is True and status["workspace_action"] == "status"
    srv.call_tool("stop", {})


def test_panic_state_refuses_enter_and_leave_but_allows_status(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(tmp_path, monkeypatch, driver=driver)
    srv.call_tool("start", {})
    srv.panic.state = "user"
    for action in ("enter", "leave"):
        body = body_of(srv.call_tool("workspace", {"action": action}))
        assert body["refused"] == "user-took-control", (action, body)
    assert driver.hotkeys == []
    status = body_of(srv.call_tool("workspace", {"action": "status"}))
    assert status["ok"] is True
    srv.panic.state = "ai"
    srv.call_tool("stop", {})


def test_handoff_mode_refuses_enter_and_leave_but_allows_status(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(tmp_path, monkeypatch, driver=driver)
    srv.call_tool("start", {})
    srv.session.session_mode = "human-handoff"
    for action in ("enter", "leave"):
        body = body_of(srv.call_tool("workspace", {"action": action}))
        assert body["refused"] == "user-took-control", (action, body)
        assert body["session"] == {"handoff": True}
    status = body_of(srv.call_tool("workspace", {"action": "status"}))
    assert status["ok"] is True
    srv.call_tool("stop", {})


# =========================================================================
# Server: refusal codes (unavailable / unverified / switch-failed / error)
# =========================================================================

def test_workspace_unavailable_off_windows_is_refused(
    tmp_path, monkeypatch, isolated_lease
):
    monkeypatch.setattr(workspace_mod, "IS_WINDOWS", False)
    srv = make_server(tmp_path, monkeypatch, workspace=VirtualDesktopWorkspace())
    srv.call_tool("start", {})
    for action in ("status", "enter"):
        body = body_of(srv.call_tool("workspace", {"action": action}))
        assert body["ok"] is False, (action, body)
        assert body["refused"] == "workspace-unavailable", (action, body)
        assert "verdict" not in body
    # leave with nothing entered early-returns (no driver creation).
    leave = body_of(srv.call_tool("workspace", {"action": "leave"}))
    assert leave["ok"] is True and leave["noop"] is True
    assert srv.budget.used == 0, "a refused enter is refunded (zero budget consumed)"
    assert srv.workspace._driver is None
    srv.call_tool("stop", {})


def test_start_virtual_desktop_off_windows_refuses_workspace_unavailable(
    tmp_path, monkeypatch, isolated_lease
):
    monkeypatch.setattr(workspace_mod, "IS_WINDOWS", False)
    srv = make_server(
        tmp_path, monkeypatch,
        env={"CU_EXECUTION_MODE": "virtual-desktop"},
        workspace=VirtualDesktopWorkspace(),
    )
    body = body_of(srv.call_tool("start", {}))
    assert body["ok"] is False
    assert body["refused"] == "workspace-unavailable"
    assert srv.session.state == "IDLE"
    assert srv.session.role is None


def test_workspace_unverified_when_status_cannot_read_the_desktop(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver(current=None)
    srv = make_server(tmp_path, monkeypatch, driver=driver)
    srv.call_tool("start", {})
    body = body_of(srv.call_tool("workspace", {"action": "status"}))
    assert body["refused"] == "workspace-unverified"
    assert body["detail"].startswith("cannot read")
    srv.call_tool("stop", {})


def test_workspace_switch_failed_when_the_user_desktop_is_not_reached(
    tmp_path, monkeypatch, isolated_lease
):
    driver = StuckDriver(current="other-desk")
    ws = make_workspace(driver)
    srv = make_server(tmp_path, monkeypatch, workspace=ws)
    srv.call_tool("start", {})
    ws.entered = True
    ws.bound_desktop_id = AGENT
    ws.user_desktop_id = USER
    srv.session.workspace_entered_by_session = True
    body = body_of(srv.call_tool("workspace", {"action": "leave"}))
    assert body["refused"] == "workspace-switch-failed"
    assert "12" in body["hint"]
    assert len(driver.hotkeys) == 12
    assert srv.session.workspace_entered_by_session is True
    srv.call_tool("stop", {})


def test_workspace_error_when_the_driver_raises_and_enter_is_refunded(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch, budget=5,
        env={"CU_EXECUTION_MODE": "virtual-desktop"}, driver=driver,
    )
    srv.call_tool("start", {})
    leave = body_of(srv.call_tool("workspace", {"action": "leave"}))
    assert leave["ok"] is True and leave["left"] is True
    driver.fail_new = True
    body = body_of(srv.call_tool("workspace", {"action": "enter"}))
    assert body["ok"] is False
    assert body["refused"] == "workspace-error"
    assert "verdict" not in body
    assert srv.budget.used == 0, "a failed enter refunds its budget charge"
    assert srv.session.workspace_entered_by_session is False
    srv.call_tool("stop", {})


# =========================================================================
# Server: start/stop bracket in virtual-desktop mode + control_status
# =========================================================================

def test_start_virtual_desktop_enters_workspace_and_stop_leaves(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch, env={"CU_EXECUTION_MODE": "virtual-desktop"}, driver=driver
    )
    start = body_of(srv.call_tool("start", {}))
    assert start["ok"] is True
    assert start["execution_mode"] == "virtual-desktop"
    assert start["execution_mode_requested"] == "virtual-desktop"
    assert start["fallback_applied"] is None
    assert start["workspace"]["entered"] is True
    assert start["workspace"]["bound_desktop_id"] == AGENT
    assert start["workspace"]["active_desktop_id"] == AGENT
    assert start["workspace"]["method"] == "hotkey"
    assert srv.session.workspace_entered_by_session is True
    assert driver.hotkeys == ["win+ctrl+d"]

    status = body_of(srv.call_tool("control_status", {}))
    ws = status["workspace"]
    assert {
        "entered", "mode", "exec_mode", "name", "active_desktop_id",
        "bound_desktop_id", "user_desktop_id", "method", "allow_move",
        "idle_s", "idle_effective_s",
    } <= set(ws)
    assert ws["entered"] is True
    assert ws["mode"] == "virtual-desktop" and ws["exec_mode"] == "virtual-desktop"
    assert ws["bound_desktop_id"] == AGENT
    assert ws["active_desktop_id"] == AGENT
    assert ws["method"] == "hotkey"
    assert ws["allow_move"] is False
    assert ws["idle_s"] == 0.0

    stop = body_of(srv.call_tool("stop", {}))
    assert stop["ok"] is True and stop["was_active"] is True
    assert stop["result"]["workspace_left"] is True
    assert "win+ctrl+right" in driver.hotkeys
    assert driver.current == USER
    assert srv.session.workspace_entered_by_session is False
    assert srv.session.state == "IDLE"


def test_start_virtual_desktop_rolls_back_to_idle_when_enter_fails(
    tmp_path, monkeypatch, isolated_lease
):
    filter_backend = FakeFilter()
    driver = FakeDesktopDriver()
    driver.fail_new = True
    srv = make_server(
        tmp_path, monkeypatch, env={"CU_EXECUTION_MODE": "virtual-desktop"},
        driver=driver, filter_backend=filter_backend,
    )
    body = body_of(srv.call_tool("start", {}))
    assert body["ok"] is False
    assert body["refused"] == "workspace-error"
    assert "verdict" not in body
    assert srv.session.state == "IDLE"
    assert srv.session.role is None
    assert srv.session.workspace_entered_by_session is False
    assert filter_backend.start_calls == 0
    assert srv.budget.used == 0


def test_start_virtual_desktop_reports_workspace_unverified(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver(current=None)
    srv = make_server(
        tmp_path, monkeypatch, env={"CU_EXECUTION_MODE": "virtual-desktop"}, driver=driver
    )
    body = body_of(srv.call_tool("start", {}))
    assert body["ok"] is False
    assert body["refused"] == "workspace-unverified"
    assert srv.session.state == "IDLE"


def test_start_virtual_desktop_leaves_workspace_when_filter_fails(
    tmp_path, monkeypatch, isolated_lease
):
    filter_backend = FakeFilter(fail_start=True)
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch, env={"CU_EXECUTION_MODE": "virtual-desktop"},
        driver=driver, filter_backend=filter_backend,
    )
    body = body_of(srv.call_tool("start", {}))
    assert body["refused"] == "filter-unavailable"
    assert srv.session.state == "IDLE"
    assert srv.session.workspace_entered_by_session is False
    assert driver.current == USER, "rollback leaves the workspace the start entered"
    assert "win+ctrl+right" in driver.hotkeys
    assert srv.session.role is None


def test_start_virtual_desktop_observer_does_not_enter_workspace(
    tmp_path, monkeypatch, isolated_lease
):
    class BrokenLease:
        def __init__(self):
            self.shared = False
            self.owned = False
            self.error = "WaitForSingleObject returned 5 err=0"
            self.recovered_from_crash = False

        def acquire(self, shared=False):
            return self

        def release(self):
            return False

    monkeypatch.setattr(session_mod, "ControllerLease", lambda: BrokenLease())
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch, env={"CU_EXECUTION_MODE": "virtual-desktop"}, driver=driver
    )
    body = body_of(srv.call_tool("start", {}))
    assert body["role"] == "observer"
    assert body["execution_mode"] == "coexist"
    assert body["execution_mode_requested"] == "virtual-desktop"
    assert body["fallback_applied"] == "virtual-desktop->coexist"
    assert any("observer" in warning for warning in body["warnings"])
    assert driver.hotkeys == []
    assert srv.session.workspace_entered_by_session is False
    srv.call_tool("stop", {})


def test_control_status_workspace_block_reports_knobs(tmp_path, monkeypatch, isolated_lease):
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch,
        env={"CU_WORKSPACE_IDLE_S": "30", "CU_WORKSPACE_ALLOW_MOVE": "1"},
        driver=driver,
    )
    srv.call_tool("start", {})
    ws = body_of(srv.call_tool("control_status", {}))["workspace"]
    assert ws["idle_s"] == 30.0
    assert ws["idle_effective_s"] == 0.0, "ACTIVE session defers to CU_SESSION_IDLE_S"
    assert ws["allow_move"] is True
    assert ws["entered"] is False
    assert ws["method"] == "hotkey"
    srv.call_tool("stop", {})


# =========================================================================
# Fix pack: leave early-return, readback fallback, CU_WORKSPACE_IDLE_S
# =========================================================================

def test_leave_without_an_entered_workspace_does_not_create_a_driver(monkeypatch):
    created = []

    def boom(*a, **k):
        created.append(1)
        raise AssertionError("leave() must not initialise the driver")

    monkeypatch.setattr(workspace_mod, "ComDesktopDriver", boom)
    monkeypatch.setattr(workspace_mod, "IS_WINDOWS", True)
    ws = VirtualDesktopWorkspace()
    ws.request_leave()
    assert ws.take_leave_request() is True
    result = ws.leave()
    assert result["left"] is False and result["noop"] is True
    assert result["method"] == "hotkey"
    assert created == []
    assert ws._driver is None


def test_drain_skips_leave_when_no_workspace_was_entered(
    tmp_path, monkeypatch, isolated_lease
):
    ws = VirtualDesktopWorkspace()  # driver None: must stay uninitialised
    srv = make_server(tmp_path, monkeypatch, workspace=ws)
    srv.call_tool("start", {})
    srv.panic.toggle()  # queues request_leave
    status = body_of(srv.call_tool("control_status", {}))
    assert status["ok"] is True
    assert ws._driver is None, "nothing entered -> drain does not create a driver"
    srv.panic.toggle()
    srv.call_tool("stop", {})


class ReadbackFailsOnceDriver(FakeDesktopDriver):
    """The read-back right after Win+Ctrl+D fails, later reads recover."""

    def __init__(self, sequence):
        super().__init__()
        self.sequence = list(sequence)

    def current_desktop_id(self):
        if self.sequence:
            return self.sequence.pop(0)
        return self.current


class UnreadableAfterNewDriver(FakeDesktopDriver):
    def __init__(self):
        super().__init__()
        self.after_new = False

    def new_desktop(self):
        super().new_desktop()
        self.after_new = True

    def current_desktop_id(self):
        if self.after_new:
            return None
        return super().current_desktop_id()


def test_enter_readback_failure_switches_back_to_the_user_desktop():
    # initial settle USER/USER; post-new read None (unverified); fallback reads
    # AGENT/AGENT (settled) -> switch_right -> USER/USER (settled).
    driver = ReadbackFailsOnceDriver([USER, USER, None, AGENT, AGENT, USER, USER])
    ws = make_workspace(driver)
    with pytest.raises(WorkspaceUnverified) as exc:
        ws.enter("task")
    message = str(exc.value)
    assert "switched back to the user desktop" in message
    assert "win+ctrl+right" in driver.hotkeys
    assert ws.entered is False and ws.bound_desktop_id is None


def test_enter_readback_failure_notes_when_switch_back_also_fails():
    driver = UnreadableAfterNewDriver()
    ws = make_workspace(driver)
    with pytest.raises(WorkspaceUnverified) as exc:
        ws.enter("task")
    message = str(exc.value)
    assert "could not switch back to the user desktop" in message
    assert driver.hotkeys == ["win+ctrl+d"]
    assert ws.entered is False and ws.bound_desktop_id is None


def test_workspace_idle_tick_is_suspended_while_the_session_is_active(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    ws = make_workspace(driver, idle_s=30.0)
    srv = make_server(tmp_path, monkeypatch, workspace=ws)
    now = [100.0]
    srv.session.clock = lambda: now[0]
    srv.call_tool("start", {})
    ws.enter("task")
    srv.session.workspace_entered_by_session = True
    now[0] = 200.0
    assert srv._workspace_idle_tick() is False
    assert ws.entered is True
    assert driver.current == AGENT
    srv.call_tool("stop", {})


def test_workspace_idle_tick_is_suspended_in_starting_and_stopping(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    ws = make_workspace(driver, idle_s=30.0)
    srv = make_server(tmp_path, monkeypatch, workspace=ws)
    now = [100.0]
    srv.session.clock = lambda: now[0]
    srv.call_tool("start", {})
    ws.enter("task")
    srv.session.workspace_entered_by_session = True
    srv._workspace_activity_mono = 100.0
    now[0] = 500.0
    for state in ("STARTING", "STOPPING"):
        srv.session.state = state
        assert srv._workspace_idle_tick() is False, state
        assert ws.entered is True and driver.current == AGENT, state
        assert srv.session.workspace_entered_by_session is True, state
    # IDLE is the one state where the tick may act (mock clock, no thread started).
    srv.session.state = "IDLE"
    assert srv._workspace_idle_tick() is True
    assert ws.entered is False and driver.current == USER
    srv.call_tool("stop", {})


def test_workspace_idle_tick_is_off_when_idle_s_is_zero_or_not_entered(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    ws = make_workspace(driver, idle_s=0.0)
    srv = make_server(tmp_path, monkeypatch, workspace=ws)
    now = [100.0]
    srv.session.clock = lambda: now[0]
    srv.call_tool("start", {})
    srv.session.state = "IDLE"
    ws.enter("task")
    now[0] = 1000.0
    assert srv._workspace_idle_tick() is False
    assert ws.entered is True and driver.current == AGENT

    ws.idle_s = 30.0
    ws.entered = False
    assert srv._workspace_idle_tick() is False
    assert driver.current == AGENT
    srv.call_tool("stop", {})


def test_workspace_idle_tick_leaves_after_timeout_and_audits(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    ws = make_workspace(driver, idle_s=30.0)
    srv = make_server(tmp_path, monkeypatch, workspace=ws)
    now = [100.0]
    srv.session.clock = lambda: now[0]
    srv.call_tool("start", {})
    ws.enter("task")
    srv.session.workspace_entered_by_session = True
    srv._workspace_activity_mono = 100.0
    srv.session.state = "IDLE"
    now[0] = 120.0
    assert srv._workspace_idle_tick() is False, "before the idle timeout"
    assert ws.entered is True
    now[0] = 130.0
    assert srv._workspace_idle_tick() is True
    assert ws.entered is False
    assert driver.current == USER
    assert srv.session.workspace_entered_by_session is False
    rows = []
    for base, _dirs, files in os.walk(srv.audit.root):
        for name in files:
            if name == "actions.jsonl":
                with open(os.path.join(base, name), encoding="utf-8") as fh:
                    rows.extend(json.loads(line) for line in fh if line.strip())
    idle_rows = [
        row for row in rows
        if row.get("action") == "workspace"
        and row.get("workspace_action") == "leave"
        and row.get("trigger") == "idle"
    ]
    assert idle_rows, "the idle leave writes an audit row"
    assert idle_rows[-1]["action_id"] is None
    srv.call_tool("stop", {})


def test_workspace_idle_tick_swallows_leave_failures(
    tmp_path, monkeypatch, isolated_lease
):
    logs = []
    driver = StuckDriver(current="other-desk")
    ws = make_workspace(driver, idle_s=5.0)
    srv = make_server(tmp_path, monkeypatch, workspace=ws)
    srv._log = logs.append
    now = [100.0]
    srv.session.clock = lambda: now[0]
    srv.call_tool("start", {})
    ws.entered = True
    ws.bound_desktop_id = AGENT
    ws.user_desktop_id = USER
    srv.session.workspace_entered_by_session = True
    srv._workspace_activity_mono = 100.0
    srv.session.state = "IDLE"
    now[0] = 200.0
    assert srv._workspace_idle_tick() is False
    assert ws.entered is True
    assert srv.session.workspace_entered_by_session is True
    assert any("workspace idle leave failed" in line for line in logs)
    srv.call_tool("stop", {})


def test_workspace_idle_timer_thread_leaves_when_idle(tmp_path, monkeypatch, isolated_lease):
    driver = FakeDesktopDriver()
    ws = make_workspace(driver, idle_s=0.05)
    srv = make_server(tmp_path, monkeypatch, workspace=ws)
    srv.call_tool("start", {})
    ws.enter("task")
    srv.session.workspace_entered_by_session = True
    srv.session.state = "IDLE"
    # Pretend the agent desktop has been idle for longer than idle_s.
    srv._workspace_activity_mono = srv.session.clock() - 10.0
    srv._ensure_workspace_idle_timer()
    thread = srv._workspace_idle_thread
    assert thread is not None and thread.is_alive()
    thread.join(3.0)
    try:
        assert not thread.is_alive(), "the loop exits after a successful idle leave"
        assert ws.entered is False
        assert driver.current == USER
        assert srv.session.workspace_entered_by_session is False
    finally:
        srv._stop_workspace_idle_timer()
        srv.call_tool("stop", {})


def test_virtual_desktop_start_starts_the_idle_timer_and_shutdown_stops_it(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    srv = make_server(
        tmp_path, monkeypatch,
        env={"CU_EXECUTION_MODE": "virtual-desktop", "CU_WORKSPACE_IDLE_S": "30"},
        driver=driver,
    )
    assert srv._workspace_idle_thread is None, "lazy: no thread before the first enter"
    srv.call_tool("start", {})
    thread = srv._workspace_idle_thread
    stop_evt = srv._workspace_idle_stop
    assert thread is not None and thread.is_alive()
    close_seen = {}
    original_close = srv.workspace.close

    def spy_close():
        close_seen["stop_set"] = stop_evt.is_set()
        close_seen["thread_ref"] = srv._workspace_idle_thread
        close_seen["stop_ref"] = srv._workspace_idle_stop
        original_close()

    srv.workspace.close = spy_close
    srv.shutdown()
    thread.join(1.0)
    assert not thread.is_alive(), "shutdown() sets the idle timer stop event"
    assert srv._workspace_idle_stop is None
    assert close_seen == {"stop_set": True, "thread_ref": None, "stop_ref": None}, (
        "shutdown() stops the idle timer BEFORE closing the workspace driver"
    )


def test_stop_reports_workspace_left_false_when_leave_is_a_noop(
    tmp_path, monkeypatch, isolated_lease
):
    driver = FakeDesktopDriver()
    ws = make_workspace(driver)
    srv = make_server(tmp_path, monkeypatch, workspace=ws)
    srv.call_tool("start", {})
    # The session flag says entered, but the workspace object has nothing to
    # leave: leave() returns left:false and stop must NOT report workspace_left:true.
    srv.session.workspace_entered_by_session = True
    ws.entered = False
    stopped = body_of(srv.call_tool("stop", {}))
    assert stopped["ok"] is True and stopped["was_active"] is True
    assert stopped["result"]["workspace_left"] is False
    assert srv.session.workspace_entered_by_session is False
    assert srv.session.state == "IDLE"


def test_concurrent_leave_switches_the_desktop_only_once():
    entered = threading.Event()
    release = threading.Event()

    class BlockingDriver(FakeDesktopDriver):
        def __init__(self):
            super().__init__()
            self.switch_calls = 0

        def switch_right(self):
            self.switch_calls += 1
            entered.set()
            release.wait(2.0)
            super().switch_right()

    driver = BlockingDriver()
    ws = make_workspace(driver)
    ws.enter("task")
    results = []
    errors = []

    def run():
        try:
            results.append(ws.leave())
        except Exception as exc:
            errors.append(exc)

    first = threading.Thread(target=run)
    first.start()
    assert entered.wait(2.0), "the first leave is inside the switch"
    second = threading.Thread(target=run)
    second.start()
    time.sleep(0.05)
    assert results == [], "the second leave must wait on the switch lock"
    release.set()
    first.join(2.0)
    second.join(2.0)
    assert errors == []
    assert len(results) == 2
    assert sorted(bool(r.get("left")) for r in results) == [False, True]
    assert driver.switch_calls == 1
    assert driver.hotkeys.count("win+ctrl+right") == 1
    assert ws.entered is False and driver.current == USER
