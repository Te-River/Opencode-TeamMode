"""Physical-input monitor + shared-channel policy knobs (P1.5).

A dedicated message-pump thread owns two low-level Win32 hooks
(`WH_KEYBOARD_LL` + `WH_MOUSE_LL`).  Only **physical** events count as human
input: our own `SendInput` events carry `LLKHF_INJECTED` / `LLKHF_LOWER_IL_INJECTED`
(keyboard) or `LLMHF_INJECTED` (mouse) and are ignored.  `GetLastInputInfo` is
NOT used for the yield decision — `SendInput` refreshes it too — it is only a
reference reading for `control_status`.

If the hook thread cannot start, `armed` stays False and the server's yield
gate degrades to the focus/target gates with an explicit warning; the hard
safety boundaries (panic / secure-desktop / elevation) are unchanged.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes

IS_WINDOWS = os.name == "nt"

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
WM_MOUSEHWHEEL = 0x020E

KEY_DOWN_MESSAGES = frozenset({WM_KEYDOWN, WM_SYSKEYDOWN})
KEY_UP_MESSAGES = frozenset({WM_KEYUP, WM_SYSKEYUP})
MOUSE_DOWN_MESSAGES = frozenset({WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN, WM_XBUTTONDOWN})
MOUSE_UP_MESSAGES = frozenset({WM_LBUTTONUP, WM_RBUTTONUP, WM_MBUTTONUP, WM_XBUTTONUP})

LLKHF_INJECTED = 0x10
LLKHF_LOWER_IL_INJECTED = 0x02
LLMHF_INJECTED = 0x01

# A missed button-up (desktop switch, hook restart) must not leave the yield
# gate permanently busy: with no button event for this long the counter heals
# back to 0.
BUTTONS_SELF_HEAL_S = 8.0

# Defaults (read once at server startup from the environment).
DEFAULT_HUMAN_YIELD = True
DEFAULT_HUMAN_YIELD_MS = 250
DEFAULT_YIELD_MAX_WAIT_MS = 1500
DEFAULT_RESTORE_CURSOR = False

WM_QUIT = 0x0012

# P3-C physical confirmation hotkeys: Ctrl+Alt+Shift+F9 approve / F8 deny.
# Detected on the EXISTING WH_KEYBOARD_LL hook thread (never RegisterHotKey, so
# err=1409 exclusive-reservation conflicts cannot happen).
CONFIRM_APPROVE_VK = 0x78  # F9
CONFIRM_DENY_VK = 0x77     # F8
_MOD_VKS = {
    "ctrl": frozenset({0x11, 0xA2, 0xA3}),   # VK_CONTROL / LCONTROL / RCONTROL
    "alt": frozenset({0x12, 0xA4, 0xA5}),    # VK_MENU / LMENU / RMENU
    "shift": frozenset({0x10, 0xA0, 0xA1}),  # VK_SHIFT / LSHIFT / RSHIFT
}


def _state_mods(state) -> dict:
    """Accept a dict ({ctrl/alt/shift: bool}) or a set/list of held modifier VKs."""
    if isinstance(state, (set, frozenset, list, tuple)):
        held = {int(v) for v in state if isinstance(v, int) or str(v).isdigit()}
        return {name: bool(held & vks) for name, vks in _MOD_VKS.items()}
    state = state if isinstance(state, dict) else {}
    out = {"ctrl": False, "alt": False, "shift": False}
    for key, value in state.items():
        name = str(key).strip().lower()
        if name in ("ctrl", "control"):
            out["ctrl"] = bool(value)
        elif name in ("alt", "menu"):
            out["alt"] = bool(value)
        elif name == "shift":
            out["shift"] = bool(value)
    return out


def confirm_hotkey_action(vk, physical_mod_state, injected) -> str | None:
    """'approve' (Ctrl+Alt+Shift+F9) | 'deny' (F8 combo) | None.

    Injected events (our own SendInput or a lower-IL injector) never count;
    all three modifier keys must be PHYSICALLY held right now.
    """
    if bool(injected):
        return None
    mods = _state_mods(physical_mod_state)
    if not (mods["ctrl"] and mods["alt"] and mods["shift"]):
        return None
    try:
        code = int(vk)
    except Exception:
        return None
    if code == CONFIRM_APPROVE_VK:
        return "approve"
    if code == CONFIRM_DENY_VK:
        return "deny"
    return None


def is_confirm_hotkey(vk, physical_mod_state, injected) -> bool:
    """True when `vk` is F9/F8 with all three physical modifiers held (physical only)."""
    return confirm_hotkey_action(vk, physical_mod_state, injected) is not None


def async_modifier_state() -> dict | None:
    """GetAsyncKeyState cross-check of the modifiers physically down right now.

    The hook-tracked modifier set can get stuck when a keyup event is lost
    (desktop switch, hook restart) — that would let an unmodified F9/F8 act as
    a confirmation.  This is the OS's own answer: None when it cannot be read
    (non-Windows), otherwise {ctrl, alt, shift: bool}.
    """
    if not IS_WINDOWS:
        return None
    try:
        user32, _ = _win_libs()
    except Exception:
        return None
    out = {"ctrl": False, "alt": False, "shift": False}
    try:
        for name, vk in (("ctrl", 0x11), ("alt", 0x12), ("shift", 0x10)):
            out[name] = bool(int(user32.GetAsyncKeyState(int(vk))) & 0x8000)
    except Exception:
        return None
    return out


_AUTO_CROSSCHECK = object()


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


# =========================================================================
# Pure predicates / policy parsing (no Win32 call)
# =========================================================================


def is_physical_keyboard_flags(flags) -> bool:
    """True when a WH_KEYBOARD_LL event is NOT injected (ours or lower-IL)."""
    return (int(flags) & (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED)) == 0


def is_physical_mouse_flags(flags) -> bool:
    """True when a WH_MOUSE_LL event is NOT injected."""
    return (int(flags) & LLMHF_INJECTED) == 0


def is_key_down_message(msg) -> bool:
    return int(msg) in KEY_DOWN_MESSAGES


def is_key_up_message(msg) -> bool:
    return int(msg) in KEY_UP_MESSAGES


def is_mouse_down_message(msg) -> bool:
    return int(msg) in MOUSE_DOWN_MESSAGES


def is_mouse_up_message(msg) -> bool:
    return int(msg) in MOUSE_UP_MESSAGES


def next_buttons_down(current: int, msg) -> int:
    """Pure button counter transition: down +1, up -1, clamped at >= 0."""
    value = max(0, int(current))
    if is_mouse_down_message(msg):
        return value + 1
    if is_mouse_up_message(msg):
        return max(0, value - 1)
    return value


def _env_ms(raw, default: int) -> int:
    if raw is None or not str(raw).strip():
        return int(default)
    try:
        value = float(str(raw).strip())
    except ValueError:
        return int(default)
    if value < 0 or value != value:  # negative / NaN fall back to default
        return int(default)
    return int(round(value))


def _env_flag(raw, default: bool) -> bool:
    if raw is None or not str(raw).strip():
        return bool(default)
    value = str(raw).strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    return bool(default)


def parse_app_list(raw) -> list[str]:
    """Comma-separated exe names / paths -> normalised basenames (keep order, dedupe)."""
    if raw is None:
        return []
    out: list[str] = []
    for part in str(raw).split(","):
        name = normalise_process(part)
        if name and name not in out:
            out.append(name)
    return out


def normalise_process(process) -> str:
    return str(process or "").strip().replace("\\", "/").rsplit("/", 1)[-1].strip().lower()


def read_policy(env: dict | None = None) -> dict:
    """Read the P1.5 human knobs ONCE; bad values fall back to the defaults."""
    source = os.environ if env is None else env
    return {
        "human_yield": _env_flag(source.get("CU_HUMAN_YIELD"), DEFAULT_HUMAN_YIELD),
        "yield_ms": _env_ms(source.get("CU_HUMAN_YIELD_MS"), DEFAULT_HUMAN_YIELD_MS),
        "yield_max_wait_ms": _env_ms(
            source.get("CU_YIELD_MAX_WAIT_MS"), DEFAULT_YIELD_MAX_WAIT_MS
        ),
        "restore_cursor": _env_flag(source.get("CU_RESTORE_CURSOR"), DEFAULT_RESTORE_CURSOR),
        "app_allowlist": parse_app_list(source.get("CU_APP_ALLOWLIST")),
        "app_denylist": parse_app_list(source.get("CU_APP_DENYLIST")),
    }


def app_allowed(process, allowlist=(), denylist=()) -> tuple[bool, str | None]:
    """(allowed, rule) for one target process name; empty lists never block.

    A non-empty allowlist fails closed for an unknown process name.
    """
    name = normalise_process(process)
    allow = {normalise_process(p) for p in (allowlist or ()) if normalise_process(p)}
    deny = {normalise_process(p) for p in (denylist or ()) if normalise_process(p)}
    if name and name in deny:
        return False, "denylist"
    if allow and name not in allow:
        return False, "allowlist"
    return True, None


# =========================================================================
# Win32 helpers
# =========================================================================


def _win_libs():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.SetWindowsHookExW.argtypes = [
        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
    ]
    user32.SetWindowsHookExW.restype = ctypes.c_void_p
    user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.CallNextHookEx.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t,
    ]
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
    ]
    user32.GetMessageW.restype = ctypes.c_int
    user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t,
    ]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
    ]
    user32.PeekMessageW.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    return user32, kernel32


def system_idle_ms() -> int | None:
    """GetLastInputInfo reference value ONLY — never used by the yield gate.

    SendInput refreshes this clock, so it cannot distinguish human input from
    ours; it is reported by control_status as an external cross-check only.
    """
    if not IS_WINDOWS:
        return None
    try:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
        user32.GetLastInputInfo.restype = wintypes.BOOL
        kernel32.GetTickCount.restype = wintypes.DWORD
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        tick = int(kernel32.GetTickCount()) & 0xFFFFFFFF
        return max(0, int((tick - int(info.dwTime)) & 0xFFFFFFFF))
    except Exception:
        return None


_KB_PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)
_MS_PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)


class PhysicalInputMonitor:
    """Dedicated message-pump thread owning WH_KEYBOARD_LL + WH_MOUSE_LL."""

    def __init__(self, clock=time.monotonic, mod_crosscheck=_AUTO_CROSSCHECK):
        self._clock = clock
        if mod_crosscheck is _AUTO_CROSSCHECK:
            mod_crosscheck = async_modifier_state if IS_WINDOWS else None
        self._mod_crosscheck = mod_crosscheck if callable(mod_crosscheck) else None
        self._lock = threading.Lock()
        self._armed = False
        self._error: str | None = None
        self._last_input_mono: float | None = None
        self._buttons_down = 0
        self._last_button_event_mono: float | None = None
        self._event_seq = 0
        # P3-C confirmation hotkey state (physical keys only).
        self._mod_keys_down: set[int] = set()
        self._confirm_seq = 0
        self._confirm_action: str | None = None
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._user32 = None
        self._kb_proc = None
        self._ms_proc = None

    # -- lifecycle ---------------------------------------------------------
    def start(self, wait_s: float = 2.0) -> dict:
        """Install both hooks on the pump thread; failure leaves armed=False."""
        with self._lock:
            if self._armed and self._thread is not None and self._thread.is_alive():
                return {"armed": True, "hook_armed": True, "error": None}
            self._armed = False
            self._error = None
            self._buttons_down = 0
            self._last_button_event_mono = None
            self._mod_keys_down = set()
            self._confirm_action = None
        if not IS_WINDOWS:
            with self._lock:
                self._error = "not-windows"
            return {"armed": False, "hook_armed": False, "error": "not-windows"}
        self._stop = threading.Event()
        self._ready = threading.Event()
        thread = threading.Thread(
            target=self._pump, name="computeruse-native-input", daemon=True
        )
        self._thread = thread
        thread.start()
        self._ready.wait(max(0.0, float(wait_s)))
        with self._lock:
            return {
                "armed": bool(self._armed),
                "hook_armed": bool(self._armed),
                "error": self._error,
            }

    def stop(self, timeout_s: float = 2.0) -> None:
        self._stop.set()
        thread = self._thread
        tid = int(self._thread_id or 0)
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        if tid:
            try:
                user32, _ = _win_libs()
                # The pump creates its message queue before `_ready`, but a stop
                # racing the very first start could still post before the queue
                # exists; re-post while the thread is alive instead of losing the
                # WM_QUIT and leaving GetMessageW blocked forever.
                while True:
                    user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
                    if thread is None or not thread.is_alive():
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    thread.join(timeout=min(0.05, remaining))
            except Exception:
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        with self._lock:
            self._armed = False
            self._thread = None
            self._thread_id = 0
            self._buttons_down = 0
            self._last_button_event_mono = None
            self._mod_keys_down = set()
            self._confirm_action = None

    @property
    def armed(self) -> bool:
        with self._lock:
            return bool(self._armed)

    # -- pump thread -------------------------------------------------------
    def _pump(self, *_unused) -> None:
        hook_kb = None
        hook_ms = None
        user32 = None
        try:
            try:
                user32, kernel32 = _win_libs()
                self._user32 = user32
                self._thread_id = int(kernel32.GetCurrentThreadId() or 0)
                # Create this thread's message queue BEFORE `_ready` is set, so a
                # PostThreadMessageW(WM_QUIT) from stop() can never arrive first
                # and be dropped (which would leave GetMessageW blocked forever).
                probe_msg = wintypes.MSG()
                user32.PeekMessageW(ctypes.byref(probe_msg), None, 0, 0, 0)
                self._kb_proc = _KB_PROC(self._kb_call)
                self._ms_proc = _MS_PROC(self._ms_call)
                try:
                    hmod = int(kernel32.GetModuleHandleW(None) or 0) or None
                except Exception:
                    hmod = None
                hook_kb = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kb_proc, hmod, 0)
                if not hook_kb:
                    self._error = (
                        f"SetWindowsHookEx(WH_KEYBOARD_LL) failed err={ctypes.get_last_error()}"
                    )
                else:
                    hook_ms = user32.SetWindowsHookExW(WH_MOUSE_LL, self._ms_proc, hmod, 0)
                    if not hook_ms:
                        self._error = (
                            f"SetWindowsHookEx(WH_MOUSE_LL) failed err={ctypes.get_last_error()}"
                        )
                        user32.UnhookWindowsHookEx(hook_kb)
                        hook_kb = None
                if hook_kb and hook_ms:
                    with self._lock:
                        self._armed = True
                        self._error = None
            except Exception as exc:
                self._error = f"{type(exc).__name__}: {exc}"
            finally:
                self._ready.set()
            # The early exit (stop() raced start(), or hook setup failed) MUST
            # still fall through to the outer finally: otherwise a hook that was
            # installed before the stop flag was seen would never be unhooked.
            if not self._armed or self._stop.is_set():
                return
            msg = wintypes.MSG()
            try:
                while not self._stop.is_set():
                    ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                    if ret <= 0:
                        break
            except Exception:
                pass
        finally:
            with self._lock:
                self._armed = False
            try:
                if user32 is not None:
                    if hook_kb:
                        user32.UnhookWindowsHookEx(hook_kb)
                    if hook_ms:
                        user32.UnhookWindowsHookEx(hook_ms)
            except Exception:
                pass
            self._kb_proc = None
            self._ms_proc = None

    def _kb_call(self, n_code, wparam, lparam):
        try:
            if n_code >= 0:
                kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                self._record_keyboard(int(wparam), int(kb.flags), vk=int(kb.vkCode))
        except Exception:
            pass
        try:
            return int(self._user32.CallNextHookEx(None, n_code, wparam, lparam))
        except Exception:
            return 0

    def _ms_call(self, n_code, wparam, lparam):
        try:
            if n_code >= 0:
                ms = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                self._record_mouse(int(wparam), int(ms.flags))
        except Exception:
            pass
        try:
            return int(self._user32.CallNextHookEx(None, n_code, wparam, lparam))
        except Exception:
            return 0

    # -- state transitions (pure enough to drive from tests) --------------
    def _physical_mod_state_locked(self) -> dict:
        return {
            name: bool(self._mod_keys_down & vks) for name, vks in _MOD_VKS.items()
        }

    def _record_keyboard(self, wparam, flags, vk=None) -> bool:
        if not is_physical_keyboard_flags(flags):
            # Injected keys never touch the physical modifier state or confirm.
            return False
        now = self._clock()
        with self._lock:
            self._last_input_mono = now
            if is_key_down_message(wparam):
                self._event_seq += 1
            if vk is not None:
                try:
                    code = int(vk)
                except Exception:
                    code = None
                if code is not None:
                    if is_key_down_message(wparam):
                        if any(code in vks for vks in _MOD_VKS.values()):
                            self._mod_keys_down.add(code)
                        # Cross-check ONLY on the confirm key itself: inside a
                        # WH_KEYBOARD_LL callback the event is not yet in the
                        # OS async key state (a blocked key never updates it),
                        # so cross-checking a modifier's own keydown would read
                        # "up" and heal away the key just pressed.
                        if code in (CONFIRM_APPROVE_VK, CONFIRM_DENY_VK):
                            action = self._cross_checked_confirm_action_locked(code)
                            if action is not None:
                                self._confirm_seq += 1
                                self._confirm_action = action
                    elif is_key_up_message(wparam):
                        self._mod_keys_down.discard(code)
        return True

    def _cross_checked_confirm_action_locked(self, vk: int) -> str | None:
        fn = self._mod_crosscheck
        if fn is not None:
            try:
                cross = fn()
            except Exception:
                cross = None
            if isinstance(cross, dict) and cross:
                mods = _state_mods(cross)
                for name, vks in _MOD_VKS.items():
                    if not mods[name]:
                        # A lost keyup leaves the tracked set stuck ON; the OS
                        # async state is ground truth, so heal and refuse —
                        # an unmodified F9/F8 must never confirm.
                        self._mod_keys_down -= set(vks)
                if not (mods["ctrl"] and mods["alt"] and mods["shift"]):
                    return None
        return confirm_hotkey_action(
            vk, self._physical_mod_state_locked(), False
        )

    def physical_modifier_state(self) -> dict:
        with self._lock:
            return self._physical_mod_state_locked()

    def confirm_event_seq(self) -> int:
        with self._lock:
            return int(self._confirm_seq)

    def confirm_action_since(self, seq: int) -> str | None:
        """'approve' | 'deny' when a physical confirm hotkey landed AFTER `seq`."""
        with self._lock:
            if self._confirm_seq > int(seq):
                return self._confirm_action
            return None

    def _record_mouse(self, wparam, flags) -> bool:
        if not is_physical_mouse_flags(flags):
            return False
        now = self._clock()
        with self._lock:
            self._last_input_mono = now
            if is_mouse_down_message(wparam) or is_mouse_up_message(wparam):
                self._buttons_down = next_buttons_down(self._buttons_down, wparam)
                self._last_button_event_mono = now
                if is_mouse_down_message(wparam):
                    self._event_seq += 1
        return True

    def reset_buttons(self) -> None:
        with self._lock:
            self._buttons_down = 0
            self._last_button_event_mono = None

    def reset_modifiers(self) -> None:
        """Desktop-switch self-heal: clear a possibly-stuck physical modifier set."""
        with self._lock:
            self._mod_keys_down = set()

    def _heal_buttons_locked(self, now: float) -> None:
        if self._buttons_down > 0 and self._last_button_event_mono is not None:
            if now - self._last_button_event_mono > BUTTONS_SELF_HEAL_S:
                self._buttons_down = 0
                self._last_button_event_mono = None

    def event_seq(self) -> int:
        with self._lock:
            return int(self._event_seq)

    def snapshot(self) -> dict:
        now = self._clock()
        with self._lock:
            self._heal_buttons_locked(now)
            age_ms = None
            if self._last_input_mono is not None:
                age_ms = max(0, int(round((now - self._last_input_mono) * 1000)))
            return {
                "armed": bool(self._armed),
                "hook_armed": bool(self._armed),
                "error": self._error,
                "last_physical_input_age_ms": age_ms,
                "physical_buttons_down": int(self._buttons_down),
                "last_event_seq": int(self._event_seq),
            }
