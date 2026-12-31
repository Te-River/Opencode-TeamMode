"""SetWinEventHook wakeups for `wait` (out-of-context: no DLL injection).

The `wait window=…` tool used to poll `find_windows` every 150 ms.  That stays
as the fallback; this module adds an event-driven wake: a dedicated message
pump thread installs three `WINEVENT_OUTOFCONTEXT` hooks (object create, object
show, foreground change) and sets per-wait events when any of them fires.

`WINEVENT_OUTOFCONTEXT` is the whole reason this is safe: the OS calls our
callback on OUR thread while it pumps messages, so nothing is injected into
any target process.  If the hook cannot be installed (`SetWinEventHook` fails,
non-Windows) `armed` stays False with an `error`, and `wait()` degrades to a
bounded 150 ms poll tick — the caller keeps working, and reports the fallback
honestly instead of pretending to be event-driven.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes

IS_WINDOWS = os.name == "nt"

EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_CREATE = 0x8000
EVENT_OBJECT_SHOW = 0x8002
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
WATCHED_EVENTS = (EVENT_SYSTEM_FOREGROUND, EVENT_OBJECT_CREATE, EVENT_OBJECT_SHOW)

WM_QUIT = 0x0012
DEFAULT_POLL_S = 0.15   # the existing polling cadence, kept as the fallback tick
CANCEL_SLICE_S = 0.05   # stop_event is checked on this slice while event-waiting

if IS_WINDOWS:
    _PROC_TYPE = ctypes.WINFUNCTYPE(
        None,
        wintypes.HANDLE,   # HWINEVENTHOOK
        wintypes.DWORD,    # event
        wintypes.HWND,     # hwnd
        wintypes.LONG,     # idObject
        wintypes.LONG,     # idChild
        wintypes.DWORD,    # dwEventThread
        wintypes.DWORD,    # dwmsEventTime
    )
else:  # pragma: no cover - non-Windows has no WinEvent hooks
    _PROC_TYPE = None


def _load_user32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetWinEventHook.argtypes = [
        wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
        _PROC_TYPE if _PROC_TYPE is not None else ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    ]
    user32.SetWinEventHook.restype = wintypes.HANDLE
    user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
    user32.UnhookWinEvent.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
    ]
    user32.GetMessageW.restype = ctypes.c_int
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
        wintypes.UINT,
    ]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    ]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    return user32


_WATCHED_NAMES = [
    "EVENT_SYSTEM_FOREGROUND",
    "EVENT_OBJECT_CREATE",
    "EVENT_OBJECT_SHOW",
]


def empty_snapshot() -> dict:
    """The control_status shape for a watcher that was never created/started."""
    return {
        "armed": False,
        "started": False,
        "error": None,
        "events": 0,
        "waiters": 0,
        "seq": 0,
        "hooks": 0,
        "watched": list(_WATCHED_NAMES),
    }


class WinEventWatcher:
    """Owns the hook thread and hands waiters a wake event."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._armed = False
        self._started = False
        self._error: str | None = None
        self._seq = 0
        self._events = 0
        self._waiters: list[threading.Event] = []
        self._thread_id = 0
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop_requested = threading.Event()
        self._hooks: list[int] = []
        self._proc = None
        self._msg: wintypes.MSG | None = None
        self._keepalive = None

    @property
    def armed(self) -> bool:
        return bool(self._armed)

    def seq(self) -> int:
        with self._lock:
            return int(self._seq)

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "armed": bool(self._armed),
                "started": bool(self._started),
                "error": self._error,
                "events": int(self._events),
                "waiters": len(self._waiters),
                "seq": int(self._seq),
                "hooks": len(self._hooks),
                "watched": list(_WATCHED_NAMES),
            }

    # -- lifecycle ---------------------------------------------------------
    def start(self, wait_s: float = 1.0) -> dict:
        with self._lock:
            if self._armed and self._thread is not None and self._thread.is_alive():
                return {"armed": True, "error": None}
            self._armed = False
            self._error = None
        if not IS_WINDOWS:
            with self._lock:
                self._error = "not-windows"
            return {"armed": False, "error": "not-windows"}
        self._stop_requested.clear()
        self._ready = threading.Event()
        thread = threading.Thread(
            target=self._run, name="computeruse-winevent", daemon=True
        )
        self._thread = thread
        with self._lock:
            self._started = True
        thread.start()
        self._ready.wait(max(0.0, float(wait_s)))
        with self._lock:
            return {"armed": bool(self._armed), "error": self._error}

    def stop(self, timeout_s: float = 1.0) -> None:
        # A stop that lands before the thread published `_thread_id` must not
        # lose its WM_QUIT: the flag is checked after publication AND the post
        # is retried while the thread is still alive.
        self._stop_requested.set()
        thread = self._thread
        deadline = time.monotonic() + max(0.05, float(timeout_s))
        while thread is not None and thread.is_alive() and thread is not threading.current_thread():
            tid = int(self._thread_id or 0)
            if tid:
                try:
                    user32 = _load_user32()
                    user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
                except Exception:
                    pass
            if time.monotonic() >= deadline:
                break
            thread.join(timeout=0.02)
        # Fallback unhook (the pump's own finally normally did this already).
        self._unhook_all()
        with self._lock:
            self._armed = False
            self._thread = None
        try:
            self._ready.set()
        except Exception:
            pass

    def _unhook_all(self) -> None:
        """Idempotent: unhook whatever is still installed (thread finally + stop)."""
        with self._lock:
            hooks = list(self._hooks)
            self._hooks = []
        if not hooks:
            return
        try:
            user32 = _load_user32()
            for hook in hooks:
                try:
                    user32.UnhookWinEvent(hook)
                except Exception:
                    pass
        except Exception:
            pass

    def _run(self) -> None:  # pragma: no cover - needs a real Windows message pump
        try:
            user32 = _load_user32()
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            msg = wintypes.MSG()
            # Create the thread message queue before publishing the thread id.
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            self._msg = msg
            self._thread_id = int(kernel32.GetCurrentThreadId())
            if self._stop_requested.is_set():
                return
            if _PROC_TYPE is None:
                raise RuntimeError("WinEventProc type unavailable")
            self._keepalive = _PROC_TYPE(self._on_event)
            flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
            for event_id in WATCHED_EVENTS:
                hook = user32.SetWinEventHook(
                    event_id, event_id, None, self._keepalive, 0, 0, flags
                )
                if hook:
                    self._hooks.append(int(hook))
            if not self._hooks:
                with self._lock:
                    self._error = f"SetWinEventHook failed err={ctypes.get_last_error()}"
                    self._armed = False
                self._ready.set()
                return
            with self._lock:
                self._armed = True
                self._error = None
            self._ready.set()
            while True:
                if self._stop_requested.is_set():
                    break
                ret = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if ret == 0 or ret == -1:
                    break
                if msg.hWnd:
                    try:
                        user32.TranslateMessage(ctypes.byref(msg))
                        user32.DispatchMessageW(ctypes.byref(msg))
                    except Exception:
                        pass
        except Exception as exc:
            with self._lock:
                self._armed = False
                self._error = f"{type(exc).__name__}: {exc}"
            try:
                self._ready.set()
            except Exception:
                pass
        finally:
            # Self-exit must unhook too: a stop() that raced the thread id would
            # otherwise leave the hooks installed with no pump to serve them.
            self._unhook_all()
            with self._lock:
                self._armed = False

    def _on_event(self, _hook, _event, _hwnd, _id_object, _id_child,
                  _thread, _time) -> None:  # pragma: no cover - callback on pump thread
        try:
            with self._lock:
                self._seq += 1
                self._events += 1
                waiters = list(self._waiters)
            for waiter in waiters:
                try:
                    waiter.set()
                except Exception:
                    pass
        except Exception:
            pass

    # -- waking ------------------------------------------------------------
    def wait(
        self, timeout_s: float, stop_event: threading.Event | None = None,
        since: int | None = None,
    ) -> str:
        """'event' | 'tick' | 'timeout' | 'cancelled' | 'poll'.

        Armed: wake on a watched WinEvent ('event', immediate), re-scan after
        one 150 ms slice ('tick' — the old polling cadence kept as a backstop),
        'timeout' at the deadline, or 'cancelled' when `stop_event` is set
        (checked on a short slice so stop wakes promptly).
        Unarmed (fallback): one bounded poll tick of at most 150 ms ('poll').
        """
        timeout_s = max(0.0, float(timeout_s))
        if stop_event is not None and stop_event.is_set():
            return "cancelled"
        if not self._armed:
            step = min(timeout_s, DEFAULT_POLL_S)
            if step <= 0:
                return "timeout"
            if stop_event is not None:
                if stop_event.wait(step):
                    return "cancelled"
            else:
                time.sleep(step)
            return "poll"
        if since is not None and self.seq() != int(since):
            return "event"
        waiter = threading.Event()
        with self._lock:
            self._waiters.append(waiter)
        try:
            deadline = time.monotonic() + timeout_s
            slice_end = time.monotonic() + min(timeout_s, DEFAULT_POLL_S)
            while True:
                if stop_event is not None and stop_event.is_set():
                    return "cancelled"
                now = time.monotonic()
                remaining = deadline - now
                if remaining <= 0:
                    return "timeout"
                left = slice_end - now
                if left <= 0:
                    return "tick"
                if waiter.wait(min(left, remaining, CANCEL_SLICE_S)):
                    return "event"
        finally:
            with self._lock:
                try:
                    self._waiters.remove(waiter)
                except ValueError:
                    pass
