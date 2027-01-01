"""The start()/stop() session bracket: gates, lease, teardown, dry_run, reserved keys."""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path

import pytest
from PIL import Image

from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse import session as session_mod
from computeruse.capture import Frame
from computeruse.server import (
    COMPOSITE,
    LIFECYCLE,
    MUTATING,
    READ_ONLY,
    TOOL_SPECS,
    WORKSPACE_SET,
    ComputerUseServer,
    ToolFailure,
)

WINDOW = {
    "hwnd": 222,
    "title": "Target - Notepad",
    "process": "notepad.exe",
    "pid": 42,
    "rect": [10, 20, 410, 320],
}
TITLE_MARKER = "S3CRET-WINDOW-TITLE-b31f"
TEXT_MARKER = "S3CRET-TYPED-TEXT-b31f"

MINIMAL_ARGS = {
    "screenshot": {},
    "click": {"x": 5, "y": 6},
    "type_text": {"text": TEXT_MARKER, "expect_title": TITLE_MARKER},
    "key": {"keys": "ctrl+s", "expect_title": TITLE_MARKER},
    "scroll": {"x": 5, "y": 6, "delta": 120},
    "drag": {"from": [1, 2], "to": [3, 4]},
    "list_windows": {},
    "focus_window": {"title": TITLE_MARKER},
    "move": {"x": 5, "y": 6},
    "wait": {"ms": 0},
    "control_status": {},
    "workspace": {"action": "status"},
    "inspect": {},
    "click_element": {"ref": "e1"},
    "set_value": {"ref": "e1", "text": TEXT_MARKER},
    "act": {"steps": [{"tool": "wait", "args": {"ms": 0}}]},
}
CURRENT_NON_LC = sorted({t["name"] for t in TOOL_SPECS} - LIFECYCLE)


class FakeFilter:
    """A filter backend stub recording calls and keeping its own active flag."""

    def __init__(self, enabled=True, hide_ok=True, fail_start=False):
        self.enabled = enabled
        self.hide_ok = hide_ok
        self.fail_start = fail_start
        self.active = False
        self.start_calls = 0
        self.hide_calls = 0

    def start_session_filter(self):
        self.start_calls += 1
        if self.fail_start:
            return {"ok": False, "enabled": False, "error": "backend refused"}
        self.active = True
        return {
            "ok": True,
            "enabled": bool(self.enabled),
            "backend": "fake",
            "capture_mode": "affinity",
            "style": "aurora-tint",
            "affinity": "excluded",
        }

    def hide_session_filter(self):
        self.hide_calls += 1
        if self.hide_ok:
            self.active = False
        return {"ok": bool(self.hide_ok), "hidden": bool(self.hide_ok)}

    def status(self):
        return {
            "enabled": bool(self.enabled and self.active),
            "backend": "fake",
            "capture_mode": "affinity",
            "style": "aurora-tint",
            "affinity": "excluded",
        }


class BlockingFilter(FakeFilter):
    """Blocks the start while the filter comes up, so stop() can race it."""

    def __init__(self, entered, release):
        super().__init__()
        self.entered = entered
        self.release_evt = release

    def start_session_filter(self):
        self.entered.set()
        self.release_evt.wait(2.0)
        return super().start_session_filter()


@pytest.fixture
def isolated_lease(monkeypatch):
    """A unique named-mutex per test so a failed test cannot strand other tests."""
    name = f"Local\\computeruse-test-{os.getpid()}-{uuid.uuid4().hex}"
    monkeypatch.setattr(session_mod, "controller_mutex_name", lambda sid=None: name)
    return name


def make_server(tmp_path, monkeypatch, *, budget=0, filter_backend=None, env=None):
    if env:
        for key, value in env.items():
            monkeypatch.setenv(key, value)
    srv = ComputerUseServer(
        budget=budget,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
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


def install_sentinels(monkeypatch):
    rec = {"inject": [], "focus": [], "find": []}

    def recorder(name):
        return lambda *a, **k: rec["inject"].append((name, a, k)) or None

    monkeypatch.setattr(input_mod, "click", recorder("click"))
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: rec["inject"].append(("type_text", a, k)) or {"path": "wm_char"},
    )
    monkeypatch.setattr(input_mod, "press", recorder("press"))
    monkeypatch.setattr(input_mod, "scroll", recorder("scroll"))
    monkeypatch.setattr(input_mod, "drag", recorder("drag"))
    monkeypatch.setattr(input_mod, "move_to", recorder("move"))

    def fake_focus(hwnd):
        rec["focus"].append(int(hwnd))
        rec["inject"].append(("focus_window", (hwnd,), {}))
        return True

    def fake_find(pattern, limit=8):
        rec["find"].append((pattern, limit))
        return [dict(WINDOW)]

    monkeypatch.setattr(input_mod, "focus_window", fake_focus)
    monkeypatch.setattr(input_mod, "find_windows", fake_find)
    return rec


def body_of(result):
    return json.loads(result["content"][0]["text"])


def audit_rows(srv):
    rows = []
    for base, _dirs, files in os.walk(srv.audit.root):
        for name in files:
            if name == "actions.jsonl":
                text = (Path(base) / name).read_text(encoding="utf-8")
                rows.extend(json.loads(line) for line in text.splitlines() if line.strip())
    return rows


def audit_raw(srv):
    chunks = []
    for base, _dirs, files in os.walk(srv.audit.root):
        for name in files:
            chunks.append((Path(base) / name).read_text(encoding="utf-8", errors="replace"))
    return "\n".join(chunks)


def frame_files(srv):
    found = []
    for base, _dirs, files in os.walk(srv.audit.root):
        if os.path.basename(base) in ("frames", "shots"):
            found.extend(files)
    return found


# =========================================================================
# Terminal contract + the gates that never touch the desktop
# =========================================================================

def test_terminal_contract_sets_and_session_gate_coverage():
    sets = (LIFECYCLE, READ_ONLY, WORKSPACE_SET, MUTATING, COMPOSITE)
    union = set().union(*sets)
    non_lifecycle = READ_ONLY | WORKSPACE_SET | MUTATING | COMPOSITE
    assert len(union) == 18
    assert len(non_lifecycle) == 16  # all 16 non-lifecycle names are shipped (18 tools incl. start/stop)
    assert non_lifecycle.isdisjoint(LIFECYCLE)
    assert non_lifecycle | LIFECYCLE == union
    for spec in TOOL_SPECS:
        assert sum(1 for group in sets if spec["name"] in group) == 1


def variants_for(name):
    spec = next(t for t in TOOL_SPECS if t["name"] == name)
    base = dict(MINIMAL_ARGS[name])
    variants = [("bare", base)]
    if "window" in spec["inputSchema"]["properties"]:
        variants.append(("window", dict(base, window=TITLE_MARKER)))
    variants.append(("dry_run", dict(base, dry_run=True)))
    return variants


@pytest.mark.parametrize("name", CURRENT_NON_LC)
def test_every_non_lifecycle_tool_refuses_before_start_with_zero_side_effects(
    tmp_path, monkeypatch, name
):
    rec = install_sentinels(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    for variant, args in variants_for(name):
        result = srv.call_tool(name, args)
        body = body_of(result)
        assert body["ok"] is False, (variant, body)
        assert body["refused"] == "session-not-started", (variant, body)
        assert "verdict" not in body, (variant, body)
        assert body["session"] == {"state": "IDLE", "active": False}
        assert "Call start() before any computeruse tool; stop() is always allowed." in body["hint"]
    assert rec["focus"] == [] and rec["inject"] == [] and rec["find"] == []
    assert srv.budget.used == 0
    assert frame_files(srv) == []
    raw = audit_raw(srv)
    assert TITLE_MARKER not in raw and TEXT_MARKER not in raw
    assert srv.session.state == "IDLE"


def test_lifecycle_tools_are_exempt_and_start_stop_round_trip(
    tmp_path, monkeypatch, isolated_lease
):
    fake = FakeFilter()
    srv = make_server(tmp_path, monkeypatch, filter_backend=fake)
    stop = body_of(srv.call_tool("stop", {}))
    assert stop["ok"] is True and stop["stopped"] is True and stop["was_active"] is False
    assert stop["reason"] == "done"
    assert set(stop["result"]) == {"filter_off", "workspace_left", "lease_released"}

    start = body_of(srv.call_tool("start", {}))
    assert start["ok"] is True and start["already_active"] is False
    assert start["state"] == "ACTIVE"
    assert start["session_seq"] == 1
    assert start["role"] == "controller"
    assert start["execution_mode"] == "coexist"
    assert set(start["filter"]) >= {"enabled", "backend", "capture_mode", "style", "affinity"}
    assert "workspace" in start and "session" in start
    assert fake.start_calls == 1 and fake.active is True
    assert srv.audit.action_dir.name == "s000001"

    stop = body_of(srv.call_tool("stop", {"reason": "abort"}))
    assert stop["ok"] is True and stop["stopped"] is True and stop["was_active"] is True
    assert stop["reason"] == "abort"
    assert stop["result"]["lease_released"] is True
    assert fake.hide_calls == 1 and fake.active is False
    assert srv.session.state == "IDLE"
    assert srv.session.role is None, "the controller role is released on stop"
    assert srv.audit.action_dir.name == "s000000"


def test_lifecycle_schemas_are_closed(tmp_path, monkeypatch, isolated_lease):
    srv = make_server(tmp_path, monkeypatch)
    with pytest.raises(ToolFailure):
        srv.call_tool("start", {"label": "x" * 81})
    with pytest.raises(ToolFailure):
        srv.call_tool("start", {"bogus": 1})
    with pytest.raises(ToolFailure):
        srv.call_tool("stop", {"reason": "whatever"})
    body = body_of(srv.call_tool("stop", {}))
    assert body["reason"] == "done"


def test_start_is_idempotent_and_refreshes_the_idle_lease(
    tmp_path, monkeypatch, isolated_lease
):
    now = [100.0]
    srv = make_server(tmp_path, monkeypatch)
    srv.session.clock = lambda: now[0]
    first = body_of(srv.call_tool("start", {}))
    assert first["session_seq"] == 1
    assert srv.session.last_activity_mono == 100.0
    now[0] = 130.0
    second = body_of(srv.call_tool("start", {}))
    assert second["ok"] is True and second["already_active"] is True
    assert second["session_seq"] == 1
    assert second["state"] == "ACTIVE"
    assert second["role"] == "controller"
    assert "filter" in second and "workspace" in second
    assert srv.session.last_activity_mono == 130.0
    srv.call_tool("stop", {})


def test_every_active_call_refreshes_the_lease_even_when_refused(
    tmp_path, monkeypatch, isolated_lease
):
    now = [10.0]
    srv = make_server(tmp_path, monkeypatch)
    srv.session.clock = lambda: now[0]
    srv.call_tool("start", {})
    now[0] = 20.0
    with pytest.raises(ToolFailure):
        srv.call_tool("click", {"x": 1, "y": 2, "bogus": 1})  # schema ToolFailure
    assert srv.session.last_activity_mono == 20.0
    now[0] = 30.0
    srv.panic.state = "user"
    srv.call_tool("click", {"x": 1, "y": 2})  # refused user-took-control
    assert srv.session.last_activity_mono == 30.0
    srv.panic.state = "ai"
    srv.call_tool("stop", {})


def test_key_preflight_is_symmetric_and_consumes_no_budget(
    tmp_path, monkeypatch, isolated_lease
):
    rec = install_sentinels(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    for keys in ("bogus+f12", "f12+bogus"):
        with pytest.raises(ToolFailure) as err:
            srv.call_tool("key", {"keys": keys, "expect_title": "Target - Notepad"})
        assert "invalid keys" in str(err.value)
        assert "bogus" in str(err.value)
    assert srv.budget.used == 0
    assert rec["inject"] == []
    response = srv.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "key", "arguments": {"keys": "bogus+f12", "expect_title": "Target - Notepad"}},
        }
    )
    assert response["result"]["isError"] is True
    assert "invalid keys" in response["result"]["content"][0]["text"]
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


@pytest.mark.parametrize("fkey", ["f12", "f11", "f10", "f9", "f8", "f7", "f6"])
def test_reserved_hotkeys_are_refused_and_inject_nothing(
    tmp_path, monkeypatch, isolated_lease, fkey
):
    rec = install_sentinels(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    body = body_of(
        srv.call_tool("key", {"keys": f"ctrl+alt+shift+{fkey}", "expect_title": "Target - Notepad"})
    )
    assert body["ok"] is False
    assert body["refused"] == "reserved-hotkey"
    assert "verdict" not in body
    assert rec["inject"] == []
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_plain_esc_is_allowed_and_keys_charge_the_budget(
    tmp_path, monkeypatch, isolated_lease
):
    rec = install_sentinels(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    body = body_of(
        srv.call_tool("key", {"keys": "esc", "expect_title": "Target - Notepad"})
    )
    assert body["ok"] is True
    assert [call[0] for call in rec["inject"]] == ["press"]
    assert srv.budget.used == 1
    srv.call_tool("stop", {})


def test_is_reserved_hotkey_accepts_names_vks_and_strings():
    assert safety_mod.is_reserved_hotkey("ctrl+alt+shift+f12") is True
    assert safety_mod.is_reserved_hotkey(["ctrl", "alt", "shift", "f9"]) is True
    assert safety_mod.is_reserved_hotkey([0x11, 0x12, 0x10, 0x7B]) is True
    assert safety_mod.is_reserved_hotkey(["ctrl", "alt", "shift"]) is False
    assert safety_mod.is_reserved_hotkey(["esc"]) is False
    assert safety_mod.is_reserved_hotkey("ctrl+f12") is False


# =========================================================================
# start / stop concurrency, rollback, teardown layers
# =========================================================================

def test_concurrent_start_waits_then_times_out_as_session_busy(
    tmp_path, monkeypatch, isolated_lease
):
    monkeypatch.setattr(session_mod, "START_WAIT_S", 0.05)
    srv = make_server(tmp_path, monkeypatch)
    entered = threading.Event()
    release = threading.Event()

    def slow_probe(frame_image=None):
        entered.set()
        release.wait(2.0)
        return {"active": False, "reason": None}

    monkeypatch.setattr(safety_mod, "secure_desktop_probe", slow_probe)
    box = {}
    worker = threading.Thread(
        target=lambda: box.setdefault("first", srv.call_tool("start", {})), daemon=True
    )
    worker.start()
    assert entered.wait(1.0)
    try:
        second = body_of(srv.call_tool("start", {}))
        assert second["ok"] is False
        assert second["refused"] == "session-busy"
        assert "retry start() or stop()" in second["hint"]
    finally:
        release.set()
        worker.join(3.0)
    first = body_of(box["first"])
    assert first["ok"] is True and first["state"] == "ACTIVE"
    srv.call_tool("stop", {})


def test_concurrent_start_that_settles_returns_already_active(
    tmp_path, monkeypatch, isolated_lease
):
    monkeypatch.setattr(session_mod, "START_WAIT_S", 2.0)
    srv = make_server(tmp_path, monkeypatch)
    entered = threading.Event()
    release = threading.Event()

    def slow_probe(frame_image=None):
        entered.set()
        release.wait(2.0)
        return {"active": False, "reason": None}

    monkeypatch.setattr(safety_mod, "secure_desktop_probe", slow_probe)
    box = {}
    first_thread = threading.Thread(
        target=lambda: box.setdefault("first", srv.call_tool("start", {})), daemon=True
    )
    first_thread.start()
    assert entered.wait(1.0)
    second_thread = threading.Thread(
        target=lambda: box.setdefault("second", srv.call_tool("start", {})), daemon=True
    )
    second_thread.start()
    time.sleep(0.05)
    release.set()
    first_thread.join(3.0)
    second_thread.join(3.0)
    first = body_of(box["first"])
    second = body_of(box["second"])
    assert first["ok"] is True
    assert second["ok"] is True and second["already_active"] is True
    assert second["session_seq"] == first["session_seq"]
    srv.call_tool("stop", {})


def test_stop_during_starting_aborts_the_start_and_leaves_nothing_behind(
    tmp_path, monkeypatch, isolated_lease
):
    entered = threading.Event()
    release = threading.Event()
    fake = BlockingFilter(entered, release)
    srv = make_server(tmp_path, monkeypatch, filter_backend=fake)
    box = {}
    worker = threading.Thread(
        target=lambda: box.setdefault("start", srv.call_tool("start", {})), daemon=True
    )
    worker.start()
    assert entered.wait(1.0)
    assert srv.session.state == "STARTING"
    stop_box = {}
    stopper = threading.Thread(
        target=lambda: stop_box.setdefault("stop", srv.call_tool("stop", {})), daemon=True
    )
    stopper.start()
    time.sleep(0.05)  # stop has set attempt_stop_event and is waiting on the start
    release.set()
    worker.join(3.0)
    stopper.join(3.0)
    start_body = body_of(box["start"])
    assert start_body["ok"] is False
    assert start_body["refused"] == "session-busy"
    assert start_body["hint"] == "start aborted by stop()"
    stop_body = body_of(stop_box["stop"])
    assert stop_body["ok"] is True and stop_body["was_active"] is False
    assert srv.session.state == "IDLE"
    assert srv.session.filter_active is False
    assert fake.active is False
    assert fake.hide_calls >= 1
    assert srv.session.owns_controller_mutex is False
    assert srv.session.lease is None


def test_stop_is_idempotent(tmp_path, monkeypatch, isolated_lease):
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    first = body_of(srv.call_tool("stop", {}))
    assert first["ok"] is True and first["stopped"] is True and first["was_active"] is True
    second = body_of(srv.call_tool("stop", {}))
    assert second["ok"] is True and second["stopped"] is True and second["was_active"] is False
    assert srv.session.state == "IDLE"
    assert srv.session.session_seq == 1


def test_stop_succeeds_under_panic_exhausted_budget_and_secure_desktop(
    tmp_path, monkeypatch, isolated_lease
):
    fake = FakeFilter()
    srv = make_server(tmp_path, monkeypatch, budget=1, filter_backend=fake)
    srv.call_tool("start", {})
    install_sentinels(monkeypatch)
    click = body_of(srv.call_tool("click", {"x": 1, "y": 2, "settle_ms": 0}))
    assert click["ok"] is True
    assert srv.budget.used == 1 and srv.budget.exhausted is True

    srv.panic.state = "user"
    monkeypatch.setattr(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {"active": True, "reason": "uac"},
    )
    stop = body_of(srv.call_tool("stop", {"reason": "need_human"}))
    assert stop["ok"] is True and stop["stopped"] is True and stop["was_active"] is True
    assert stop["reason"] == "need_human"
    assert stop["result"]["filter_off"] is True
    assert fake.hide_calls == 1 and fake.active is False
    assert srv.session.state == "IDLE"
    assert srv.budget.used == 1


def test_start_rolls_back_when_the_filter_refuses_and_consumes_the_seq(
    tmp_path, monkeypatch, isolated_lease
):
    fake = FakeFilter(fail_start=True)
    srv = make_server(tmp_path, monkeypatch, filter_backend=fake)
    body = body_of(srv.call_tool("start", {}))
    assert body["ok"] is False
    assert body["refused"] == "filter-unavailable"
    assert srv.session.state == "IDLE"
    assert srv.session.session_seq == 1, "a failed start still consumes its sequence number"
    assert srv.session.owns_controller_mutex is False
    assert srv.session.lease is None
    fake.fail_start = False
    ok = body_of(srv.call_tool("start", {}))
    assert ok["ok"] is True and ok["session_seq"] == 2
    srv.call_tool("stop", {})


def test_start_is_refused_when_panic_has_taken_control(
    tmp_path, monkeypatch, isolated_lease
):
    srv = make_server(tmp_path, monkeypatch)
    srv.panic.state = "user"
    body = body_of(srv.call_tool("start", {}))
    assert body["refused"] == "user-took-control"
    assert srv.session.state == "IDLE"
    assert srv.session.session_seq == 1
    assert srv.session.owns_controller_mutex is False
    assert srv.session.lease is None


def test_idle_timer_calls_the_same_teardown(tmp_path, monkeypatch, isolated_lease):
    fake = FakeFilter()
    srv = make_server(
        tmp_path, monkeypatch, filter_backend=fake, env={"CU_SESSION_IDLE_S": "0.05"}
    )
    assert srv.session.idle_timeout_s == pytest.approx(0.05)
    srv.session.idle_poll_s = 0.02
    triggers = []
    orig = srv._teardown_session

    def spy(**kwargs):
        triggers.append(kwargs.get("trigger"))
        return orig(**kwargs)

    monkeypatch.setattr(srv, "_teardown_session", spy)
    srv.call_tool("start", {})
    deadline = time.monotonic() + 5.0
    while srv.session.state != "IDLE" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert srv.session.state == "IDLE", "the idle lease never fired"
    assert triggers == ["idle-timeout"]
    assert fake.hide_calls == 1 and fake.active is False
    stop_rows = [row for row in audit_rows(srv) if row.get("action") == "session-stop"]
    assert stop_rows and stop_rows[-1]["trigger"] == "idle-timeout"
    assert stop_rows[-1]["filter_off"] is True


def test_shutdown_hides_the_session_filter(tmp_path, monkeypatch, isolated_lease):
    fake = FakeFilter()
    srv = make_server(tmp_path, monkeypatch, filter_backend=fake)
    srv.call_tool("start", {})
    assert fake.active is True
    srv.shutdown()
    assert fake.hide_calls == 1 and fake.active is False
    assert srv.session.state == "IDLE"
    stop_rows = [row for row in audit_rows(srv) if row.get("action") == "session-stop"]
    assert stop_rows and stop_rows[-1]["trigger"] == "shutdown"


def test_no_injection_after_stop_returns(tmp_path, monkeypatch, isolated_lease):
    rec = install_sentinels(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    srv.call_tool("stop", {})
    before = len(rec["inject"])
    body = body_of(srv.call_tool("click", {"x": 5, "y": 6}))
    assert body["refused"] == "session-not-started"
    assert len(rec["inject"]) == before


# =========================================================================
# dry_run
# =========================================================================

def test_dry_run_runs_preflight_without_inject_focus_budget_or_frames(
    tmp_path, monkeypatch, isolated_lease
):
    rec = install_sentinels(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    frames_before = frame_files(srv)
    body = body_of(
        srv.call_tool(
            "click", {"x": 5, "y": 6, "window": TITLE_MARKER, "dry_run": True}
        )
    )
    assert body["ok"] is True and body["dry_run"] is True
    assert body["would_do"]["action"] == "click"
    assert body["would_do"]["requires_focus"] is True
    assert body["would_do"]["inject"] is True
    assert body["preflight"]["session"]["state"] == "ACTIVE"
    # P3-D: dry_run resolves the target window (a read-only find_windows call)
    # so would_do can name the target hwnd/title; it still never focuses/injects.
    assert rec["focus"] == [] and rec["inject"] == []
    assert rec["find"] == [(TITLE_MARKER, 64)], "find_windows only for target resolution"
    assert srv.budget.used == 0
    assert frame_files(srv) == frames_before
    rows = [row for row in audit_rows(srv) if row.get("dry_run") is True]
    assert len(rows) == 1 and rows[0]["action"] == "click"
    assert TITLE_MARKER not in audit_raw(srv)
    assert TITLE_MARKER not in json.dumps(body), "the dry_run echo is redacted too"
    assert "window_len" in body["args_echo"] and "window_len" in body["would_do"]["params"]

    move = body_of(srv.call_tool("move", {"x": 1, "y": 2, "dry_run": True}))
    assert move["would_do"]["requires_focus"] is False
    assert rec["find"] == [(TITLE_MARKER, 64)], "point/no-window dry_run adds no find call"
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_dry_run_is_allowed_under_panic_and_handoff(
    tmp_path, monkeypatch, isolated_lease
):
    rec = install_sentinels(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    srv.panic.state = "user"
    dry = body_of(srv.call_tool("click", {"x": 1, "y": 2, "dry_run": True}))
    assert dry["ok"] is True and dry["dry_run"] is True
    assert dry["preflight"]["panic"] == "user"
    refused = body_of(srv.call_tool("click", {"x": 1, "y": 2}))
    assert refused["refused"] == "user-took-control"

    srv.panic.state = "ai"
    srv.session.session_mode = "human-handoff"
    refused = body_of(srv.call_tool("click", {"x": 1, "y": 2}))
    assert refused["refused"] == "user-took-control"
    assert refused["session"] == {"handoff": True}
    assert "Human is operating" in refused["hint"]
    dry = body_of(srv.call_tool("click", {"x": 1, "y": 2, "dry_run": True}))
    assert dry["ok"] is True and dry["dry_run"] is True
    read = body_of(srv.call_tool("control_status", {}))
    assert read["ok"] is True
    assert rec["inject"] == [] and rec["focus"] == []
    srv.call_tool("stop", {})


# =========================================================================
# control_status + instructions
# =========================================================================

def test_control_status_session_block_unlimited_and_verdict_priority(
    tmp_path, monkeypatch, isolated_lease
):
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    status = body_of(srv.call_tool("control_status", {}))
    assert status["budget"]["unlimited"] is True
    assert status["budget"]["used"] == 0
    assert status["verdict"] == "ready"
    sess = status["session"]
    assert set(sess) >= {
        "state", "active", "session_seq", "role",
        "started_at_age_s", "idle_for_s", "idle_limit_s", "filter",
    }
    assert sess["state"] == "ACTIVE" and sess["active"] is True
    assert sess["role"] == "controller" and sess["session_seq"] == 1
    assert sess["started_at_age_s"] is not None and sess["idle_for_s"] is not None
    assert sess["idle_limit_s"] == pytest.approx(300.0)
    srv.panic.state = "user"
    status = body_of(srv.call_tool("control_status", {}))
    assert status["verdict"] == "user-took-control"
    srv.panic.state = "ai"
    srv.call_tool("stop", {})


def test_control_status_budget_exhausted_verdict_only_for_a_finite_budget(
    tmp_path, monkeypatch, isolated_lease
):
    srv = make_server(tmp_path, monkeypatch, budget=1)
    srv.call_tool("start", {})
    install_sentinels(monkeypatch)
    srv.call_tool("click", {"x": 1, "y": 2, "settle_ms": 0})
    status = body_of(srv.call_tool("control_status", {}))
    assert status["budget"]["unlimited"] is False
    assert status["budget"]["exhausted"] is True
    assert status["verdict"] == "budget-exhausted"
    refused = body_of(srv.call_tool("click", {"x": 1, "y": 2}))
    assert refused["refused"] == "budget-exhausted"
    assert "--budget" in refused["hint"]
    srv.call_tool("stop", {})


def test_initialize_instructions_are_generated_from_the_live_tool_table(tmp_path):
    srv = ComputerUseServer(
        budget=0, ttl_days=1, audit_root=str(tmp_path / "a"), log=lambda _m: None, indicator=None
    )
    text = srv.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}
    )["result"]["instructions"]
    assert f"{len(TOOL_SPECS)} tools" in text
    assert "start()" in text and "stop()" in text and "need_human" in text
    assert "coord_space='image'" in text
    assert "unlimited" in text
    assert "expect_title" in text
    finite = ComputerUseServer(
        budget=7, ttl_days=1, audit_root=str(tmp_path / "b"), log=lambda _m: None, indicator=None
    )
    text2 = finite.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    )["result"]["instructions"]
    assert "7 mutating actions" in text2


def test_start_label_is_fingerprinted_not_audited(tmp_path, monkeypatch, isolated_lease):
    srv = make_server(tmp_path, monkeypatch)
    body = body_of(srv.call_tool("start", {"label": TITLE_MARKER}))
    assert body["ok"] is True
    raw = audit_raw(srv)
    assert TITLE_MARKER not in raw
    rows = [row for row in audit_rows(srv) if row.get("action") == "session-start"]
    assert rows
    assert rows[0]["args_echo"]["label_len"] == len(TITLE_MARKER)
    assert "label_sha1_8" in rows[0]["args_echo"]
    srv.call_tool("stop", {})


# =========================================================================
# observer mode (second process loses the controller mutex)
# =========================================================================

def test_observer_session_is_read_only_and_never_releases_the_controller_lease(
    tmp_path, monkeypatch, isolated_lease
):
    rec = install_sentinels(monkeypatch)
    primary = make_server(tmp_path / "a", monkeypatch, filter_backend=FakeFilter())
    observer = make_server(tmp_path / "b", monkeypatch, filter_backend=FakeFilter())
    try:
        p = body_of(primary.call_tool("start", {}))
        assert p["role"] == "controller"
        o = body_of(observer.call_tool("start", {}))
        assert o["ok"] is True
        assert o["role"] == "observer"
        assert observer.session.owns_controller_mutex is False
        assert observer.session.lease is None
        assert observer.session.filter_backend.start_calls == 0

        status = body_of(observer.call_tool("control_status", {}))
        assert status["ok"] is True

        used_before = observer.budget.used
        refused = body_of(
            observer.call_tool("click", {"x": 5, "y": 6, "window": TITLE_MARKER})
        )
        assert refused["refused"] == "controller-busy"
        assert "verdict" not in refused
        assert rec["focus"] == [] and rec["inject"] == []
        assert observer.budget.used == used_before == 0

        dry = body_of(observer.call_tool("click", {"x": 5, "y": 6, "dry_run": True}))
        assert dry["ok"] is True and dry["dry_run"] is True
        assert dry["would_do"]["action"] == "click"
        assert observer.budget.used == 0

        stopped = body_of(observer.call_tool("stop", {}))
        assert stopped["ok"] is True and stopped["was_active"] is True
        assert stopped["result"]["lease_released"] is False

        third = make_server(tmp_path / "c", monkeypatch)
        try:
            t = body_of(third.call_tool("start", {}))
            assert t["role"] == "observer", "observer stop must not release the primary's lease"
        finally:
            third.call_tool("stop", {})

        pstop = body_of(primary.call_tool("stop", {}))
        assert pstop["ok"] is True
        assert pstop["result"]["lease_released"] is True
    finally:
        try:
            primary.call_tool("stop", {})
        except Exception:
            pass
        try:
            observer.call_tool("stop", {})
        except Exception:
            pass

    fresh = make_server(tmp_path / "d", monkeypatch)
    try:
        f = body_of(fresh.call_tool("start", {}))
        assert f["role"] == "controller"
    finally:
        fresh.call_tool("stop", {})


# =========================================================================
# Fix round: lease/SID, timer race, rollback, redaction, sensitive-target
# =========================================================================

def test_current_user_sid_is_the_real_sid_on_windows():
    if os.name != "nt":
        pytest.skip("Windows-only SID probe")
    sid = session_mod.current_user_sid()
    assert sid and sid.startswith("S-1-"), f"current_user_sid returned {sid!r}"
    assert sid in session_mod.controller_mutex_name()


def test_negative_idle_env_falls_back_to_default_not_silently_off():
    settings = session_mod.session_env_settings(
        {"CU_SESSION_IDLE_S": "-1", "CU_SESSION_MAX_S": "-5"}
    )
    assert settings["idle_timeout_s"] == pytest.approx(300.0)
    assert settings["max_lifetime_s"] == pytest.approx(0.0)
    zero = session_mod.session_env_settings({"CU_SESSION_IDLE_S": "0", "CU_SESSION_MAX_S": "0"})
    assert zero["idle_timeout_s"] == 0.0 and zero["max_lifetime_s"] == 0.0


def test_lease_release_sets_the_release_event_even_when_not_owned():
    lease = session_mod.ControllerLease()
    assert lease.release() is False
    assert lease._release_evt.is_set(), "an unowned lease must still unblock its keeper"
    shared = session_mod.ControllerLease().acquire(shared=True)
    assert shared.owned is False
    assert shared.release() is False


def test_start_rollback_after_commit_tears_the_active_session_down(
    tmp_path, monkeypatch, isolated_lease
):
    fake = FakeFilter()
    srv = make_server(tmp_path, monkeypatch, filter_backend=fake)
    real_append = srv.audit.append
    state = {"raised": False}

    def append(row):
        if row.get("action") == "session-start" and not state["raised"]:
            state["raised"] = True
            raise RuntimeError("audit exploded after commit")
        return real_append(row)

    monkeypatch.setattr(srv.audit, "append", append)
    body = body_of(srv.call_tool("start", {}))
    assert body["ok"] is False
    assert body["refused"] == "session-busy"
    assert body["rolled_back_from"] == "ACTIVE"
    assert "audit exploded after commit" in body["hint"]
    assert srv.session.state == "IDLE"
    assert fake.active is False and fake.hide_calls == 1
    assert srv.session.lease is None and srv.session.owns_controller_mutex is False
    stop_rows = [row for row in audit_rows(srv) if row.get("action") == "session-stop"]
    assert stop_rows and stop_rows[-1]["trigger"] == "start-rollback"


def test_stop_that_times_out_while_start_unwinds_leaves_no_stopping_state(
    tmp_path, monkeypatch, isolated_lease
):
    monkeypatch.setattr(session_mod, "STOP_WAIT_S", 0.05)
    entered = threading.Event()
    release = threading.Event()
    fake = BlockingFilter(entered, release)
    srv = make_server(tmp_path, monkeypatch, filter_backend=fake)
    box = {}
    worker = threading.Thread(
        target=lambda: box.setdefault("start", srv.call_tool("start", {})), daemon=True
    )
    worker.start()
    assert entered.wait(1.0)
    stop_body = body_of(srv.call_tool("stop", {}))
    assert stop_body["ok"] is True and stop_body["was_active"] is False
    assert any("still unwinding" in warning for warning in stop_body["warnings"])
    assert srv.session.state == "STARTING", "stop must not rewrite the state it timed out on"
    release.set()
    worker.join(3.0)
    start_body = body_of(box["start"])
    assert start_body["refused"] == "session-busy"
    assert srv.session.state == "IDLE", "the start's own rollback owns STARTING -> IDLE"
    assert srv.session.role is None
    assert fake.active is False and fake.hide_calls >= 1
    assert srv.session.lease is None


def test_a_new_session_timer_survives_the_previous_teardown(
    tmp_path, monkeypatch, isolated_lease
):
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    first_timer = srv._timer_thread
    assert first_timer is not None and first_timer.is_alive()
    assert not srv._timer_stop.is_set()
    srv.call_tool("stop", {})
    assert srv._timer_stop is None
    srv.call_tool("start", {})
    second_timer = srv._timer_thread
    assert second_timer is not None and second_timer.is_alive()
    assert srv._timer_stop is not None and not srv._timer_stop.is_set()
    assert second_timer is not first_timer
    srv.call_tool("stop", {})


def test_sensitive_target_blocks_terminal_typing_unless_the_human_allows_it(
    tmp_path, monkeypatch, isolated_lease
):
    rec = install_sentinels(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(
        input_mod, "foreground_window",
        lambda: {"hwnd": 222, "title": "cmd", "process": "cmd.exe", "pid": 42, "rect": [0, 0, 10, 10]},
    )
    for name, args in (
        ("type_text", {"text": "echo hi", "expect_title": "cmd"}),
        ("key", {"keys": "esc", "expect_title": "cmd"}),
    ):
        body = body_of(srv.call_tool(name, args))
        assert body["refused"] == "sensitive-target", (name, body)
        assert 'stop(reason="need_human")' in body["hint"]
        assert "verdict" not in body
    assert rec["inject"] == []
    assert srv.budget.used == 0

    monkeypatch.setenv("CU_ALLOW_TERMINAL_TYPING", "1")
    allowed = body_of(srv.call_tool("type_text", {"text": "echo hi", "expect_title": "cmd"}))
    assert allowed["ok"] is True
    assert [call[0] for call in rec["inject"]] == ["type_text"]
    srv.call_tool("stop", {})


def test_is_terminal_target_matrix(monkeypatch):
    assert safety_mod.is_terminal_target(process="cmd.exe") is True
    assert safety_mod.is_terminal_target(process=r"C:\Windows\System32\cmd.exe") is True
    assert safety_mod.is_terminal_target(process="windowsterminal.exe") is True
    assert safety_mod.is_terminal_target(process="pwsh.exe") is True
    assert safety_mod.is_terminal_target(window_class="ConsoleWindowClass") is True
    assert safety_mod.is_terminal_target(window_class="CASCADIA_HOSTING_WINDOW_CLASS") is True
    assert safety_mod.is_terminal_target(process="notepad.exe", window_class="Notepad") is False
    monkeypatch.setattr(safety_mod, "window_class_of", lambda hwnd: "ConsoleWindowClass")
    assert safety_mod.is_terminal_target(process="explorer.exe", hwnd=123) is True


def test_execution_mode_requested_is_reported_with_a_warning(
    tmp_path, monkeypatch, isolated_lease
):
    srv = make_server(tmp_path / "p", monkeypatch, env={"CU_EXECUTION_MODE": "parallel"})
    body = body_of(srv.call_tool("start", {}))
    assert body["execution_mode"] == "coexist"
    assert body["execution_mode_requested"] == "parallel"
    assert body["fallback_applied"] == "parallel->coexist"
    assert any("parallel" in warning for warning in body["warnings"])
    status = body_of(srv.call_tool("control_status", {}))
    assert status["session"]["execution_mode"] == "coexist"
    assert status["session"]["execution_mode_requested"] == "parallel"
    assert status["session"]["execution_mode_warning"]
    srv.call_tool("stop", {})

    bad = make_server(tmp_path / "b", monkeypatch, env={"CU_EXECUTION_MODE": "bogus"})
    bogus = body_of(bad.call_tool("start", {}))
    assert bogus["execution_mode_requested"] == "bogus"
    assert any("not a known mode" in warning for warning in bogus["warnings"])
    bad.call_tool("stop", {})


def test_linearization_stop_between_preflight_and_inject_aborts_the_injection(
    tmp_path, monkeypatch, isolated_lease
):
    rec = install_sentinels(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    calls = {"n": 0}
    image = Image.new("RGB", (2, 2), (50, 50, 50))
    frame = Frame(raw=bytes((30, 30, 30, 255)), width=1, height=1, left=0, top=0, sha1="sha")

    def shot(region=None, display=None):
        calls["n"] += 1
        if calls["n"] == 2:  # the before-frame: stop() lands mid-action
            srv.call_tool("stop", {})
        return frame, image.copy(), True, None

    srv._shot = shot
    body = body_of(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is False
    assert body["refused"] == "session-not-started"
    assert "verdict" not in body
    assert rec["inject"] == [], "a stopped session must not reach the injector"
    assert srv.budget.used == 0
    assert srv.session.state == "IDLE"


def test_lease_error_fails_closed_to_observer_instead_of_controller(
    tmp_path, monkeypatch, isolated_lease
):
    class BrokenLease:
        def __init__(self):
            self.shared = False
            self.owned = False
            self.error = "WaitForSingleObject returned 5 err=0"
            self.recovered_from_crash = False
            self.released = 0

        def acquire(self, shared=False):
            return self

        def release(self):
            self.released += 1
            return False

    lease = BrokenLease()
    monkeypatch.setattr(session_mod, "ControllerLease", lambda: lease)
    srv = make_server(tmp_path, monkeypatch)
    body = body_of(srv.call_tool("start", {}))
    assert body["ok"] is True
    assert body["role"] == "observer", "a lease error other than not-windows must fail closed"
    assert body["session"]["lease_error"]
    assert any("lease unavailable" in warning for warning in body["warnings"])
    assert lease.released == 1
    assert srv.session.owns_controller_mutex is False and srv.session.lease is None
    srv.call_tool("stop", {})


def test_filter_hide_retry_is_scoped_to_the_failed_session(
    tmp_path, monkeypatch, isolated_lease
):
    import time as time_mod

    monkeypatch.setattr(time_mod, "sleep", lambda _s: None)
    fake = FakeFilter()
    srv = make_server(tmp_path, monkeypatch, filter_backend=fake)
    srv.call_tool("start", {})  # session_seq = 1
    srv.call_tool("stop", {})
    srv.call_tool("start", {})  # session_seq = 2
    base = fake.hide_calls
    srv._retry_hide_filter(fake, 1)  # stale token: must not touch the new session's filter
    assert fake.hide_calls == base
    assert fake.active is True
    srv.call_tool("stop", {})
    base = fake.hide_calls
    srv._retry_hide_filter(fake, 2)  # current seq + IDLE: retries once
    assert fake.hide_calls == base + 1


def test_refused_envelope_echo_is_redacted(tmp_path, monkeypatch):
    srv = make_server(tmp_path, monkeypatch)
    body = body_of(
        srv.call_tool(
            "type_text",
            {"text": TEXT_MARKER, "expect_title": TITLE_MARKER, "window": TITLE_MARKER},
        )
    )
    assert body["refused"] == "session-not-started"
    dumped = json.dumps(body)
    assert TEXT_MARKER not in dumped and TITLE_MARKER not in dumped
    assert body["args_echo"]["text_len"] == len(TEXT_MARKER)
    assert body["args_echo"]["window_len"] == len(TITLE_MARKER)
