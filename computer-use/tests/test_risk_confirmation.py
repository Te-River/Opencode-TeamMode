"""P3-B server-side risk grading + CU_CONFIRM_RISK matrix + P3-D dry_run."""

from __future__ import annotations

import hashlib
import json

import pytest
from PIL import Image

from computeruse import capture as capture_mod
from computeruse import capture_backend as cb
from computeruse import input as input_mod
from computeruse import risk as risk_mod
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
RISK_ENV = (
    "CU_CONFIRM_RISK",
    "CU_CONFIRM_TIMEOUT_S",
    "CU_RISK_PATTERNS",
    "CU_APP_ALLOWLIST",
    "CU_APP_DENYLIST",
    "CU_ALLOW_TERMINAL_TYPING",
    "CU_HUMAN_YIELD",
)


class _FakeFilter:
    def start_session_filter(self):
        return {"ok": True, "enabled": False, "backend": "fake", "capture_mode": "off",
                "style": "aurora-tint", "affinity": None}

    def hide_session_filter(self):
        return {"ok": True, "hidden": True}

    def status(self):
        return {"enabled": False, "backend": "fake", "capture_mode": "off",
                "style": "aurora-tint", "affinity": None, "probe": None}


def _make_server(tmp_path, monkeypatch, *, env=None, budget=0, log=None):
    for key in RISK_ENV:
        monkeypatch.delenv(key, raising=False)
    for key, value in (env or {}).items():
        monkeypatch.setenv(key, str(value))
    srv = ComputerUseServer(
        budget=budget,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
        log=log if log is not None else (lambda _m: None),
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


def _element_state(**overrides):
    state = {
        "enabled": True,
        "control_type": 50000,
        "automation_id": "ok",
        "name": "",
        "class": "Button",
        "focused": False,
        "offscreen": False,
        "is_password": False,
        "rect": [100, 100, 120, 120],
    }
    state.update(overrides)
    return state


def _patch_pattern_click(monkeypatch, state, *, executed=None):
    monkeypatch.setattr(
        uia_mod, "prepare_click_element",
        lambda *a, **k: {
            "state": dict(state), "mode": "pattern", "pattern": {
                "pattern_used": "invoke", "delivery_method": "uia-invoke", "action": "invoke"},
            "center": None, "rect": state.get("rect"), "offscreen": False,
            "tree_changed": None, "target_identity_preserved": None,
        },
    )

    def execute(*a, **k):
        if executed is not None:
            executed.append(a)
        return {
            "delivery": {"method": "uia-invoke", "pattern_used": "invoke",
                         "pattern_action": "invoke"},
            "element_after": {"enabled": True, "focused": False},
        }

    monkeypatch.setattr(uia_mod, "execute_pattern_click", execute)


# =========================================================================
# Pure risk policy + classification
# =========================================================================


def test_risk_policy_env_parsing_and_timeout_clamp(monkeypatch):
    defaults = risk_mod.read_policy({})
    assert defaults["confirm_risk"] is False
    assert defaults["confirm_timeout_s"] == 15
    assert defaults["extra_patterns"] == () and defaults["pattern_errors"] == []

    assert risk_mod.read_policy({"CU_CONFIRM_RISK": "1"})["confirm_risk"] is True
    assert risk_mod.read_policy({"CU_CONFIRM_RISK": "true"})["confirm_risk"] is True
    assert risk_mod.read_policy({"CU_CONFIRM_RISK": "0"})["confirm_risk"] is False
    assert risk_mod.read_policy({"CU_CONFIRM_RISK": "maybe"})["confirm_risk"] is False

    for raw, expected in (
        ("", 15), ("abc", 15), ("nan", 15), ("NaN", 15), ("inf", 15),
        ("-inf", 15), ("1e999", 15), ("-5", 3), ("1", 3), ("2.4", 3),
        ("20", 20), ("45", 45), ("100", 45),
    ):
        assert risk_mod.read_policy({"CU_CONFIRM_TIMEOUT_S": raw})["confirm_timeout_s"] == expected

    parsed = risk_mod.read_policy({"CU_RISK_PATTERNS": "launch\\s+missiles, 自毁"})
    assert len(parsed["extra_patterns"]) == 2 and parsed["pattern_errors"] == []
    parsed2 = risk_mod.read_policy({"CU_RISK_PATTERNS": "foo\nbar\n"})
    assert len(parsed2["extra_patterns"]) == 2
    bad = risk_mod.read_policy({"CU_RISK_PATTERNS": "[unclosed"})
    assert bad["pattern_errors"] and len(bad["pattern_errors"]) == 1


def test_risk_classification_three_levels():
    policy = risk_mod.read_policy({})
    # reversible
    base = risk_mod.assess("click", {"window": {"title": "Target - Notepad", "process": "notepad.exe"}}, policy)
    assert base["risk"] == "reversible" and base["risk_reason"] is None
    assert base["confirmation_required"] is False and base["confirmation"] is None

    # sensitive: terminal typing (unless human opted in), password manager,
    # password field, captcha, denylisted app, elevated, secure desktop
    terminal = risk_mod.assess(
        "type_text", {"window": {"process": "cmd.exe", "class": ""}}, policy
    )
    assert terminal["risk"] == "sensitive" and terminal["risk_reason"] == "terminal-input"
    assert risk_mod.refusal_code_for("terminal-input") == "sensitive-target"
    allowed = risk_mod.assess(
        "type_text",
        {"window": {"process": "cmd.exe", "class": ""}, "terminal_typing_allowed": True},
        policy,
    )
    assert allowed["risk"] == "reversible"
    console_cls = risk_mod.assess(
        "key", {"window": {"process": "", "class": "ConsoleWindowClass"}}, policy
    )
    assert console_cls["risk"] == "sensitive" and console_cls["risk_reason"] == "terminal-input"
    assert risk_mod.assess(
        "click", {"window": {"process": "keepass.exe"}}, policy
    )["risk_reason"] == "password-manager"
    assert risk_mod.assess(
        "click", {"window": {"title": "Bitwarden - Vault", "process": "chrome.exe"}}, policy
    )["risk_reason"] == "password-manager"
    assert risk_mod.assess(
        "type_text", {"window": {"title": "My Bank - Login", "process": "chrome.exe"}}, policy
    )["risk_reason"] == "login-credential"
    assert risk_mod.assess(
        "key", {"window": {"title": "Sign in - Example", "process": "chrome.exe"}}, policy
    )["risk_reason"] == "login-credential"
    assert risk_mod.assess(
        "click", {"window": {"title": "My Bank - Login", "process": "chrome.exe"}}, policy
    )["risk"] == "reversible"
    assert risk_mod.assess(
        "set_value", {"element": {"is_password": True}}, policy
    )["risk_reason"] == "password-field"
    assert risk_mod.assess(
        "click_element", {"element": {"is_password_process": True}}, policy
    )["risk_reason"] == "password-field"
    assert risk_mod.assess(
        "click", {"window": {"title": "Just a moment..."}}, policy
    )["risk_reason"] == "captcha"
    assert risk_mod.assess(
        "click_element", {"element": {"automation_id": "recaptcha-widget"}}, policy
    )["risk_reason"] == "captcha"
    assert risk_mod.assess(
        "click", {"denylisted_app": True}, policy
    )["risk_reason"] == "app-denylist"
    assert risk_mod.assess(
        "click_element", {"elevated": True}, policy
    )["risk_reason"] == "elevation"
    assert risk_mod.refusal_code_for("elevation") == "needs-elevation"
    assert risk_mod.assess(
        "click", {"secure_desktop": True}, policy
    )["risk_reason"] == "secure-desktop"
    # unreadable focused element: window-level sensitive still wins; otherwise
    # fail closed to consequential fallback (never reversible)
    assert risk_mod.assess(
        "type_text",
        {"window": {"process": "bitwarden.exe"}, "element_unreadable": True},
        policy,
    )["risk_reason"] == "password-manager"
    unreadable = risk_mod.assess(
        "type_text",
        {"window": {"title": "Target - Notepad", "process": "notepad.exe"},
         "element_unreadable": True},
        policy,
    )
    assert unreadable["risk"] == "consequential"
    assert unreadable["risk_reason"] == "classification-error-fallback-consequential"

    # consequential: risky names/ids, consent, captcha submit, sensitive input,
    # drag recycle/cross-process, extra human patterns
    for name in ("Delete", "永久删除", "Pay now", "Submit order"):
        r = risk_mod.assess("click_element", {"element": {"name": name}}, policy)
        assert r["risk"] == "consequential", name
        assert r["risk_reason"] == "consequential-pattern"
    ident = risk_mod.assess("click_element", {"element": {"automation_id": "btn_delete"}}, policy)
    assert ident["risk"] == "consequential" and ident["risk_reason"] == "consequential-pattern"
    agree = risk_mod.assess("click_element", {"element": {"name": "I agree"}}, policy)
    assert agree["risk_reason"] == "agreement-or-consent"
    agree_cn = risk_mod.assess("click_element", {"element": {"name": "同意协议"}}, policy)
    assert agree_cn["risk_reason"] == "agreement-or-consent"
    captcha_submit = risk_mod.assess("click_element", {"element": {"name": "提交验证码"}}, policy)
    assert captcha_submit["risk"] == "consequential"
    assert captcha_submit["risk_reason"] == "captcha-submit"
    sensitive_input = risk_mod.assess(
        "set_value",
        {"element": {"automation_id": "user_password", "class": "Edit", "name": "User Password"}},
        policy,
    )
    assert sensitive_input["risk"] == "consequential"
    assert sensitive_input["risk_reason"] == "sensitive-input-field"
    typed_secret = risk_mod.assess(
        "type_text", {"element": {"automation_id": "api_token", "class": "Edit"}}, policy
    )
    assert typed_secret["risk_reason"] == "sensitive-input-field"
    card = risk_mod.assess(
        "type_text", {"element": {"name": "身份证号"}}, policy
    )
    assert card["risk_reason"] == "sensitive-input-field"
    recycle = risk_mod.assess(
        "drag",
        {
            "drag_from": {"process": "chrome.exe", "title": "Chrome"},
            "drag_to": {"process": "explorer.exe", "title": "Recycle Bin"},
        },
        policy,
    )
    assert recycle["risk"] == "consequential" and recycle["risk_reason"] == "recycle-bin-drop"
    cross = risk_mod.assess(
        "drag",
        {
            "drag_from": {"process": "chrome.exe", "title": "Chrome"},
            "drag_to": {"process": "explorer.exe", "title": "File Explorer"},
        },
        policy,
    )
    assert cross["risk"] == "consequential" and cross["risk_reason"] == "cross-process-drag"
    same = risk_mod.assess(
        "drag",
        {
            "drag_from": {"process": "chrome.exe", "title": "Chrome"},
            "drag_to": {"process": "chrome.exe", "title": "Chrome"},
        },
        policy,
    )
    assert same["risk"] == "reversible"


def test_risk_matrix_and_fail_closed_paths(monkeypatch):
    confirm_on = risk_mod.read_policy({"CU_CONFIRM_RISK": "1"})
    confirm_off = risk_mod.read_policy({})
    base_ctx = {"window": {"title": "Target - Notepad", "process": "notepad.exe"}}

    off = risk_mod.assess("click", base_ctx, confirm_off)
    on = risk_mod.assess("click", base_ctx, confirm_on)
    assert off["risk"] == on["risk"] == "reversible"
    assert off["confirmation_required"] is False and on["confirmation_required"] is False
    assert off["confirmation"] is None and on["confirmation"] is None

    risky_ctx = {"element": {"name": "Delete"}}
    risky_off = risk_mod.assess("click_element", risky_ctx, confirm_off)
    risky_on = risk_mod.assess("click_element", risky_ctx, confirm_on)
    assert risky_off["risk"] == risky_on["risk"] == "consequential"
    assert risky_off["confirmation_required"] is False
    assert risky_off["confirmation"] == "not-required-by-config"
    assert risky_on["confirmation_required"] is True
    assert risky_on["confirmation"] == "required"

    sensitive_ctx = {"window": {"process": "keepass.exe"}}
    for policy in (confirm_off, confirm_on):
        s = risk_mod.assess("click", sensitive_ctx, policy)
        assert s["risk"] == "sensitive"
        assert s["confirmation_required"] is False and s["confirmation"] is None

    # human CU_RISK_PATTERNS extra pattern
    extra = risk_mod.read_policy({"CU_RISK_PATTERNS": "launch\\s+missiles"})
    matched = risk_mod.assess("click_element", {"element": {"name": "Launch Missiles"}}, extra)
    assert matched["risk"] == "consequential" and matched["risk_reason"] == "risk-patterns"

    # invalid CU_RISK_PATTERNS fail closed to consequential (never reversible)
    invalid = risk_mod.read_policy({"CU_RISK_PATTERNS": "[unclosed"})
    closed = risk_mod.assess("click", base_ctx, invalid)
    assert closed["risk"] == "consequential"
    assert closed["risk_reason"] == "risk-patterns-invalid-fallback-consequential"
    assert closed["confirmation"] == "not-required-by-config"
    # sensitive stays sensitive even with the stricter failure mode
    still_sensitive = risk_mod.assess(
        "type_text", {"window": {"process": "cmd.exe"}}, invalid
    )
    assert still_sensitive["risk"] == "sensitive"

    # internal classifier exception -> consequential fallback, never reversible
    monkeypatch.setattr(
        risk_mod, "_classify",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("matcher exploded")),
    )
    fallback = risk_mod.assess("click", base_ctx, confirm_off)
    assert fallback["risk"] == "consequential"
    assert fallback["risk_reason"] == "classification-error-fallback-consequential"
    assert fallback["confirmation"] == "not-required-by-config"
    fallback_on = risk_mod.assess("click", base_ctx, confirm_on)
    assert fallback_on["confirmation_required"] is True


# =========================================================================
# Server: risk on envelopes/audit + sensitive hard refusals
# =========================================================================


def test_control_status_reports_effective_confirmation_policy(tmp_path, monkeypatch):
    srv = _make_server(
        tmp_path, monkeypatch,
        env={"CU_CONFIRM_RISK": "1", "CU_CONFIRM_TIMEOUT_S": "99",
             "CU_RISK_PATTERNS": "[unclosed"},
    )
    srv.call_tool("start", {})
    status = _body(srv.call_tool("control_status", {}))
    conf = status["confirmation"]
    assert conf["confirm_risk"] is True
    assert conf["confirm_timeout_s"] == 45, "timeout is hard-clamped to 3..45"
    assert conf["confirm_armed"] is False
    assert "confirmation-unavailable" in conf["note"]
    assert conf["risk_patterns_error_count"] == 1
    srv.call_tool("stop", {})


def test_reversible_action_and_audit_carry_risk(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is True
    assert body["risk"] == "reversible"
    assert body["confirmation_required"] is False
    assert "risk_reason" not in body and "confirmation" not in body
    row = _rows(srv)[-1]
    assert row["action"] == "click" and row["risk"] == "reversible"
    moved = _body(srv.call_tool("move", {"x": 5, "y": 6}))
    assert moved["risk"] == "reversible" and _rows(srv)[-1]["risk"] == "reversible"
    srv.call_tool("stop", {})


def test_consequential_click_element_matrix_and_audit_risk(tmp_path, monkeypatch):
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st)

    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is True and body["delivery"]["method"] == "uia-invoke"
    assert body["risk"] == "consequential"
    assert body["risk_reason"] == "consequential-pattern"
    assert body["confirmation_required"] is False
    assert body["confirmation"] == "not-required-by-config"
    assert srv.budget.used == 1, "CU_CONFIRM_RISK=0 executes consequential actions"
    row = _rows(srv)[-1]
    assert row["risk"] == "consequential"
    assert row["confirmation"] == "not-required-by-config"
    assert row["risk_reason"] == "consequential-pattern"
    srv.call_tool("stop", {})

    # CU_CONFIRM_RISK=1: physical confirmation is not available yet (P3-2), so
    # a required confirmation FAILS CLOSED with confirmation-unavailable.
    srv2 = _make_server(tmp_path / "on", monkeypatch, env={"CU_CONFIRM_RISK": "1"})
    srv2.call_tool("start", {})
    ref2 = srv2._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body2 = _body(srv2.call_tool("click_element", {"ref": ref2, "settle_ms": 0}))
    assert body2["ok"] is False and body2["refused"] == "confirmation-unavailable"
    assert body2["risk"] == "consequential"
    assert body2["risk_reason"] == "consequential-pattern"
    assert body2["confirmation_required"] is True
    assert body2["confirmation"] == "required"
    assert body2["confirm_armed"] is False
    assert "Human confirmation hook is not armed" in body2["hint"]
    assert srv2.budget.used == 0, "confirmation-unavailable must not inject or charge"
    row2 = _rows(srv2)[-1]
    assert row2["refused"] == "confirmation-unavailable"
    assert row2["risk"] == "consequential"
    assert row2["confirmation_required"] is True and row2["confirm_armed"] is False
    srv2.call_tool("stop", {})


def test_sensitive_password_field_click_element_hard_refused(tmp_path, monkeypatch):
    st = _element_state(name="Password", automation_id="pw", is_password=True,
                        control_type=50004, **{"class": "Edit"})
    executed = []
    _patch_pattern_click(monkeypatch, st, executed=executed)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50004, automation_id="pw")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "sensitive-target"
    assert body["risk"] == "sensitive" and body["risk_reason"] == "password-field"
    assert "need_human" in body["hint"]
    assert executed == [] and srv.budget.used == 0
    assert _rows(srv)[-1]["risk"] == "sensitive"
    assert _rows(srv)[-1]["risk_reason"] == "password-field"
    srv.call_tool("stop", {})


def test_sensitive_password_manager_and_captcha_windows_refused(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    typed = []
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 1},
    )
    monkeypatch.setattr(
        input_mod, "foreground_window",
        lambda: {"hwnd": 444, "title": "Bitwarden - Vault", "process": "bitwarden.exe",
                 "pid": 9, "rect": [0, 0, 800, 600]},
    )
    pm = _body(srv.call_tool("type_text", {
        "text": "secret", "expect_title": "Bitwarden",
    }))
    assert pm["ok"] is False and pm["refused"] == "sensitive-target"
    assert pm["risk"] == "sensitive" and pm["risk_reason"] == "password-manager"
    assert "need_human" in pm["hint"]
    assert typed == [] and srv.budget.used == 0
    assert _rows(srv)[-1]["risk"] == "sensitive"

    # CU_CONFIRM_RISK=1 cannot unlock a sensitive target either
    srv_on = _make_server(tmp_path / "on", monkeypatch, env={"CU_CONFIRM_RISK": "1"})
    srv_on.call_tool("start", {})
    monkeypatch.setattr(
        input_mod, "foreground_window",
        lambda: {"hwnd": 444, "title": "Bitwarden - Vault", "process": "bitwarden.exe",
                 "pid": 9, "rect": [0, 0, 800, 600]},
    )
    still = _body(srv_on.call_tool("type_text", {
        "text": "secret", "expect_title": "Bitwarden",
    }))
    assert still["ok"] is False and still["refused"] == "sensitive-target"
    assert still["risk"] == "sensitive" and srv_on.budget.used == 0
    srv_on.call_tool("stop", {})

    # CAPTCHA window via coordinate click
    clicks = []
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WIN))
    monkeypatch.setattr(
        input_mod, "window_at_skip_own",
        lambda x, y, own=None: {
            "hwnd": 555, "title": "Just a moment...", "process": "chrome.exe",
            "pid": 8, "rect": [0, 0, 800, 600],
        },
    )
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    cap = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert cap["ok"] is False and cap["refused"] == "sensitive-target"
    assert cap["risk"] == "sensitive" and cap["risk_reason"] == "captcha"
    assert "need_human" in cap["hint"]
    assert clicks == [] and srv.budget.used == 0
    srv.call_tool("stop", {})


def test_sensitive_terminal_typing_and_allow_env(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    typed = []
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 1},
    )
    monkeypatch.setattr(
        input_mod, "foreground_window",
        lambda: {"hwnd": 333, "title": "Command Prompt", "process": "cmd.exe",
                 "pid": 7, "rect": [0, 0, 800, 600]},
    )
    denied = _body(srv.call_tool("type_text", {
        "text": "dir", "expect_title": "Command",
    }))
    assert denied["ok"] is False and denied["refused"] == "sensitive-target"
    assert denied["risk"] == "sensitive" and denied["risk_reason"] == "terminal-input"
    assert "need_human" in denied["hint"]
    assert typed == [] and srv.budget.used == 0
    row = _rows(srv)[-1]
    assert row["refused"] == "sensitive-target" and row["risk"] == "sensitive"
    srv.call_tool("stop", {})

    allowed = _make_server(
        tmp_path / "allow", monkeypatch, env={"CU_ALLOW_TERMINAL_TYPING": "1"}
    )
    allowed.call_tool("start", {})
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 1},
    )
    monkeypatch.setattr(
        input_mod, "foreground_window",
        lambda: {"hwnd": 333, "title": "Command Prompt", "process": "cmd.exe",
                 "pid": 7, "rect": [0, 0, 800, 600]},
    )
    ok = _body(allowed.call_tool("type_text", {
        "text": "dir", "expect_title": "Command",
    }))
    assert ok["ok"] is True
    assert ok["risk"] == "reversible"
    assert len(typed) == 1 and allowed.budget.used == 1
    allowed.call_tool("stop", {})


def test_sensitive_app_denylist_elevation_and_secure_desktop_risk(tmp_path, monkeypatch):
    # CU_APP_DENYLIST hit
    srv = _make_server(tmp_path, monkeypatch, env={"CU_APP_DENYLIST": "notepad.exe"})
    srv.call_tool("start", {})
    denied = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert denied["ok"] is False and denied["refused"] == "sensitive-target"
    assert denied["detail"]["reason"] == "app-not-allowed"
    assert denied["risk"] == "sensitive" and denied["risk_reason"] == "app-denylist"
    assert denied["confirmation_required"] is False
    row = _rows(srv)[-1]
    assert row["risk"] == "sensitive" and row["risk_reason"] == "app-denylist"
    srv.call_tool("stop", {})

    # elevated target (coordinate click)
    srv2 = _make_server(tmp_path / "elev", monkeypatch)
    srv2.call_tool("start", {})
    monkeypatch.setattr(
        safety_mod, "target_elevation",
        lambda x, y, **kw: {"verdict": "elevated", "detail": "higher IL", "target": {"pid": 1}},
    )
    elev = _body(srv2.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert elev["ok"] is False and elev["refused"] == "needs-elevation"
    assert elev["risk"] == "sensitive" and elev["risk_reason"] == "elevation"
    assert elev["detail"] == "higher IL", "elevation evidence kept on the refusal"
    assert elev["target"] == {"pid": 1}
    assert "need_human" in elev["hint"]
    assert srv2.budget.used == 0
    assert _rows(srv2)[-1]["risk"] == "sensitive"
    srv2.call_tool("stop", {})

    # secure desktop
    srv3 = _make_server(tmp_path / "secure", monkeypatch)
    srv3.call_tool("start", {})
    monkeypatch.setattr(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {"active": True, "reason": "uac"},
    )
    secure = _body(srv3.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert secure["ok"] is False and secure["refused"] == "secure-desktop"
    assert secure["risk"] == "sensitive" and secure["risk_reason"] == "secure-desktop"
    assert "need_human" in secure["hint"]
    assert srv3.budget.used == 0
    assert _rows(srv3)[-1]["risk"] == "sensitive"
    srv3.call_tool("stop", {})


def test_sensitive_input_field_set_value_is_consequential(tmp_path, monkeypatch):
    st = _element_state(
        name="User Password", automation_id="user_password", control_type=50004,
        is_password=False,
    )
    st["class"] = "Edit"
    monkeypatch.setattr(
        uia_mod, "prepare_set_value",
        lambda *a, **k: {"state": dict(st), "has_value_pattern": True, "readonly": False,
                          "tree_changed": None, "target_identity_preserved": None},
    )
    monkeypatch.setattr(
        uia_mod, "execute_set_value",
        lambda *a, **k: {"value_matches": True, "value_len": 3, "readback_available": True},
    )
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50004, automation_id="user_password")
    body = _body(srv.call_tool("set_value", {"ref": ref, "text": "tok"}))
    assert body["ok"] is True
    assert body["risk"] == "consequential"
    assert body["risk_reason"] == "sensitive-input-field"
    assert body["confirmation"] == "not-required-by-config"
    assert srv.budget.used == 1
    assert _rows(srv)[-1]["risk"] == "consequential"
    srv.call_tool("stop", {})

    srv_on = _make_server(tmp_path / "on", monkeypatch, env={"CU_CONFIRM_RISK": "1"})
    srv_on.call_tool("start", {})
    ref2 = srv_on._uia_refs.ref_for([1, 2], HWND, control_type=50004, automation_id="user_password")
    body2 = _body(srv_on.call_tool("set_value", {"ref": ref2, "text": "tok"}))
    assert body2["ok"] is False and body2["refused"] == "confirmation-unavailable"
    assert body2["risk"] == "consequential"
    assert body2["risk_reason"] == "sensitive-input-field"
    assert body2["confirmation_required"] is True
    assert body2["confirmation"] == "required"
    assert body2["confirm_armed"] is False
    assert srv_on.budget.used == 0
    srv_on.call_tool("stop", {})


def test_drag_recycle_bin_and_cross_process_are_consequential(tmp_path, monkeypatch):
    def point_window(x, y, own=None):
        if int(x) >= 50:
            return {"hwnd": 600, "title": "Recycle Bin", "class": "SysListView32",
                    "process": "explorer.exe", "pid": 9, "rect": [0, 0, 800, 600]}
        return {"hwnd": 500, "title": "Chrome", "class": "Chrome_WidgetWin_1",
                "process": "chrome.exe", "pid": 8, "rect": [0, 0, 800, 600]}

    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(input_mod, "window_at_skip_own", point_window)
    drag_args = {"from": [10, 10], "to": [100, 100], "duration_ms": 50, "settle_ms": 0}
    recycle = _body(srv.call_tool("drag", dict(drag_args)))
    assert recycle["ok"] is True
    assert recycle["risk"] == "consequential"
    assert recycle["risk_reason"] == "recycle-bin-drop"
    assert recycle["confirmation"] == "not-required-by-config"
    assert srv.budget.used == 1
    assert _rows(srv)[-1]["risk"] == "consequential"

    monkeypatch.setattr(
        input_mod, "window_at_skip_own",
        lambda x, y, own=None: (
            {"hwnd": 600, "title": "File Explorer", "class": "CabinetWClass",
             "process": "explorer.exe", "pid": 9, "rect": [0, 0, 800, 600]}
            if int(x) >= 50 else
            {"hwnd": 500, "title": "Chrome", "class": "Chrome_WidgetWin_1",
             "process": "chrome.exe", "pid": 8, "rect": [0, 0, 800, 600]}
        ),
    )
    cross = _body(srv.call_tool("drag", dict(drag_args)))
    assert cross["risk"] == "consequential"
    assert cross["risk_reason"] == "cross-process-drag"

    monkeypatch.setattr(
        input_mod, "window_at_skip_own",
        lambda x, y, own=None: {"hwnd": 500, "title": "Chrome", "class": "Chrome_WidgetWin_1",
                                "process": "chrome.exe", "pid": 8, "rect": [0, 0, 800, 600]},
    )
    same = _body(srv.call_tool("drag", dict(drag_args)))
    assert same["risk"] == "reversible"
    srv.call_tool("stop", {})


def test_classification_exception_and_invalid_patterns_fail_closed_server(
    tmp_path, monkeypatch
):
    logs = []
    srv = _make_server(tmp_path, monkeypatch, log=logs.append)
    srv.call_tool("start", {})
    real_assess = risk_mod.assess
    monkeypatch.setattr(
        risk_mod, "assess",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is True, "classification fallback must not fail the action"
    assert body["risk"] == "consequential"
    assert body["risk_reason"] == "classification-error-fallback-consequential"
    assert body["confirmation"] == "not-required-by-config"
    assert len([ln for ln in logs if "risk classification failed" in ln]) == 1, (
        "one failure -> one WARNING log line (no duplicate)"
    )
    assert "boom" not in json.dumps(body)
    row = _rows(srv)[-1]
    assert row["risk"] == "consequential"
    assert row["risk_reason"] == "classification-error-fallback-consequential"
    srv.call_tool("stop", {})
    monkeypatch.setattr(risk_mod, "assess", real_assess)

    logs2 = []
    srv2 = _make_server(
        tmp_path / "invalid", monkeypatch, env={"CU_RISK_PATTERNS": "[unclosed"},
        log=logs2.append,
    )
    assert any("CU_RISK_PATTERNS invalid" in line for line in logs2)
    srv2.call_tool("start", {})
    body2 = _body(srv2.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body2["ok"] is True
    assert body2["risk"] == "consequential"
    assert body2["risk_reason"] == "risk-patterns-invalid-fallback-consequential"
    assert body2["confirmation"] == "not-required-by-config"
    srv2.call_tool("stop", {})


def test_server_context_read_failure_falls_back_to_consequential(tmp_path, monkeypatch):
    logs = []
    srv = _make_server(tmp_path, monkeypatch, log=logs.append)
    srv.call_tool("start", {})
    monkeypatch.setattr(
        srv, "_risk_context",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("target read failed")),
    )
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is True
    assert body["risk"] == "consequential"
    assert body["risk_reason"] == "classification-error-fallback-consequential"
    assert body["confirmation_required"] is False
    assert body["confirmation"] == "not-required-by-config"
    assert any("WARNING risk context failed" in line for line in logs)
    assert "target read failed" not in json.dumps(body)
    srv.call_tool("stop", {})


def test_models_cannot_self_report_risk_or_confirmation():
    schema = next(t for t in cu_server.TOOL_SPECS if t["name"] == "click")["inputSchema"]
    for forged in (
        {"x": 1, "y": 2, "risk": "reversible"},
        {"x": 1, "y": 2, "confirmed": True},
        {"x": 1, "y": 2, "safety_acknowledgement": True},
        {"x": 1, "y": 2, "confirmation": "approved"},
    ):
        assert cu_server.validate(schema, forged), forged


def test_extra_risk_patterns_server_hit(tmp_path, monkeypatch):
    st = _element_state(name="Launch Missiles", automation_id="launch")
    _patch_pattern_click(monkeypatch, st)
    srv = _make_server(
        tmp_path, monkeypatch, env={"CU_RISK_PATTERNS": "launch\\s+missiles"}
    )
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="launch")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is True
    assert body["risk"] == "consequential" and body["risk_reason"] == "risk-patterns"
    assert body["confirmation"] == "not-required-by-config"
    srv.call_tool("stop", {})


def test_type_text_focused_element_probe_drives_risk(tmp_path, monkeypatch):
    logs = []
    srv = _make_server(tmp_path, monkeypatch, log=logs.append)
    srv.call_tool("start", {})
    typed = []
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 1},
    )
    monkeypatch.setattr(uia_mod, "probe_focused_element", lambda **kw: {
        "uia_available": True, "found": True, "reason": None,
        "element": {"name": "User Password", "automation_id": "user_password",
                    "class": "Edit", "role": "Edit", "is_password": False},
    })
    body = _body(srv.call_tool("type_text", {"text": "tok", "expect_title": "Target"}))
    assert body["ok"] is True
    assert body["risk"] == "consequential"
    assert body["risk_reason"] == "sensitive-input-field"
    assert body["confirmation"] == "not-required-by-config"
    assert srv.budget.used == 1 and len(typed) == 1

    # focused element IsPassword -> sensitive hard refusal
    monkeypatch.setattr(uia_mod, "probe_focused_element", lambda **kw: {
        "uia_available": True, "found": True, "reason": None,
        "element": {"name": "Password", "automation_id": "pw", "class": "Edit",
                    "role": "Edit", "is_password": True},
    })
    pw = _body(srv.call_tool("type_text", {"text": "x", "expect_title": "Target"}))
    assert pw["ok"] is False and pw["refused"] == "sensitive-target"
    assert pw["risk"] == "sensitive" and pw["risk_reason"] == "password-field"
    assert srv.budget.used == 1

    # probe unavailable -> consequential fallback (never reversible)
    logs.clear()
    monkeypatch.setattr(uia_mod, "probe_focused_element", lambda **kw: {
        "uia_available": False, "found": None, "element": None, "reason": "uia-timeout",
    })
    fb = _body(srv.call_tool("type_text", {"text": "hello", "expect_title": "Target"}))
    assert fb["ok"] is True
    assert fb["risk"] == "consequential"
    assert fb["risk_reason"] == "classification-error-fallback-consequential"
    assert fb["confirmation"] == "not-required-by-config"
    assert srv.budget.used == 2
    assert len([ln for ln in logs if "risk classification failed" in ln]) == 1
    assert "uia-timeout" not in json.dumps(fb)
    srv.call_tool("stop", {})

    # CU_CONFIRM_RISK=1 + probe unavailable -> fallback consequential -> fail closed
    srv_on = _make_server(tmp_path / "on", monkeypatch, env={"CU_CONFIRM_RISK": "1"})
    srv_on.call_tool("start", {})
    monkeypatch.setattr(uia_mod, "probe_focused_element", lambda **kw: {
        "uia_available": False, "found": None, "element": None, "reason": "uia-timeout",
    })
    blocked = _body(srv_on.call_tool("type_text", {"text": "x", "expect_title": "Target"}))
    assert blocked["ok"] is False and blocked["refused"] == "confirmation-unavailable"
    assert blocked["risk"] == "consequential"
    assert blocked["risk_reason"] == "classification-error-fallback-consequential"
    assert blocked["confirmation_required"] is True
    assert blocked["confirm_armed"] is False
    assert srv_on.budget.used == 0
    srv_on.call_tool("stop", {})


def test_type_text_probe_unavailable_keeps_window_sensitive(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    typed = []
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 1},
    )
    monkeypatch.setattr(
        input_mod, "foreground_window",
        lambda: {"hwnd": 444, "title": "Bitwarden - Vault", "process": "bitwarden.exe",
                 "pid": 9, "rect": [0, 0, 800, 600]},
    )
    monkeypatch.setattr(uia_mod, "probe_focused_element", lambda **kw: {
        "uia_available": False, "found": None, "element": None, "reason": "uia-timeout",
    })
    body = _body(srv.call_tool("type_text", {"text": "secret", "expect_title": "Bitwarden"}))
    assert body["ok"] is False and body["refused"] == "sensitive-target"
    assert body["risk"] == "sensitive" and body["risk_reason"] == "password-manager"
    assert "need_human" in body["hint"]
    assert typed == [] and srv.budget.used == 0
    row = _rows(srv)[-1]
    assert row["refused"] == "sensitive-target"
    assert row["risk"] == "sensitive" and row["risk_reason"] == "password-manager"
    assert "classification-error-fallback-consequential" not in json.dumps(body)
    srv.call_tool("stop", {})


def test_dry_run_type_text_other_window_treats_probe_unavailable(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    probe_calls = []
    monkeypatch.setattr(
        uia_mod, "probe_focused_element",
        lambda **kw: probe_calls.append(kw) or {
            "uia_available": True, "found": True, "reason": None,
            "element": {"name": "Body", "automation_id": "edit", "class": "Edit",
                        "role": "Edit", "is_password": False},
        },
    )
    monkeypatch.setattr(
        input_mod, "foreground_window",
        lambda: {"hwnd": 999, "title": "Other Window", "process": "other.exe",
                 "pid": 5, "rect": [0, 0, 800, 600]},
    )
    dry = _body(srv.call_tool("type_text", {
        "text": "x", "expect_title": "Target", "window": "Notepad", "dry_run": True,
    }))
    wd = dry["would_do"]
    assert dry["ok"] is True and dry["dry_run"] is True
    assert probe_calls == [], "must not read another window's focused element"
    assert wd["target"]["hwnd"] == HWND
    assert wd["risk"] == "consequential"
    assert wd["risk_reason"] == "classification-error-fallback-consequential"
    assert wd["confirmation"] == "not-required-by-config"
    assert wd["would_refuse"] is None
    assert srv.budget.used == 0
    srv.call_tool("stop", {})

    srv_on = _make_server(tmp_path / "on", monkeypatch, env={"CU_CONFIRM_RISK": "1"})
    srv_on.call_tool("start", {})
    monkeypatch.setattr(
        input_mod, "foreground_window",
        lambda: {"hwnd": 999, "title": "Other Window", "process": "other.exe",
                 "pid": 5, "rect": [0, 0, 800, 600]},
    )
    dry_on = _body(srv_on.call_tool("type_text", {
        "text": "x", "expect_title": "Target", "window": "Notepad", "dry_run": True,
    }))
    assert dry_on["would_do"]["risk"] == "consequential"
    assert dry_on["would_do"]["confirmation_required"] is True
    assert dry_on["would_do"]["would_refuse"] == "confirmation-unavailable"
    assert srv_on.budget.used == 0
    srv_on.call_tool("stop", {})


def test_uia_probe_focused_element_returns_metadata_and_degrades(
    _benign_focused_element_probe,
):
    real_probe = _benign_focused_element_probe

    class _El:
        CurrentName = "User Password"
        CurrentAutomationId = "api_token"
        CurrentClassName = "Edit"
        CurrentControlType = 50004
        CurrentIsPassword = 0

    class _Uia:
        def GetFocusedElement(self):
            return _El()

    class _W:
        def __init__(self, uia):
            self.uia = uia

        def submit(self, fn, timeout=None, cancel_event=None, abandon_event=None):
            return fn(self.uia)

    res = real_probe(worker=_W(_Uia()))
    assert res["uia_available"] is True and res["found"] is True
    assert res["element"]["name"] == "User Password"
    assert res["element"]["automation_id"] == "api_token"
    assert res["element"]["is_password"] is False

    class _Boom:
        def GetFocusedElement(self):
            raise RuntimeError("no uia")

    err = real_probe(worker=_W(_Boom()))
    assert err["uia_available"] is False and err["found"] is None
    assert "GetFocusedElement failed" in err["reason"]

    class _NoneUia:
        def GetFocusedElement(self):
            return None

    none = real_probe(worker=_W(_NoneUia()))
    assert none["uia_available"] is True and none["found"] is False


def test_move_elevated_target_is_sensitive_elevation(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(
        safety_mod, "target_elevation",
        lambda x, y, **kw: {"verdict": "elevated", "detail": "higher", "target": {"pid": 1}},
    )
    moved = []
    monkeypatch.setattr(input_mod, "move_to", lambda x, y: moved.append((x, y)))
    body = _body(srv.call_tool("move", {"x": 5, "y": 6}))
    assert body["ok"] is False and body["refused"] == "needs-elevation"
    assert body["risk"] == "sensitive" and body["risk_reason"] == "elevation"
    assert "need_human" in body["hint"]
    assert moved == [] and srv.budget.used == 0
    row = _rows(srv)[-1]
    assert row["action"] == "move" and row["risk"] == "sensitive"
    dry = _body(srv.call_tool("move", {"x": 5, "y": 6, "dry_run": True}))
    assert dry["would_do"]["risk"] == "sensitive"
    assert dry["would_do"]["risk_reason"] == "elevation"
    assert dry["would_do"]["would_refuse"] == "needs-elevation"
    srv.call_tool("stop", {})


def test_set_value_prepare_password_refusal_carries_risk(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50004, automation_id="pw")
    monkeypatch.setattr(
        uia_mod, "prepare_set_value",
        lambda *a, **k: (_ for _ in ()).throw(
            uia_mod.UiaActionRefused(
                "sensitive-target", "password field or password-manager process"
            )
        ),
    )
    body = _body(srv.call_tool("set_value", {"ref": ref, "text": "x"}))
    assert body["ok"] is False and body["refused"] == "sensitive-target"
    assert body["risk"] == "sensitive" and body["risk_reason"] == "password-field"
    assert srv.budget.used == 0
    row = _rows(srv)[-1]
    assert row["refused"] == "sensitive-target"
    assert row["risk"] == "sensitive" and row["risk_reason"] == "password-field"
    srv.call_tool("stop", {})


def test_point_target_missing_or_unreadable_window_falls_back(tmp_path, monkeypatch):
    logs = []
    srv = _make_server(tmp_path, monkeypatch, log=logs.append)
    srv.call_tool("start", {})
    monkeypatch.setattr(input_mod, "window_at_skip_own", lambda x, y, own=None: None)
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is True
    assert body["risk"] == "consequential"
    assert body["risk_reason"] == "classification-error-fallback-consequential"
    assert len([ln for ln in logs if "risk context failed" in ln]) == 1
    srv.call_tool("stop", {})

    logs2 = []
    srv2 = _make_server(tmp_path / "meta", monkeypatch, log=logs2.append)
    srv2.call_tool("start", {})
    monkeypatch.setattr(
        input_mod, "window_at_skip_own", lambda x, y, own=None: {"hwnd": 999}
    )
    monkeypatch.setattr(input_mod, "describe_window", lambda hwnd: {})
    monkeypatch.setattr(safety_mod, "window_class_of", lambda hwnd: "")
    with pytest.raises(RuntimeError):
        srv2._window_risk_info({"hwnd": 999})
    meta = _body(srv2.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert meta["ok"] is True
    assert meta["risk"] == "consequential"
    assert meta["risk_reason"] == "classification-error-fallback-consequential"
    assert len([ln for ln in logs2 if "risk context failed" in ln]) == 1
    srv2.call_tool("stop", {})


def test_refusal_risk_fields_consistent_on_later_gates(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    mismatch = _body(srv.call_tool("type_text", {
        "text": "x", "expect_title": "Other Window",
    }))
    assert mismatch["ok"] is False and mismatch["refused"] == "focus-mismatch"
    assert mismatch["risk"] == "reversible"
    assert mismatch["confirmation_required"] is False
    row = _rows(srv)[-1]
    assert row["refused"] == "focus-mismatch" and row["risk"] == "reversible"
    assert row["confirmation_required"] is False

    # _mutate's in-lock budget refusal (the preflight budget gate refuses
    # before risk classification exists; this one is AFTER 2c)
    budgeted = _make_server(tmp_path / "b", monkeypatch)
    budgeted.call_tool("start", {})
    monkeypatch.setattr(budgeted.budget, "try_consume", lambda: False)
    second = _body(budgeted.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert second["ok"] is False and second["refused"] == "budget-exhausted"
    assert second["risk"] == "reversible"
    assert second["confirmation_required"] is False
    assert _rows(budgeted)[-1]["risk"] == "reversible"
    budgeted.call_tool("stop", {})

    busy = _make_server(tmp_path / "y", monkeypatch, env={"CU_YIELD_MAX_WAIT_MS": "20"})
    busy.call_tool("start", {})

    class _BusyMonitor:
        def snapshot(self):
            return {"armed": True, "hook_armed": True, "error": None,
                    "last_physical_input_age_ms": 0, "physical_buttons_down": 0,
                    "last_event_seq": 0}

        def event_seq(self):
            return 0

        def stop(self, timeout_s=2.0):
            return None

    busy.input_monitor = _BusyMonitor()
    busy._monitor_attempted = True
    waited = _body(busy.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert waited["ok"] is False and waited["refused"] == "user-input-busy"
    assert waited["risk"] == "reversible"
    assert waited["confirmation_required"] is False
    row_busy = _rows(busy)[-1]
    assert row_busy["refused"] == "user-input-busy"
    assert row_busy["risk"] == "reversible"
    busy.call_tool("stop", {})
    srv.call_tool("stop", {})


def test_dry_run_elevation_passes_skip_hwnds(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(srv, "_own_overlay_hwnds", lambda: {777})
    seen = []

    def elev(x, y, skip_hwnds=None):
        seen.append(skip_hwnds)
        return {"verdict": "ok", "detail": None, "target": None}

    monkeypatch.setattr(safety_mod, "target_elevation", elev)
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "dry_run": True}))
    assert body["ok"] is True
    assert seen and all(value == {777} for value in seen), seen
    srv.call_tool("stop", {})


# =========================================================================
# P3-D dry_run would_do enhancement
# =========================================================================


def test_dry_run_would_do_target_capture_delivery_and_risk(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    injected, focused = [], []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: injected.append(a))
    monkeypatch.setattr(input_mod, "focus_window", lambda h: focused.append(h) or True)

    click = _body(srv.call_tool("click", {"x": 5, "y": 6, "dry_run": True}))
    wd = click["would_do"]
    assert click["ok"] is True and click["dry_run"] is True
    assert wd["risk"] == "reversible" and wd["confirmation_required"] is False
    assert wd["target"] == {"hwnd": HWND, "title": "Target - Notepad", "process": "notepad.exe"}
    assert wd["capture_xy"] == [5, 6]
    assert wd["delivery"]["method"] == "mouse" and wd["delivery"]["path"] == "mouse"
    assert wd["would_refuse"] is None
    assert click["preflight"]["risk"] == "reversible"
    assert _rows(srv)[-1]["risk"] == "reversible"
    assert _rows(srv)[-1]["would_do"]["would_refuse"] is None

    # type_text dry_run: static focus-mismatch is reported in would_refuse
    mismatch = _body(srv.call_tool("type_text", {
        "text": "hi", "expect_title": "Other Window", "dry_run": True,
    }))
    assert mismatch["would_do"]["would_refuse"] == "focus-mismatch"
    assert mismatch["would_do"]["risk"] == "reversible"
    assert mismatch["would_do"]["target"]["hwnd"] == HWND
    assert mismatch["would_do"]["delivery"]["method"] == "focused-control"
    assert mismatch["would_do"]["capture_xy"] is None

    # click under panic: dry_run still answers, and reports what would refuse
    srv.panic.state = "user"
    panic_dry = _body(srv.call_tool("click", {"x": 5, "y": 6, "dry_run": True}))
    assert panic_dry["ok"] is True and panic_dry["would_do"]["would_refuse"] == "user-took-control"
    srv.panic.state = "ai"

    assert injected == [] and focused == []
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_dry_run_click_element_risk_delivery_and_sensitive_refusals(tmp_path, monkeypatch):
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    dry = _body(srv.call_tool("click_element", {"ref": ref, "dry_run": True}))
    wd = dry["would_do"]
    assert dry["ok"] is True and dry["dry_run"] is True
    assert wd["risk"] == "consequential"
    assert wd["confirmation_required"] is False
    assert wd["confirmation"] == "not-required-by-config"
    assert wd["delivery"]["path"] == "pattern"
    assert wd["delivery"]["method"] == "uia-invoke"
    assert wd["delivery"]["pattern_used"] == "invoke"
    assert wd["target"]["hwnd"] == HWND and wd["target"]["title"] == "Target - Notepad"
    assert wd["would_refuse"] is None
    assert srv.budget.used == 0

    # CU_CONFIRM_RISK=1 dry_run marks confirmation_required and reports the
    # fail-closed refusal (no wait/inject; placeholder refused until P3-2)
    srv_on = _make_server(tmp_path / "on", monkeypatch, env={"CU_CONFIRM_RISK": "1"})
    srv_on.call_tool("start", {})
    ref_on = srv_on._uia_refs.ref_for([1, 2], HWND, control_type=50000,
                                      automation_id="btn_delete")
    dry_on = _body(srv_on.call_tool("click_element", {"ref": ref_on, "dry_run": True}))
    assert dry_on["would_do"]["risk"] == "consequential"
    assert dry_on["would_do"]["confirmation_required"] is True
    assert dry_on["would_do"]["confirmation"] == "required"
    assert dry_on["would_do"]["would_refuse"] == "confirmation-unavailable"
    assert dry_on["preflight"]["would_refuse"] == "confirmation-unavailable"
    assert srv_on.budget.used == 0
    srv_on.call_tool("stop", {})

    # disabled element -> static would_refuse element-disabled
    st_disabled = _element_state(name="Delete", enabled=False)
    _patch_pattern_click(monkeypatch, st_disabled)
    ref3 = srv._uia_refs.ref_for([3, 4], HWND, control_type=50000, automation_id="ok")
    disabled = _body(srv.call_tool("click_element", {"ref": ref3, "dry_run": True}))
    assert disabled["would_do"]["would_refuse"] == "element-disabled"
    assert disabled["would_do"]["uia"]["would_refuse"] == "element-disabled"

    # set_value password field -> sensitive risk + would_refuse sensitive-target
    st_pw = _element_state(name="Password", is_password=True, control_type=50004)
    st_pw["class"] = "Edit"
    monkeypatch.setattr(
        uia_mod, "prepare_set_value",
        lambda *a, **k: {"state": dict(st_pw), "has_value_pattern": False, "readonly": False,
                          "tree_changed": None, "target_identity_preserved": None},
    )
    ref_pw = srv._uia_refs.ref_for([5, 6], HWND, control_type=50004, automation_id="pw")
    pw = _body(srv.call_tool("set_value", {"ref": ref_pw, "text": "x", "dry_run": True}))
    assert pw["would_do"]["risk"] == "sensitive"
    assert pw["would_do"]["risk_reason"] == "password-field"
    assert pw["would_do"]["would_refuse"] == "sensitive-target"
    assert pw["would_do"]["confirmation_required"] is False
    assert "name" not in pw["would_do"]["uia"]["element"]
    assert srv.budget.used == 0
    srv.call_tool("stop", {})
