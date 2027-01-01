"""Session bracket: state machine, controller lease, filter backend and executors.

`start()` / `stop()` own the lifecycle of a computeruse session.  Everything a
tool call is gated on lives here, in memory, and is independent of the host:

* **State** — IDLE -> STARTING -> ACTIVE -> STOPPING -> IDLE.  `session_seq` is
  allocated when a start enters STARTING and is never reused (a failed start
  still consumes its number so the audit directory `s<seq:06d>` never collides).
* **Controller lease** — one process per user is the controller; a second
  process gets `role: "observer"` (read-only / dry-run only) via a named mutex
  `Local\\com.te-river.computeruse.controller.<user SID>`.  `CU_SHARED=1` /
  `--shared` skips the mutex and keeps `role: "controller"` with `shared=true`.
* **Filter backend** — the per-session screen filter is an interface here; the
  P0 build ships a no-op backend, the indicator layer implements the pixels.
* **Executors** — LocalExecutor runs a tool in this process; WorkerPipeExecutor
  is the routing seam for the parallel child session.
"""

from __future__ import annotations

import ctypes
import getpass
import os
import threading
import time
from ctypes import wintypes

from . import native_input

IDLE = "IDLE"
STARTING = "STARTING"
ACTIVE = "ACTIVE"
STOPPING = "STOPPING"

# Bounded waits for a concurrent transition (seconds).  Module constants so a
# test can shorten them without touching the state machine.
START_WAIT_S = 5.0
STOP_WAIT_S = 15.0

CONTROLLER_MUTEX_PREFIX = "Local\\com.te-river.computeruse.controller."
WAIT_OBJECT_0 = 0x00000000
WAIT_ABANDONED = 0x00000080
WAIT_TIMEOUT = 0x00000102
TOKEN_QUERY = 0x0008
TOKEN_USER = 1


# =========================================================================
# Environment (read once at process start; a bad value falls back to default)
# =========================================================================

def _env_seconds(raw, default: float) -> float:
    """A non-negative number of seconds; `0` is an explicit "off", a negative or
    unparseable value falls back to the default (never silently disables a guard)."""
    if raw is None or not str(raw).strip():
        return default
    try:
        value = float(str(raw).strip())
    except ValueError:
        return default
    if value < 0:
        return default
    return value


def session_env_settings(env: dict | None = None) -> dict:
    """The session knobs: CU_SESSION_IDLE_S (300), CU_SESSION_MAX_S (0), CU_SHARED."""
    source = os.environ if env is None else env
    return {
        "idle_timeout_s": _env_seconds(source.get("CU_SESSION_IDLE_S"), 300.0),
        "max_lifetime_s": _env_seconds(source.get("CU_SESSION_MAX_S"), 0.0),
        "shared": native_input._env_flag(source.get("CU_SHARED"), False),
    }


EXEC_MODES = ("parallel", "coexist", "virtual-desktop")


def execution_mode_setting(env: dict | None = None) -> dict:
    """(requested, warning) for CU_EXECUTION_MODE, read once at process start.

    `coexist` and `virtual-desktop` are implemented (the latter enters a virtual
    desktop workspace on start and leaves it on stop); `parallel` (child session)
    is not implemented in this build, so it is reported (never silently dropped)
    and the effective mode falls back to `coexist` with an explicit warning.
    """
    source = os.environ if env is None else env
    raw = source.get("CU_EXECUTION_MODE")
    if raw is None or not str(raw).strip():
        return {"requested": "coexist", "warning": None}
    value = str(raw).strip().lower()
    if value not in EXEC_MODES:
        return {
            "requested": value,
            "warning": (
                f"CU_EXECUTION_MODE={value!r} is not a known mode {list(EXEC_MODES)}; "
                "falling back to 'coexist'"
            ),
        }
    if value == "parallel":
        return {
            "requested": value,
            "warning": (
                f"CU_EXECUTION_MODE={value!r} is not implemented in this build; "
                "running 'coexist'"
            ),
        }
    return {"requested": value, "warning": None}


# =========================================================================
# Filter backend interface
# =========================================================================

class FilterBackend:
    """The per-session screen filter.  The indicator layer provides the real one."""

    name = "none"

    def start_session_filter(self) -> dict:
        """Turn the session filter on.  Must answer
        {ok, enabled, backend, capture_mode, style, affinity}."""
        raise NotImplementedError

    def hide_session_filter(self) -> dict:
        """Take the session filter down.  Must answer {ok, hidden}."""
        raise NotImplementedError

    def status(self) -> dict:
        """Read-only snapshot: {enabled, backend, capture_mode, style, affinity}."""
        raise NotImplementedError


class NoopFilterBackend(FilterBackend):
    """P0 stand-in: the start/stop bracket is enforced, no filter pixels exist yet."""

    name = "none"

    def _shape(self, **extra) -> dict:
        out = {
            "enabled": False,
            "backend": "none",
            "capture_mode": "off",
            "style": None,
            "affinity": None,
        }
        out.update(extra)
        return out

    def start_session_filter(self) -> dict:
        return self._shape(ok=True, hidden=True)

    def hide_session_filter(self) -> dict:
        return {"ok": True, "hidden": True}

    def status(self) -> dict:
        return self._shape()


# =========================================================================
# Controller lease (named mutex)
# =========================================================================

def current_user_sid() -> str | None:
    """The logged-in user's SID string, so the mutex is per-user not per-session."""
    if os.name != "nt":
        return None
    try:
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            needed = wintypes.DWORD(0)
            advapi32.GetTokenInformation(
                token, TOKEN_USER, None, 0, ctypes.byref(needed)
            )
            if not needed.value:
                return None
            buf = ctypes.create_string_buffer(needed.value)
            if not advapi32.GetTokenInformation(
                token, TOKEN_USER, buf, needed.value, ctypes.byref(needed)
            ):
                return None
            sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p)).contents.value
            if not sid_ptr:
                return None
            advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
            advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
            text = ctypes.c_wchar_p()
            if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(text)):
                return None
            return text.value
        finally:
            kernel32.CloseHandle(token)
    except Exception:
        return None


def controller_mutex_name(sid: str | None = None) -> str:
    resolved = sid or current_user_sid() or os.environ.get("USERNAME") or getpass.getuser()
    return CONTROLLER_MUTEX_PREFIX + str(resolved)


# One retained handle per mutex name for this process lifetime (see below).
_RETAINED_MUTEX_HANDLES: dict[str, int] = {}
_RETAINED_MUTEX_LOCK = threading.Lock()


def _retain_mutex_handle(name: str, handle: int) -> bool:
    """Keep a handle to the named mutex object open for this process lifetime.

    A Windows kernel object dies with its LAST handle.  If the controller is
    killed and nobody else has the mutex object open, the next CreateMutexW
    makes a brand-new (never-abandoned) object and WAIT_ABANDONED can never be
    observed.  An observer (or any second instance that tried and lost) keeps
    the object alive, so the holder's death leaves it ABANDONED and the next
    acquire reports `recovered_from_crash: true`.  One handle per name; the OS
    closes it at process exit.

    Returns True when THIS handle became the retained one.  False means the
    name already had a retained handle and the CALLER owns closing the new one
    (otherwise every failed acquire leaks a handle).
    """
    key = str(name)
    with _RETAINED_MUTEX_LOCK:
        if key in _RETAINED_MUTEX_HANDLES:
            return False
        _RETAINED_MUTEX_HANDLES[key] = int(handle)
        return True


class ControllerLease:
    """One attempt at the cross-process controller mutex.

    The WaitForSingleObject call runs on a tiny keeper thread so that
    ReleaseMutex always happens on the thread that owns the mutex — a stop
    triggered by the idle timer runs on a different thread than the start.
    """

    def __init__(self) -> None:
        self.shared = False
        self.owned = False
        self.recovered_from_crash = False
        self.error: str | None = None
        self._done = threading.Event()
        self._release_evt = threading.Event()
        self._thread: threading.Thread | None = None

    def acquire(self, shared: bool = False) -> "ControllerLease":
        self.shared = bool(shared)
        if self.shared:
            self._done.set()
            return self
        if os.name != "nt":
            self.error = "not-windows"
            self._done.set()
            return self
        self._thread = threading.Thread(target=self._run, name="computeruse-lease", daemon=True)
        self._thread.start()
        if not self._done.wait(2.0):
            self.error = "controller lease thread did not answer within 2s"
        return self

    def _run(self) -> None:
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
            kernel32.ReleaseMutex.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            name = controller_mutex_name()
            handle = kernel32.CreateMutexW(None, False, name)
            if not handle:
                self.error = f"CreateMutexW failed err={ctypes.get_last_error()}"
                self._done.set()
                return
            try:
                result = int(kernel32.WaitForSingleObject(handle, 0))
            except Exception:
                try:
                    kernel32.CloseHandle(handle)
                except Exception:
                    pass
                raise
            if result in (WAIT_OBJECT_0, WAIT_ABANDONED):
                self.owned = True
                self.recovered_from_crash = result == WAIT_ABANDONED
                self._done.set()
                self._release_evt.wait()
                try:
                    kernel32.ReleaseMutex(handle)
                except Exception:
                    pass
                try:
                    kernel32.CloseHandle(handle)
                except Exception:
                    pass
                return
            if result != WAIT_TIMEOUT:
                # An error answer is not "we lost the race": never retain it.
                self.error = f"WaitForSingleObject returned {result} err={ctypes.get_last_error()}"
                try:
                    kernel32.CloseHandle(handle)
                except Exception:
                    pass
                self._done.set()
                return
            # Not ours (WAIT_TIMEOUT): keep the mutex OBJECT alive across the
            # holder's death so its abandonment stays observable.  Only the
            # FIRST handle per name is retained; a duplicate is closed here.
            try:
                if not _retain_mutex_handle(name, handle):
                    kernel32.CloseHandle(handle)
            except Exception:
                try:
                    kernel32.CloseHandle(handle)
                except Exception:
                    pass
            self._done.set()
        except Exception as exc:  # never let the lease thread kill start()
            self.error = f"{type(exc).__name__}: {exc}"
            self._done.set()

    def release(self) -> bool:
        """True only when a mutex this lease owned was actually released.

        The release event is set unconditionally: a keeper thread that acquires
        the mutex AFTER its caller stopped waiting must still be told to let go
        instead of waiting forever.
        """
        owned = bool(self.owned)
        self.owned = False
        self._release_evt.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(1.0)
        return owned


# =========================================================================
# Executors
# =========================================================================

class LocalExecutor:
    """Runs the tool in this process (coexist / virtual-desktop)."""

    kind = "local"

    def __init__(self, dispatch):
        self._dispatch = dispatch

    def execute(self, name: str, args: dict) -> dict:
        return self._dispatch(name, args)


class WorkerPipeExecutor:
    """Routes the same (name, args) to the child-session worker (parallel mode)."""

    kind = "child-session"

    def __init__(self, send=None):
        self._send = send

    def execute(self, name: str, args: dict) -> dict:
        raise RuntimeError("parallel child-session executor is not available in this build")


# =========================================================================
# Session controller
# =========================================================================

class SessionController:
    """Fields the bracket, gates, teardown and control_status all read."""

    def __init__(
        self,
        idle_timeout_s: float = 300.0,
        max_lifetime_s: float = 0.0,
        idle_poll_s: float = 5.0,
        clock=time.monotonic,
        filter_backend: FilterBackend | None = None,
        shared: bool = False,
        requested_exec_mode: str = "coexist",
        exec_mode_warning: str | None = None,
    ):
        self.state = IDLE
        self.role: str | None = "controller"
        self.session_seq = 0
        self.label: str | None = None
        self.started_at_mono: float | None = None
        self.last_activity_mono: float | None = None
        self.session_mode = "running"
        self.exec_mode_effective = "coexist"
        self.requested_exec_mode = requested_exec_mode
        self.exec_mode_warning: str | None = exec_mode_warning
        self.execution_backend = "local"
        self.fallback_applied: str | None = None
        self.executor = None
        self.workspace_entered_by_session = False
        self.filter_active = False
        self.filter_backend: FilterBackend = filter_backend or NoopFilterBackend()
        self.stop_event: threading.Event | None = None
        self.attempt_stop_event: threading.Event | None = None
        self.lock = threading.RLock()
        self.cv = threading.Condition(self.lock)
        self._inject_lock = threading.Lock()
        self.owns_controller_mutex = False
        self.shared = bool(shared)
        self.recovered_from_crash = False
        self.lease: ControllerLease | None = None
        self.idle_timeout_s = float(idle_timeout_s)
        self.max_lifetime_s = float(max_lifetime_s)
        self.idle_poll_s = float(idle_poll_s)
        self.clock = clock
        self.session_start_used = 0

    def refresh_lease(self) -> None:
        self.last_activity_mono = self.clock()

    def filter_status(self) -> dict:
        try:
            raw = self.filter_backend.status()
        except Exception as exc:
            raw = {"enabled": False, "backend": "none", "capture_mode": "off", "style": None, "affinity": None,
                   "error": f"{type(exc).__name__}: {exc}"}
        if not isinstance(raw, dict):
            raw = {}
        out = {
            "enabled": bool(raw.get("enabled")),
            "backend": raw.get("backend"),
            "capture_mode": raw.get("capture_mode"),
            "style": raw.get("style"),
            "affinity": raw.get("affinity"),
        }
        if raw.get("error"):
            out["error"] = raw["error"]
        return out

    def lease_expired(self, now: float | None = None) -> str | None:
        """Which lease rule expired: 'idle-timeout' | 'max-lifetime' | None."""
        if self.state != ACTIVE:
            return None
        now = self.clock() if now is None else now
        if (
            self.max_lifetime_s > 0
            and self.started_at_mono is not None
            and now - self.started_at_mono > self.max_lifetime_s
        ):
            return "max-lifetime"
        if (
            self.idle_timeout_s > 0
            and self.last_activity_mono is not None
            and now - self.last_activity_mono > self.idle_timeout_s
        ):
            return "idle-timeout"
        return None

    def release_lease(self) -> bool:
        lease = self.lease
        self.lease = None
        self.owns_controller_mutex = False
        self.recovered_from_crash = False
        if lease is None:
            return False
        try:
            return lease.release()
        except Exception:
            return False
