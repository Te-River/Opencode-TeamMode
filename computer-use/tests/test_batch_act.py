"""P2-A: `act` controlled short-batch tool (final 17-tool surface)."""

from __future__ import annotations

import hashlib
import json
import time

import pytest
from PIL import Image

from computeruse import audit as audit_mod
from computeruse import capture as capture_mod
from computeruse import capture_backend as cb
from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse import server as cu_server
from computeruse import uia as uia_mod
from computeruse.capture import Frame, ImageLedger
from computeruse.server import ComputerUseServer, ToolFailure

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


class _FakeFilter:
    def start_session_filter(self):
        return {"ok": True, "enabled": False, "backend": "fake", "capture_mode": "off",
                "style": "aurora-tint", "affinity": None}

    def hide_session_filter(self):
        return {"ok": True, "hidden": True}

    def status(self):
        return {"enabled": False, "backend": "fake", "capture_mode": "off",
                "style": "aurora-tint", "affinity": None, "probe": None}


def _make_server(tmp_path, monkeypatch, *, budget=0, image_ledger=None):
    srv = ComputerUseServer(
        budget=budget,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
        log=lambda _m: None,
        indicator=None,
        filter_backend=_FakeFilter(),
        shared=True,
        image_ledger=image_ledger if image_ledger is not None else ImageLedger(),
    )
    srv._runtime_ready = True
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
    monkeypatch.setattr(
        input_mod, "find_windows",
        lambda pattern, limit=8: (
            [dict(WIN)] if str(pattern).casefold() in WIN["title"].casefold() else []
        ),
    )
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: True)
    monkeypatch.setattr(input_mod, "window_rect", lambda hwnd: [0, 0, 800, 600])
    monkeypatch.setattr(input_mod, "window_at_skip_own", lambda x, y, own=None: dict(WIN))
    monkeypatch.setattr(input_mod, "root_window", lambda hwnd: int(hwnd or 0))
    monkeypatch.setattr(input_mod, "cursor_pos", lambda: {"x": 1, "y": 2})
    monkeypatch.setattr(input_mod, "move_to", lambda x, y: None)
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: None)
    monkeypatch.setattr(input_mod, "scroll", lambda *a, **k: None)
    monkeypatch.setattr(
        input_mod, "drag",
        lambda *a, **k: {"steps_sent": 1, "total_steps": 1, "interrupted": False},
    )
    monkeypatch.setattr(
        input_mod, "press",
        lambda *a, **k: {"keys_sent": 1, "total": 1, "interrupted": False},
    )
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: {"method": "wm-char", "control": 1, "control_class": "Edit",
                         "chars": len(a[0]) if a else 0, "failed_at": None, "error": None},
    )
    monkeypatch.setattr(cb, "visible_window_rect", lambda hwnd: [0, 0, 800, 600])
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [dict(_TARGET_Z)])
    monkeypatch.setattr(
        capture_mod, "virtual_screen", lambda: {"x": 0, "y": 0, "w": 800, "h": 600}
    )
    monkeypatch.setattr(
        "computeruse.dpi.dpi_report",
        lambda: {"scale": 1.0, "dpi": 96, "dpi_aware": True, "method": "test"},
    )
    image = Image.new("RGB", (800, 600), (10, 20, 30))
    raw = image.tobytes()
    frame = Frame(
        raw=raw, width=800, height=600, left=0, top=0,
        sha1=hashlib.sha1(raw).hexdigest(), image=image,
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


def _action_rows(srv):
    return [r for r in _rows(srv) if r.get("action") not in ("session-start", "session-stop")]


def _click_step(**extra):
    return {"tool": "click", "args": {"x": 5, "y": 6, "settle_ms": 0, **extra}}


# =========================================================================
# Schema / whitelist / terminal surface
# =========================================================================


def test_act_schema_shape_whitelist_and_surface():
    spec = next(t for t in cu_server.TOOL_SPECS if t["name"] == "act")
    schema = spec["inputSchema"]
    assert schema["required"] == ["steps"]
    steps = schema["properties"]["steps"]
    assert steps["minItems"] == 1 and steps["maxItems"] == cu_server.ACT_MAX_STEPS == 16
    item = steps["items"]
    assert item["required"] == ["tool", "args"]
    assert item["additionalProperties"] is False
    assert item["properties"]["tool"]["enum"] == list(cu_server.ACT_SUB_TOOLS)
    assert set(cu_server.ACT_SUB_TOOLS) == {
        "click", "click_element", "type_text", "key", "scroll",
        "set_value", "focus_window", "move", "wait",
    }
    props = schema["properties"]
    assert props["include_image"]["default"] is True
    assert props["max_width"]["default"] == 1280
    assert "dry_run" not in props and "window" not in props and "expect_after" not in props
    assert "act" in cu_server.COMPOSITE


def test_act_static_invalid_step_rejects_whole_batch(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    clicks = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    rows_before = len(_rows(srv))

    def expect_reject(args, *needles):
        with pytest.raises(ToolFailure) as exc:
            srv.call_tool("act", args)
        text = str(exc.value)
        for needle in needles:
            assert needle in text, (needle, text)
        assert clicks == [], "static reject must execute zero steps"
        assert srv.budget.used == 0
        assert len(_rows(srv)) == rows_before, "static reject writes no action audit row"

    # step 1 invalid args after a valid step 0: whole batch still zero actions
    expect_reject(
        {"steps": [_click_step(), {"tool": "click", "args": {"x": 1}}]},
        "step 1", "required",
    )
    expect_reject(
        {"steps": [_click_step(), {"tool": "click", "args": {"x": 1, "y": 2, "bogus": 3}}]},
        "step 1", "unknown field",
    )
    expect_reject({"steps": [{"tool": "drag", "args": {"from": [1, 2], "to": [3, 4]}}]},
                  "steps[0].tool")
    expect_reject({"steps": [{"tool": "act", "args": {"steps": []}}]}, "steps[0].tool")
    expect_reject(
        {"steps": [_click_step(), {"tool": "wait", "args": {"ms": 2001}}]},
        "step 1 (wait)", "2000",
    )
    expect_reject(
        {"steps": [{"tool": "wait", "args": {"window": "Notepad", "timeout_ms": 100}}]},
        "step 0 (wait)", "polling",
    )
    expect_reject({"steps": [{"tool": "wait", "args": {}}]}, "step 0 (wait)", "ms")
    expect_reject(
        {"steps": [_click_step(dry_run=True)]}, "step 0 (click)", "dry_run",
    )
    expect_reject(
        {"steps": [_click_step(dry_run=False)]}, "step 0 (click)", "dry_run",
    )
    expect_reject(
        {"steps": [_click_step(), {"tool": "key", "args": {
            "keys": "ctrl+notakey", "expect_title": "Target"}}]},
        "step 1 (key)", "invalid keys",
    )
    expect_reject(
        {"steps": [_click_step(), {"tool": "key", "args": {
            "keys": "ctrl+alt+shift+f7", "expect_title": "Target"}}]},
        "step 1 (key)", "reserved hotkey",
    )
    expect_reject({"steps": [_click_step()] * 17}, "<= 16")
    expect_reject({"steps": []}, ">= 1")
    srv.call_tool("stop", {})


def test_act_wait_2000_is_allowed_inside_batch(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    slept = []
    # P4: the wait sleep is cancel-aware (`_wait_on(stop_event, seconds)`),
    # not a raw time.sleep — record the requested seconds at that seam.
    monkeypatch.setattr(
        cu_server.ComputerUseServer,
        "_wait_on",
        staticmethod(lambda cancel_event, seconds: slept.append(seconds) or False),
    )
    body = _body(srv.call_tool("act", {
        "steps": [{"tool": "wait", "args": {"ms": 2000}}],
        "include_image": False,
    }))
    assert body["completed"] is True
    assert body["results"][0]["status"] == "ok"
    assert body["results"][0]["result"]["requested_ms"] == 2000
    assert 2.0 in slept
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_act_session_not_started_and_no_dry_run_param(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    refused = _body(srv.call_tool("act", {"steps": [_click_step()]}))
    assert refused["ok"] is False and refused["refused"] == "session-not-started"
    assert "results" not in refused
    srv.call_tool("start", {})
    with pytest.raises(ToolFailure) as exc:
        srv.call_tool("act", {"steps": [_click_step()], "dry_run": True})
    assert "dry_run" in str(exc.value)
    # outer gate: an observer session cannot run a batch
    srv.session.role = "observer"
    denied = _body(srv.call_tool("act", {"steps": [_click_step()]}))
    assert denied["refused"] == "controller-busy"
    srv.session.role = "controller"
    srv.call_tool("stop", {})


# =========================================================================
# Sequential execution + stop conditions
# =========================================================================


def test_act_runs_steps_sequentially_and_returns_results(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    order = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: order.append("click"))
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: order.append("type") or {
            "method": "wm-char", "chars": len(a[0]) if a else 0,
            "control": 1, "control_class": "Edit", "failed_at": None, "error": None,
        },
    )
    monkeypatch.setattr(
        input_mod, "press",
        lambda *a, **k: order.append("press") or {"keys_sent": 1, "total": 1, "interrupted": False},
    )
    steps = [
        _click_step(),
        {"tool": "type_text", "args": {"text": "hi", "expect_title": "Target"}},
        {"tool": "key", "args": {"keys": "Return", "expect_title": "Target"}},
        {"tool": "wait", "args": {"ms": 0}},
    ]
    result = srv.call_tool("act", {"steps": steps})
    body = _body(result)
    assert order == ["click", "type", "press"]
    assert body["ok"] is True and body["completed"] is True
    assert body["stopped_at"] is None and body["stop_reason"] is None
    assert body["total_steps"] == 4 and body["executed_steps"] == 4
    assert body["skipped_steps"] == 0
    assert len(body["results"]) == len(steps)
    assert [r["index"] for r in body["results"]] == [0, 1, 2, 3]
    assert all(r["status"] == "ok" for r in body["results"])
    first = body["results"][0]["result"]
    assert first["action_id"].startswith("a")
    assert first["verdict"] in ("changed", "no-observable-change")
    assert first["postcondition"] == "n/a"
    assert body["results"][1]["result"]["delivery"]["method"] == "wm-char"
    assert body["results"][3]["result"]["mode"] == "sleep"
    # budget: only the 3 mutating sub-steps charged; act itself charges nothing
    assert srv.budget.used == 3
    assert body["budget"]["used"] == 3
    # auto screenshot after the batch
    shot = body["screenshot"]
    assert shot["ok"] is True and shot["coord_map"] and shot["path"]
    assert any(b.get("type") == "image" for b in result["content"])
    srv.call_tool("stop", {})


def test_act_stops_on_refusal_and_skips_rest(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    clicks, typed = [], []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 1},
    )
    steps = [
        _click_step(),
        {"tool": "type_text", "args": {"text": "x", "expect_title": "Other Window"}},
        _click_step(),
    ]
    body = _body(srv.call_tool("act", {"steps": steps, "include_image": False}))
    assert body["ok"] is False
    assert body["completed"] is False
    assert body["stopped_at"] == 1
    assert body["stop_reason"] == "refused:focus-mismatch"
    assert len(body["results"]) == 3
    assert body["results"][0]["status"] == "ok"
    assert body["results"][1]["status"] == "refused"
    assert body["results"][1]["result"]["refused"] == "focus-mismatch"
    assert body["results"][2]["status"] == "skipped"
    assert body["results"][2]["skipped_reason"] == (
        "not-executed: earlier step stopped (refused:focus-mismatch)"
    )
    assert body["executed_steps"] == 2 and body["skipped_steps"] == 1
    assert clicks == [(5, 6, "left", 1, [])] and typed == []
    assert srv.budget.used == 1
    assert "批次" in body["hint"]
    srv.call_tool("stop", {})


def test_act_stops_on_tool_failure_error(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    clicks = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    steps = [
        _click_step(),
        {"tool": "focus_window", "args": {"title": "NoSuchWindow"}},
        _click_step(),
    ]
    body = _body(srv.call_tool("act", {"steps": steps, "include_image": False}))
    assert body["completed"] is False
    assert body["stopped_at"] == 1 and body["stop_reason"] == "error"
    assert body["results"][1]["status"] == "error"
    assert body["results"][1]["result"]["isError"] is True
    assert "window-not-found" in body["results"][1]["result"]["error"]
    assert body["results"][2]["status"] == "skipped"
    assert "(error)" in body["results"][2]["skipped_reason"]
    assert len(clicks) == 1 and srv.budget.used == 1
    srv.call_tool("stop", {})


def test_act_stops_on_user_interrupt(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    clicks = []
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: {
            "method": "wm-char-interrupted", "control": 1, "control_class": "Edit",
            "chars": 5, "failed_at": None, "error": None, "interrupted": True,
        },
    )
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    steps = [
        {"tool": "type_text", "args": {"text": "abcdefgh", "expect_title": "Target"}},
        _click_step(),
    ]
    body = _body(srv.call_tool("act", {"steps": steps, "include_image": False}))
    assert body["completed"] is False
    assert body["stopped_at"] == 0
    assert body["stop_reason"] == "interrupted:user-input"
    assert body["results"][0]["status"] == "error"
    assert body["results"][0]["result"]["interrupted"] == "user-input"
    assert body["results"][1]["status"] == "skipped"
    assert clicks == []
    srv.call_tool("stop", {})


def test_act_stops_on_expect_after_fail_but_continues_on_unknown(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    clicks = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    fail_step = _click_step(expect_after={"element_exists": {"role": "button", "name": "Nope"}})
    unknown_step = _click_step(expect_after={"element_exists": {"role": "button", "name": "Busy"}})

    monkeypatch.setattr(
        uia_mod, "find_elements",
        lambda root, **kw: (
            {"uia_available": True, "found": False, "count": 0}
            if kw.get("name") == "Nope"
            else {"uia_available": False, "found": None, "reason": "comtypes-unavailable"}
        ),
    )
    stopped = _body(srv.call_tool("act", {
        "steps": [fail_step, _click_step()], "include_image": False,
    }))
    assert stopped["completed"] is False
    assert stopped["stopped_at"] == 0 and stopped["stop_reason"] == "postcondition-fail"
    assert stopped["results"][0]["status"] == "ok"
    assert stopped["results"][0]["result"]["postcondition"] == "fail"
    assert stopped["results"][1]["status"] == "skipped"
    assert len(clicks) == 1

    clicks.clear()
    continued = _body(srv.call_tool("act", {
        "steps": [unknown_step, _click_step()], "include_image": False,
    }))
    assert continued["completed"] is True
    assert continued["stop_reason"] is None
    assert continued["results"][0]["status"] == "ok"
    assert continued["results"][0]["result"]["postcondition"] == "unknown"
    assert continued["results"][1]["status"] == "ok"
    assert len(clicks) == 2
    srv.call_tool("stop", {})


def test_act_stops_when_session_stop_event_is_set(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})

    def stop_during_click(*a, **k):
        srv.session.stop_event.set()

    monkeypatch.setattr(input_mod, "click", stop_during_click)
    raw = srv.call_tool("act", {
        "steps": [_click_step(), _click_step()], "include_image": False,
    })
    body = _body(raw)
    assert body["ok"] is False and body["completed"] is False
    assert body["stopped_at"] == 0 and body["stop_reason"] == "session-stopped"
    assert body["results"][0]["status"] == "ok"
    assert body["results"][1]["status"] == "skipped"
    assert "(session-stopped)" in body["results"][1]["skipped_reason"]
    assert body["screenshot"] == {"ok": False, "skipped": "session-stopped"}
    assert len(raw["content"]) == 1, "no image block for a skipped screenshot"
    rows = _action_rows(srv)
    assert not any(r.get("action") == "screenshot" for r in rows), (
        "a session-stopped batch must not write a screenshot audit row"
    )
    shots_dir = srv.audit.action_dir / "shots"
    assert not list(shots_dir.glob("*.png")) if shots_dir.exists() else True

    # stop_event already set before the batch: zero steps execute, no screenshot
    srv.session.stop_event = __import__("threading").Event()
    srv.session.stop_event.set()
    before_used = srv.budget.used
    body2 = _body(srv.call_tool("act", {
        "steps": [{"tool": "wait", "args": {"ms": 0}}, _click_step()],
        "include_image": False,
    }))
    assert body2["ok"] is False and body2["completed"] is False
    assert body2["executed_steps"] == 0 and body2["skipped_steps"] == 2
    assert body2["stopped_at"] == 0 and body2["stop_reason"] == "session-stopped"
    assert body2["screenshot"] == {"ok": False, "skipped": "session-stopped"}
    assert all(r["status"] == "skipped" for r in body2["results"])
    assert not any(r.get("action") == "screenshot" for r in _action_rows(srv))
    assert srv.budget.used == before_used
    srv.session.stop_event = __import__("threading").Event()
    srv.call_tool("stop", {})


def test_act_budget_charged_only_by_substeps(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch, budget=2)
    srv.call_tool("start", {})
    body = _body(srv.call_tool("act", {
        "steps": [_click_step(), _click_step(), _click_step()],
        "include_image": False,
    }))
    assert body["completed"] is False
    assert body["results"][0]["status"] == "ok"
    assert body["results"][1]["status"] == "ok"
    assert body["results"][2]["status"] == "refused"
    assert body["results"][2]["result"]["refused"] == "budget-exhausted"
    assert body["stop_reason"] == "refused:budget-exhausted"
    assert srv.budget.used == 2
    assert body["budget"]["used"] == 2
    srv.call_tool("stop", {})

    unlimited = _make_server(tmp_path / "u", monkeypatch, budget=0)
    unlimited.call_tool("start", {})
    u = _body(unlimited.call_tool("act", {
        "steps": [_click_step(), _click_step()], "include_image": False,
    }))
    assert u["completed"] is True
    assert unlimited.budget.used == 2, "act must not charge the budget itself"
    unlimited.call_tool("stop", {})


def test_act_wall_time_budget_skips_remaining_steps(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    clicks = []
    monkeypatch.setattr(cu_server, "ACT_BATCH_WALL_BUDGET_S", 0.02)

    def slow_click(*a, **k):
        time.sleep(0.06)
        clicks.append(a)

    monkeypatch.setattr(input_mod, "click", slow_click)
    body = _body(srv.call_tool("act", {
        "steps": [_click_step(), _click_step(), {"tool": "wait", "args": {"ms": 0}}],
        "include_image": False,
    }))
    assert body["ok"] is False and body["completed"] is False
    assert body["stop_reason"] == "batch-time-budget"
    assert body["stopped_at"] == 1
    assert body["results"][0]["status"] == "ok"
    assert len(clicks) == 1
    assert body["results"][1]["status"] == "skipped"
    assert "batch-time-budget" in body["results"][1]["skipped_reason"]
    assert body["results"][2]["status"] == "skipped"
    assert body["executed_steps"] == 1 and body["skipped_steps"] == 2
    assert body["screenshot"]["ok"] is True  # not session-stopped: screenshot still runs
    srv.call_tool("stop", {})


def test_act_classify_error_without_reason_falls_back_to_error(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    mcp = {"content": [{"type": "text", "text": json.dumps({"ok": False})}], "isError": False}
    entry, reason = srv._classify_batch_step(0, "click", {}, mcp, None)
    assert entry["status"] == "error" and reason == "error"
    mcp2 = {
        "content": [{"type": "text", "text": json.dumps({"ok": True, "postcondition": "fail"})}],
        "isError": False,
    }
    entry2, reason2 = srv._classify_batch_step(
        0, "click", {"expect_after": {"window_title_contains": "x"}}, mcp2, None
    )
    assert entry2["status"] == "ok" and reason2 == "postcondition-fail"


# =========================================================================
# Audit batch linkage
# =========================================================================


def test_act_audit_batch_id_step_index_and_summary(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    first = _body(srv.call_tool("act", {
        "steps": [_click_step(), {"tool": "wait", "args": {"ms": 0}}],
        "include_image": False,
    }))
    assert first["batch_id"] == "b000001"
    rows = _action_rows(srv)
    step_rows = [r for r in rows if r.get("batch_id") == "b000001" and "step_index" in r]
    assert len(step_rows) == 1, "wait writes no audit row; only the click is a step row"
    click_row = step_rows[0]
    assert click_row["action"] == "click" and click_row["step_index"] == 0
    assert click_row["action_id"] is not None
    summaries = [r for r in rows if r.get("action") == "act"]
    assert len(summaries) == 1
    summary = summaries[0]
    assert summary["batch_id"] == "b000001"
    assert summary["total_steps"] == 2
    assert summary["executed_steps"] == 2
    assert summary["skipped_steps"] == 0
    assert summary["stop_reason"] is None
    assert isinstance(summary["duration_ms"], int)
    assert "step_index" not in summary
    assert not any(r.get("action") == "wait" for r in rows)
    shot_rows = [
        r for r in rows if r.get("action") == "screenshot" and r.get("batch_id") == "b000001"
    ]
    assert len(shot_rows) == 1, "the trailing screenshot row carries the batch_id"
    assert "step_index" not in shot_rows[0]

    second = _body(srv.call_tool("act", {
        "steps": [_click_step()], "include_image": False,
    }))
    assert second["batch_id"] == "b000002"
    rows2 = [r for r in _action_rows(srv) if r.get("batch_id") == "b000002"]
    assert {r["action"] for r in rows2} == {"click", "act", "screenshot"}
    assert all(r["batch_id"] == "b000002" for r in rows2)
    ids = [r["action_id"] for r in rows2 if r.get("action") == "click"]
    assert ids[0].startswith("a") and ids[0] != click_row["action_id"]
    srv.call_tool("stop", {})


def test_act_refused_step_and_skipped_steps_audit(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    body = _body(srv.call_tool("act", {
        "steps": [
            _click_step(),
            {"tool": "type_text", "args": {"text": "x", "expect_title": "Other"}},
            _click_step(),
        ],
        "include_image": False,
    }))
    batch_id = body["batch_id"]
    rows = [r for r in _action_rows(srv) if r.get("batch_id") == batch_id and "step_index" in r]
    assert [(r["action"], r["step_index"]) for r in rows] == [("click", 0), ("type_text", 1)]
    assert rows[1]["refused"] == "focus-mismatch"
    assert not any(r.get("step_index") == 2 for r in rows), "skipped step writes no row"
    summary = next(r for r in _action_rows(srv) if r.get("action") == "act")
    assert summary["total_steps"] == 3 and summary["executed_steps"] == 2
    assert summary["skipped_steps"] == 1
    assert summary["stop_reason"] == "refused:focus-mismatch"
    srv.call_tool("stop", {})


# =========================================================================
# include_image / screenshot
# =========================================================================


def test_act_include_image_default_dedup_budget_and_off(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    first = srv.call_tool("act", {"steps": [{"tool": "wait", "args": {"ms": 0}}]})
    body = _body(first)
    shot = body["screenshot"]
    assert shot["ok"] is True
    assert shot["path"] and shot["coord_map"] and "image" in shot
    assert any(b.get("type") == "image" for b in first["content"])
    assert len(first["content"]) == 2  # text + image block
    assert srv.images.snapshot()["attached"] == 1

    # same frame -> repeat-frame dedup: no attachment, path + coord_map stay
    second = srv.call_tool("act", {"steps": [{"tool": "wait", "args": {"ms": 0}}]})
    body2 = _body(second)
    assert body2["screenshot"]["image_omitted_reason"] == "repeat-frame"
    assert body2["screenshot"]["path"] and body2["screenshot"]["coord_map"]
    assert not any(b.get("type") == "image" for b in second["content"])
    assert len(second["content"]) == 1
    assert srv.images.snapshot()["attached"] == 1

    # include_image false on a FRESH server/ledger (no repeat-frame dedup in
    # play): screenshot is taken, but no image is encoded/attached/charged
    off_srv = _make_server(tmp_path / "off", monkeypatch)
    off_srv.call_tool("start", {})
    attached_before = off_srv.images.snapshot()["attached"]
    off = off_srv.call_tool("act", {
        "steps": [{"tool": "wait", "args": {"ms": 0}}], "include_image": False,
    })
    body3 = _body(off)
    assert body3["screenshot"]["ok"] is True and body3["screenshot"]["coord_map"]
    assert body3["screenshot"]["path"]
    assert "image" not in body3["screenshot"]
    assert "image_omitted_reason" not in body3["screenshot"]
    assert not any(b.get("type") == "image" for b in off["content"])
    assert off_srv.images.snapshot()["attached"] == attached_before == 0
    off_srv.call_tool("stop", {})
    srv.call_tool("stop", {})

    # per-session image budget: omitted with reason "budget", PNG path still given
    tiny = _make_server(tmp_path / "tiny", monkeypatch, image_ledger=ImageLedger(budget_bytes=1))
    tiny.call_tool("start", {})
    budget_resp = tiny.call_tool("act", {"steps": [{"tool": "wait", "args": {"ms": 0}}]})
    budget_body = _body(budget_resp)
    assert budget_body["screenshot"]["image_omitted_reason"] == "budget"
    assert budget_body["screenshot"]["path"]
    assert not any(b.get("type") == "image" for b in budget_resp["content"])
    tiny.call_tool("stop", {})


def test_act_refusal_and_live_redact_nested_step_args(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    secret_text = "SECRET-PW-123"
    secret_title = "My Bank - Login"
    secret_eq = "S3CRET-EQ-999"
    steps = [
        {"tool": "type_text", "args": {"text": secret_text, "expect_title": secret_title}},
        {"tool": "click", "args": {
            "x": 1, "y": 2, "window": secret_title,
            "expect_after": {"element_value": {"ref": "e1", "equals": secret_eq}},
        }},
        {"tool": "wait", "args": {"ms": 0}},
    ]
    refused = srv.call_tool("act", {"steps": steps})
    body = _body(refused)
    assert body["refused"] == "session-not-started"
    echo = body["args_echo"]["steps"]
    assert [s["tool"] for s in echo] == ["type_text", "click", "wait"]
    assert "text" not in echo[0]["args"] and "expect_title" not in echo[0]["args"]
    assert echo[0]["args"]["text_len"] == len(secret_text)
    assert echo[0]["args"]["text_sha1_8"] == audit_mod.sha1_8(secret_text)
    assert echo[0]["args"]["expect_title_len"] == len(secret_title)
    assert echo[0]["args"]["expect_title_sha1_8"] == audit_mod.sha1_8(secret_title)
    assert "window" not in echo[1]["args"]
    assert echo[1]["args"]["window_len"] == len(secret_title)
    elem = echo[1]["args"]["expect_after"]["element_value"]
    assert "equals" not in elem and elem["equals_len"] == len(secret_eq)
    assert elem["equals_sha1_8"] == audit_mod.sha1_8(secret_eq)
    blob = json.dumps(body, ensure_ascii=False) + srv.audit.rows_file.read_text(encoding="utf-8")
    for secret in (secret_text, secret_title, secret_eq):
        assert secret not in blob, f"secret leaked in refusal reply/audit: {secret!r}"
    assert audit_mod.redact_args("act", {"steps": steps}) == body["args_echo"]

    # live run with a secret type_text body: results + audit still leak nothing
    srv.call_tool("start", {})
    live_steps = [
        {"tool": "type_text", "args": {"text": secret_text, "expect_title": "Target"}},
        {"tool": "click", "args": {
            "x": 5, "y": 6, "settle_ms": 0,
            "expect_after": {"element_value": {"ref": "e1", "equals": secret_eq}},
        }},
    ]
    live = srv.call_tool("act", {"steps": live_steps, "include_image": False})
    live_blob = json.dumps(_body(live), ensure_ascii=False) + srv.audit.rows_file.read_text(
        encoding="utf-8"
    )
    assert secret_text not in live_blob and secret_eq not in live_blob
    srv.call_tool("stop", {})


# =========================================================================
# UIA sub-steps inside act
# =========================================================================


def test_act_runs_click_element_and_set_value_steps(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    state = {
        "enabled": True, "control_type": 50004, "automation_id": "edit", "focused": False,
        "offscreen": False, "is_password": False, "rect": [100, 100, 200, 130], "class": "Edit",
    }
    monkeypatch.setattr(
        uia_mod, "prepare_click_element",
        lambda *a, **k: {
            "state": dict(state), "mode": "pattern", "pattern": {
                "pattern_used": "invoke", "delivery_method": "uia-invoke", "action": "invoke"},
            "center": None, "rect": [100, 100, 200, 130], "offscreen": False,
            "tree_changed": None, "target_identity_preserved": None,
        },
    )
    monkeypatch.setattr(
        uia_mod, "execute_pattern_click",
        lambda *a, **k: {
            "delivery": {"method": "uia-invoke", "pattern_used": "invoke",
                         "pattern_action": "invoke"},
            "element_after": {"enabled": True, "focused": False},
        },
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
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50004, automation_id="edit")
    body = _body(srv.call_tool("act", {
        "steps": [
            {"tool": "click_element", "args": {"ref": ref, "settle_ms": 0}},
            {"tool": "set_value", "args": {"ref": ref, "text": "hi"}},
        ],
        "include_image": False,
    }))
    assert body["completed"] is True
    assert body["results"][0]["status"] == "ok"
    assert body["results"][0]["result"]["delivery"]["method"] == "uia-invoke"
    assert body["results"][1]["status"] == "ok"
    assert body["results"][1]["result"]["delivery"]["method"] == "uia-value"
    assert body["results"][1]["result"]["value_matches"] is True
    assert srv.budget.used == 2
    srv.call_tool("stop", {})
