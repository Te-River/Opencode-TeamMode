"""`key` whole-combo preflight (roadmap §5 P0 test list, §5 P0-D.2/D.3).

Two properties, each verified through the real call path (never by reading
the source):

* every `+`-separated segment is resolved to a virtual key BEFORE anything is
  injected or the action budget is charged, and an unknown segment is an
  `isError` text failure — not a JSON-RPC `-32603` — with the same answer
  whether the bad segment comes first or last;
* the human-only physical combinations (`ctrl+alt+shift` + F12/F11/F10 panic
  ladder, F9/F8 confirmation, F7/F6 hand-off) are refused as
  `reserved-hotkey`: `ok:false`, no `verdict`, zero injection, zero budget,
  one redacted audit row.  A lone `esc` stays allowed (models need it to
  dismiss dialogs, and the panic hook ignores injected keys).
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import pytest
from PIL import Image

from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse import session as session_mod
from computeruse.capture import Frame
from computeruse.server import ComputerUseServer, ToolFailure

TITLE = "Target - Notepad"
WINDOW = {
    "hwnd": 222,
    "title": TITLE,
    "process": "notepad.exe",
    "pid": 42,
    "rect": [10, 20, 410, 320],
}
# F12/F11/F10 panic ladder, F9/F8 confirmation, F7/F6 parallel hand-off.
RESERVED_FKEYS = ["f12", "f11", "f10", "f9", "f8", "f7", "f6"]


@pytest.fixture
def isolated_lease(monkeypatch):
    """A unique named-mutex per test, so nothing collides with a real server."""
    name = f"Local\\computeruse-test-{os.getpid()}-{uuid.uuid4().hex}"
    monkeypatch.setattr(session_mod, "controller_mutex_name", lambda sid=None: name)
    return name


def make_server(tmp_path, monkeypatch, *, budget=0):
    srv = ComputerUseServer(
        budget=budget,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
        log=lambda _m: None,
        indicator=None,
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
    monkeypatch.setattr(
        input_mod, "press",
        lambda combo, repeat=1, should_stop=None: calls.append(("press", combo, repeat)),
    )
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: calls.append(("click", a, k)))
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: calls.append(("type_text", a, k)) or {"path": "wm_char"},
    )
    monkeypatch.setattr(
        input_mod, "focus_window", lambda hwnd: calls.append(("focus_window", int(hwnd))) or True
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


def audit_text(srv):
    chunks = []
    for base, _dirs, files in os.walk(srv.audit.root):
        for fname in files:
            chunks.append((Path(base) / fname).read_text(encoding="utf-8", errors="replace"))
    return "\n".join(chunks)


def audit_rows(srv):
    rows = []
    for base, _dirs, files in os.walk(srv.audit.root):
        for fname in files:
            if fname == "actions.jsonl":
                text = (Path(base) / fname).read_text(encoding="utf-8")
                rows.extend(json.loads(line) for line in text.splitlines() if line.strip())
    return rows


# =========================================================================
# Every segment is resolved before any injection or charge
# =========================================================================

@pytest.mark.parametrize(
    "keys",
    ["bogus+f12", "f12+bogus", "ctrl+bogus", "bogus", "ctrl+bogus+shift+f12"],
)
def test_an_unknown_key_segment_is_rejected_before_injection_or_budget(
    tmp_path, monkeypatch, isolated_lease, keys
):
    calls = record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    with pytest.raises(ToolFailure) as err:
        srv.call_tool("key", {"keys": keys, "expect_title": TITLE})
    assert "invalid keys" in str(err.value)
    assert "bogus" in str(err.value)
    assert calls == [], "an unresolvable combo must not reach the injector"
    assert srv.budget.used == 0
    assert srv.session.state == "ACTIVE"
    srv.call_tool("stop", {})


def test_bogus_first_and_bogus_last_answer_identically(tmp_path, monkeypatch, isolated_lease):
    record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    messages = []
    for keys in ("bogus+f12", "f12+bogus"):
        with pytest.raises(ToolFailure) as err:
            srv.call_tool("key", {"keys": keys, "expect_title": TITLE})
        messages.append(str(err.value))
    assert messages[0] == messages[1], f"order-dependent error: {messages}"
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


@pytest.mark.parametrize("keys", ["+f12", "ctrl++s", "ctrl+f12+", " "])
def test_empty_segments_and_blank_combos_are_rejected(tmp_path, monkeypatch, isolated_lease, keys):
    calls = record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    with pytest.raises(ToolFailure):
        srv.call_tool("key", {"keys": keys, "expect_title": TITLE})
    assert calls == []
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_invalid_keys_is_an_is_error_text_not_a_jsonrpc_internal_error(
    tmp_path, monkeypatch, isolated_lease
):
    calls = record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    response = rpc(srv, "key", {"keys": "bogus+f12", "expect_title": TITLE})
    assert "error" not in response, f"must not be -32603: {response}"
    assert response["result"]["isError"] is True
    assert "invalid keys" in response["result"]["content"][0]["text"]
    assert response["result"]["content"][0]["text"].startswith("error: ")
    assert calls == [] and srv.budget.used == 0
    srv.call_tool("stop", {})


# =========================================================================
# Reserved hotkeys: link 6..12 of the human-only ladder
# =========================================================================

@pytest.mark.parametrize("fkey", RESERVED_FKEYS)
def test_every_reserved_combination_is_refused_and_charges_nothing(
    tmp_path, monkeypatch, isolated_lease, fkey
):
    calls = record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    body = body_of(
        srv.call_tool("key", {"keys": f"ctrl+alt+shift+{fkey}", "expect_title": TITLE})
    )
    assert body["ok"] is False
    assert body["refused"] == "reserved-hotkey"
    assert "verdict" not in body
    assert body["action"] == "key" and body["action_id"] is None
    assert "human" in body["hint"].lower()
    assert calls == []
    assert srv.budget.used == 0
    assert srv.session.state == "ACTIVE"
    rows = [row for row in audit_rows(srv) if row.get("refused") == "reserved-hotkey"]
    assert rows and rows[-1]["action"] == "key"
    assert rows[-1]["action_id"] is None
    assert TITLE not in audit_text(srv), "a refusal row must fingerprint the window title"
    srv.call_tool("stop", {})


@pytest.mark.parametrize(
    "combo",
    [
        "CTRL+ALT+SHIFT+F12",
        "control+menu+shift+f12",
        "alt+ctrl+shift+f10",
        " ctrl + alt + shift + f9 ",
        "shift+alt+ctrl+f6",
    ],
)
def test_reserved_combination_spellings_and_aliases_hit_the_same_gate(
    tmp_path, monkeypatch, isolated_lease, combo
):
    calls = record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    body = body_of(srv.call_tool("key", {"keys": combo, "expect_title": TITLE}))
    assert body["refused"] == "reserved-hotkey", (combo, body)
    assert calls == [] and srv.budget.used == 0
    srv.call_tool("stop", {})


def test_reserved_refusal_does_not_charge_a_finite_budget(tmp_path, monkeypatch, isolated_lease):
    calls = record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch, budget=1)
    srv.call_tool("start", {})
    refused = body_of(
        srv.call_tool("key", {"keys": "ctrl+alt+shift+f12", "expect_title": TITLE})
    )
    assert refused["refused"] == "reserved-hotkey"
    assert srv.budget.used == 0, "the one human-granted slot is still there"
    allowed = body_of(srv.call_tool("key", {"keys": "esc", "expect_title": TITLE}))
    assert allowed["ok"] is True
    assert srv.budget.used == 1
    exhausted = body_of(srv.call_tool("key", {"keys": "esc", "expect_title": TITLE}))
    assert exhausted["refused"] == "budget-exhausted"
    assert [call[0] for call in calls] == ["press"]
    srv.call_tool("stop", {})


# =========================================================================
# What stays allowed
# =========================================================================

def test_plain_esc_is_allowed_and_charges_the_budget(tmp_path, monkeypatch, isolated_lease):
    calls = record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    body = body_of(srv.call_tool("key", {"keys": "esc", "expect_title": TITLE}))
    assert body["ok"] is True
    assert "verdict" in body
    assert calls == [("press", "esc", 1)]
    assert srv.budget.used == 1
    srv.call_tool("stop", {})


def test_ordinary_shortcut_is_allowed(tmp_path, monkeypatch, isolated_lease):
    calls = record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    body = body_of(srv.call_tool("key", {"keys": "ctrl+s", "expect_title": TITLE}))
    assert body["ok"] is True
    assert calls == [("press", "ctrl+s", 1)]
    assert srv.budget.used == 1
    srv.call_tool("stop", {})


def test_reserved_combo_is_preempted_by_the_session_gate_before_start(
    tmp_path, monkeypatch, isolated_lease
):
    calls = record_input(monkeypatch)
    srv = make_server(tmp_path, monkeypatch)
    body = body_of(
        srv.call_tool("key", {"keys": "ctrl+alt+shift+f12", "expect_title": TITLE})
    )
    assert body["refused"] == "session-not-started", "the session gate runs first"
    assert calls == [] and srv.budget.used == 0


def test_is_reserved_hotkey_matrix():
    for fkey in RESERVED_FKEYS:
        vk = input_mod.vk_for(fkey)
        assert safety_mod.is_reserved_hotkey(f"ctrl+alt+shift+{fkey}") is True
        assert safety_mod.is_reserved_hotkey(["ctrl", "alt", "shift", fkey]) is True
        assert safety_mod.is_reserved_hotkey([0x11, 0x12, 0x10, vk]) is True

    for allowed in (
        "esc",
        ["esc"],
        [],
        None,
        "ctrl+alt+shift",            # no F-key: not the ladder
        "ctrl+alt+shift+f5",         # F5 is not on the reserved list
        "ctrl+f12",                  # missing two modifiers
        "alt+shift+f12",
        "ctrl+shift+f12",
        "ctrl+alt+f12",
        "ctrl+alt+shift+tab",
        "not-a-key+ctrl+alt+shift",  # unresolvable, never a false positive
    ):
        assert safety_mod.is_reserved_hotkey(allowed) is False, allowed
