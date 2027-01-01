"""P0 hard properties, re-checked from outside the implementation's own tests.

These are the independent spot-checks for the first P0 package:

* an unstarted session refuses `screenshot` / `click` as `session-not-started`
  and changes neither `budget.used` nor anything on the desktop;
* `start` -> `stop` holds a real cross-process controller lease (a unique mutex
  name per test so a real server process is never collided with) and releases
  it on stop, so the next `start` is a controller again;
* `control_status.budget` carries `unlimited`, and `verdict` follows the
  documented priority (panic > exhausted finite budget > ready);
* a finite `--budget 7` allows exactly seven mutating actions and refuses the
  eighth as `budget-exhausted` without charging it;
* `stop` still hides the session filter and leaves the virtual desktop
  workspace the session entered; a failed leave reports `workspace_left:false`
  with a warning while the filter is still taken down.
"""

from __future__ import annotations

import json
import os
import uuid

import pytest
from PIL import Image

from computeruse import cli as cli_mod
from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse import session as session_mod
from computeruse import workspace as workspace_mod
from computeruse.capture import Frame
from computeruse.server import ComputerUseServer

TITLE = "Target - Notepad"
WINDOW = {
    "hwnd": 222,
    "title": TITLE,
    "process": "notepad.exe",
    "pid": 42,
    "rect": [10, 20, 410, 320],
}


class FakeFilter:
    def __init__(self):
        self.active = False
        self.start_calls = 0
        self.hide_calls = 0

    def start_session_filter(self):
        self.start_calls += 1
        self.active = True
        return {
            "ok": True,
            "enabled": True,
            "backend": "fake",
            "capture_mode": "affinity",
            "style": "aurora-tint",
            "affinity": "excluded",
        }

    def hide_session_filter(self):
        self.hide_calls += 1
        self.active = False
        return {"ok": True, "hidden": True}

    def status(self):
        return {
            "enabled": self.active,
            "backend": "fake",
            "capture_mode": "affinity",
            "style": "aurora-tint",
            "affinity": "excluded",
        }


@pytest.fixture
def isolated_lease(monkeypatch):
    name = f"Local\\computeruse-test-{os.getpid()}-{uuid.uuid4().hex}"
    monkeypatch.setattr(session_mod, "controller_mutex_name", lambda sid=None: name)
    return name


def make_server(tmp_path, monkeypatch, *, budget=0, filter_backend=None, sub="audit"):
    srv = ComputerUseServer(
        budget=budget,
        ttl_days=1,
        audit_root=str(tmp_path / sub),
        log=lambda _m: None,
        indicator=None,
        filter_backend=filter_backend,
    )
    srv._runtime_ready = True
    monkeypatch.setattr(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None},
    )
    monkeypatch.setattr(
        safety_mod, "target_elevation",
        lambda x, y: {"verdict": "ok", "detail": None, "target": None},
    )
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WINDOW))
    image = Image.new("RGB", (2, 2), (50, 50, 50))
    frame = Frame(raw=bytes((30, 30, 30, 255)), width=1, height=1, left=0, top=0, sha1="sha")
    srv._shot = lambda region=None, display=None: (frame, image.copy(), True, None)
    return srv


def record_input(monkeypatch):
    calls = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: calls.append(("click", a, k)))
    monkeypatch.setattr(input_mod, "press", lambda *a, **k: calls.append(("press", a, k)))
    monkeypatch.setattr(input_mod, "move_to", lambda *a, **k: calls.append(("move", a, k)))
    monkeypatch.setattr(
        input_mod, "focus_window", lambda hwnd: calls.append(("focus", int(hwnd))) or True
    )
    return calls


def body_of(result):
    return json.loads(result["content"][0]["text"])


def rpc(srv, name, args, request_id=1):
    return srv.handle(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        }
    )


# =========================================================================

def test_unstarted_screenshot_and_click_are_refused_and_charge_nothing(
    tmp_path, monkeypatch, isolated_lease
):
    calls = record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    used_before = srv.budget.used
    for name, args in (("screenshot", {}), ("click", {"x": 5, "y": 6})):
        response = rpc(srv, name, args)
        assert "error" not in response
        assert response["result"]["isError"] is False
        body = body_of(response["result"])
        assert body["ok"] is False, body
        assert body["refused"] == "session-not-started"
        assert "verdict" not in body
        assert body["session"] == {"state": "IDLE", "active": False}
        assert "start()" in body["hint"] and "stop()" in body["hint"]
        assert srv.budget.used == used_before == 0
    assert calls == []
    assert srv.session.state == "IDLE"


def test_start_stop_round_trip_holds_and_releases_the_controller_lease(
    tmp_path, monkeypatch, isolated_lease
):
    record_input(monkeypatch)
    primary = make_server(tmp_path, monkeypatch, sub="primary")
    observer = make_server(tmp_path, monkeypatch, sub="observer")
    third = make_server(tmp_path, monkeypatch, sub="third")
    try:
        idle_stop = body_of(primary.call_tool("stop", {}))
        assert idle_stop["ok"] is True and idle_stop["was_active"] is False

        started = body_of(primary.call_tool("start", {}))
        assert started["ok"] is True and started["state"] == "ACTIVE"
        assert started["role"] == "controller"
        assert started["session_seq"] == 1
        assert primary.session.owns_controller_mutex is True
        assert primary.session.lease is not None

        second = body_of(observer.call_tool("start", {}))
        assert second["role"] == "observer"
        assert observer.session.owns_controller_mutex is False
        assert observer.session.lease is None

        stopped = body_of(primary.call_tool("stop", {}))
        assert stopped["ok"] is True and stopped["was_active"] is True
        assert stopped["result"]["lease_released"] is True
        assert primary.session.state == "IDLE"
        assert primary.session.owns_controller_mutex is False
        assert primary.session.lease is None
        assert primary.budget.used == 0

        after = body_of(third.call_tool("start", {}))
        assert after["role"] == "controller" and after["session_seq"] == 1
        third.call_tool("stop", {})

        refused = body_of(primary.call_tool("screenshot", {}))
        assert refused["refused"] == "session-not-started"
    finally:
        for srv in (primary, observer, third):
            try:
                srv.call_tool("stop", {})
            except Exception:
                pass


def test_observer_refusal_with_window_touches_no_focus_and_no_resolver(
    tmp_path, monkeypatch, isolated_lease
):
    record_input(monkeypatch)
    resolved = []
    focused = []
    monkeypatch.setattr(
        input_mod, "find_windows",
        lambda pattern, limit=8: resolved.append(pattern) or [dict(WINDOW)],
    )
    monkeypatch.setattr(
        input_mod, "focus_window", lambda hwnd: focused.append(int(hwnd)) or True
    )
    primary = make_server(tmp_path, monkeypatch, sub="primary")
    observer = make_server(tmp_path, monkeypatch, sub="observer")
    try:
        assert body_of(primary.call_tool("start", {}))["role"] == "controller"
        assert body_of(observer.call_tool("start", {}))["role"] == "observer"

        refused = body_of(
            observer.call_tool("click", {"x": 5, "y": 6, "window": TITLE})
        )
        assert refused["ok"] is False
        assert refused["refused"] == "controller-busy"
        assert "verdict" not in refused
        assert focused == [], "a controller-busy refusal must not have focused first"
        assert resolved == [], "a controller-busy refusal must not resolve the window"
        assert observer.budget.used == 0

        read = body_of(observer.call_tool("screenshot", {}))
        assert read["ok"] is True, "observer keeps the read-only surface"
    finally:
        for srv in (primary, observer):
            try:
                srv.call_tool("stop", {})
            except Exception:
                pass


def test_control_status_unlimited_field_and_verdict_priority(
    tmp_path, monkeypatch, isolated_lease
):
    record_input(monkeypatch)
    unlimited = make_server(tmp_path, monkeypatch, sub="u")
    assert unlimited.budget.limit == 0 and unlimited.budget.unlimited is True
    unlimited.call_tool("start", {})
    status = body_of(rpc(unlimited, "control_status", {})["result"])
    assert status["budget"] == {"used": 0, "limit": 0, "remaining": -1, "exhausted": False, "unlimited": True}
    assert status["verdict"] == "ready"
    assert status["session"]["active"] is True and status["session"]["state"] == "ACTIVE"

    unlimited.panic.state = "user"
    assert body_of(unlimited.call_tool("control_status", {}))["verdict"] == "user-took-control"
    unlimited.panic.state = "ai"
    unlimited.call_tool("stop", {})

    finite = make_server(tmp_path, monkeypatch, budget=7, sub="f")
    finite.call_tool("start", {})
    status = body_of(finite.call_tool("control_status", {}))
    assert status["budget"]["unlimited"] is False
    assert status["budget"]["limit"] == 7
    assert status["budget"]["remaining"] == 7
    assert status["verdict"] == "ready"
    finite.call_tool("stop", {})


def test_finite_budget_of_seven_allows_seven_and_refuses_the_eighth(
    tmp_path, monkeypatch, isolated_lease
):
    calls = record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch, budget=7, filter_backend=FakeFilter())
    srv.call_tool("start", {})
    for index in range(7):
        body = body_of(srv.call_tool("click", {"x": 1, "y": 2, "settle_ms": 0}))
        assert body["ok"] is True, (index, body)
        assert body["budget"]["used"] == index + 1
        assert body["budget"]["unlimited"] is False
    assert srv.budget.used == 7

    eighth = body_of(srv.call_tool("click", {"x": 1, "y": 2, "settle_ms": 0}))
    assert eighth["ok"] is False
    assert eighth["refused"] == "budget-exhausted"
    assert "verdict" not in eighth
    assert "--budget" in eighth["hint"]
    assert eighth["budget"]["used"] == 7
    assert srv.budget.used == 7
    assert len(calls) == 7, "the eighth call never reached the injector"

    # Read-only tools still work, and stop is never blocked by the ceiling.
    status = body_of(srv.call_tool("control_status", {}))
    assert status["ok"] is True
    assert status["verdict"] == "budget-exhausted"
    assert status["budget"]["exhausted"] is True
    stopped = body_of(srv.call_tool("stop", {"reason": "done"}))
    assert stopped["ok"] is True and stopped["was_active"] is True
    assert srv.session.state == "IDLE"
    assert srv.budget.used == 7


class FakeWorkspaceDriver:
    """No COM, no real desktop: an in-memory two-desktop world."""

    method = "hotkey"

    def __init__(self):
        self.current = "user-desk"
        self.hotkeys: list[str] = []
        self.fail_switch = False

    def current_desktop_id(self):
        return self.current

    def new_desktop(self):
        self.hotkeys.append("win+ctrl+d")
        self.current = "agent-desk"

    def switch_right(self):
        self.hotkeys.append("win+ctrl+right")
        if self.fail_switch:
            raise RuntimeError("hotkey blocked")
        self.current = "user-desk" if self.current == "agent-desk" else "agent-desk"

    def move_window_to_desktop(self, hwnd, desktop_id):
        pass


def _enter_workspace(srv, driver):
    ws = workspace_mod.VirtualDesktopWorkspace(
        driver=driver, allow_move=False, idle_s=0.0, sleep=lambda _s: None
    )
    ws.entered = True
    ws.name = "task"
    ws.user_desktop_id = "user-desk"
    ws.bound_desktop_id = "agent-desk"
    ws.active_desktop_id = "agent-desk"
    driver.current = "agent-desk"
    srv.workspace = ws
    srv.session.exec_mode_effective = "virtual-desktop"
    srv.session.workspace_entered_by_session = True
    return ws


def test_stop_hides_the_filter_and_leaves_the_virtual_desktop_workspace(
    tmp_path, monkeypatch, isolated_lease
):
    fake = FakeFilter()
    srv = make_server(tmp_path, monkeypatch, filter_backend=fake)
    srv.call_tool("start", {})
    assert fake.active is True
    driver = FakeWorkspaceDriver()
    ws = _enter_workspace(srv, driver)
    stopped = body_of(srv.call_tool("stop", {}))
    assert stopped["ok"] is True and stopped["was_active"] is True
    assert stopped["result"]["filter_off"] is True
    assert stopped["result"]["workspace_left"] is True
    assert "win+ctrl+right" in driver.hotkeys
    assert driver.current == "user-desk"
    assert ws.entered is False
    assert not stopped["warnings"]
    assert fake.active is False and fake.hide_calls == 1
    assert srv.session.workspace_entered_by_session is False
    assert srv.session.state == "IDLE"


def test_stop_still_hides_the_filter_when_workspace_leave_fails(
    tmp_path, monkeypatch, isolated_lease
):
    fake = FakeFilter()
    srv = make_server(tmp_path, monkeypatch, filter_backend=fake)
    srv.call_tool("start", {})
    driver = FakeWorkspaceDriver()
    _enter_workspace(srv, driver)
    driver.fail_switch = True
    stopped = body_of(srv.call_tool("stop", {}))
    assert stopped["ok"] is True and stopped["was_active"] is True
    assert stopped["result"]["filter_off"] is True
    assert stopped["result"]["workspace_left"] is False
    assert any("workspace leave failed" in warning for warning in stopped["warnings"])
    assert fake.active is False and fake.hide_calls == 1
    assert srv.session.workspace_entered_by_session is False
    assert srv.session.state == "IDLE"


def test_cli_defaults_are_zero_and_seven_when_explicitly_asked():
    parser = cli_mod.build_parser()
    assert parser.parse_args([]).budget == 0
    assert parser.parse_args(["--budget", "7"]).budget == 7
    assert parser.parse_args([]).shared is False
    assert parser.parse_args(["--shared"]).shared is True
    help_text = parser.format_help()
    assert "0 = unlimited" in help_text
    assert "default 0" in help_text
    assert "start/stop" in help_text
