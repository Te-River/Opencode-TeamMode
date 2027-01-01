"""Virtual desktop workspace (P0.5): public IVirtualDesktopManager + hotkey fallback.

The workspace is the non-parallel fallback channel: the agent gets its own
Windows virtual desktop, and the session's `workspace(enter|leave|status)`
tool plus `start`/`stop` own the enter/leave bracket.

Two layers, so the orchestration is testable without touching a real desktop:

* `ComDesktopDriver` — the Windows driver.  It uses ONLY the public
  `IVirtualDesktopManager` COM interface (declared statically through comtypes,
  never via a runtime `GetModule`) for the read-only desktop-id questions
  (`GetWindowDesktopId`, `IsWindowOnCurrentVirtualDesktop`,
  `MoveWindowToDesktop`), and the two documented Windows hotkeys as the only
  switching primitive: `Win+Ctrl+D` creates a new desktop and switches to it,
  `Win+Ctrl+Right` cycles to the next desktop (at most MAX_HOTKEY_STEPS steps,
  read back after every step).
* `VirtualDesktopWorkspace` — the pure orchestration: bound desktop id, the
  user desktop remembered on enter, the settle rule (a switch is only done
  when two consecutive current-desktop reads agree after the animation), and
  the refusal classification (`workspace-unavailable` / `workspace-unverified`
  / `workspace-switch-failed` / `workspace-error`).

The undocumented `IVirtualDesktopManagerInternal` vtable is a SEAM ONLY:
its slot layout differs per Windows build and a wrong index kills the
process, so an entry may only ever exist for a whitelisted build
(`INTERNAL_WHITELIST_BUILDS`, read through `RtlGetVersion` — not the
manifest-shimmed version APIs) AFTER an isolated child-process probe proved
the offsets.  Nothing ships calibrated, so every build (including this
machine's 26320 / 26H2) reports `method: "hotkey"`.

Cross-process reuse of an existing desktop BY NAME needs a desktop
enumeration seam, which the public COM interface does not provide; with the
hotkey method a name only binds within this process (re-enter with the same
name reuses the bound desktop, a different name creates a new one).
"""

from __future__ import annotations

import ctypes
import os
import threading
import time

from . import native_input

IS_WINDOWS = os.name == "nt"

# Public COM class/interface ids of IVirtualDesktopManager (Windows 10/11).
VDM_CLSID = "{AA509086-5CA9-4C25-8F95-589D3C07B48A}"
VDM_IID = "{A5CD92FF-29BE-454C-8D04-D82879FB3F1B}"

# The two documented virtual-desktop shortcuts.  Win+Ctrl+D creates a desktop
# and switches to it; Win+Ctrl+Right cycles through existing desktops.
HOTKEY_NEW_DESKTOP = "win+ctrl+d"
HOTKEY_NEXT_DESKTOP = "win+ctrl+right"
MAX_HOTKEY_STEPS = 12

# A switch animates for a moment: the active desktop id must be read as the
# same value twice in a row before the switch counts as settled.
SETTLE_TIMEOUT_S = 1.5
SETTLE_POLL_S = 0.05

# Windows 11 builds whose release is in the calibration whitelist for the
# undocumented IVirtualDesktopManagerInternal vtable.  `read_windows_build`
# asks ntdll!RtlGetVersion for the real build number.
INTERNAL_WHITELIST_BUILDS = {
    22631: "Win11 23H2",
    26100: "Win11 24H2",
    26200: "Win11 25H2",
}

# No build ships a calibrated vtable index here: an entry may only be added
# after the isolated child-process probe proved the slot layout on that build.
_INTERNAL_CALIBRATION: dict[int, dict] = {}

# CU_WORKSPACE_IDLE_S default: 0 = off.
DEFAULT_WORKSPACE_IDLE_S = 0.0
# CU_WORKSPACE_ALLOW_MOVE default: moving an existing user window is OFF.
DEFAULT_WORKSPACE_ALLOW_MOVE = False


# =========================================================================
# Refusal codes (mapped to the formal table by the server)
# =========================================================================

class WorkspaceError(Exception):
    """Base workspace failure; `code` is the formal refusal code."""

    code = "workspace-error"


class WorkspaceUnavailable(WorkspaceError):
    """Not Windows, or COM initialisation / IVirtualDesktopManager failed."""

    code = "workspace-unavailable"


class WorkspaceUnverified(WorkspaceError):
    """The active desktop id could not be read back after a switch."""

    code = "workspace-unverified"


class WorkspaceSwitchFailed(WorkspaceError):
    """The hotkey switch did not reach the target desktop within the limit."""

    code = "workspace-switch-failed"


# =========================================================================
# Environment policy (read once at process start; bad values fall back)
# =========================================================================

def read_policy(env: dict | None = None) -> dict:
    """The workspace knobs: CU_WORKSPACE_IDLE_S (0 = off) and CU_WORKSPACE_ALLOW_MOVE (0)."""
    source = os.environ if env is None else env
    idle_s = DEFAULT_WORKSPACE_IDLE_S
    raw = source.get("CU_WORKSPACE_IDLE_S")
    if raw is not None and str(raw).strip():
        try:
            value = float(str(raw).strip())
        except ValueError:
            value = DEFAULT_WORKSPACE_IDLE_S
        if 0 < value < float("inf"):
            idle_s = value
    allow_move = native_input._env_flag(
        source.get("CU_WORKSPACE_ALLOW_MOVE"), DEFAULT_WORKSPACE_ALLOW_MOVE
    )
    return {"idle_s": idle_s, "allow_move": bool(allow_move)}


# =========================================================================
# Real build number (RtlGetVersion) + the IVirtualDesktopManagerInternal seam
# =========================================================================

class _OSVERSIONINFOW(ctypes.Structure):
    _fields_ = [
        ("dwOSVersionInfoSize", ctypes.c_ulong),
        ("dwMajorVersion", ctypes.c_ulong),
        ("dwMinorVersion", ctypes.c_ulong),
        ("dwBuildNumber", ctypes.c_ulong),
        ("dwPlatformId", ctypes.c_ulong),
        ("szCSDVersion", ctypes.c_wchar * 128),
    ]


def read_windows_build() -> int | None:
    """The real OS build via ntdll!RtlGetVersion.

    GetVersionEx / sys.getwindowsversion are shimmed by the application
    compatibility manifest, so a build whitelist read through them could be
    lied to.  RtlGetVersion is not.  Returns None off Windows or on failure.
    """
    if not IS_WINDOWS:
        return None
    try:
        ntdll = ctypes.WinDLL("ntdll")
        fn = ntdll.RtlGetVersion
        fn.argtypes = [ctypes.POINTER(_OSVERSIONINFOW)]
        fn.restype = ctypes.c_long
        info = _OSVERSIONINFOW()
        info.dwOSVersionInfoSize = ctypes.sizeof(_OSVERSIONINFOW)
        status = fn(ctypes.byref(info))
        if status != 0:
            return None
        return int(info.dwBuildNumber)
    except Exception:
        return None


def internal_method_for_build(build: int | None) -> str:
    """'internal' only for a whitelisted build that ALSO has a calibrated vtable.

    Every other build — including uncalibrated builds inside the whitelist and
    this machine's 26320 / 26H2 — falls back to 'hotkey'.
    """
    if build is not None and build in INTERNAL_WHITELIST_BUILDS and build in _INTERNAL_CALIBRATION:
        return "internal"
    return "hotkey"


class InternalSeam:
    """SEAM ONLY: the undocumented IVirtualDesktopManagerInternal vtable.

    The slot layout differs per Windows build and a wrong index crashes the
    process, so a build may only get an entry in `_INTERNAL_CALIBRATION` after
    an isolated child-process probe proved the offsets.  With no calibrated
    entry the workspace stays on the hotkey method and this class only reports
    what the seam would allow.
    """

    @staticmethod
    def info(build: int | None = None) -> dict:
        if build is None:
            build = read_windows_build()
        whitelisted = build is not None and build in INTERNAL_WHITELIST_BUILDS
        calibrated = build is not None and build in _INTERNAL_CALIBRATION
        return {
            "build": build,
            "build_name": INTERNAL_WHITELIST_BUILDS.get(build) if build is not None else None,
            "whitelisted": bool(whitelisted),
            "calibrated": bool(calibrated),
            "method": internal_method_for_build(build),
        }


# =========================================================================
# COM driver (public IVirtualDesktopManager) + hotkey fallback
# =========================================================================

_VDM_INTERFACE = None
_USER32 = None


def _user32():
    global _USER32
    if _USER32 is None:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetShellWindow.argtypes = []
        user32.GetShellWindow.restype = wintypes.HWND
        _USER32 = user32
    return _USER32


def _load_comtypes():
    """Import comtypes lazily: only a real Windows workspace operation needs it."""
    if not IS_WINDOWS:
        raise WorkspaceUnavailable("virtual desktop workspace is Windows-only")
    try:
        import comtypes
    except Exception as exc:  # ImportError or a broken comtypes install
        raise WorkspaceUnavailable(
            f"comtypes unavailable: {type(exc).__name__}: {exc}"
        ) from exc
    return comtypes


def _vdm_interface(comtypes_mod):
    """Static COM declaration of IVirtualDesktopManager — never comtypes GetModule."""
    global _VDM_INTERFACE
    if _VDM_INTERFACE is not None:
        return _VDM_INTERFACE
    from ctypes import POINTER, c_int, c_void_p

    GUID = comtypes_mod.GUID
    COMMETHOD = comtypes_mod.COMMETHOD
    HRESULT = comtypes_mod.HRESULT
    IUnknown = comtypes_mod.IUnknown

    class IVirtualDesktopManager(IUnknown):
        _iid_ = GUID(VDM_IID)
        _methods_ = [
            COMMETHOD(
                [], HRESULT, "IsWindowOnCurrentVirtualDesktop",
                (["in"], c_void_p, "topLevelWindow"),
                (["out"], POINTER(c_int), "onCurrentDesktop"),
            ),
            COMMETHOD(
                [], HRESULT, "GetWindowDesktopId",
                (["in"], c_void_p, "topLevelWindow"),
                (["out"], POINTER(GUID), "desktopId"),
            ),
            COMMETHOD(
                [], HRESULT, "MoveWindowToDesktop",
                (["in"], c_void_p, "topLevelWindow"),
                (["in"], POINTER(GUID), "desktopId"),
            ),
        ]

    _VDM_INTERFACE = IVirtualDesktopManager
    return _VDM_INTERFACE


def _guid_str(gid) -> str:
    text = str(gid).strip().upper()
    if not text.startswith("{"):
        text = "{" + text + "}"
    return text


class ComDesktopDriver:
    """Public COM IVirtualDesktopManager + the Win+Ctrl+D / Win+Ctrl+Right hotkeys.

    Each COM call creates the manager on the calling thread (CoCreateInstance is
    in-proc and cheap), so a call from the idle-lease timer thread cannot use an
    apartment-marshalled pointer created on the server thread.  No vtable
    address of the undocumented IVirtualDesktopManagerInternal is ever touched.
    """

    method = "hotkey"

    def __init__(self, press_hotkey=None):
        # Fail fast (workspace-unavailable) off Windows or without comtypes,
        # without creating any COM object yet.
        _load_comtypes()
        self._press_hotkey = press_hotkey

    # -- COM -------------------------------------------------------------
    def _manager(self):
        comtypes = _load_comtypes()
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
        interface = _vdm_interface(comtypes)
        try:
            return comtypes.CoCreateInstance(
                comtypes.GUID(VDM_CLSID),
                interface=interface,
                clsctx=comtypes.CLSCTX_INPROC_SERVER,
            )
        except Exception as exc:
            raise WorkspaceUnavailable(
                f"IVirtualDesktopManager unavailable: {type(exc).__name__}: {exc}"
            ) from exc

    def current_desktop_id(self) -> str | None:
        """The active desktop id, read through the foreground/shell window.

        The public interface has no GetCurrentDesktopId: a window on the active
        desktop is asked instead.  GetForegroundWindow may be 0 or its window may
        be unreadable; GetShellWindow is the second try.
        """
        manager = self._manager()
        user32 = _user32()
        for hwnd in (user32.GetForegroundWindow(), user32.GetShellWindow()):
            if not hwnd:
                continue
            try:
                gid = manager.GetWindowDesktopId(int(hwnd))
            except Exception:
                continue
            if gid is not None:
                return _guid_str(gid)
        return None

    def window_desktop_id(self, hwnd: int) -> str | None:
        if not int(hwnd or 0):
            raise WorkspaceError("GetWindowDesktopId needs a non-zero hwnd")
        manager = self._manager()
        try:
            gid = manager.GetWindowDesktopId(int(hwnd))
        except Exception as exc:
            raise WorkspaceError(
                f"GetWindowDesktopId failed: {type(exc).__name__}: {exc}"
            ) from exc
        return _guid_str(gid) if gid is not None else None

    def is_window_on_current_desktop(self, hwnd: int) -> bool | None:
        if not int(hwnd or 0):
            return None
        manager = self._manager()
        try:
            return bool(manager.IsWindowOnCurrentVirtualDesktop(int(hwnd)))
        except Exception:
            return None

    def move_window_to_desktop(self, hwnd: int, desktop_id: str) -> None:
        if not int(hwnd or 0):
            raise WorkspaceError("MoveWindowToDesktop needs a non-zero hwnd")
        comtypes = _load_comtypes()
        manager = self._manager()
        gid = comtypes.GUID(desktop_id if str(desktop_id).startswith("{") else "{" + str(desktop_id) + "}")
        try:
            manager.MoveWindowToDesktop(int(hwnd), gid)
        except Exception as exc:
            raise WorkspaceError(
                f"MoveWindowToDesktop failed: {type(exc).__name__}: {exc}"
            ) from exc

    # -- hotkey fallback --------------------------------------------------
    def _press(self, combo: str) -> None:
        if self._press_hotkey is not None:
            self._press_hotkey(combo)
            return
        from . import input as input_mod

        input_mod.press(combo)

    def new_desktop(self) -> None:
        try:
            self._press(HOTKEY_NEW_DESKTOP)
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(
                f"hotkey {HOTKEY_NEW_DESKTOP} failed: {type(exc).__name__}: {exc}"
            ) from exc

    def switch_right(self) -> None:
        try:
            self._press(HOTKEY_NEXT_DESKTOP)
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(
                f"hotkey {HOTKEY_NEXT_DESKTOP} failed: {type(exc).__name__}: {exc}"
            ) from exc

    def close(self) -> None:
        """Nothing to release: the COM manager is created and dropped per call."""


# =========================================================================
# VirtualDesktopWorkspace — orchestration over a driver
# =========================================================================

class VirtualDesktopWorkspace:
    """The agent desktop workspace: enter/leave/status + a thread-safe leave queue.

    `driver` is injected in tests; None builds a ComDesktopDriver lazily on the
    first operation.  `status_info()` never touches the driver, so control_status
    and the start/stop envelopes can read the workspace block without side effects.
    """

    def __init__(
        self,
        driver=None,
        *,
        allow_move: bool | None = None,
        idle_s: float | None = None,
        sleep=time.sleep,
        clock=time.monotonic,
    ):
        policy = read_policy() if (allow_move is None or idle_s is None) else {}
        self._driver = driver
        self.allow_move = (
            bool(policy.get("allow_move", DEFAULT_WORKSPACE_ALLOW_MOVE))
            if allow_move is None
            else bool(allow_move)
        )
        self.idle_s = (
            float(policy.get("idle_s", DEFAULT_WORKSPACE_IDLE_S))
            if idle_s is None
            else float(idle_s)
        )
        self.sleep = sleep
        self.clock = clock
        self.entered = False
        self.name: str | None = None
        self.bound_desktop_id: str | None = None
        self.user_desktop_id: str | None = None
        self.active_desktop_id: str | None = None
        self._leave_requested = False
        self._lock = threading.Lock()
        # Serializes desktop switching: idle thread, teardown, panic drain and
        # tool calls must never switch the desktop concurrently.
        self._switch_lock = threading.RLock()

    # -- driver ------------------------------------------------------------
    def _get_driver(self):
        if self._driver is not None:
            return self._driver
        self._driver = ComDesktopDriver()
        return self._driver

    @staticmethod
    def _method_of(driver) -> str:
        return str(getattr(driver, "method", "hotkey"))

    # -- read-back helpers -------------------------------------------------
    def _read_desktop(self, driver) -> str:
        try:
            current = driver.current_desktop_id()
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(
                f"reading the active virtual desktop failed: {type(exc).__name__}: {exc}"
            ) from exc
        if not current:
            raise WorkspaceUnverified("cannot read the active virtual desktop id")
        return str(current)

    def _settled_desktop_id(self, driver) -> str:
        """Wait for the switch animation to settle: two consecutive equal reads."""
        deadline = self.clock() + SETTLE_TIMEOUT_S
        previous = None
        while True:
            current = self._read_desktop(driver)
            if previous is not None and current == previous:
                return current
            previous = current
            if self.clock() >= deadline:
                raise WorkspaceUnverified(
                    "the virtual desktop switch did not settle within "
                    f"{SETTLE_TIMEOUT_S:g}s (two consecutive reads never agreed)"
                )
            self.sleep(SETTLE_POLL_S)

    def _switch_to_desktop(self, driver, target_id: str) -> tuple[str, int]:
        """Cycle Win+Ctrl+Right until the active desktop is target_id (<= MAX_HOTKEY_STEPS)."""
        current = self._settled_desktop_id(driver)
        for step in range(1, MAX_HOTKEY_STEPS + 1):
            if current == target_id:
                return current, step - 1
            try:
                driver.switch_right()
            except WorkspaceError:
                raise
            except Exception as exc:
                raise WorkspaceError(
                    f"hotkey {HOTKEY_NEXT_DESKTOP} failed: {type(exc).__name__}: {exc}"
                ) from exc
            current = self._settled_desktop_id(driver)
            if current == target_id:
                return current, step
        raise WorkspaceSwitchFailed(
            f"desktop {target_id} was not reached within the {MAX_HOTKEY_STEPS}-step "
            "Switch-Right limit (a third-party shortcut may conflict)"
        )

    # -- operations --------------------------------------------------------
    def enter(self, name: str | None = None) -> dict:
        """Serialized enter: one desktop switch at a time."""
        with self._switch_lock:
            return self._enter(name)

    def _enter(self, name: str | None = None) -> dict:
        """Create (Win+Ctrl+D) or reuse the bound desktop and switch to it."""
        driver = self._get_driver()
        target_name = str(name).strip() if isinstance(name, str) and str(name).strip() else None
        if self.entered and self.bound_desktop_id and (target_name is None or target_name == self.name):
            current = self._settled_desktop_id(driver)
            steps = 0
            if current != self.bound_desktop_id:
                current, steps = self._switch_to_desktop(driver, self.bound_desktop_id)
            self.active_desktop_id = current
            return {
                "reused": True,
                "steps": steps,
                "desktop_id": self.bound_desktop_id,
                "user_desktop_id": self.user_desktop_id,
                "active_desktop_id": current,
                "name": self.name,
                "method": self._method_of(driver),
            }
        current = self._settled_desktop_id(driver)
        user_desktop_id = self.user_desktop_id if (self.entered and self.user_desktop_id) else current
        try:
            driver.new_desktop()
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(
                f"hotkey {HOTKEY_NEW_DESKTOP} failed: {type(exc).__name__}: {exc}"
            ) from exc
        try:
            created = self._settled_desktop_id(driver)
        except WorkspaceError as exc:
            # Win+Ctrl+D may already have created AND switched to a new desktop
            # before the read-back failed: best-effort switch back to the user
            # desktop so the human is not stranded on an orphan agent desktop.
            switched_back = False
            try:
                self._switch_to_desktop(driver, user_desktop_id)
                switched_back = True
            except Exception:
                switched_back = False
            note = (
                "the new desktop may have been created; switched back to the user desktop"
                if switched_back
                else "the new desktop may have been created; could not switch back to the user desktop"
            )
            raise type(exc)(f"{exc} — {note}") from exc
        if created == user_desktop_id:
            raise WorkspaceSwitchFailed(
                f"hotkey {HOTKEY_NEW_DESKTOP} did not switch to a new virtual desktop "
                "(shortcut conflict or virtual desktops disabled); no workspace was entered"
            )
        self.entered = True
        self.name = target_name
        self.user_desktop_id = user_desktop_id
        self.bound_desktop_id = created
        self.active_desktop_id = created
        return {
            "reused": False,
            "steps": 1,
            "desktop_id": created,
            "user_desktop_id": user_desktop_id,
            "active_desktop_id": created,
            "name": self.name,
            "method": self._method_of(driver),
        }

    def leave(self) -> dict:
        """Serialized leave; the no-op early return runs under the lock too."""
        with self._switch_lock:
            return self._leave()

    def _leave(self) -> dict:
        """Switch back to the user desktop recorded on enter (idempotent no-op otherwise)."""
        if not self.entered or not self.bound_desktop_id:
            # Early return BEFORE `_get_driver()`: a queued leave on a session
            # that never entered a workspace must not initialise COM.
            return {
                "left": False,
                "noop": True,
                "steps": 0,
                "desktop_id": None,
                "user_desktop_id": self.user_desktop_id,
                "active_desktop_id": self.active_desktop_id,
                "name": None,
                "method": self._method_of(self._driver),
            }
        driver = self._get_driver()
        target = self.user_desktop_id
        if not target:
            raise WorkspaceUnverified(
                "the user desktop id was never recorded; cannot leave the workspace"
            )
        current = self._settled_desktop_id(driver)
        steps = 0
        if current != target:
            current, steps = self._switch_to_desktop(driver, target)
        self.entered = False
        self.name = None
        self.bound_desktop_id = None
        self.active_desktop_id = current
        return {
            "left": True,
            "noop": False,
            "steps": steps,
            "desktop_id": None,
            "user_desktop_id": target,
            "active_desktop_id": current,
            "name": None,
            "method": self._method_of(driver),
        }

    def status(self) -> dict:
        """Read-only: refresh the active desktop id and report the binding."""
        driver = self._get_driver()
        current = self._settled_desktop_id(driver)
        self.active_desktop_id = current
        build = read_windows_build()
        return {
            "entered": bool(self.entered),
            "name": self.name,
            "active_desktop_id": current,
            "bound_desktop_id": self.bound_desktop_id,
            "user_desktop_id": self.user_desktop_id,
            "active_matches_bound": (
                current == self.bound_desktop_id if self.bound_desktop_id else None
            ),
            "method": self._method_of(driver),
            "build": build,
            "internal_seam": InternalSeam.info(build),
            "allow_move": bool(self.allow_move),
            "idle_s": float(self.idle_s),
        }

    def status_info(self) -> dict:
        """Side-effect-free snapshot for control_status / envelopes (no driver call)."""
        return {
            "entered": bool(self.entered),
            "name": self.name,
            "active_desktop_id": self.active_desktop_id,
            "bound_desktop_id": self.bound_desktop_id,
            "user_desktop_id": self.user_desktop_id,
            "method": self._method_of(self._driver) if self._driver is not None else "hotkey",
            "allow_move": bool(self.allow_move),
            "idle_s": float(self.idle_s),
        }

    def current_desktop_id(self) -> str | None:
        """Pure read for the preflight gate: None when unreadable (never raises)."""
        try:
            driver = self._get_driver()
            current = driver.current_desktop_id()
        except Exception:
            return None
        if not current:
            return None
        self.active_desktop_id = str(current)
        return str(current)

    def move_window_to_desktop(self, hwnd: int, desktop_id: str | None = None) -> dict:
        """Move an existing user window into the workspace — ONLY with CU_WORKSPACE_ALLOW_MOVE=1."""
        if not self.allow_move:
            raise WorkspaceError(
                "CU_WORKSPACE_ALLOW_MOVE=0: moving an existing user window to the agent desktop "
                "is disabled (start a new instance on the agent desktop instead; the human can "
                "set CU_WORKSPACE_ALLOW_MOVE=1 to allow MoveWindowToDesktop)"
            )
        driver = self._get_driver()
        target = desktop_id or self.bound_desktop_id
        if not target:
            raise WorkspaceError("no bound workspace desktop to move the window to")
        if not int(hwnd or 0):
            raise WorkspaceError("move_window_to_desktop needs a non-zero hwnd")
        try:
            driver.move_window_to_desktop(int(hwnd), target)
        except WorkspaceError:
            raise
        except Exception as exc:
            raise WorkspaceError(
                f"MoveWindowToDesktop failed: {type(exc).__name__}: {exc}"
            ) from exc
        return {"hwnd": int(hwnd), "desktop_id": target}

    # -- panic hotkey hand-off: queue only, no COM on the hotkey thread ----
    def request_leave(self) -> None:
        with self._lock:
            self._leave_requested = True

    def take_leave_request(self) -> bool:
        with self._lock:
            pending = self._leave_requested
            self._leave_requested = False
        return pending

    def close(self) -> None:
        driver = self._driver
        if driver is None:
            return
        try:
            driver.close()
        except Exception:
            pass
        self._driver = None
