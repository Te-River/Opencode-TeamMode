"""The 0.0.8 tool-surface expansion — schemas, plumbing, and `window:` semantics.

Nothing here injects input: every mutating call is driven through a monkeypatched
`input` module and a stubbed `_shot`, so a test can assert the exact argument order
(and the finally that releases a held modifier/button) without touching the desktop.
"""

import json

import pytest
from PIL import Image

from computeruse import input as input_mod
from computeruse import server as cu_server
from computeruse.capture import Frame
from computeruse.server import TOOL_SPECS, ComputerUseServer, ToolFailure, validate

WINDOW = {"hwnd": 222, "title": "Target - Notepad", "process": "notepad.exe", "pid": 42, "rect": [10, 20, 410, 320]}
OTHER = {"hwnd": 111, "title": "User window", "process": "explorer.exe", "pid": 7, "rect": [0, 0, 500, 400]}


def _activate(srv):
    """A live session without touching the desktop: the gates read state only."""
    srv.session.state = "ACTIVE"
    return srv


def _server(tmp_path, budget=5):
    srv = ComputerUseServer(budget=budget, ttl_days=1, audit_root=str(tmp_path), log=lambda _m: None, indicator=None)
    # Skip runtime init: no panic hotkey and no indicator thread in a unit test.
    srv._runtime_ready = True
    return _activate(srv)


def _body(result):
    return json.loads(result["content"][0]["text"])


def _schema(name):
    return next(t for t in TOOL_SPECS if t["name"] == name)["inputSchema"]


def _patch_mutate(monkeypatch, srv):
    """Pre-checks + capture stubbed; the injected call is what each test owns."""
    image = Image.new("RGB", (2, 2), (50, 50, 50))
    frame = Frame(raw=bytes((30, 30, 30, 255)), width=1, height=1, left=0, top=0, sha1="sha")
    srv._shot = lambda region=None, display=None: (frame, image.copy(), True, None)
    monkeypatch.setattr(
        cu_server.safety, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None},
    )
    monkeypatch.setattr(
        cu_server.safety, "target_elevation",
        lambda x, y, **kw: {"verdict": "ok", "detail": None, "target": None},
    )
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WINDOW))


# =========================================================================
# Schemas
# =========================================================================

def test_current_tools_and_the_window_property_by_contract_set():
    from computeruse.server import LIFECYCLE, MUTATING, READ_ONLY

    current = {t["name"] for t in TOOL_SPECS}
    assert len(TOOL_SPECS) == len(current)
    assert current <= (LIFECYCLE | READ_ONLY | MUTATING | {"workspace", "act"})
    for spec in TOOL_SPECS:
        props = spec["inputSchema"]["properties"]
        if spec["name"] in (READ_ONLY | MUTATING):
            prop = props["window"]
            assert prop["type"] == "string" and prop["maxLength"] == 200
            assert "focus it and restore" not in prop["description"] or spec["name"] in {
                "click", "type_text", "key", "scroll", "drag"
            }
        else:
            assert "window" not in props, f"{spec['name']} must not carry window"
        if spec["name"] in MUTATING:
            assert props["dry_run"]["type"] == "boolean"
        else:
            assert "dry_run" not in props, f"{spec['name']} must not carry dry_run"


def test_new_tool_schemas_enforce_required_fields_and_limits():
    assert _schema("list_windows")["properties"]["limit"]["maximum"] == 20
    assert _schema("list_windows")["properties"]["limit"]["default"] == 8
    assert _schema("focus_window")["required"] == ["title"]
    assert _schema("move")["required"] == ["x", "y"]
    wait = _schema("wait")["properties"]
    assert wait["ms"]["maximum"] == 10000
    assert wait["timeout_ms"]["minimum"] == 100 and wait["timeout_ms"]["maximum"] == 30000
    assert wait["foreground"]["default"] is False
    scroll = _schema("scroll")["properties"]["horizontal"]
    assert scroll["default"] is False
    assert _schema("drag")["properties"]["button"]["enum"] == ["left", "right", "middle"]
    modifiers = _schema("click")["properties"]["modifiers"]
    assert modifiers["items"]["enum"] == ["ctrl", "shift", "alt", "win"]
    assert modifiers["maxItems"] == 4


def test_validation_rejects_bad_new_arguments():
    assert validate(_schema("wait"), {"timeout_ms": 50}), "timeout floors at 100 ms"
    assert validate(_schema("list_windows"), {"limit": 21}), "limit caps at 20"
    assert validate(_schema("click"), {"x": 1, "y": 2, "modifiers": ["hyper"]})
    assert validate(_schema("click"), {"x": 1, "y": 2, "modifiers": ["ctrl"] * 5})
    assert validate(_schema("focus_window"), {})
    assert validate(_schema("focus_window"), {"title": "ok"}) == []


def test_window_descriptions_name_the_no_focus_behaviour():
    from computeruse.server import MUTATING, READ_ONLY

    props = {
        spec["name"]: spec["inputSchema"]["properties"]["window"]["description"]
        for spec in TOOL_SPECS
        if spec["name"] in (READ_ONLY | MUTATING)
        and "window" in spec["inputSchema"]["properties"]
    }
    assert "IGNORED" in props["control_status"]
    assert "IGNORED" in props["move"]
    assert "EXTRA" in props["list_windows"]
    assert "wait for" in props["wait"]
    assert "itself" in props["focus_window"]


# =========================================================================
# Low-level input primitives (no SendInput)
# =========================================================================

def _keyboard(events):
    return [ev for ev in events if ev.type == input_mod.INPUT_KEYBOARD]


def test_click_holds_modifiers_in_order_and_releases_them_after_the_click(monkeypatch):
    sent = []
    monkeypatch.setattr(input_mod, "_send", lambda *events: sent.append(events))
    input_mod.click(10, 20, "left", 1, ["ctrl", "shift", "ctrl"])
    flat = [ev for batch in sent for ev in batch]
    keys = _keyboard(flat)
    assert [ev.ki.wVk for ev in keys] == [0x11, 0x10, 0x10, 0x11]  # dedupe, press order, release reversed
    assert keys[0].ki.dwFlags == 0 and keys[1].ki.dwFlags == 0
    assert keys[2].ki.dwFlags == input_mod.KEYEVENTF_KEYUP
    assert keys[3].ki.dwFlags == input_mod.KEYEVENTF_KEYUP
    mouse = [ev for ev in flat if ev.type == input_mod.INPUT_MOUSE]
    assert len(mouse) == 3  # move + leftdown + leftup, all between press and release


def test_click_releases_modifiers_even_when_the_click_send_throws(monkeypatch):
    calls = []

    def fake_send(*events):
        calls.append(events)
        if len(calls) == 2:
            raise RuntimeError("SendInput failed")

    monkeypatch.setattr(input_mod, "_send", fake_send)
    with pytest.raises(RuntimeError):
        input_mod.click(1, 2, modifiers=["ctrl"])
    assert len(calls) == 3
    release = _keyboard(calls[2])
    assert release and release[0].ki.dwFlags == input_mod.KEYEVENTF_KEYUP


def test_scroll_horizontal_uses_hwheel_flag(monkeypatch):
    sent = []
    monkeypatch.setattr(input_mod, "_send", lambda *events: sent.append(events))
    input_mod.scroll(1, 2, 120, horizontal=True)
    wheel = sent[0][-1]
    assert wheel.mi.dwFlags == input_mod.MOUSEEVENTF_HWHEEL
    assert wheel.mi.mouseData == 120

    sent.clear()
    input_mod.scroll(1, 2, -120)
    assert sent[0][-1].mi.dwFlags == input_mod.MOUSEEVENTF_WHEEL


def test_drag_uses_the_requested_button_and_releases_it(monkeypatch):
    sent = []
    monkeypatch.setattr(input_mod, "_send", lambda *events: sent.append(events))
    input_mod.drag((0, 0), (10, 10), duration_ms=50, button="right")
    flags = [ev.mi.dwFlags for batch in sent for ev in batch if ev.type == input_mod.INPUT_MOUSE]
    assert any(f & input_mod.MOUSEEVENTF_RIGHTDOWN for f in flags)
    assert flags[-1] == input_mod.MOUSEEVENTF_RIGHTUP
    assert not any(f & (input_mod.MOUSEEVENTF_LEFTDOWN | input_mod.MOUSEEVENTF_LEFTUP) for f in flags)


def test_drag_releases_the_button_even_when_a_move_throws(monkeypatch):
    calls = []

    def fake_send(*events):
        calls.append(events)
        if len(calls) == 2:
            raise RuntimeError("move failed")

    monkeypatch.setattr(input_mod, "_send", fake_send)
    with pytest.raises(RuntimeError):
        input_mod.drag((0, 0), (10, 10), duration_ms=50, button="middle")
    release = calls[-1][-1]
    assert release.mi.dwFlags == input_mod.MOUSEEVENTF_MIDDLEUP


# =========================================================================
# Dispatch plumbing for the extended parameters
# =========================================================================

def test_click_dispatch_passes_deduped_modifiers_and_charges_budget(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    _patch_mutate(monkeypatch, srv)
    calls = []
    monkeypatch.setattr(
        input_mod, "click",
        lambda x, y, button="left", clicks=1, modifiers=None: calls.append((x, y, button, clicks, modifiers)),
    )
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "modifiers": ["shift", "ctrl", "shift"]}))
    assert calls == [(5, 6, "left", 1, ["shift", "ctrl"])]
    assert body["args_echo"]["modifiers"] == ["shift", "ctrl"]
    assert body["budget"]["used"] == 1


def test_scroll_and_drag_dispatch_forward_the_new_parameters(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    _patch_mutate(monkeypatch, srv)
    seen = {}
    monkeypatch.setattr(input_mod, "scroll", lambda x, y, delta, horizontal=False: seen.update(scroll=(x, y, delta, horizontal)))
    monkeypatch.setattr(
        input_mod, "drag",
        lambda frm, to, duration_ms=300, button="left", should_stop=None: seen.update(drag=(frm, to, duration_ms, button)),
    )
    srv.call_tool("scroll", {"x": 1, "y": 2, "delta": 120, "horizontal": True})
    srv.call_tool("drag", {"from": [3, 4], "to": [5, 6], "duration_ms": 50, "button": "right"})
    assert seen["scroll"] == (1, 2, 120, True)
    assert seen["drag"] == ((3, 4), (5, 6), 50, "right")


# =========================================================================
# list_windows
# =========================================================================

def test_list_windows_shape_and_window_argument_is_an_extra_filter(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    calls = []
    monkeypatch.setattr(
        input_mod, "find_windows",
        lambda pattern, limit=8: calls.append((pattern, limit)) or [dict(WINDOW), dict(OTHER)],
    )
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    body = _body(srv.call_tool("list_windows", {"pattern": "Target", "window": "note", "limit": 5}))
    assert calls and calls[0][0] == "target"
    assert body["count"] == 1
    row = body["windows"][0]
    assert set(row) == {"hwnd", "title", "process", "pid", "rect", "foreground"}
    assert row["hwnd"] == 222
    assert row["foreground"] is False


def test_list_windows_without_a_filter_uses_the_unfiltered_enumeration(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    monkeypatch.setattr(input_mod, "visible_windows", lambda limit=20: [dict(WINDOW), dict(OTHER)])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WINDOW))
    body = _body(srv.call_tool("list_windows", {"limit": 1}))
    assert body["count"] == 1
    assert body["windows"][0]["hwnd"] == 222
    assert body["windows"][0]["foreground"] is True


def test_list_windows_excludes_our_own_indicator_window(tmp_path, monkeypatch):
    own = {"hwnd": 777, "title": "computeruse-indicator", "process": "python.exe", "pid": 1, "rect": [0, 0, 1920, 1080]}

    class FakeIndicator:
        window_handle = 777

    srv = ComputerUseServer(
        budget=5, ttl_days=1, audit_root=str(tmp_path), log=lambda _m: None, indicator=FakeIndicator()
    )
    srv._runtime_ready = True
    _activate(srv)
    monkeypatch.setattr(input_mod, "visible_windows", lambda limit=20: [dict(own), dict(WINDOW)])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WINDOW))
    body = _body(srv.call_tool("list_windows", {}))
    assert [row["hwnd"] for row in body["windows"]] == [222]


# =========================================================================
# focus_window
# =========================================================================

def test_focus_window_prefers_the_foreground_match_and_reports_before_after(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    _patch_mutate(monkeypatch, srv)
    focus_calls = []
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [dict(WINDOW), dict(OTHER)])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: focus_calls.append(int(hwnd)) or True)
    body = _body(srv.call_tool("focus_window", {"title": "window"}))
    assert focus_calls == [111], "the already-foreground match wins over the larger one"
    assert body["window"]["hwnd"] == 111
    assert body["focus_before"]["hwnd"] == 111 and body["focus_after"]["hwnd"] == 111
    assert body["focused"] is True
    assert body["budget"]["used"] == 1


def test_focus_window_falls_back_to_the_largest_match(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    _patch_mutate(monkeypatch, srv)
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [dict(WINDOW), dict(OTHER)])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: {"hwnd": 999, "title": "elsewhere", "pid": 1, "process": "x", "rect": [0, 0, 1, 1]})
    focus_calls = []
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: focus_calls.append(int(hwnd)) or True)
    body = _body(srv.call_tool("focus_window", {"title": "window"}))
    assert focus_calls == [222]
    assert body["focused"] is False


def test_focus_window_missing_target_is_a_tool_failure(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [])
    with pytest.raises(ToolFailure) as err:
        srv.call_tool("focus_window", {"title": "no such window"})
    assert "window-not-found" in str(err.value)


def test_focus_window_accepts_window_as_the_title_and_is_not_double_wrapped(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    _patch_mutate(monkeypatch, srv)
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    seen = []
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: seen.append(pattern) or [dict(WINDOW)])
    focus_calls = []
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: focus_calls.append(int(hwnd)) or True)
    body = _body(srv.call_tool("focus_window", {"window": "Note"}))
    assert seen == ["Note"]
    assert body["window"]["hwnd"] == 222
    assert focus_calls == [222], "the generic focus+restore wrapper must not undo the tool's own focus"


def test_focus_window_foreground_target_need_not_be_in_the_match_list(tmp_path, monkeypatch):
    """Foreground-first must not depend on find_windows' 8-result area cap."""
    srv = _server(tmp_path)
    _patch_mutate(monkeypatch, srv)
    tiny = {"hwnd": 555, "title": "Tiny Target window", "process": "x.exe", "pid": 5, "rect": [0, 0, 40, 30]}
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(tiny))
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [])
    focus_calls = []
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: focus_calls.append(int(hwnd)) or True)
    body = _body(srv.call_tool("focus_window", {"title": "Target"}))
    assert body["window"]["hwnd"] == 555
    assert focus_calls == [555]


# =========================================================================
# move
# =========================================================================

def test_move_only_moves_the_pointer_and_never_captures(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    monkeypatch.setattr(
        cu_server.safety, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None},
    )
    positions = iter([{"x": 1, "y": 2}, {"x": 5, "y": 6}])
    monkeypatch.setattr(input_mod, "cursor_pos", lambda: next(positions))
    moves = []
    monkeypatch.setattr(input_mod, "move_to", lambda x, y: moves.append((x, y)))
    srv._shot = lambda *a, **k: (_ for _ in ()).throw(AssertionError("move must not capture"))
    body = _body(srv.call_tool("move", {"x": 5, "y": 6}))
    assert moves == [(5, 6)]
    assert body["cursor_before"] == {"x": 1, "y": 2}
    assert body["cursor_after"] == {"x": 5, "y": 6}
    assert body["moved"] is True
    assert body["budget"]["used"] == 1
    assert body["audit"]


def test_move_refuses_when_the_budget_is_spent_and_does_not_move(tmp_path, monkeypatch):
    srv = _server(tmp_path, budget=1)
    monkeypatch.setattr(
        cu_server.safety, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None},
    )
    positions = [{"x": 0, "y": 0}, {"x": 1, "y": 1}]
    monkeypatch.setattr(input_mod, "cursor_pos", lambda: positions.pop(0))
    moves = []
    monkeypatch.setattr(input_mod, "move_to", lambda x, y: moves.append((x, y)))
    assert _body(srv.call_tool("move", {"x": 1, "y": 1}))["moved"] is True
    body = _body(srv.call_tool("move", {"x": 2, "y": 2}))
    assert body["refused"] == "budget-exhausted"
    assert moves == [(1, 1)]


# =========================================================================
# wait
# =========================================================================

def test_wait_ms_sleeps_and_reports_the_measured_wait(tmp_path):
    body = _body(_server(tmp_path).call_tool("wait", {"ms": 20}))
    assert body["mode"] == "sleep"
    assert body["requested_ms"] == 20
    assert body["waited_ms"] >= 10


def test_wait_polls_until_the_window_appears(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        input_mod, "find_windows",
        lambda pattern, limit=8: calls.append(pattern) or ([] if len(calls) == 1 else [dict(WINDOW)]),
    )
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    body = _body(_server(tmp_path).call_tool("wait", {"window": "Note", "timeout_ms": 1000}))
    assert body["found"] is True
    assert body["polls"] == 2
    assert body["window"]["hwnd"] == 222
    assert body["timeout_ms"] == 1000


def test_wait_times_out_honestly(tmp_path, monkeypatch):
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    body = _body(_server(tmp_path).call_tool("wait", {"window": "Ghost", "timeout_ms": 100}))
    assert body["found"] is False
    assert body["window"] is None
    assert body["waited_ms"] >= 90
    assert "timeout_ms" in body["hint"]


def test_wait_foreground_requires_the_window_to_be_foreground(tmp_path, monkeypatch):
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [dict(WINDOW)])
    foregrounds = [dict(OTHER), dict(WINDOW), dict(WINDOW)]
    monkeypatch.setattr(input_mod, "foreground_window", lambda: foregrounds.pop(0) if foregrounds else dict(WINDOW))
    body = _body(_server(tmp_path).call_tool("wait", {"window": "Note", "timeout_ms": 1000, "foreground": True}))
    assert body["found"] is True
    assert body["polls"] == 2


def test_wait_rejects_both_ms_and_window_and_neither(tmp_path):
    srv = _server(tmp_path)
    with pytest.raises(ToolFailure) as both:
        srv.call_tool("wait", {"window": "Note", "ms": 10})
    assert "not both" in str(both.value)
    with pytest.raises(ToolFailure) as neither:
        srv.call_tool("wait", {})
    assert "pass ms" in str(neither.value)


# =========================================================================
# window: semantics and control_status
# =========================================================================

def test_no_focus_tools_never_resolve_or_focus_the_window(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    monkeypatch.setattr(
        cu_server.safety, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None},
    )
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [dict(WINDOW)])
    monkeypatch.setattr(input_mod, "visible_windows", lambda limit=20: [dict(WINDOW)])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    monkeypatch.setattr(input_mod, "cursor_pos", lambda: {"x": 0, "y": 0})
    monkeypatch.setattr(input_mod, "move_to", lambda x, y: None)
    focus_calls = []
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: focus_calls.append(int(hwnd)) or True)

    srv.call_tool("list_windows", {"window": "Target"})
    srv.call_tool("wait", {"window": "Target", "timeout_ms": 100})
    srv.call_tool("move", {"x": 1, "y": 1, "window": "Target"})
    srv.call_tool("control_status", {"window": "Target"})
    assert focus_calls == []


def test_control_status_adds_cursor_foreground_monitors_and_keeps_indicator(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    monkeypatch.setattr(
        cu_server.safety, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None},
    )
    monkeypatch.setattr(input_mod, "cursor_pos", lambda: {"x": 3, "y": 4})
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WINDOW))
    monkeypatch.setattr(cu_server.capture, "monitors", lambda: [{"x": 0, "y": 0, "w": 1920, "h": 1080}])
    body = _body(srv.call_tool("control_status", {}))
    assert body["cursor"] == {"x": 3, "y": 4}
    assert body["foreground"] == {
        "title": WINDOW["title"], "process": WINDOW["process"], "pid": WINDOW["pid"], "rect": WINDOW["rect"],
    }
    assert body["monitors"] == [{"x": 0, "y": 0, "w": 1920, "h": 1080}]
    assert body["indicator"] is None
    assert body["budget"]["used"] == 0, "control_status must never charge the budget"


def test_read_only_tools_write_no_audit_rows(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [dict(WINDOW)])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    before = srv.audit.total_bytes()
    srv.call_tool("list_windows", {"pattern": "Target"})
    srv.call_tool("wait", {"ms": 0})
    assert srv.audit.total_bytes() == before


# =========================================================================
# Review fixes: contaminated captures, own overlay, pulse target, armed hint
# =========================================================================

class ContaminatedIndicator:
    """Hide mode whose suspend never acks; snapshot carries the timeout count."""

    window_handle = 4242

    def __init__(self):
        # Pre-seeded non-zero so a "cumulative instead of delta" bug cannot hide.
        self.timeouts = 7

    def start(self):
        return self.snapshot()

    def stop(self):
        pass

    def pulse(self, x=None, y=None):
        pass

    def suspend_capture(self):
        self.timeouts += 1
        return False

    def resume_capture(self):
        return False

    def snapshot(self):
        return {
            "enabled": True,
            "running": True,
            "capture_mode": "hide",
            "capture_timeouts": self.timeouts,
            "visible": True,
        }


def _install_contaminated(tmp_path, monkeypatch):
    srv = ComputerUseServer(
        budget=5, ttl_days=1, audit_root=str(tmp_path), log=lambda _m: None, indicator=ContaminatedIndicator()
    )
    srv._runtime_ready = True
    _activate(srv)
    monkeypatch.setattr(
        cu_server.safety, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None},
    )
    monkeypatch.setattr(
        cu_server.safety, "target_elevation",
        lambda x, y, **kw: {"verdict": "ok", "detail": None, "target": None},
    )
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WINDOW))
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: None)
    monkeypatch.setattr(
        cu_server.capture, "grab",
        lambda region=None, display=None: Frame(
            raw=bytes((1, 2, 3, 255)), width=1, height=1, left=0, top=0, sha1="x"
        ),
    )
    return srv


def test_contaminated_capture_suppresses_the_pixel_verdict(tmp_path, monkeypatch):
    srv = _install_contaminated(tmp_path, monkeypatch)
    body = _body(srv.call_tool("click", {"x": 1, "y": 2, "settle_ms": 0}))
    assert body["verdict"] == "capture-contaminated"
    assert body["changed_pixels_pct"] is None
    assert body["baseline_pct"] is None
    assert body["capture_contaminated"] is True
    assert body["capture_timeouts"] == 6
    assert body["capture_reason"] == "timeout"
    assert "指示器边框" in body["hint"]
    assert body["budget"]["used"] == 1
    # Same instance, second action: the count must still be THIS action's delta,
    # not 7 + 12 accumulated.
    second = _body(srv.call_tool("click", {"x": 1, "y": 2, "settle_ms": 0}))
    assert second["capture_timeouts"] == 6


def test_contaminated_screenshot_says_so(tmp_path, monkeypatch):
    srv = _install_contaminated(tmp_path, monkeypatch)
    body = _body(srv.call_tool("screenshot", {}))
    assert body["capture_contaminated"] is True
    assert "指示器边框" in body["capture_note"]
    assert body["capture_timeouts"] == 2
    assert body["capture_reason"] == "timeout"


def test_resolve_window_skips_our_own_overlay(monkeypatch):
    own = {"hwnd": 777, "title": "computeruse-indicator", "process": "python.exe", "pid": 1, "rect": [0, 0, 10, 10]}
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=64: [dict(own), dict(WINDOW)])
    assert cu_server._resolve_window("indicator", exclude_hwnd=777)["hwnd"] == 222


class FiveHwndIndicator:
    """Every overlay window is visible; the server must exclude all five."""

    window_handle = 1
    window_handles = [1, 2, 3, 4, 5]

    def start(self):
        return self.snapshot()

    def stop(self):
        pass

    def pulse(self, x=None, y=None):
        pass

    def suspend_capture(self):
        return True

    def resume_capture(self):
        return True

    def snapshot(self):
        return {
            "enabled": True,
            "running": True,
            "capture_mode": "affinity",
            "capture_timeouts": 0,
            "visible": False,
        }


def _five_hwnd_server(tmp_path):
    server = ComputerUseServer(
        budget=5, ttl_days=1, audit_root=str(tmp_path), log=lambda _m: None, indicator=FiveHwndIndicator()
    )
    server._runtime_ready = True
    _activate(server)
    own_rows = [
        {"hwnd": hwnd, "title": "computeruse-indicator-bottom", "process": "python.exe", "pid": 1, "rect": [0, 0, 10, 10]}
        for hwnd in FiveHwndIndicator.window_handles
    ]
    return server, own_rows


def test_list_windows_excludes_all_five_overlay_windows(tmp_path, monkeypatch):
    server, own_rows = _five_hwnd_server(tmp_path)
    monkeypatch.setattr(input_mod, "visible_windows", lambda limit=20: own_rows + [dict(WINDOW)])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    body = _body(server.call_tool("list_windows", {}))
    assert [row["hwnd"] for row in body["windows"]] == [222]


def test_resolve_focus_and_wait_never_pick_an_overlay_window(tmp_path, monkeypatch):
    server, own_rows = _five_hwnd_server(tmp_path)
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=64: [dict(row) for row in own_rows])
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    with pytest.raises(ToolFailure):
        cu_server._resolve_window("indicator", exclude_hwnds=set(FiveHwndIndicator.window_handles))
    with pytest.raises(ToolFailure):
        server.call_tool("click", {"x": 1, "y": 2, "window": "indicator"})
    with pytest.raises(ToolFailure):
        server.call_tool("focus_window", {"title": "indicator"})
    body = _body(server.call_tool("wait", {"window": "indicator", "timeout_ms": 100}))
    assert body["found"] is False
    assert body["window"] is None


def test_type_text_pulses_at_the_foreground_window_centre(tmp_path, monkeypatch):
    srv = _server(tmp_path)
    _patch_mutate(monkeypatch, srv)
    pulses = []
    srv._indicate = lambda xy=None: pulses.append(xy)
    monkeypatch.setattr(input_mod, "type_text_focused", lambda text, interval=0, should_stop=None: {"path": "wm_char"})
    body = _body(srv.call_tool("type_text", {"text": "hi", "expect_title": "Target"}))
    assert body["ok"] is True
    assert pulses == [(210, 170)], "WINDOW.rect [10,20,410,320] -> centre"


def test_focus_and_wait_ask_for_64_matches(tmp_path, monkeypatch):
    limits = []
    monkeypatch.setattr(
        input_mod, "find_windows",
        lambda pattern, limit=8: limits.append(limit) or [dict(WINDOW)],
    )
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(OTHER))
    srv = _server(tmp_path)
    srv._mutate = lambda **kwargs: {"ok": True}
    srv._focus_window({"title": "Targ"})
    srv._wait({"window": "Targ", "timeout_ms": 100})
    assert limits == [64, 64]


def test_panic_refusal_hint_names_the_hotkey_that_actually_armed(tmp_path):
    srv = _server(tmp_path)
    srv.panic.combo = "Ctrl+Alt+Shift+F11"
    srv.panic.state = "user"
    body = _body(srv.call_tool("click", {"x": 1, "y": 2}))
    assert body["refused"] == "user-took-control"
    assert "Ctrl+Alt+Shift+F11" in body["hint"]
    assert "F12" not in body["hint"]
