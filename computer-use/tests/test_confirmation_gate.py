"""P3-C physical human confirmation: hotkeys, waiting, binding, banner, codes."""

from __future__ import annotations

import hashlib
import json
import threading

from PIL import Image

from computeruse import capture as capture_mod
from computeruse import capture_backend as cb
from computeruse import confirmation as confirmation_mod
from computeruse import indicator as indicator_mod
from computeruse import input as input_mod
from computeruse import native_input as native_mod
from computeruse import safety as safety_mod
from computeruse import server as cu_server
from computeruse import session as session_mod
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
CONFIRM_ENV = (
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


class _FakeConfirmMonitor:
    """Physical-input monitor double exposing the P3-C confirm event queue."""

    def __init__(self, *, armed=True, actions=None, on_action=None, on_poll=None,
                 age_ms=1000, buttons_down=0):
        self.armed_flag = bool(armed)
        self.actions = list(actions or [])
        self.on_action = on_action
        self.on_poll = on_poll
        self._seq = 0
        self._action = None
        self.poll_calls = 0
        self.age_ms = age_ms
        self.buttons_down = int(buttons_down)

    def snapshot(self):
        return {
            "armed": self.armed_flag,
            "hook_armed": self.armed_flag,
            "error": None if self.armed_flag else "test-unavailable",
            "last_physical_input_age_ms": self.age_ms,
            "physical_buttons_down": self.buttons_down,
            "last_event_seq": 0,
        }

    @property
    def armed(self):
        return self.armed_flag

    def event_seq(self):
        return 0

    def confirm_event_seq(self):
        return int(self._seq)

    def confirm_action_since(self, seq):
        self.poll_calls += 1
        if self.on_poll is not None:
            self.on_poll(self.poll_calls)
        if self._seq <= int(seq) and self.actions:
            action = self.actions.pop(0)
            self._action = action
            self._seq += 1
            if self.on_action is not None:
                self.on_action(action)
        if self._seq > int(seq):
            return self._action
        return None

    def stop(self, timeout_s=2.0):
        return None


class _FakeIndicator:
    def __init__(self):
        self.banner_texts = []
        self.banner_shown = []
        self.sounds = 0

    def set_banner_text(self, text):
        self.banner_texts.append(text)

    def show_banner_now(self, text=None):
        self.banner_shown.append(text)

    def play_confirm_tone(self):
        self.sounds += 1

    def pulse(self, x=None, y=None):
        pass

    def snapshot(self):
        return {"enabled": False, "capture_mode": "off", "capture_timeouts": 0}


def _make_server(
    tmp_path, monkeypatch, *, env=None, budget=0, log=None, monitor=None, indicator=None
):
    for key in CONFIRM_ENV:
        monkeypatch.delenv(key, raising=False)
    for key, value in (env or {}).items():
        monkeypatch.setenv(key, str(value))
    srv = ComputerUseServer(
        budget=budget,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
        log=log if log is not None else (lambda _m: None),
        indicator=indicator,
        filter_backend=_FakeFilter(),
        shared=True,
        image_ledger=ImageLedger(),
        input_monitor=monitor,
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
    # Deterministic RuntimeId-alive probe for confirmation stale checks.
    monkeypatch.setattr(
        uia_mod, "probe_runtime_alive",
        lambda win, entry: {"uia_available": True, "found": True, "reason": None},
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


def _short_confirm(srv, monkeypatch, timeout_s=0.06):
    monkeypatch.setattr(confirmation_mod, "CONFIRM_POLL_S", 0.01)
    srv._risk_policy["confirm_timeout_s"] = timeout_s


# =========================================================================
# Phase 1: confirm hotkey detection
# =========================================================================


def test_confirm_hotkey_pure_predicates():
    mods = {"ctrl": True, "alt": True, "shift": True}
    assert native_mod.confirm_hotkey_action(native_mod.CONFIRM_APPROVE_VK, mods, False) == "approve"
    assert native_mod.confirm_hotkey_action(native_mod.CONFIRM_DENY_VK, mods, False) == "deny"
    assert native_mod.is_confirm_hotkey(0x78, mods, False) is True
    assert native_mod.is_confirm_hotkey(0x77, mods, False) is True

    # injected keys never count (our own SendInput / lower-IL injector)
    assert native_mod.confirm_hotkey_action(0x78, mods, True) is None
    assert native_mod.is_confirm_hotkey(0x78, mods, True) is False
    assert native_mod.is_confirm_hotkey(0x77, mods, True) is False

    # each missing modifier rejects
    for missing in ("ctrl", "alt", "shift"):
        state = dict(mods)
        state[missing] = False
        assert native_mod.is_confirm_hotkey(0x78, state, False) is False
        assert native_mod.confirm_hotkey_action(0x77, state, False) is None
    assert native_mod.is_confirm_hotkey(0x78, {}, False) is False
    # fake/stuck modifier truthiness still requires all three
    assert native_mod.is_confirm_hotkey(
        0x78, {"ctrl": True, "alt": True, "shift": False}, False
    ) is False

    # other F-keys are not confirmation keys
    assert native_mod.is_confirm_hotkey(0x76, mods, False) is False  # F7
    assert native_mod.is_confirm_hotkey(0x7B, mods, False) is False  # F12
    assert native_mod.is_confirm_hotkey(0x75, mods, False) is False  # F6

    # alternate key spellings / set form
    assert native_mod.is_confirm_hotkey(
        0x78, {"CTRL": 1, "Alt": "yes", "Shift": 1}, False
    ) is True
    assert native_mod.is_confirm_hotkey(0x78, {0x11, 0x12, 0x10}, False) is True
    assert native_mod.is_confirm_hotkey(0x78, {0x11, 0x10}, False) is False


def test_monitor_tracks_physical_modifiers_and_confirm_hotkeys():
    # mod_crosscheck=lambda: None = OS async state unavailable -> tracked only.
    mon = native_mod.PhysicalInputMonitor(clock=lambda: 100.0, mod_crosscheck=lambda: None)
    # injected modifiers are ignored completely
    assert mon._record_keyboard(
        native_mod.WM_KEYDOWN,
        native_mod.LLKHF_INJECTED | native_mod.LLKHF_LOWER_IL_INJECTED,
        vk=0x11,
    ) is False
    assert mon.physical_modifier_state() == {"ctrl": False, "alt": False, "shift": False}

    for vk in (0x11, 0x12, 0x10):
        assert mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=vk) is True
    assert mon.physical_modifier_state() == {"ctrl": True, "alt": True, "shift": True}
    assert mon.confirm_event_seq() == 0

    # injected F9 cannot approve
    assert mon._record_keyboard(
        native_mod.WM_KEYDOWN, native_mod.LLKHF_INJECTED, vk=0x78
    ) is False
    assert mon.confirm_event_seq() == 0

    # physical F9 approves (Ctrl+Alt+Shift+ dimension)
    mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=0x78)
    assert mon.confirm_event_seq() == 1
    assert mon.confirm_action_since(0) == "approve"
    assert mon.confirm_action_since(1) is None

    # release shift -> physical F8 does NOT deny
    mon._record_keyboard(native_mod.WM_KEYUP, 0, vk=0x10)
    assert mon.physical_modifier_state()["shift"] is False
    mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=0x77)
    assert mon.confirm_event_seq() == 1

    # re-press shift -> physical F8 denies
    mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=0x10)
    mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=0x77)
    assert mon.confirm_event_seq() == 2
    assert mon.confirm_action_since(1) == "deny"


def test_monitor_cross_checks_async_modifiers_and_heals_stuck_tracked_state():
    cross = {"ctrl": True, "alt": True, "shift": True}
    mon = native_mod.PhysicalInputMonitor(
        clock=lambda: 100.0, mod_crosscheck=lambda: dict(cross)
    )
    for vk in (0x11, 0x12, 0x10):
        mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=vk)
    assert mon.physical_modifier_state() == {"ctrl": True, "alt": True, "shift": True}

    # A lost SHIFT keyup left the tracked set stuck ON; the OS async state is
    # ground truth -> F9 must NOT confirm and the stuck modifier is healed.
    cross["shift"] = False
    mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=0x78)
    assert mon.confirm_event_seq() == 0
    assert mon.physical_modifier_state()["shift"] is False
    assert mon.physical_modifier_state()["ctrl"] is True

    # All three physically down per the OS -> F9 confirms again.
    cross["shift"] = True
    mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=0x10)
    mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=0x78)
    assert mon.confirm_event_seq() == 1
    assert mon.confirm_action_since(0) == "approve"

    # reset_modifiers (desktop-switch self-heal) clears the tracked set.
    mon.reset_modifiers()
    assert mon.physical_modifier_state() == {"ctrl": False, "alt": False, "shift": False}


def test_monitor_confirm_survives_async_key_state_lagging_one_event():
    """WH_KEYBOARD_LL fires BEFORE the OS async key state updates.

    A modifier's own keydown must only be tracked (never healed by a stale
    async read); only F9/F8 runs the cross-check.  Lagging async state must
    therefore keep the tracked modifiers and approve on physical F9.
    """
    cross = {"ctrl": False, "alt": False, "shift": False}
    mon = native_mod.PhysicalInputMonitor(
        clock=lambda: 100.0, mod_crosscheck=lambda: dict(cross)
    )
    for vk, name in ((0x11, "ctrl"), (0x12, "alt"), (0x10, "shift")):
        mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=vk)
        assert mon.physical_modifier_state()[name] is True, "lagged async must not heal"
        assert mon.confirm_event_seq() == 0
    assert mon.physical_modifier_state() == {"ctrl": True, "alt": True, "shift": True}

    # By the time F9 arrives the async state has caught up -> approve.
    cross.update(ctrl=True, alt=True, shift=True)
    mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=0x78)
    assert mon.confirm_event_seq() == 1
    assert mon.confirm_action_since(0) == "approve"

    # Async still lagging at F9 (reports a modifier up) -> veto, no confirm.
    cross["alt"] = False
    mon._record_keyboard(native_mod.WM_KEYDOWN, 0, vk=0x78)
    assert mon.confirm_event_seq() == 1


def test_control_status_reports_armed_confirmation(tmp_path, monkeypatch):
    mon = _FakeConfirmMonitor(armed=True)
    srv = _make_server(
        tmp_path, monkeypatch, monitor=mon,
        env={"CU_CONFIRM_RISK": "1", "CU_CONFIRM_TIMEOUT_S": "20"},
    )
    srv.call_tool("start", {})
    conf = _body(srv.call_tool("control_status", {}))["confirmation"]
    assert conf["confirm_armed"] is True
    assert conf["confirm_risk"] is True
    assert conf["confirm_timeout_s"] == 20
    assert "Ctrl+Alt+Shift+F9" in conf["note"]
    assert "Ctrl+Alt+Shift+F8" in conf["note"]
    srv.call_tool("stop", {})


# =========================================================================
# Phase 2: waiting, codes, binding, no-focus-before-confirm
# =========================================================================


def test_confirmation_f9_approves_and_executes(tmp_path, monkeypatch):
    executed = []
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st, executed=executed)
    mon = _FakeConfirmMonitor(actions=["approve"])
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_CONFIRM_RISK": "1"})
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is True
    assert body["delivery"]["method"] == "uia-invoke"
    assert body["risk"] == "consequential"
    assert body["confirmation_required"] is True
    assert body["confirmation"] == "approved"
    assert len(executed) == 1 and srv.budget.used == 1
    row = _rows(srv)[-1]
    assert row["risk"] == "consequential" and row["confirmation"] == "approved"
    assert "binding" not in json.dumps(body)
    srv.call_tool("stop", {})


def test_confirmation_timeout_refused_zero_side_effects(tmp_path, monkeypatch):
    executed = []
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st, executed=executed)
    mon = _FakeConfirmMonitor(actions=[])
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_CONFIRM_RISK": "1"})
    _short_confirm(srv, monkeypatch, 0.06)
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "confirmation-timeout"
    assert body["risk"] == "consequential"
    assert body["confirmation_required"] is True
    assert body["confirm_armed"] is True
    assert "timed out" in body["hint"] and "Ctrl+Alt+Shift+F9" in body["hint"]
    assert executed == [] and srv.budget.used == 0
    row = _rows(srv)[-1]
    assert row["refused"] == "confirmation-timeout"
    assert row["risk"] == "consequential"
    srv.call_tool("stop", {})


def test_confirmation_f8_deny_refused_zero_side_effects(tmp_path, monkeypatch):
    executed = []
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st, executed=executed)
    mon = _FakeConfirmMonitor(actions=["deny"])
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_CONFIRM_RISK": "1"})
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "confirmation-denied"
    assert body["risk"] == "consequential"
    assert body["confirm_armed"] is True
    assert "Ctrl+Alt+Shift+F8" in body["hint"]
    assert executed == [] and srv.budget.used == 0
    assert _rows(srv)[-1]["refused"] == "confirmation-denied"
    srv.call_tool("stop", {})


def test_confirmation_wait_interrupted_by_panic_and_stop_event(tmp_path, monkeypatch):
    # panic toggled while waiting -> immediate user-took-control, no inject/budget
    executed = []
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st, executed=executed)
    holder = {}

    def panic_poll(_n):
        holder["srv"].panic.state = "user"

    mon = _FakeConfirmMonitor(actions=[], on_poll=panic_poll)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_CONFIRM_RISK": "1"})
    _short_confirm(srv, monkeypatch, 0.5)
    holder["srv"] = srv
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "user-took-control"
    assert body["risk"] == "consequential"
    assert executed == [] and srv.budget.used == 0
    srv.panic.state = "ai"
    srv.call_tool("stop", {})

    # stop_event set while waiting -> confirmation-stale (session-stopped);
    # the panic state is still "ai", so user-took-control would contradict it.
    def stop_poll(_n):
        holder2["srv"].session.stop_event.set()

    holder2 = {}
    mon2 = _FakeConfirmMonitor(actions=[], on_poll=stop_poll)
    srv2 = _make_server(tmp_path / "stop", monkeypatch, monitor=mon2, env={"CU_CONFIRM_RISK": "1"})
    _short_confirm(srv2, monkeypatch, 0.5)
    holder2["srv"] = srv2
    srv2.call_tool("start", {})
    ref2 = srv2._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body2 = _body(srv2.call_tool("click_element", {"ref": ref2, "settle_ms": 0}))
    assert body2["ok"] is False and body2["refused"] == "confirmation-stale"
    assert body2["detail"] == "session-stopped"
    assert body2["risk"] == "consequential" and body2["confirm_armed"] is True
    assert executed == [] and srv2.budget.used == 0
    srv2.session.stop_event = threading.Event()
    srv2.call_tool("stop", {})

    # session state leaves ACTIVE mid-wait (no stop_event) -> session-not-started
    holder3 = {}

    def idle_poll(_n):
        holder3["srv"].session.state = session_mod.IDLE

    mon3 = _FakeConfirmMonitor(actions=[], on_poll=idle_poll)
    srv3 = _make_server(tmp_path / "idle", monkeypatch, monitor=mon3, env={"CU_CONFIRM_RISK": "1"})
    _short_confirm(srv3, monkeypatch, 0.5)
    holder3["srv"] = srv3
    srv3.call_tool("start", {})
    ref3 = srv3._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body3 = _body(srv3.call_tool("click_element", {"ref": ref3, "settle_ms": 0}))
    assert body3["ok"] is False and body3["refused"] == "confirmation-stale"
    assert body3["detail"] == "session-not-started"
    assert executed == [] and srv3.budget.used == 0
    srv3.call_tool("stop", {})


def test_confirmation_not_armed_refuses_unavailable(tmp_path, monkeypatch):
    executed = []
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st, executed=executed)
    mon = _FakeConfirmMonitor(armed=False)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_CONFIRM_RISK": "1"})
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "confirmation-unavailable"
    assert body["confirm_armed"] is False
    assert "Human confirmation hook is not armed" in body["hint"]
    assert executed == [] and srv.budget.used == 0
    srv.call_tool("stop", {})


def test_confirmation_stale_after_session_or_target_change(tmp_path, monkeypatch):
    # session_seq changes during the wait -> confirmation-stale
    executed = []
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st, executed=executed)
    holder = {}

    def bump_seq(_action):
        holder["srv"].session.session_seq += 1

    mon = _FakeConfirmMonitor(actions=["approve"], on_action=bump_seq)
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_CONFIRM_RISK": "1"})
    holder["srv"] = srv
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "confirmation-stale"
    assert body["risk"] == "consequential"
    assert body["detail"] == "session-seq-changed"
    assert executed == [] and srv.budget.used == 0
    assert _rows(srv)[-1]["refused"] == "confirmation-stale"
    srv.call_tool("stop", {})

    # target focus window changes during the wait -> confirmation-stale
    holder2 = {}

    def swap_foreground(_action):
        holder2["monkeypatch"].setattr(
            input_mod, "foreground_window",
            lambda: {"hwnd": 999, "title": "Other", "process": "other.exe",
                     "pid": 5, "rect": [0, 0, 800, 600]},
        )

    mon2 = _FakeConfirmMonitor(actions=["approve"], on_action=swap_foreground)
    srv2 = _make_server(tmp_path / "target", monkeypatch, monitor=mon2,
                        env={"CU_CONFIRM_RISK": "1"})
    holder2["monkeypatch"] = monkeypatch
    monkeypatch.setattr(uia_mod, "probe_focused_element", lambda **kw: {
        "uia_available": True, "found": True, "reason": None,
        "element": {"name": "Delete", "automation_id": "btn_delete", "class": "Button",
                    "role": "Button", "is_password": False},
    })
    typed = []
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 1},
    )
    srv2.call_tool("start", {})
    body2 = _body(srv2.call_tool("type_text", {"text": "x", "expect_title": "Target"}))
    assert body2["ok"] is False and body2["refused"] == "confirmation-stale"
    assert typed == [] and srv2.budget.used == 0
    srv2.call_tool("stop", {})


def test_confirmation_binding_mismatch_and_ref_gone_direct(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    args = {"x": 1, "y": 2, "settle_ms": 0}
    snapshot = srv._confirmation_snapshot("click", args, target_window={"hwnd": HWND})
    # unchanged args/target -> not stale
    assert srv._confirmation_stale_reason(
        snapshot, "click", args, target_window={"hwnd": HWND}
    ) is None
    # changed args -> binding mismatch -> confirmation-stale
    stale = srv._confirmation_stale_refusal(
        snapshot, "click", {"x": 9, "y": 2, "settle_ms": 0},
        target_window={"hwnd": HWND},
        risk_fields={"risk": "consequential", "confirmation_required": True},
    )
    assert stale["refused"] == "confirmation-stale"
    assert stale["detail"] == "binding-mismatch"
    assert stale["risk"] == "consequential"
    # ref RuntimeId gone -> stale ref-gone
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="ok")
    ref_args = {"ref": ref, "settle_ms": 0}
    ref_snapshot = srv._confirmation_snapshot("click_element", ref_args)
    monkeypatch.setattr(
        uia_mod, "probe_runtime_alive",
        lambda win, entry: {"uia_available": True, "found": False, "reason": None},
    )
    assert srv._confirmation_stale_reason(ref_snapshot, "click_element", ref_args) == "ref-gone"
    srv.call_tool("stop", {})


def test_confirmation_refusal_does_not_focus_window_target(tmp_path, monkeypatch):
    # window: target whose risk is consequential via CU_RISK_PATTERNS; deny/timeout
    # must refuse BEFORE focus_window (zero focus calls, zero inject/budget).
    for actions, policy_timeout, expected in (
        (["deny"], 0.5, "confirmation-denied"),
        ([], 0.05, "confirmation-timeout"),
    ):
        focus_calls = []
        clicks = []
        mon = _FakeConfirmMonitor(actions=list(actions))
        srv = _make_server(
            tmp_path / str(expected), monkeypatch, monitor=mon,
            env={"CU_CONFIRM_RISK": "1", "CU_RISK_PATTERNS": "Notepad"},
        )
        if actions == []:
            _short_confirm(srv, monkeypatch, policy_timeout)
        monkeypatch.setattr(
            input_mod, "focus_window", lambda hwnd: focus_calls.append(int(hwnd)) or True
        )
        monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
        srv.call_tool("start", {})
        body = _body(srv.call_tool("click", {
            "x": 5, "y": 6, "window": "Notepad", "settle_ms": 0,
        }))
        assert body["ok"] is False and body["refused"] == expected, (expected, body)
        assert body["risk"] == "consequential"
        assert focus_calls == [], "confirmation failure must not move focus"
        assert clicks == [] and srv.budget.used == 0
        assert _rows(srv)[-1]["refused"] == expected
        srv.call_tool("stop", {})


def test_confirmation_window_target_approve_prompts_once_and_focuses_after(
    tmp_path, monkeypatch
):
    order = []
    focus_calls = []
    clicks = []
    mon = _FakeConfirmMonitor(actions=["approve"], on_action=lambda _a: order.append("approve"))
    srv = _make_server(
        tmp_path, monkeypatch, monitor=mon,
        env={"CU_CONFIRM_RISK": "1", "CU_RISK_PATTERNS": "Notepad"},
    )

    def _focus(hwnd):
        order.append("focus")
        focus_calls.append(int(hwnd))
        return True

    monkeypatch.setattr(input_mod, "focus_window", _focus)
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    srv.call_tool("start", {})
    body = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "window": "Notepad", "settle_ms": 0,
    }))
    assert body["ok"] is True, body
    assert body["risk"] == "consequential"
    assert body["confirmation"] == "approved"
    assert mon.poll_calls >= 1 and mon.actions == [], "prompted exactly once"
    assert focus_calls and focus_calls[0] == HWND
    assert order.index("approve") < order.index("focus"), "focus only after approval"
    assert len(clicks) == 1 and srv.budget.used == 1
    srv.call_tool("stop", {})


# =========================================================================
# Phase 3: banner / sound / indicator degrade
# =========================================================================


def test_confirmation_banner_text_never_contains_typed_body():
    secret = "SECRET-PW-1234"
    text = confirmation_mod.confirmation_banner_text(
        "type_text", {"text": secret, "expect_title": "My Bank - Login"},
        target_title="My Bank - Login",
    )
    assert secret not in text
    assert "输入 14 字符文本" in text
    assert "Ctrl+Alt+Shift+F9" in text and "Ctrl+Alt+Shift+F8" in text
    assert "批准" in text and "拒绝" in text

    click_text = confirmation_mod.confirmation_banner_text(
        "click_element", {"ref": "e1"}, target_title="Target - Notepad",
        element_name="Delete",
    )
    assert "click_element" in click_text and "Delete" in click_text
    assert "Target - Notepad" in click_text
    assert "Ctrl+Alt+Shift+F9" in click_text and "Ctrl+Alt+Shift+F8" in click_text


def test_confirmation_banner_and_sound_with_indicator(tmp_path, monkeypatch):
    secret = "SECRET-PW-1234"
    indicator = _FakeIndicator()
    mon = _FakeConfirmMonitor(actions=["approve"])
    srv = _make_server(
        tmp_path, monkeypatch, monitor=mon, indicator=indicator,
        env={"CU_CONFIRM_RISK": "1"},
    )
    monkeypatch.setattr(uia_mod, "probe_focused_element", lambda **kw: {
        "uia_available": True, "found": True, "reason": None,
        "element": {"name": "Delete", "automation_id": "btn_delete", "class": "Button",
                    "role": "Button", "is_password": False},
    })
    typed = []
    monkeypatch.setattr(
        input_mod, "type_text_focused",
        lambda *a, **k: typed.append(a) or {"method": "wm-char", "chars": 1},
    )
    srv.call_tool("start", {})
    body = _body(srv.call_tool("type_text", {"text": secret, "expect_title": "Target"}))
    assert body["ok"] is True and body["risk"] == "consequential"
    assert body["confirmation"] == "approved"
    assert len(typed) == 1
    assert indicator.sounds == 1
    assert len(indicator.banner_shown) == 1
    banner = indicator.banner_shown[0]
    assert indicator.banner_texts == [None], "banner override restored after the wait"
    assert secret not in banner
    assert "输入 14 字符文本" in banner
    assert "Ctrl+Alt+Shift+F9" in banner and "Ctrl+Alt+Shift+F8" in banner
    assert "type_text" in banner
    srv.call_tool("stop", {})


def test_confirmation_works_without_indicator_banner(tmp_path, monkeypatch):
    executed = []
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st, executed=executed)
    mon = _FakeConfirmMonitor(actions=["approve"])
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, indicator=None,
                       env={"CU_CONFIRM_RISK": "1"})
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is True and body["confirmation"] == "approved"
    assert len(executed) == 1
    srv.call_tool("stop", {})


def test_indicator_banner_override_and_confirm_tone_api():
    ind = indicator_mod.Indicator(mode="off", sound="off", env={})
    assert ind.banner_text() is None
    ind.set_banner_text("确认？ type_text · 输入 3 字符文本 · Ctrl+Alt+Shift+F9 批准 / Ctrl+Alt+Shift+F8 拒绝")
    assert ind.banner_text() == (
        "确认？ type_text · 输入 3 字符文本 · Ctrl+Alt+Shift+F9 批准 / Ctrl+Alt+Shift+F8 拒绝"
    )
    assert ind.play_confirm_tone() is False, "CU_INDICATOR_SOUND=off plays nothing"
    ind.clear_banner_text()
    assert ind.banner_text() is None

    ind2 = indicator_mod.Indicator(mode="off", sound="both", env={})
    played = []
    ind2._play = lambda kind: played.append(kind)
    assert ind2.play_confirm_tone() is True
    assert played == ["confirm"]


# =========================================================================
# Matrix: CU_CONFIRM_RISK=0 unaffected; act sub-steps use the same gate
# =========================================================================


def test_confirm_risk_zero_unaffected_no_confirmation_prompt(tmp_path, monkeypatch):
    executed = []
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st, executed=executed)
    indicator = _FakeIndicator()
    mon = _FakeConfirmMonitor(actions=[])
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, indicator=indicator)
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is True
    assert body["risk"] == "consequential"
    assert body["confirmation"] == "not-required-by-config"
    assert body["confirmation_required"] is False
    assert len(executed) == 1 and srv.budget.used == 1
    assert mon.poll_calls == 0
    assert indicator.banner_texts == [] and indicator.sounds == 0
    srv.call_tool("stop", {})


def test_act_substep_uses_the_same_confirmation_gate(tmp_path, monkeypatch):
    executed = []
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st, executed=executed)
    mon = _FakeConfirmMonitor(actions=["approve"])
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_CONFIRM_RISK": "1"})
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body = _body(srv.call_tool("act", {
        "steps": [
            {"tool": "click_element", "args": {"ref": ref, "settle_ms": 0}},
            {"tool": "wait", "args": {"ms": 0}},
        ],
        "include_image": False,
    }))
    assert body["completed"] is True
    assert body["results"][0]["status"] == "ok"
    assert body["results"][0]["result"]["confirmation"] == "approved"
    assert len(executed) == 1 and srv.budget.used == 1
    srv.call_tool("stop", {})

    # denied sub-step stops the batch with the confirmation-denied refusal
    mon2 = _FakeConfirmMonitor(actions=["deny"])
    srv2 = _make_server(tmp_path / "deny", monkeypatch, monitor=mon2,
                        env={"CU_CONFIRM_RISK": "1"})
    srv2.call_tool("start", {})
    ref2 = srv2._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body2 = _body(srv2.call_tool("act", {
        "steps": [
            {"tool": "click_element", "args": {"ref": ref2, "settle_ms": 0}},
            {"tool": "wait", "args": {"ms": 0}},
        ],
        "include_image": False,
    }))
    assert body2["completed"] is False
    assert body2["stop_reason"] == "refused:confirmation-denied"
    assert body2["results"][0]["status"] == "refused"
    assert body2["results"][1]["status"] == "skipped"
    assert body2["budget"]["used"] == 0
    srv2.call_tool("stop", {})


# =========================================================================
# Review round: window: target liveness / replacement stale detection
# =========================================================================


def _dead_window_shape(hwnd):
    """What `input.describe_window(dead hwnd)` returns: truthy, all empty."""
    return {"hwnd": int(hwnd), "title": "", "process": "unknown", "pid": 0, "rect": None}


def test_confirmation_window_target_dead_during_wait_refuses_stale(tmp_path, monkeypatch):
    """The approved `window:` target dies while waiting -> confirmation-stale.

    `describe_window(dead)` is a truthy dict (title "", process "unknown"), so a
    truthiness liveness check never fires and the dead target re-grades the
    call reversible -> unconfirmed inject.  Must be zero inject / zero budget.
    """
    focus_calls = []
    clicks = []
    holder = {}

    def kill_target(_action):
        mp = holder["monkeypatch"]
        mp.setattr(input_mod, "describe_window", _dead_window_shape)
        mp.setattr(safety_mod, "window_class_of", lambda hwnd: "")

    mon = _FakeConfirmMonitor(actions=["approve"], on_action=kill_target)
    srv = _make_server(
        tmp_path, monkeypatch, monitor=mon,
        env={"CU_CONFIRM_RISK": "1", "CU_RISK_PATTERNS": "Notepad"},
    )
    holder["monkeypatch"] = monkeypatch
    monkeypatch.setattr(
        input_mod, "focus_window", lambda hwnd: focus_calls.append(int(hwnd)) or True
    )
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    srv.call_tool("start", {})
    body = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "window": "Notepad", "settle_ms": 0,
    }))
    assert body["ok"] is False, body
    assert body["refused"] == "confirmation-stale"
    assert body["detail"] == "target-window-gone"
    assert body["risk"] == "consequential"
    assert body["confirmation_required"] is True
    assert body["confirm_armed"] is True
    assert focus_calls == [] and clicks == [] and srv.budget.used == 0
    assert _rows(srv)[-1]["refused"] == "confirmation-stale"
    srv.call_tool("stop", {})


def test_confirmation_window_target_replaced_or_gone_during_wait(tmp_path, monkeypatch):
    clicks = []
    holder = {}

    def drop_windows(_action):
        holder["monkeypatch"].setattr(
            input_mod, "find_windows", lambda pattern, limit=8: []
        )

    mon = _FakeConfirmMonitor(actions=["approve"], on_action=drop_windows)
    srv = _make_server(
        tmp_path / "gone", monkeypatch, monitor=mon,
        env={"CU_CONFIRM_RISK": "1", "CU_RISK_PATTERNS": "Notepad"},
    )
    holder["monkeypatch"] = monkeypatch
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    srv.call_tool("start", {})
    body = _body(srv.call_tool("click", {
        "x": 5, "y": 6, "window": "Notepad", "settle_ms": 0,
    }))
    assert body["refused"] == "confirmation-stale"
    assert body["detail"] == "target-window-gone"
    assert clicks == [] and srv.budget.used == 0
    srv.call_tool("stop", {})

    # the selector now resolves to a DIFFERENT live hwnd -> target-changed
    holder2 = {}

    def swap_hwnd(_action):
        holder2["monkeypatch"].setattr(
            input_mod, "find_windows",
            lambda pattern, limit=8: [dict(WIN, hwnd=999, title="Notepad Fresh")],
        )

    mon2 = _FakeConfirmMonitor(actions=["approve"], on_action=swap_hwnd)
    srv2 = _make_server(
        tmp_path / "swap", monkeypatch, monitor=mon2,
        env={"CU_CONFIRM_RISK": "1", "CU_RISK_PATTERNS": "Notepad"},
    )
    holder2["monkeypatch"] = monkeypatch
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    srv2.call_tool("start", {})
    body2 = _body(srv2.call_tool("click", {
        "x": 5, "y": 6, "window": "Notepad", "settle_ms": 0,
    }))
    assert body2["refused"] == "confirmation-stale"
    assert body2["detail"] == "target-changed"
    assert clicks == [] and srv2.budget.used == 0
    srv2.call_tool("stop", {})


def test_confirmation_window_alive_predicate(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    assert srv._confirmation_window_alive(HWND) is True
    # dead shape: empty title + unknown process + no class -> gone
    monkeypatch.setattr(input_mod, "describe_window", _dead_window_shape)
    monkeypatch.setattr(safety_mod, "window_class_of", lambda hwnd: "")
    assert srv._confirmation_window_alive(HWND) is False
    # a live window always has a class name -> alive
    monkeypatch.setattr(safety_mod, "window_class_of", lambda hwnd: "Notepad")
    assert srv._confirmation_window_alive(HWND) is True
    # title alone is enough even with an unknown process
    monkeypatch.setattr(safety_mod, "window_class_of", lambda hwnd: "")
    monkeypatch.setattr(
        input_mod, "describe_window",
        lambda hwnd: {"hwnd": int(hwnd), "title": "Untitled", "process": "unknown",
                      "pid": 0, "rect": None},
    )
    assert srv._confirmation_window_alive(HWND) is True


# =========================================================================
# Review round: yield exemption for the approve hotkey
# =========================================================================


def test_confirmation_approve_hotkey_exonerated_from_recent_input_yield(
    tmp_path, monkeypatch
):
    # Coordinate click is yield-gated (pattern click_element is not), so this
    # exercises the yield precheck right after the approval.
    clicks = []
    # age_ms=1: the physical approve hotkey itself IS recent physical input
    mon = _FakeConfirmMonitor(actions=["approve"], age_ms=1)
    srv = _make_server(
        tmp_path, monkeypatch, monitor=mon,
        env={"CU_CONFIRM_RISK": "1", "CU_RISK_PATTERNS": "Notepad",
             "CU_YIELD_MAX_WAIT_MS": "0"},
    )
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    srv.call_tool("start", {})
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is True, body
    assert body["confirmation"] == "approved"
    assert len(clicks) == 1 and srv.budget.used == 1
    srv.call_tool("stop", {})


def test_confirmation_approve_still_yields_to_held_mouse_buttons(tmp_path, monkeypatch):
    clicks = []
    mon = _FakeConfirmMonitor(actions=["approve"], age_ms=1, buttons_down=1)
    srv = _make_server(
        tmp_path, monkeypatch, monitor=mon,
        env={"CU_CONFIRM_RISK": "1", "CU_RISK_PATTERNS": "Notepad",
             "CU_YIELD_MAX_WAIT_MS": "0"},
    )
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    srv.call_tool("start", {})
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "user-input-busy"
    assert clicks == [] and srv.budget.used == 0
    srv.call_tool("stop", {})


# =========================================================================
# Review round: indicator thread exclusivity (banner hold + posted rerender)
# =========================================================================


def test_indicator_banner_and_tone_post_to_window_thread():
    ind = indicator_mod.Indicator(mode="off", sound="both", env={})
    posted = []
    ind._post = lambda msg: posted.append(msg)
    ind._thread_id = 4242
    ind.set_banner_text("确认？ x")
    assert ind.banner_text() == "确认？ x"
    assert posted == [indicator_mod.WM_APP_PULSE], "render posted, never caller-thread"
    ind.show_banner_now("show")
    assert posted[-1] == indicator_mod.WM_APP_PULSE and len(posted) == 2
    assert ind.play_confirm_tone() is True
    assert posted[-1] == indicator_mod.WM_APP_CONFIRM_TONE
    played = []
    ind._play = lambda kind: played.append(kind)
    ind._on_message(indicator_mod.WM_APP_CONFIRM_TONE, 0)
    assert played == ["confirm"]

    # _on_pulse re-renders on the window thread when the override changed
    rendered = []
    ind2 = indicator_mod.Indicator(mode="off", sound="off", env={})
    ind2._render_frames = lambda: rendered.append("render")
    ind2._banner_dirty = True
    ind2._on_pulse()
    assert rendered == ["render"]


# =========================================================================
# Review round: drag / focus_window target + banner; dry_run would_wait
# =========================================================================


def test_confirmation_banner_and_target_cover_drag_and_focus_window(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    assert srv._confirmation_selector("focus_window", {"title": "Notepad"}) == "Notepad"
    assert srv._confirmation_target_hwnd("focus_window", {"title": "Notepad"}) == HWND
    focus_text = srv._confirmation_banner_text("focus_window", {"title": "Notepad"})
    assert "focus_window" in focus_text and "Notepad" in focus_text
    assert "Ctrl+Alt+Shift+F9" in focus_text

    drag_args = {"from": [1, 1], "to": [2, 2]}
    assert srv._confirmation_target_hwnd("drag", drag_args) == HWND
    drag_text = srv._confirmation_banner_text("drag", drag_args)
    assert "drag" in drag_text and "Target - Notepad" in drag_text

    snap = srv._confirmation_snapshot(
        "click", {"x": 1, "y": 2, "settle_ms": 0},
        window_selector="Notepad", target_window={"hwnd": HWND},
    )
    assert snap["window"] == "Notepad"
    # `move` acts on coordinates and ignores `window:` -> no selector
    assert srv._confirmation_selector("move", {"x": 1, "y": 2, "window": "Notepad"}) is None
    assert srv._confirmation_target_hwnd(
        "move", {"x": 1, "y": 2, "window": "Notepad"}
    ) == HWND
    srv.call_tool("stop", {})


def test_dry_run_reports_would_wait_confirmation_when_armed(tmp_path, monkeypatch):
    executed = []
    st = _element_state(name="Delete", automation_id="btn_delete")
    _patch_pattern_click(monkeypatch, st, executed=executed)
    mon = _FakeConfirmMonitor(actions=[])
    srv = _make_server(tmp_path, monkeypatch, monitor=mon, env={"CU_CONFIRM_RISK": "1"})
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([1, 2], HWND, control_type=50000, automation_id="btn_delete")
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0, "dry_run": True}))
    wd = body["would_do"]
    assert wd["confirmation_required"] is True
    assert wd["would_wait_confirmation"] is True
    assert wd["would_refuse"] is None
    assert executed == [] and srv.budget.used == 0
    assert mon.poll_calls == 0, "dry_run never waits for confirmation"
    srv.call_tool("stop", {})

    # unarmed: still the fail-closed refusal, no would_wait_confirmation
    srv_off = _make_server(tmp_path / "off", monkeypatch, env={"CU_CONFIRM_RISK": "1"})
    srv_off.call_tool("start", {})
    ref_off = srv_off._uia_refs.ref_for([1, 2], HWND, control_type=50000,
                                        automation_id="btn_delete")
    dry_off = _body(srv_off.call_tool("click_element", {
        "ref": ref_off, "settle_ms": 0, "dry_run": True,
    }))
    assert dry_off["would_do"]["would_refuse"] == "confirmation-unavailable"
    assert "would_wait_confirmation" not in dry_off["would_do"]
    srv_off.call_tool("stop", {})
