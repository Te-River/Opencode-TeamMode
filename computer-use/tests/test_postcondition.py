"""P2-B: structured postconditions (`expect_after`) + `changed_regions`."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from computeruse import audit as audit_mod
from computeruse import capture as capture_mod
from computeruse import capture_backend as cb
from computeruse import diff as diff_mod
from computeruse import input as input_mod
from computeruse import postcondition as postcondition_mod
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


class _FakeFilter:
    def start_session_filter(self):
        return {"ok": True, "enabled": False, "backend": "fake", "capture_mode": "off",
                "style": "aurora-tint", "affinity": None}

    def hide_session_filter(self):
        return {"ok": True, "hidden": True}

    def status(self):
        return {"enabled": False, "backend": "fake", "capture_mode": "off",
                "style": "aurora-tint", "affinity": None, "probe": None}


def _frame_from(image):
    return Frame(
        raw=image.tobytes(),
        width=image.width,
        height=image.height,
        left=0,
        top=0,
        sha1=hashlib.sha1(image.tobytes()).hexdigest(),
        image=image,
    )


def _make_server(tmp_path, monkeypatch, *, budget=0):
    srv = ComputerUseServer(
        budget=budget,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
        log=lambda _m: None,
        indicator=None,
        filter_backend=_FakeFilter(),
        shared=True,
        image_ledger=ImageLedger(),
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
            [dict(WIN)]
            if str(pattern).casefold() in WIN["title"].casefold()
            else []
        ),
    )
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: True)
    monkeypatch.setattr(input_mod, "window_rect", lambda hwnd: [0, 0, 800, 600])
    monkeypatch.setattr(
        input_mod, "window_at_skip_own",
        lambda x, y, own=None: dict(WIN),
    )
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
    frame = _frame_from(image)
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
# Schema + pure postcondition rules
# =========================================================================


def test_expect_after_schema_only_on_the_nine_mutating_tools():
    mutating = {
        "click", "type_text", "key", "scroll", "drag", "focus_window",
        "move", "click_element", "set_value",
    }
    assert cu_server.MUTATING == mutating
    for spec in cu_server.TOOL_SPECS:
        name = spec["name"]
        props = spec["inputSchema"]["properties"]
        if name in mutating:
            assert "expect_after" in props, name
            schema = props["expect_after"]
            for key in ("window_title_contains", "foreground_title_contains",
                        "element_exists", "element_value"):
                assert key in schema["properties"], (name, key)
        else:
            assert "expect_after" not in props, name
    click_schema = next(t for t in cu_server.TOOL_SPECS if t["name"] == "click")["inputSchema"]
    assert cu_server.validate(
        click_schema,
        {"x": 1, "y": 2, "expect_after": {
            "window_title_contains": "A",
            "foreground_title_contains": "B",
            "element_exists": {"role": "button", "name": "Save", "ref": "e1"},
            "element_value": {"ref": "e1", "equals": "hello"},
        }},
    ) == []
    assert cu_server.validate(click_schema, {"x": 1, "y": 2, "expect_after": {"bogus": 1}}) != []
    assert cu_server.validate(
        click_schema, {"x": 1, "y": 2, "expect_after": {"element_value": {"ref": "e1"}}}
    ) != []


def _probes(**overrides):
    base = {
        "find_windows": lambda needle: [{"title": "Target - Notepad"}],
        "foreground_window": lambda: {"title": "Target - Notepad", "process": "notepad.exe"},
        "probe_runtime_alive": lambda ref: {"uia_available": True, "found": True, "reason": None},
        "find_elements": lambda role, name: {
            "uia_available": True, "found": True, "count": 1, "reason": None,
        },
        "read_element_value": lambda ref: {
            "uia_available": True, "available": True, "is_password": False,
            "value": "hello", "reason": None,
        },
    }
    base.update(overrides)
    return base


def test_postcondition_pure_summary_and_redaction_rules():
    assert postcondition_mod.evaluate(None, {}) == ("n/a", [])
    assert postcondition_mod.evaluate({}, _probes()) == ("unknown", [])
    assert postcondition_mod.summarize([]) == "unknown"
    assert postcondition_mod.summarize([{"ok": True}, {"ok": None}]) == "unknown"
    assert postcondition_mod.summarize([{"ok": True}, {"ok": False}]) == "fail"

    ok_result = {
        "window_title_contains": "Target",
        "foreground_title_contains": "Notepad",
        "element_exists": {"role": "button", "name": "Save"},
        "element_value": {"ref": "e1", "equals": "hello"},
    }
    result, checks = postcondition_mod.evaluate(ok_result, _probes())
    assert result == "pass"
    assert [c["name"] for c in checks] == [
        "window_title_contains", "foreground_title_contains", "element_exists", "element_value",
    ]
    assert all(c["ok"] is True for c in checks)
    blob = json.dumps(checks, ensure_ascii=False)
    assert "hello" not in blob and "Save" not in blob and "Target" not in blob
    ev = checks[3]["evidence"]
    assert ev["equals_len"] == 5
    assert ev["equals_sha1_8"] == audit_mod.sha1_8("hello")

    # any false -> fail; unknown mixed with false still fail
    fail_spec = {"element_exists": {"role": "button"}}
    result, checks = postcondition_mod.evaluate(
        fail_spec,
        _probes(find_elements=lambda role, name: {"uia_available": True, "found": False, "count": 0}),
    )
    assert result == "fail" and checks[0]["ok"] is False

    # "not seen in a truncated walk" is unknown, never fail
    result, checks = postcondition_mod.evaluate(
        {"element_exists": {"role": "button"}},
        _probes(find_elements=lambda role, name: {
            "uia_available": True, "found": False, "count": 0, "truncated": True,
        }),
    )
    assert result == "unknown" and checks[0]["ok"] is None
    assert checks[0]["evidence"]["truncated"] is True
    assert checks[0]["evidence"]["reason"] == "search-truncated"

    # raising probes -> unknown (never pass)
    result, checks = postcondition_mod.evaluate(
        {"window_title_contains": "A", "foreground_title_contains": "B"},
        _probes(
            find_windows=lambda needle: (_ for _ in ()).throw(RuntimeError("boom title")),
            foreground_window=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
        ),
    )
    assert result == "unknown"
    assert all(c["ok"] is None for c in checks)
    assert "boom title" not in json.dumps(checks)

    # password / unreadable element_value -> unknown
    result, checks = postcondition_mod.evaluate(
        {"element_value": {"ref": "e1", "equals": "secret"}},
        _probes(read_element_value=lambda ref: {
            "uia_available": True, "available": False, "is_password": True,
            "value": None, "reason": "password-field",
        }),
    )
    assert result == "unknown" and checks[0]["ok"] is None
    assert checks[0]["evidence"]["is_password"] is True
    assert "secret" not in json.dumps(checks)
    result, checks = postcondition_mod.evaluate(
        {"element_value": {"ref": "e1", "equals": "secret"}},
        _probes(read_element_value=lambda ref: {
            "uia_available": False, "available": False, "is_password": None,
            "value": None, "reason": "uia-timeout",
        }),
    )
    assert result == "unknown" and checks[0]["ok"] is None


# =========================================================================
# Server-level expect_after
# =========================================================================


def test_window_and_foreground_title_checks_pass_fail_unknown(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    click = {"x": 5, "y": 6, "settle_ms": 0}

    ok = _body(srv.call_tool("click", {
        **click,
        "expect_after": {
            "window_title_contains": "Target",
            "foreground_title_contains": "Notepad",
        },
    }))
    assert ok["postcondition"] == "pass"
    assert [c["ok"] for c in ok["checks"]] == [True, True]
    row = _rows(srv)[-1]
    assert row["postcondition"] == "pass" and len(row["checks"]) == 2

    fail = _body(srv.call_tool("click", {
        **click,
        "expect_after": {
            "window_title_contains": "Missing",
            "foreground_title_contains": "Chrome",
        },
    }))
    assert fail["postcondition"] == "fail"
    assert [c["ok"] for c in fail["checks"]] == [False, False]

    # window probe raises -> that check is null -> overall unknown (never pass)
    real_find = input_mod.find_windows
    monkeypatch.setattr(
        input_mod, "find_windows",
        lambda pattern, limit=8: (_ for _ in ()).throw(RuntimeError("enum failed")),
    )
    unknown = _body(srv.call_tool("click", {
        **click,
        "expect_after": {
            "window_title_contains": "Target",
            "foreground_title_contains": "Notepad",
        },
    }))
    assert unknown["postcondition"] == "unknown"
    assert [c["ok"] for c in unknown["checks"]] == [None, True]

    monkeypatch.setattr(input_mod, "find_windows", real_find)
    monkeypatch.setattr(
        input_mod, "foreground_window",
        lambda: (_ for _ in ()).throw(RuntimeError("fg failed")),
    )
    # _mutate reads foreground_window itself, so exercise the foreground probe
    # directly through the evaluator (same probe callable the server passes).
    result, checks = postcondition_mod.evaluate(
        {"foreground_title_contains": "Notepad"},
        {"find_windows": lambda n: [],
         "foreground_window": lambda: (_ for _ in ()).throw(RuntimeError("fg failed"))},
    )
    assert result == "unknown" and checks[0]["ok"] is None
    srv.call_tool("stop", {})


def test_element_exists_role_name_pass_fail_unknown(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    calls = []

    def find_elements(root, *, role=None, name=None, include_offscreen=False):
        calls.append({"root": root, "role": role, "name": name,
                      "include_offscreen": include_offscreen})
        if name == "Missing":
            return {"uia_available": True, "found": False, "count": 0}
        if name == "Deep":
            return {"uia_available": True, "found": False, "count": 0, "truncated": True}
        if name == "Broken":
            return {"uia_available": False, "found": None, "reason": "comtypes-unavailable"}
        return {"uia_available": True, "found": True, "count": 2}

    monkeypatch.setattr(uia_mod, "find_elements", find_elements)
    ok = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_exists": {"role": "button", "name": "Save"}},
    }))
    assert ok["postcondition"] == "pass"
    assert ok["checks"][0]["ok"] is True
    assert ok["checks"][0]["evidence"]["count"] == 2
    assert ok["checks"][0]["evidence"]["role"] == "button"
    assert "Save" not in json.dumps(ok["checks"], ensure_ascii=False)
    assert calls[0]["role"] == "button" and calls[0]["name"] == "Save"
    assert calls[0]["root"]["hwnd"] == HWND
    assert calls[0]["include_offscreen"] is True, "offscreen elements still exist"

    fail = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_exists": {"role": "button", "name": "Missing"}},
    }))
    assert fail["postcondition"] == "fail" and fail["checks"][0]["ok"] is False

    deep = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_exists": {"role": "button", "name": "Deep"}},
    }))
    assert deep["postcondition"] == "unknown"
    assert deep["checks"][0]["ok"] is None
    assert deep["checks"][0]["evidence"]["truncated"] is True
    assert deep["checks"][0]["evidence"]["reason"] == "search-truncated"

    unknown = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_exists": {"role": "button", "name": "Broken"}},
    }))
    assert unknown["postcondition"] == "unknown"
    assert unknown["checks"][0]["ok"] is None
    assert unknown["checks"][0]["evidence"]["uia_available"] is False

    empty = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_exists": {}},
    }))
    assert empty["postcondition"] == "unknown"
    assert empty["checks"][0]["evidence"]["reason"] == "no-criteria"
    srv.call_tool("stop", {})


def test_element_exists_ref_checks_runtime_id_alive(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([7, 8, 9], HWND, control_type=50000, automation_id="ok")
    seen = []

    def probe(win, entry):
        seen.append((dict(win), dict(entry)))
        return {"uia_available": True, "found": True, "reason": None}

    monkeypatch.setattr(uia_mod, "probe_runtime_alive", probe)
    ok = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_exists": {"ref": ref}},
    }))
    assert ok["postcondition"] == "pass"
    assert ok["checks"][0]["evidence"] == {"mode": "ref", "ref": ref, "found": True}
    assert seen[0][0]["hwnd"] == HWND
    assert tuple(seen[0][1]["runtime_id"]) == (7, 8, 9)

    monkeypatch.setattr(
        uia_mod, "probe_runtime_alive",
        lambda win, entry: {"uia_available": True, "found": False, "reason": None},
    )
    gone = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_exists": {"ref": ref}},
    }))
    assert gone["postcondition"] == "fail" and gone["checks"][0]["ok"] is False

    monkeypatch.setattr(
        uia_mod, "probe_runtime_alive",
        lambda win, entry: {"uia_available": False, "found": None, "reason": "uia-timeout"},
    )
    unknown = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_exists": {"ref": ref}},
    }))
    assert unknown["postcondition"] == "unknown" and unknown["checks"][0]["ok"] is None

    # a scan that hit its cap cannot say "gone" -> unknown, not fail
    monkeypatch.setattr(
        uia_mod, "probe_runtime_alive",
        lambda win, entry: {"uia_available": True, "found": None, "reason": "search-incomplete"},
    )
    incomplete = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_exists": {"ref": ref}},
    }))
    assert incomplete["postcondition"] == "unknown"
    assert incomplete["checks"][0]["ok"] is None
    assert incomplete["checks"][0]["evidence"]["reason"] == "search-incomplete"

    # an unknown ref (cleared by start/stop) is unknown, never fail — the same
    # verdict element_value{ref} gives
    missing = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_exists": {"ref": "e999"}},
    }))
    assert missing["postcondition"] == "unknown"
    assert missing["checks"][0]["ok"] is None
    assert missing["checks"][0]["evidence"]["reason"] == "unknown-ref"
    srv.call_tool("stop", {})


def test_element_value_checks_pass_fail_unknown_and_audit_redaction(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2, 3], HWND, control_type=50004, automation_id="edit")
    secret = "S3CRET-value-9471"

    monkeypatch.setattr(
        uia_mod, "read_element_value",
        lambda win, entry, password_process=False: {
            "uia_available": True, "available": True, "is_password": False,
            "value": "hello", "reason": None,
        },
    )
    ok = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_value": {"ref": ref, "equals": "hello"}},
    }))
    assert ok["postcondition"] == "pass"
    assert ok["checks"][0]["ok"] is True
    assert ok["checks"][0]["evidence"]["matched"] is True
    assert ok["checks"][0]["evidence"]["equals_len"] == 5
    assert ok["checks"][0]["evidence"]["equals_sha1_8"] == audit_mod.sha1_8("hello")

    # fail: equals does not match, and neither the equals string nor the live
    # value may land in the envelope or the audit row
    fail = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_value": {"ref": ref, "equals": secret}},
    }))
    assert fail["postcondition"] == "fail"
    assert fail["checks"][0]["ok"] is False
    ev = fail["checks"][0]["evidence"]
    assert ev["equals_len"] == len(secret)
    assert ev["equals_sha1_8"] == audit_mod.sha1_8(secret)
    assert ev["value_len"] == 5 and ev["matched"] is False
    body_text = json.dumps(fail, ensure_ascii=False)
    assert secret not in body_text and "hello" not in body_text
    rows_text = srv.audit.rows_file.read_text(encoding="utf-8")
    assert secret not in rows_text
    row = _rows(srv)[-1]
    assert row["postcondition"] == "fail"
    assert row["checks"][0]["evidence"]["equals_len"] == len(secret)
    assert "equals" not in row["args_echo"]["expect_after"]["element_value"]
    assert row["args_echo"]["expect_after"]["element_value"]["equals_len"] == len(secret)

    # IsPassword -> unknown, value not read (probe says password field)
    monkeypatch.setattr(
        uia_mod, "read_element_value",
        lambda win, entry, password_process=False: {
            "uia_available": True, "available": False, "is_password": True,
            "value": None, "reason": "password-field",
        },
    )
    pw = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_value": {"ref": ref, "equals": secret}},
    }))
    assert pw["postcondition"] == "unknown"
    assert pw["checks"][0]["ok"] is None
    assert pw["checks"][0]["evidence"]["is_password"] is True
    assert secret not in json.dumps(pw, ensure_ascii=False)

    # unreadable / UIA unavailable -> unknown
    for probe_result in (
        {"uia_available": True, "available": False, "is_password": False,
         "value": None, "reason": "no-value-pattern"},
        {"uia_available": False, "available": False, "is_password": None,
         "value": None, "reason": "uia-timeout"},
    ):
        monkeypatch.setattr(
            uia_mod, "read_element_value",
            lambda win, entry, password_process=False, _r=probe_result: _r,
        )
        unknown = _body(srv.call_tool("click", {
            "x": 5, "y": 6, "settle_ms": 0,
            "expect_after": {"element_value": {"ref": ref, "equals": secret}},
        }))
        assert unknown["postcondition"] == "unknown"
        assert unknown["checks"][0]["ok"] is None

    # unknown ref -> unknown with reason unknown-ref (same as element_exists{ref})
    stale = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"element_value": {"ref": "e999", "equals": secret}},
    }))
    assert stale["postcondition"] == "unknown"
    assert stale["checks"][0]["ok"] is None
    assert stale["checks"][0]["evidence"]["reason"] == "unknown-ref"
    srv.call_tool("stop", {})


def test_evaluator_exception_becomes_unknown_after_injection(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(
        postcondition_mod,
        "evaluate",
        lambda expect_after, probes: (_ for _ in ()).throw(RuntimeError("probe blew up")),
    )
    body = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "settle_ms": 0,
        "expect_after": {"window_title_contains": "Target"},
    }))
    assert body["ok"] is True, "a postcondition crash must not fail the action"
    assert body["postcondition"] == "unknown"
    assert body["checks"][0]["ok"] is None
    assert body["checks"][0]["evidence"]["error"] == "RuntimeError"
    assert "probe blew up" not in json.dumps(body, ensure_ascii=False)
    assert _rows(srv)[-1]["postcondition"] == "unknown"
    srv.call_tool("stop", {})


def test_postcondition_na_when_absent_and_move_supports_expect_after(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    plain = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert plain["postcondition"] == "n/a" and plain["checks"] == []
    assert _rows(srv)[-1]["postcondition"] == "n/a"
    moved = _body(srv.call_tool("move", {
        "x": 5, "y": 6,
        "expect_after": {"foreground_title_contains": "Target"},
    }))
    assert moved["postcondition"] == "pass"
    assert moved["checks"][0]["name"] == "foreground_title_contains"
    row = _rows(srv)[-1]
    assert row["action"] == "move"
    assert row["postcondition"] == "pass"
    echo_expect = row["args_echo"]["expect_after"]
    assert "foreground_title_contains" not in echo_expect
    assert echo_expect["foreground_title_contains_len"] == len("Target")
    assert echo_expect["foreground_title_contains_sha1_8"] == audit_mod.sha1_8("Target")
    srv.call_tool("stop", {})


def test_dry_run_keeps_expect_after_unevaluated(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    called = []
    monkeypatch.setattr(
        uia_mod, "find_elements",
        lambda root, **kw: called.append(kw) or {"uia_available": True, "found": True, "count": 1},
    )
    body = _body(srv.call_tool("click", {
        "x": 5, "y": 6,
        "dry_run": True,
        "expect_after": {"element_exists": {"role": "button", "name": "Save"}},
    }))
    assert body["dry_run"] is True
    marker = body["would_do"]["expect_after"]
    assert marker["present"] is True and marker["evaluated"] is False
    assert marker["keys"] == ["element_exists"]
    assert "postcondition" not in body
    assert called == [], "dry_run must not evaluate expect_after"
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


# =========================================================================
# set_value readback + Invoke async hint
# =========================================================================


def test_set_value_keeps_uia_readback_and_evaluates_expect_after(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    state = {
        "enabled": True, "control_type": 50004, "automation_id": "edit", "focused": False,
        "offscreen": False, "is_password": False, "rect": [100, 100, 200, 130], "class": "Edit",
    }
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
    monkeypatch.setattr(
        uia_mod, "read_element_value",
        lambda win, entry, password_process=False: {
            "uia_available": True, "available": True, "is_password": False,
            "value": "hi", "reason": None,
        },
    )
    body = _body(srv.call_tool("set_value", {
        "ref": ref, "text": "hi",
        "expect_after": {"element_value": {"ref": ref, "equals": "hi"}},
    }))
    assert body["ok"] is True
    assert body["delivery"]["method"] == "uia-value"
    assert body["value_matches"] is True and body["readback_available"] is True
    assert body["postcondition"] == "pass"
    assert body["checks"][0]["ok"] is True
    srv.call_tool("stop", {})


def test_click_element_invoke_fail_hint_suggests_wait_or_inspect(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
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
        lambda *a, **k: {
            "delivery": {"method": "uia-invoke", "pattern_used": "invoke",
                         "pattern_action": "invoke"},
            "element_after": {"enabled": True, "focused": False},
        },
    )
    monkeypatch.setattr(
        uia_mod, "find_elements",
        lambda root, **kw: {"uia_available": True, "found": False, "count": 0},
    )
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="ok")
    body = _body(srv.call_tool("click_element", {
        "ref": ref, "settle_ms": 0,
        "expect_after": {"element_exists": {"role": "text", "name": "Done"}},
    }))
    assert body["postcondition"] == "fail"
    assert "wait" in body["hint"] and "inspect" in body["hint"]
    srv.call_tool("stop", {})


# =========================================================================
# changed_regions
# =========================================================================


def test_changed_regions_pure_grid_clustering_and_top_k():
    before = Image.new("RGB", (160, 160), (0, 0, 0))
    after = before.copy()
    ImageDraw.Draw(after).rectangle([32, 48, 63, 79], fill=(255, 255, 255))
    regions = diff_mod.changed_regions(before, after)
    assert regions == [{"rect": [30, 40, 70, 80], "changed_pct": 64.0}]
    assert diff_mod.changed_regions(before, before) == []

    # adjacent cells merge; separated cells stay separate
    merged_after = before.copy()
    draw = ImageDraw.Draw(merged_after)
    draw.rectangle([12, 12, 17, 17], fill=(255, 255, 255))
    draw.rectangle([22, 12, 27, 17], fill=(255, 255, 255))
    merged = diff_mod.changed_regions(before, merged_after)
    assert len(merged) == 1
    assert merged[0]["rect"] == [10, 10, 30, 20]
    assert merged[0]["changed_pct"] == 36.0  # 2 * 6x6 changed of a 20x10 rect

    split_after = before.copy()
    draw = ImageDraw.Draw(split_after)
    draw.rectangle([12, 12, 17, 17], fill=(255, 255, 255))
    draw.rectangle([52, 52, 57, 57], fill=(255, 255, 255))
    assert len(diff_mod.changed_regions(before, split_after)) == 2

    # top-k cap + largest first
    many_after = before.copy()
    draw = ImageDraw.Draw(many_after)
    draw.rectangle([0, 0, 29, 29], fill=(255, 255, 255))  # 30x30, 3x3 cells
    for index in range(6):
        x = 60 + (index % 3) * 30
        y = 60 + (index // 3) * 30
        draw.rectangle([x, y, x + 5, y + 5], fill=(255, 255, 255))
    default_regions = diff_mod.changed_regions(before, many_after)
    assert len(default_regions) == 5, "default top-k is <= 5"
    assert default_regions[0]["rect"] == [0, 0, 30, 30]
    assert default_regions[0]["changed_pct"] == 100.0
    assert len(diff_mod.changed_regions(before, many_after, top_k=2)) == 2
    assert diff_mod.changed_regions(before, many_after, top_k=0) == []


def test_mutate_envelope_and_audit_carry_changed_regions(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    before_img = Image.new("RGB", (800, 600), (10, 20, 30))
    after_img = before_img.copy()
    ImageDraw.Draw(after_img).rectangle([320, 240, 383, 303], fill=(250, 250, 250))
    before_frame = _frame_from(before_img)
    after_frame = _frame_from(after_img)
    shots = [
        (before_frame, before_img.copy(), True, None),
        (before_frame, before_img.copy(), True, None),
        (after_frame, after_img.copy(), True, None),
    ]
    srv._shot = lambda region=None, display=None: shots.pop(0)
    srv.call_tool("start", {})
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    expected = diff_mod.changed_regions(before_img, after_img)
    assert expected, "synthetic patch must produce at least one changed region"
    assert body["verdict"] == "changed"
    assert body["changed_regions"] == expected
    row = _rows(srv)[-1]
    assert row["changed_regions"] == expected
    assert row["postcondition"] == "n/a"
    assert row["checks"] == []
    srv.call_tool("stop", {})


def test_changed_regions_are_none_when_pixel_evidence_invalid(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    monkeypatch.setattr(
        srv,
        "_window_occlusion",
        lambda target: {"occlusion_free": False, "target_visible": True,
                        "occluded_by": ["other.exe"], "occluded_fraction": 1.0},
    )
    srv.call_tool("start", {})
    body = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "window": "Notepad", "settle_ms": 0,
    }))
    assert body["pixel_evidence_valid"] is False
    assert body["verdict"] == "capture-contaminated"
    assert body["changed_regions"] is None
    assert _rows(srv)[-1]["changed_regions"] is None
    srv.call_tool("stop", {})


# =========================================================================
# UIA probe internals (password iron law + find_elements)
# =========================================================================


class _FakeCache:
    def __init__(self):
        self.TreeScope = 0

    def AddProperty(self, pid):
        pass


class _FakeChildren:
    def __init__(self, items):
        self._items = list(items)

    @property
    def Length(self):
        return len(self._items)

    def GetElement(self, index):
        return self._items[index]


class _FakeValuePattern:
    def __init__(self, el):
        self.el = el

    @property
    def CurrentValue(self):
        self.el.value_reads.append("current-value")
        return self.el.value


class _El:
    def __init__(self, rid, control_type, *, name="", is_password=False, patterns=(),
                 value="", children=()):
        self.rid = tuple(rid)
        self.control_type = int(control_type)
        self.name = name
        self.is_password = bool(is_password)
        self.pattern_kinds = list(patterns)
        self.value = value
        self.children = list(children)
        self.pattern_requests = []
        self.value_reads = []

    def GetRuntimeId(self):
        return list(self.rid)

    def FindAllBuildCache(self, scope, condition, cache):
        return _FakeChildren(self.children)

    def GetCurrentPattern(self, pid):
        kind = {uia_mod.UIA_ValuePatternId: "value"}.get(int(pid))
        self.pattern_requests.append(kind)
        if kind == "value" and kind in self.pattern_kinds:
            if not hasattr(self, "_vp"):
                self._vp = _FakeValuePattern(self)
            return self._vp
        return None

    def GetCachedPropertyValue(self, pid):
        for name, prop_id in uia_mod.PATTERN_AVAILABILITY:
            if prop_id == int(pid):
                return name in self.pattern_kinds
        return None

    @property
    def CachedControlType(self):
        return self.control_type

    @property
    def CachedName(self):
        return self.name

    @property
    def CachedAutomationId(self):
        return ""

    @property
    def CachedClassName(self):
        return "App"

    @property
    def CachedBoundingRectangle(self):
        return [0, 0, 10, 10]

    @property
    def CachedIsEnabled(self):
        return 1

    @property
    def CachedHasKeyboardFocus(self):
        return 0

    @property
    def CachedIsOffscreen(self):
        return 0

    @property
    def CachedIsPassword(self):
        return 1 if self.is_password else 0

    @property
    def CurrentControlType(self):
        return self.control_type

    @property
    def CurrentAutomationId(self):
        return ""

    @property
    def CurrentClassName(self):
        return "App"

    @property
    def CurrentBoundingRectangle(self):
        return [0, 0, 10, 10]

    @property
    def CurrentIsEnabled(self):
        return 1

    @property
    def CurrentIsOffscreen(self):
        return 0

    @property
    def CurrentHasKeyboardFocus(self):
        return 0

    @property
    def CurrentIsPassword(self):
        return 1 if self.is_password else 0


class _FakeUia:
    def __init__(self, root):
        self.root = root

    def CreateCacheRequest(self):
        return _FakeCache()

    def CreateTrueCondition(self):
        return object()

    def ElementFromHandle(self, hwnd):
        return self.root if int(hwnd or 0) == HWND else None

    def ElementFromHandleBuildCache(self, hwnd, cache):
        return self.ElementFromHandle(hwnd)


class _FakeWorker:
    def __init__(self, uia):
        self.uia = uia

    def submit(self, fn, timeout=None, cancel_event=None, abandon_event=None):
        return fn(self.uia)

    def close(self):
        pass


def _fake_tree():
    normal = _El([1, 1], 50004, name="Amount", patterns=("value",), value="42")
    password = _El([2, 2], 50004, name="Password", is_password=True,
                   patterns=("value",), value="never-read-me")
    root = _El([0, 0], 50032, name="Window", children=[normal, password])
    return root, normal, password


def test_uia_postcondition_probes_and_password_value_never_read():
    root, normal, password = _fake_tree()
    worker = _FakeWorker(_FakeUia(root))

    found = uia_mod.find_elements({"hwnd": HWND}, role="edit", name="Amount", worker=worker)
    assert found["uia_available"] is True and found["found"] is True and found["count"] == 1
    missing = uia_mod.find_elements({"hwnd": HWND}, role="edit", name="Nope", worker=worker)
    assert missing["found"] is False and missing["count"] == 0
    role_only = uia_mod.find_elements({"hwnd": HWND}, role="EDIT", worker=worker)
    assert role_only["count"] == 2

    alive = uia_mod.probe_runtime_alive(
        {"hwnd": HWND}, {"runtime_id": (1, 1)}, worker=worker
    )
    assert alive == {"uia_available": True, "found": True, "reason": None}
    dead = uia_mod.probe_runtime_alive(
        {"hwnd": HWND}, {"runtime_id": (9, 9)}, worker=worker
    )
    assert dead["found"] is False

    value = uia_mod.read_element_value(
        {"hwnd": HWND}, {"runtime_id": (1, 1)}, worker=worker
    )
    assert value["available"] is True and value["is_password"] is False
    assert value["value"] == "42"

    secret = uia_mod.read_element_value(
        {"hwnd": HWND}, {"runtime_id": (2, 2)}, worker=worker
    )
    assert secret["available"] is False and secret["is_password"] is True
    assert secret["value"] is None
    assert "value" not in password.pattern_requests, (
        "password field must never even fetch the ValuePattern"
    )
    assert password.value_reads == []

    # password-manager process flag short-circuits even a non-password field
    flagged = uia_mod.read_element_value(
        {"hwnd": HWND}, {"runtime_id": (1, 1)}, password_process=True, worker=worker
    )
    assert flagged["is_password"] is True and flagged["value"] is None


def test_probe_runtime_alive_incomplete_scan_is_unknown_not_gone():
    leaves = [_El([1000 + i, 1], 50020, name=f"leaf{i}") for i in range(4100)]
    root = _El([0, 0], 50032, name="Huge", children=leaves)
    worker = _FakeWorker(_FakeUia(root))
    res = uia_mod.probe_runtime_alive(
        {"hwnd": HWND}, {"runtime_id": (99, 99)}, worker=worker
    )
    assert res["uia_available"] is True
    assert res["found"] is None, "visit-cap scan must not claim the element is gone"
    assert res["reason"] == "search-incomplete"


def test_audit_redaction_of_expect_after_is_idempotent():
    raw = {
        "x": 5,
        "expect_after": {
            "window_title_contains": "Secret Title",
            "foreground_title_contains": "Foreground Secret",
            "element_exists": {"role": "edit", "name": "Secret Name", "ref": "e1"},
            "element_value": {"ref": "e2", "equals": "S3CRET-equals"},
        },
    }
    once = audit_mod.redact_args("click", raw)
    blob = json.dumps(once, ensure_ascii=False)
    assert "S3CRET-equals" not in blob
    assert "Secret Title" not in blob and "Foreground Secret" not in blob
    assert "Secret Name" not in blob
    ea = once["expect_after"]
    assert ea["window_title_contains_len"] == len("Secret Title")
    assert ea["window_title_contains_sha1_8"] == audit_mod.sha1_8("Secret Title")
    assert ea["element_exists"]["name_len"] == len("Secret Name")
    assert ea["element_value"]["equals_len"] == len("S3CRET-equals")
    assert ea["element_value"]["equals_sha1_8"] == audit_mod.sha1_8("S3CRET-equals")
    twice = audit_mod.redact_args("click", once)
    assert twice == once, "redact_args must stay idempotent for expect_after"
