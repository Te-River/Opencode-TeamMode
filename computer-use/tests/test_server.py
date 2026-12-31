"""Tool surface, argument validation, and the JSON-RPC framing."""

import io
import json

import pytest

from computeruse import SERVER_NAME
from computeruse.server import (
    COMPOSITE,
    LIFECYCLE,
    MUTATING,
    NO_FOCUS,
    READ_ONLY,
    REFUSAL_CODES,
    TOOL_SPECS,
    WORKSPACE_SET,
    ComputerUseServer,
    ToolFailure,
    serve,
    validate,
)


def server(tmp_path):
    return ComputerUseServer(budget=5, ttl_days=1, audit_root=str(tmp_path), log=lambda _m: None)


def _activate(srv):
    """A live session without touching the desktop: the gates read state only."""
    srv.session.state = "ACTIVE"
    return srv


# --- the surface itself ---------------------------------------------------

def test_current_tools_with_the_designed_names():
    names = [t["name"] for t in TOOL_SPECS]
    assert names == [
        "start", "stop", "screenshot", "click", "type_text", "key", "scroll", "drag",
        "list_windows", "focus_window", "move", "wait", "control_status", "inspect",
        "click_element", "set_value", "act",
    ]
    assert len(names) == len(TOOL_SPECS) == 17


def test_terminal_tool_contract_sets_are_disjoint_and_cover_eighteen_names():
    sets = [LIFECYCLE, READ_ONLY, WORKSPACE_SET, MUTATING, COMPOSITE]
    terminal = set().union(*sets)
    assert len(terminal) == 18
    for left in sets:
        for right in sets:
            if left is not right:
                assert not (left & right), f"overlapping sets: {left & right}"
    assert LIFECYCLE == {"start", "stop"}
    assert READ_ONLY == {"screenshot", "control_status", "list_windows", "wait", "inspect"}
    assert WORKSPACE_SET == {"workspace"}
    assert MUTATING == {
        "click", "type_text", "key", "scroll", "drag", "focus_window",
        "move", "click_element", "set_value",
    }
    assert COMPOSITE == {"act"}


def test_current_build_is_a_subset_of_the_contract_sets():
    current_names = {t["name"] for t in TOOL_SPECS}
    union = LIFECYCLE | READ_ONLY | WORKSPACE_SET | MUTATING | COMPOSITE
    assert current_names <= union
    for name in current_names:
        owners = [
            label
            for label, group in (
                ("LIFECYCLE", LIFECYCLE),
                ("READ_ONLY", READ_ONLY),
                ("WORKSPACE_SET", WORKSPACE_SET),
                ("MUTATING", MUTATING),
                ("COMPOSITE", COMPOSITE),
            )
            if name in group
        ]
        assert len(owners) == 1, f"{name} belongs to {owners}"
    assert NO_FOCUS == (LIFECYCLE | READ_ONLY | WORKSPACE_SET | COMPOSITE | {"move"})


def test_terminal_tool_surface_is_the_final_seventeen_names():
    """P2-A hard pin: `tools/list` is EXACTLY the final 17-tool surface.

    Repo decision: WORKSPACE_SET ({"workspace"}) is NOT implemented (P0.5 was
    skipped), so the shipped surface is LIFECYCLE | READ_ONLY | MUTATING |
    COMPOSITE (17 names).  The five-set union stays 18 as the constant contract
    pinned by `test_terminal_tool_contract_sets_are_disjoint_and_cover_eighteen_names`.
    """
    current_names = {t["name"] for t in TOOL_SPECS}
    assert current_names == (LIFECYCLE | READ_ONLY | MUTATING | COMPOSITE)
    assert len(current_names) == 17
    assert "workspace" not in current_names
    assert len(LIFECYCLE | READ_ONLY | WORKSPACE_SET | MUTATING | COMPOSITE) == 18


def test_every_mutating_tool_is_in_the_budget_set():
    current_names = {t["name"] for t in TOOL_SPECS}
    assert READ_ONLY & MUTATING == set()
    assert current_names & MUTATING, "the current build must register at least one mutating tool"
    # every current tool that is not lifecycle / read-only / workspace / act is mutating
    assert current_names - LIFECYCLE - READ_ONLY - WORKSPACE_SET - COMPOSITE <= MUTATING
    # the injected dry_run property is the observable marker of the budget set
    for spec in TOOL_SPECS:
        if spec["name"] in MUTATING:
            assert "dry_run" in spec["inputSchema"]["properties"], spec["name"]
        else:
            assert "dry_run" not in spec["inputSchema"]["properties"], spec["name"]


def test_refusal_codes_match_the_formal_table():
    expected = {
        "session-not-started", "session-busy", "budget-exhausted", "focus-mismatch",
        "target-mismatch", "sensitive-target", "reserved-hotkey", "user-input-busy",
        "user-took-control", "secure-desktop", "needs-elevation", "controller-busy",
        "element-stale", "element-not-found", "element-disabled", "element-occluded",
        "element-offscreen", "confirmation-timeout", "confirmation-denied",
        "confirmation-stale", "confirmation-unavailable", "filter-unavailable",
        "filter-capture-leak", "coord-basis-missing", "workspace-not-active",
        "workspace-unavailable", "workspace-unverified", "workspace-switch-failed",
        "workspace-error", "child-session-unavailable", "child-session-starting",
        "child-session-disconnected",
    }
    assert len(expected) == 32
    assert set(REFUSAL_CODES) == expected
    assert len(REFUSAL_CODES) == 32


def test_every_schema_rejects_extra_fields():
    for spec in TOOL_SPECS:
        assert spec["inputSchema"]["additionalProperties"] is False, spec["name"]
        assert spec["inputSchema"]["type"] == "object"


def test_type_text_and_key_require_expect_title():
    for name in ("type_text", "key"):
        spec = next(t for t in TOOL_SPECS if t["name"] == name)
        assert "expect_title" in spec["inputSchema"]["required"]


def test_tools_list_is_static_and_ready_on_the_first_call(tmp_path):
    response = server(tmp_path).handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert len(response["result"]["tools"]) == len(TOOL_SPECS)


# --- validation -----------------------------------------------------------

def schema_of(name):
    return next(t for t in TOOL_SPECS if t["name"] == name)["inputSchema"]


def test_unknown_field_is_rejected():
    errors = validate(schema_of("click"), {"x": 1, "y": 2, "wat": True})
    assert any("unknown field" in e for e in errors)


def test_missing_required_field_is_rejected():
    assert validate(schema_of("click"), {"x": 1})
    assert any("required" in e for e in validate(schema_of("type_text"), {"text": "hi"}))


def test_range_and_enum_are_enforced():
    assert any("<= 2000" in e for e in validate(schema_of("click"), {"x": 1, "y": 2, "settle_ms": 9999}))
    assert any("one of" in e for e in validate(schema_of("click"), {"x": 1, "y": 2, "clicks": 3}))
    assert any("one of" in e for e in validate(schema_of("click"), {"x": 1, "y": 2, "button": "thumb"}))


def test_booleans_are_not_integers():
    assert validate(schema_of("click"), {"x": True, "y": 2})


def test_valid_args_pass():
    assert validate(schema_of("click"), {"x": 10, "y": 20}) == []
    assert validate(schema_of("type_text"), {"text": "hi", "expect_title": "Notepad"}) == []


def test_bad_args_come_back_as_is_error_not_as_a_crash(tmp_path):
    srv = _activate(server(tmp_path))
    response = srv.handle(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "click", "arguments": {"x": 1, "y": 2, "bogus": 1}},
        }
    )
    assert response["result"]["isError"] is True
    assert "unknown field" in response["result"]["content"][0]["text"]


def test_unknown_tool_is_an_error(tmp_path):
    with pytest.raises(ToolFailure):
        server(tmp_path).call_tool("rm_rf", {})


# --- JSON-RPC framing -----------------------------------------------------

def test_initialize_echoes_a_supported_protocol(tmp_path):
    response = server(tmp_path).handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "clientInfo": {"name": "opencode", "version": "2.2.1"}},
        }
    )
    result = response["result"]
    assert result["protocolVersion"] == "2025-11-25"
    assert result["serverInfo"]["name"] == SERVER_NAME
    assert "tools" in result["capabilities"]


def test_unknown_protocol_falls_back_to_the_newest_we_speak(tmp_path):
    response = server(tmp_path).handle(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2999-01-01"}}
    )
    assert response["result"]["protocolVersion"] == "2025-11-25"


def test_notifications_are_never_answered(tmp_path):
    assert server(tmp_path).handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server(tmp_path).handle({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {}}) is None


def test_unknown_method_is_minus_32601(tmp_path):
    response = server(tmp_path).handle({"jsonrpc": "2.0", "id": 9, "method": "no/such"})
    assert response["error"]["code"] == -32601


def test_serve_answers_line_delimited_requests(tmp_path):
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    stdin = io.BytesIO(b"".join(json.dumps(r).encode("utf-8") + b"\n" for r in requests))
    stdout = io.BytesIO()
    serve(server(tmp_path), stdin=stdin, stdout=stdout)
    lines = stdout.getvalue().decode("utf-8").strip().splitlines()
    assert len(lines) == 2  # the notification produced no line
    replies = [json.loads(line) for line in lines]
    assert [r["id"] for r in replies] == [1, 2]
    assert len(replies[1]["result"]["tools"]) == len(TOOL_SPECS)


def test_serve_survives_a_malformed_line(tmp_path):
    stdin = io.BytesIO(b"{not json}\n" + json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping"}).encode() + b"\n")
    stdout = io.BytesIO()
    serve(server(tmp_path), stdin=stdin, stdout=stdout)
    lines = [json.loads(line) for line in stdout.getvalue().decode().strip().splitlines()]
    assert lines[0]["error"]["code"] == -32700
    assert lines[1]["result"] == {}


def test_control_status_is_read_only_and_names_the_budget(tmp_path):
    srv = _activate(server(tmp_path))
    result = srv.call_tool("control_status", {})
    payload = json.loads(result["content"][0]["text"])
    assert result["isError"] is False
    assert payload["state"] in ("ai", "user")
    # The reported hotkey is the one that ACTUALLY armed, not the first candidate: the
    # primary is often taken by another process (measured err=1409), so the ladder is
    # allowed to land on F11/F10 — and when nothing arms, panic_error says so.
    assert payload["panic_hotkey"] in ("Ctrl+Alt+Shift+F12", "Ctrl+Alt+Shift+F11", "Ctrl+Alt+Shift+F10")
    assert payload["panic_armed"] is True or payload["panic_error"], "either it armed, or it says why it did not"
    assert payload["budget"]["limit"] == 5
    assert payload["budget"]["unlimited"] is False
    assert set(srv._budget_block()) == {"used", "limit", "exhausted", "unlimited"}
    assert srv._budget_block()["unlimited"] is False
    assert payload["session"]["state"] == "ACTIVE"
    assert payload["session"]["active"] is True
    assert payload["session"]["session_seq"] == 0
    assert payload["session"]["idle_limit_s"] >= 0
    assert set(payload["session"]["filter"]) >= {"enabled", "backend", "capture_mode", "style", "affinity"}
    assert payload["verdict"] in ("ready", "budget-exhausted", "user-took-control")
    assert payload["runtime"]["dpi_aware"] is True
    # 附图治理与审计用量都在这一行里；control_status 是唯一权威的预算读数，
    # 所以 audit.py 的 usage() 有没有、抛不抛，都不能让它失败。
    assert payload["image_attachments"] == srv.images.snapshot()
    assert {"attached", "bytes_sent", "limit", "deduped", "skipped_budget"} <= set(payload["image_attachments"])
    assert payload["audit_usage"]["available"] in (True, False)
    if not payload["audit_usage"]["available"]:
        assert "audit usage: unavailable" in payload["audit_usage"]["note"]
