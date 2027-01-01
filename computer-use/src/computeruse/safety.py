"""The safety layer the host cannot provide: budget, panic hotkey, hand-back probes.

A 2.x plugin cannot raise a confirmation dialog, and the MCP server cannot see
which agent is calling.  So every guard that has to exist *per action* lives
here, in the server process, and the model has no parameter that can clear any
of them:

* **ActionBudget** — unlimited by default (`--budget 0`); a human who sets a
  finite `--budget N` gets a one-way door for this process: there is no
  `reset`, because the point of a budget is that a human has to come back.
* **Reserved hotkeys** — the human-only physical combinations (panic ladder,
  confirmation, hand-off) are refused before they reach SendInput.
* **PanicHotkey** — `Ctrl+Alt+Shift+F12` toggles control between the model and
  the human.  While the human holds it, every mutating tool refuses.  The model
  cannot toggle it back: `control_status` takes no arguments.
* **Hand-back verdicts** — two situations where continuing would be a guess:
  an elevated target window (`needs-elevation`) and the UAC secure desktop
  (`secure-desktop`), where the input desktop is not the one we are attached to
  and injection can never land.

None of this is a security boundary.  It is a blast-radius limiter, and the
README says so in those words.
"""

from __future__ import annotations

import ctypes
import os
import threading
from ctypes import wintypes

from . import input as input_mod

IS_WINDOWS = os.name == "nt"

# --- panic hotkey ---------------------------------------------------------
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
VK_F12 = 0x7B
HOTKEY_ID = 0xB001
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
PM_NOREMOVE = 0x0000

HOTKEY_NAME = "Ctrl+Alt+Shift+F12"

# --- desktop / token probes ----------------------------------------------
DESKTOP_READOBJECTS = 0x0001
DESKTOP_SWITCHDESKTOP = 0x0100
UOI_NAME = 2
TOKEN_QUERY = 0x0008
TOKEN_INTEGRITY_LEVEL = 25
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# Integrity RIDs, for the human-readable detail only.
_IL_NAMES = {
    0x0000: "untrusted",
    0x1000: "low",
    0x2000: "medium",
    0x2100: "medium-plus",
    0x3000: "high",
    0x4000: "system",
    0x5000: "protected",
}


def _il_name(rid: int | None) -> str:
    if rid is None:
        return "unknown"
    if rid in _IL_NAMES:
        return _IL_NAMES[rid]
    if rid >= 0x4000:
        return "system+"
    if rid >= 0x3000:
        return "high"
    if rid >= 0x2000:
        return "medium+"
    if rid >= 0x1000:
        return "low+"
    return "untrusted"


# =========================================================================
# Budget
# =========================================================================

class ActionBudget:
    """Counts the mutating tools. Read-only tools are free.

    `limit <= 0` means unlimited: the count still accumulates (`used` is the
    honest reading of how much the session did) but the budget never refuses.
    A positive limit is the human's explicit hard ceiling and never resets.
    """

    def __init__(self, limit: int = 0):
        try:
            self.limit = max(0, int(limit))
        except (TypeError, ValueError):
            self.limit = 0
        self.used = 0
        self.unlimited = self.limit <= 0
        self._lock = threading.Lock()

    @property
    def exhausted(self) -> bool:
        if self.unlimited:
            return False
        with self._lock:
            return self.used >= self.limit

    def try_consume(self) -> bool:
        """Reserve one action. False once a finite budget is spent (nothing consumed)."""
        with self._lock:
            if not self.unlimited and self.used >= self.limit:
                return False
            self.used += 1
            return True

    def refund(self) -> None:
        """Give back one charge for an attempt refused before any effect landed."""
        with self._lock:
            if self.used > 0:
                self.used -= 1

    def snapshot(self) -> dict:
        with self._lock:
            used = self.used
        if self.unlimited:
            remaining, exhausted = -1, False
        else:
            remaining, exhausted = max(0, self.limit - used), used >= self.limit
        return {
            "used": used,
            "limit": self.limit,
            "remaining": remaining,
            "exhausted": exhausted,
            "unlimited": self.unlimited,
        }


# =========================================================================
# Reserved hotkeys (human-only physical combinations)
# =========================================================================

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
# F6..F12: panic ladder (F12/F11/F10), confirmation (F9/F8), hand-off (F7/F6).
RESERVED_HOTKEY_F_VKS = frozenset({0x75, 0x76, 0x77, 0x78, 0x79, 0x7A, 0x7B})
_RESERVED_MOD_VKS = frozenset({VK_SHIFT, VK_CONTROL, VK_MENU})
_MOD_ALIASES = {
    "ctrl": VK_CONTROL,
    "control": VK_CONTROL,
    "alt": VK_MENU,
    "menu": VK_MENU,
    "shift": VK_SHIFT,
}


def _vks_of(vk_list_or_mods) -> set[int]:
    if isinstance(vk_list_or_mods, str):
        items = [part.strip() for part in vk_list_or_mods.split("+") if part.strip()]
    else:
        items = list(vk_list_or_mods or [])
    vks: set[int] = set()
    for item in items:
        if isinstance(item, bool):
            raise ValueError(f"not a key: {item!r}")
        if isinstance(item, int):
            vks.add(item)
            continue
        name = str(item).strip().lower()
        if name in _MOD_ALIASES:
            vks.add(_MOD_ALIASES[name])
        else:
            vks.add(input_mod.vk_for(name))
    return vks


def is_reserved_hotkey(vk_list_or_mods) -> bool:
    """True when the combination is one of the human-only physical hotkeys.

    Accepts a key combo string (`"ctrl+alt+shift+f12"`), modifier names, or a
    list of virtual-key codes.  Any combination that holds Ctrl+Alt+Shift plus
    one of F6..F12 is reserved; a lone `esc` is NOT reserved (models need it to
    dismiss dialogs, and the panic hook ignores injected keys).
    """
    try:
        vks = _vks_of(vk_list_or_mods)
    except Exception:
        return False
    return _RESERVED_MOD_VKS <= vks and bool(vks & RESERVED_HOTKEY_F_VKS)


# =========================================================================
# Panic hotkey
# =========================================================================

# A panic key that never armed is the one safety feature that must not fail silently, and
# the first choice is often already registered by another program (measured on this
# machine, 2026-10-30: err=1409 for Ctrl+Alt+Shift+F12).  The ladder is tried in order and
# the ARMED one is what gets reported.  0x7A / 0x79 are VK_F11 / VK_F10.
PANIC_CANDIDATES = [
    (MOD_CONTROL | MOD_ALT | MOD_SHIFT, VK_F12, "Ctrl+Alt+Shift+F12"),
    (MOD_CONTROL | MOD_ALT | MOD_SHIFT, 0x7A, "Ctrl+Alt+Shift+F11"),
    (MOD_CONTROL | MOD_ALT | MOD_SHIFT, 0x79, "Ctrl+Alt+Shift+F10"),
]

class PanicHotkey:
    """Global toggle between model control ("ai") and human control ("user").

    `on_user_takeover` is called when the toggle flips to "user".  It runs ON
    THE HOTKEY THREAD and must only QUEUE work (e.g. the workspace leave
    request): COM and desktop switching stay on the server thread.
    """

    def __init__(self, on_user_takeover=None) -> None:
        self.state = "ai"
        self.count = 0
        self.armed = False
        self.combo: str | None = None
        self.error: str | None = None
        self.on_user_takeover = on_user_takeover
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._user32 = None

    def toggle(self) -> None:
        with self._lock:
            self.state = "user" if self.state == "ai" else "ai"
            self.count += 1
            took_over = self.state == "user"
        if took_over:
            self._notify_user_takeover()

    def _notify_user_takeover(self) -> None:
        callback = self.on_user_takeover
        if not callable(callback):
            return
        try:
            callback()
        except Exception:
            pass  # the panic thread must never die on a queued callback

    def start(self, wait_s: float = 2.0) -> dict:
        if not IS_WINDOWS:
            self.error = "not-windows"
            return self.snapshot()
        self._thread = threading.Thread(target=self._run, name="computeruse-panic", daemon=True)
        self._thread.start()
        self._ready.wait(wait_s)
        return self.snapshot()

    def _run(self) -> None:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._user32 = user32
            msg = wintypes.MSG()
            # Force this thread's message queue into existence before anyone
            # posts to it, or a stop() racing the start would vanish.
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
            self._thread_id = int(kernel32.GetCurrentThreadId())
            tried: list[str] = []
            for mods, vk, name in PANIC_CANDIDATES:
                if user32.RegisterHotKey(None, HOTKEY_ID, mods, vk):
                    self.combo = name
                    break
                tried.append(f"{name} err={ctypes.get_last_error()}")
            if self.combo is None:
                self.error = "RegisterHotKey failed for every candidate: " + "; ".join(tried)
                self._ready.set()
                return
            self.armed = True
            self._ready.set()
            try:
                while True:
                    ret = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                    if ret == 0 or ret == -1:  # WM_QUIT, or an error
                        break
                    if msg.message == WM_HOTKEY and int(msg.wParam) == HOTKEY_ID:
                        self.toggle()
            finally:
                user32.UnregisterHotKey(None, HOTKEY_ID)
                self.armed = False
        except Exception as exc:  # never let the hotkey thread kill the server
            self.error = f"{type(exc).__name__}: {exc}"
            self.armed = False
            self._ready.set()

    def stop(self, timeout_s: float = 2.0) -> None:
        if not self._thread or not self._thread.is_alive():
            return
        try:
            user32 = self._user32 or ctypes.WinDLL("user32", use_last_error=True)
            if self._thread_id:
                user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        except Exception:
            pass
        self._thread.join(timeout_s)

    def snapshot(self) -> dict:
        with self._lock:
            state, count = self.state, self.count
        return {
            "state": state,
            "hotkey": self.combo or HOTKEY_NAME,
            "armed": self.armed,
            "panic_count": count,
            "error": self.error,
        }


# =========================================================================
# Desktop / integrity probes
# =========================================================================

_user32 = None
_advapi32 = None
_kernel32 = None


def _libs():
    global _user32, _advapi32, _kernel32
    if _user32 is None:
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        _user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        _user32.OpenInputDesktop.restype = wintypes.HANDLE
        _user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        _user32.CloseDesktop.restype = wintypes.BOOL
        _user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
        _user32.GetThreadDesktop.restype = wintypes.HANDLE
        _user32.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
        ]
        _user32.GetUserObjectInformationW.restype = wintypes.BOOL
        _user32.GetForegroundWindow.restype = wintypes.HWND

        _advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        _advapi32.OpenProcessToken.restype = wintypes.BOOL
        _advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
        ]
        _advapi32.GetTokenInformation.restype = wintypes.BOOL
        _advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
        _advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        _advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        _advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

        _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    return _user32, _advapi32, _kernel32


class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class TOKEN_MANDATORY_LABEL(ctypes.Structure):
    _fields_ = [("Label", SID_AND_ATTRIBUTES)]


def _desktop_name(hdesk: int) -> str | None:
    if not hdesk:
        return None
    user32, _, _ = _libs()
    needed = wintypes.DWORD(0)
    buf = ctypes.create_unicode_buffer(256)
    ok = user32.GetUserObjectInformationW(hdesk, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed))
    return buf.value if ok and buf.value else None


def secure_desktop_probe(frame_image=None) -> dict:
    """Is the UAC/lock secure desktop in front of us?

    Two independent signals, either is enough:
    * the *input* desktop is not the desktop this thread is attached to (the
      secure desktop is a separate window station's desktop — our BitBlt and
      our SendInput both target the old one and cannot cross);
    * the capture is entirely black AND there is no foreground window, which is
      what a locked session looks like.

    Deliberately never consulted on its own to describe *content*: a blank
    screenshot is reported by `screenshot` as what it is, not as "no content".
    """
    info = {"active": False, "reason": None, "input_desktop": None, "thread_desktop": None}
    if not IS_WINDOWS:
        return info
    user32, _, kernel32 = _libs()
    hdesk = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS | DESKTOP_SWITCHDESKTOP)
    if hdesk:
        try:
            info["input_desktop"] = _desktop_name(hdesk)
        finally:
            user32.CloseDesktop(hdesk)
    thread_desk = user32.GetThreadDesktop(int(kernel32.GetCurrentThreadId()))
    info["thread_desktop"] = _desktop_name(thread_desk)

    if info["input_desktop"] and info["thread_desktop"] and info["input_desktop"] != info["thread_desktop"]:
        info.update(active=True, reason=f"input desktop {info['input_desktop']!r} != thread desktop {info['thread_desktop']!r}")
        return info
    if not hdesk:
        err = ctypes.get_last_error()
        if not int(user32.GetForegroundWindow() or 0):
            info.update(active=True, reason=f"OpenInputDesktop failed err={err} and no foreground window")
            return info
    if frame_image is not None:
        from . import diff as diff_mod

        if diff_mod.is_black(frame_image) and not int(user32.GetForegroundWindow() or 0):
            info.update(active=True, reason="capture is black and no foreground window")
    return info


def _rid_from_token(token) -> int | None:
    _, advapi32, _ = _libs()
    needed = wintypes.DWORD(0)
    advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(needed))
    if not needed.value:
        return None
    buf = ctypes.create_string_buffer(needed.value)
    if not advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, buf, needed.value, ctypes.byref(needed)):
        return None
    label = ctypes.cast(buf, ctypes.POINTER(TOKEN_MANDATORY_LABEL)).contents
    sid = label.Label.Sid
    if not sid:
        return None
    count_ptr = advapi32.GetSidSubAuthorityCount(sid)
    if not count_ptr:
        return None
    count = count_ptr.contents.value
    if count < 1:
        return None
    rid_ptr = advapi32.GetSidSubAuthority(sid, count - 1)
    return int(rid_ptr.contents.value) if rid_ptr else None


def integrity_rid_of_pid(pid: int) -> int | None:
    """Integrity RID of a process (0x2000 medium, 0x3000 high, ...), or None."""
    if not IS_WINDOWS or not pid:
        return None
    _, advapi32, kernel32 = _libs()
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            return _rid_from_token(token)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(handle)


def own_integrity_rid() -> int | None:
    if not IS_WINDOWS:
        return None
    _, advapi32, kernel32 = _libs()
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        return None
    try:
        return _rid_from_token(token)
    finally:
        kernel32.CloseHandle(token)


# --- terminal targets (the sensitive-target gate) -------------------------
# Typing into a terminal can run any command the human's shell allows, so the
# default is to refuse it and point at stop(reason="need_human"); the human
# opts in with CU_ALLOW_TERMINAL_TYPING=1.
TERMINAL_PROCESS_NAMES = frozenset({
    "windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe",
    "openconsole.exe", "mintty.exe", "bash.exe", "wsl.exe",
})
TERMINAL_WINDOW_CLASSES = frozenset({"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"})
_TERMINAL_CLASSES_CF = frozenset(name.casefold() for name in TERMINAL_WINDOW_CLASSES)


def window_class_of(hwnd: int) -> str:
    """Top-level window class name (read-only), or "" when unreadable."""
    if not IS_WINDOWS or not hwnd:
        return ""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        buf = ctypes.create_unicode_buffer(256)
        length = int(user32.GetClassNameW(int(hwnd), buf, 256))
        return buf.value if length else ""
    except Exception:
        return ""


def is_terminal_target(process: str | None = None, window_class: str | None = None, hwnd: int | None = None) -> bool:
    """True when the target window is a terminal (process name or window class)."""
    proc = str(process or "").strip().lower().replace("\\", "/").rsplit("/", 1)[-1]
    if proc in TERMINAL_PROCESS_NAMES:
        return True
    cls = window_class if window_class is not None else window_class_of(int(hwnd or 0))
    return str(cls or "").strip().casefold() in _TERMINAL_CLASSES_CF


def target_elevation(x: int, y: int, skip_hwnds=None) -> dict:
    """Compare the integrity level of the window under (x, y) with ours.

    verdict: "ok" (we may inject) | "elevated" (higher IL than us — refuse) |
    "unknown" (could not read it; we proceed and let the change verdict speak).
    `skip_hwnds` walks below our own overlay windows (the full-screen session
    filter must not change which window the target gate sees).
    """
    if skip_hwnds:
        target = input_mod.window_at_skip_own(int(x), int(y), skip_hwnds)
    else:
        target = input_mod.window_at(int(x), int(y))
    out = {"verdict": "unknown", "target": target, "own": None, "target_il": None, "detail": None}
    if not target or not target.get("pid"):
        out["detail"] = "no window under the point"
        return out
    own = own_integrity_rid()
    target_rid = integrity_rid_of_pid(int(target["pid"]))
    out["own"] = _il_name(own)
    out["target_il"] = _il_name(target_rid)
    if own is None or target_rid is None:
        out["detail"] = "integrity level unreadable (protected process, or access denied)"
        return out
    out["verdict"] = "elevated" if target_rid > own else "ok"
    if out["verdict"] == "ok":
        out["detail"] = None
    else:
        out["detail"] = f"target window runs at {_il_name(target_rid)}, this server at {_il_name(own)}"
    return out
