"""The desktop-operation indicator: a click-through frame that says who is driving.

Everything here is best-effort by construction.  A window, a font, a WAV write or a
Win32 call that fails records itself in ``snapshot()["error"]`` and never raises into
the MCP tool path: the indicator is a *courtesy* shown to the human while an agent
drives their desktop, and a courtesy that can break a click is worse than none.

Two hard requirements shape the code:

* **The bands must not appear in screenshots the agent takes.**  Every window gets
  ``SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)`` and the readback is the
  claim: ``snapshot()["capture_excluded"]`` is ``true``/``false``/``"unknown"`` and
  aggregates every window.  Where the readback is not ``true`` the module falls back
  to ``capture_mode="hide"``: ``suspend_capture()`` hides every window and waits for
  the window thread to acknowledge, bounded at 50 ms, and ``server._shot`` wraps
  every grab with it.  ``capture_mode`` names which path ran.
* **The taskbar must stay put.**  A topmost window covering ``rcMonitor`` triggers
  Windows' fullscreen detection: the shell auto-hides the taskbar and maximized
  windows grow into its space.  The frame is therefore drawn INSIDE ``rcWork`` — the
  taskbar's own rectangle is never painted — and no window geometry ever overlaps
  the monitor-minus-work strips.

Rendering is split into five small layered windows (top/right/bottom/left bands plus
the status pill), each with its own DIB.  Band phase frames are pre-rendered per
monitor into premultiplied BGRA: at start(), and after a monitor change with every
window hidden first (the first action after such a switch may appear ~0.37-0.64 s
later).  The animation only swaps a DIB and changes
``BLENDFUNCTION.SourceConstantAlpha`` at ~20 fps; no per-frame full-screen Pillow.

Knobs (env; CLI flags override them):

* ``CU_INDICATOR=auto|on|off`` — ``auto`` (default) is on for a Windows interactive
  desktop; ``off`` performs zero Win32 calls and starts zero threads.
* ``CU_INDICATOR_SOUND=both|start|off`` — short tones generated at runtime into the
  OS temp dir (``computeruse-indicator-<pid>*.wav``) and deleted on ``stop()``.
* ``CU_INDICATOR_IDLE_S`` — seconds of quiet before the fade-out, clamped to 3..60.
"""

from __future__ import annotations

import ctypes
import math
import os
import random
import struct
import tempfile
import threading
import time
import wave
from collections import deque
from ctypes import wintypes

IS_WINDOWS = os.name == "nt"

# --- configuration --------------------------------------------------------
ENV_MODE = "CU_INDICATOR"
ENV_SOUND = "CU_INDICATOR_SOUND"
ENV_IDLE = "CU_INDICATOR_IDLE_S"
ENV_FPS = "CU_INDICATOR_FPS"
ENV_FILTER = "CU_SCREEN_FILTER"
ENV_FILTER_STYLE = "CU_SCREEN_FILTER_STYLE"

MODE_CHOICES = ("auto", "on", "off")
FILTER_MODES = ("auto", "on", "off")
FILTER_STYLES = ("aurora-tint", "minimal-edge", "high-visibility")
DEFAULT_FILTER_STYLE = "aurora-tint"
SOUND_CHOICES = ("both", "start", "off")

# --- session filter layer (the start()/stop() bracket's visible face) -------
FILTER_KEY_PREFIX = "filter_monitor_"
FILTER_BORDER_PX = 2
FILTER_WATCH_MS = 200
FILTER_BANNER_W = 380
FILTER_BANNER_H = 40
FILTER_BANNER_TOP = 16
FILTER_BANNER_RADIUS = 12
# Cold blue full-screen tint per style: alpha 0 = no full-screen tint.
FILTER_TINT_RGBA = {
    "aurora-tint": (60, 132, 255, 26),
    "minimal-edge": (60, 132, 255, 0),
    "high-visibility": (40, 110, 255, 58),
}
# Active = warm gold edge; paused (human holds panic) = amber edge, no tint.
FILTER_EDGE_ACTIVE_RGBA = (230, 180, 80, 217)  # same warm gold as GOLD_RGBA
FILTER_EDGE_PAUSED_RGBA = (255, 176, 32, 255)
FILTER_BANNER_FILL = (20, 21, 24, 230)
FILTER_BANNER_BORDER = (255, 255, 255, 30)
FILTER_BANNER_TEXT = (245, 245, 245, 255)
FILTER_DOT_ACTIVE = (79, 195, 255, 255)
FILTER_DOT_PAUSED = (245, 158, 11, 255)
FILTER_BANNER_ACTIVE_TEXT = "AI CONTROL"
FILTER_BANNER_PAUSED_TEXT = "PAUSED - HUMAN"

DEFAULT_IDLE_S = 8.0
DEFAULT_FPS = 60
FPS_MIN = 24
FPS_MAX = 60
IDLE_MIN_S = 3.0
IDLE_MAX_S = 60.0
DEFAULT_SOUND = "both"
HOTKEY_FALLBACK = "Ctrl+Alt+Shift+F12"

# --- look ----------------------------------------------------------------
BLUE = (79, 195, 255)  # #4FC3FF, used by the probe/preview helpers
AMBER = (255, 176, 32)  # #FFB020
EDGE_PX = 80  # probe band width: how far the aurora bloom reaches
TASKBAR_EDGE_PX = 0  # no hard edge line inside the taskbar any more
FRAME_MODE = "monitor"  # the field closes on the physical screen edges
BLOOM_BASE_ALPHA = 0.02  # screen centre (~0.02; target 0.01..0.02)
BLOOM_EDGE_ALPHA = 0.22  # added at the very rim; total edge alpha ~0.24
BLOOM_NARROW_PX = 70.0  # bright 60-80 px falloff
BLOOM_WIDE_PX = 160.0  # wider, very faint halo
BLOOM_NARROW_WEIGHT = 0.75
BLOOM_WIDE_WEIGHT = 0.25
BLOOM_REACH_SAMPLES = (0, 20, 40, 80, 120)
AURORA_COLORS = (
    (59, 130, 246),  # #3B82F6 blue
    (34, 211, 238),  # #22D3EE cyan
    (139, 92, 246),  # #8B5CF6 violet
)
AURORA_PANIC_COLORS = (
    (245, 158, 11),  # #F59E0B amber
    (251, 191, 36),  # #FBBF24
    (253, 230, 138),  # #FDE68A
)
AURORA_LOW_W = 320
AMBIENT_ALPHA_BASE = BLOOM_BASE_ALPHA
AMBIENT_ALPHA_MAX = 0.24
AMBIENT_FPS = DEFAULT_FPS
AMBIENT_BLOBS = 4
BAR_W, BAR_H = 360, 36
PILL_MARGIN_ABOVE_BAND = 12
BAR_RADIUS = 12
BAR_FILL = (20, 21, 24, 230)  # #141518
PANIC_FILL = (20, 21, 24, 230)
CARD_BORDER = (255, 255, 255, 25)  # rgba(255,255,255,0.10)
TEXT_PRIMARY = (245, 245, 245, 255)
TEXT_SECONDARY = (156, 163, 175, 255)
TEXT_PANIC = (245, 158, 11, 255)
DOT_BLUE = (76, 154, 255, 255)  # #4C9AFF
DOT_AMBER = (245, 158, 11, 255)
CARD_PAD = 16
DOT_SIZE = 7
DOT_TEXT_GAP = 10
BANNER_TOP = 16
CURSOR_SIZE = 84
CURSOR_ALPHA = 0.35
GOLD_RGBA = (230, 180, 80, 217)  # #E6B450 at alpha ~0.85

BREATH_PERIOD_S = 1.5
BREATH_MIN = 0.92  # SourceConstantAlpha factor; only a light modulation now
FADE_IN_S = 0.12  # <= 150 ms
FADE_OUT_S = 0.25  # <= 300 ms
PANIC_SHOW_S = 3.0
PANIC_RELEASE_BLUE_S = 3.0
TICK_MS = 16  # ~60 fps timer; the actual rate is measured (ambient_fps_actual)
WATCH_MS = 250  # panic-state watcher; runs even while the frame is idle
SUSPEND_WAIT_S = 0.05  # hard ceiling for the capture gate

FLOW_PERIOD_S = 18.0  # slow colour/wave loop; previews use phase * this

FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
)

AMBIENT_WORK_KEY = "ambient_work"
AMBIENT_TASKBAR_KEY = "ambient_taskbar"
AMBIENT_TASKBAR_PREFIX = "ambient_taskbar_"
BANNER_KEY = "banner"
CURSOR_GLOW_KEY = "cursor_glow"
WINDOW_KEYS = (AMBIENT_WORK_KEY, AMBIENT_TASKBAR_KEY, BANNER_KEY, CURSOR_GLOW_KEY)

# --- Win32 constants ------------------------------------------------------
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

WS_POPUP = 0x80000000
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = -1

WM_TIMER = 0x0113
PM_NOREMOVE = 0x0000
WM_APP = 0x8000
WM_APP_PULSE = WM_APP + 1
WM_APP_STOP = WM_APP + 2
WM_APP_SUSPEND = WM_APP + 3
WM_APP_RESUME = WM_APP + 4
WM_APP_FRAME = WM_APP + 5
WM_APP_FILTER_TICK = WM_APP + 6
WM_APP_FILTER_ON = WM_APP + 7
WM_APP_FILTER_OFF = WM_APP + 8
WM_APP_CONFIRM_TONE = WM_APP + 9

HALFTONE = 4
COLORONCOLOR = 3
SRCCOPY = 0x00CC0020
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
VK_ESCAPE = 0x1B
LLKHF_UP = 0x80
LLKHF_INJECTED = 0x10
LLKHF_LOWER_IL_INJECTED = 0x02
WDA_EXCLUDEFROMCAPTURE = 0x00000011
MONITOR_DEFAULTTOPRIMARY = 1
MONITOR_DEFAULTTONEAREST = 2
UOI_FLAGS = 1
WSF_VISIBLE = 0x0001
ERROR_CLASS_ALREADY_EXISTS = 1410

_WINDOW_CLASS = "ComputerUseIndicatorWindow"
_class_lock = threading.Lock()
_class_registered = False


# =========================================================================
# Configuration resolvers (pure — testable without a desktop)
# =========================================================================

def _env(source):
    return os.environ if source is None else source


def resolve_mode(mode=None, env=None) -> str:
    """The requested mode. An unparseable value falls back to ``auto``, never to off:
    a typo in an env var must not silently disable a safety-facing indicator.

    ``"filter-only"`` is an INTERNAL constructor mode for the dedicated session
    filter pump (no pulse/banner windows); it is not in MODE_CHOICES, so
    CU_INDICATOR can never select it.
    """
    if mode is not None and str(mode).strip().lower() == "filter-only":
        return "filter-only"
    raw = mode if mode is not None else _env(env).get(ENV_MODE)
    text = str(raw).strip().lower() if raw is not None else "auto"
    return text if text in MODE_CHOICES else "auto"


def resolve_filter_mode(value=None, env=None) -> str:
    """CU_SCREEN_FILTER: auto (interactive desktop -> on), on, off.

    A typo falls back to ``auto`` (the same rule as the indicator mode: a bad env
    value never silently switches a safety-facing layer off).
    """
    raw = value if value is not None else _env(env).get(ENV_FILTER)
    text = str(raw).strip().lower() if raw is not None else "auto"
    return text if text in FILTER_MODES else "auto"


def resolve_filter_style(value=None, env=None) -> str:
    """CU_SCREEN_FILTER_STYLE: the human's fixed style; a typo -> aurora-tint."""
    raw = value if value is not None else _env(env).get(ENV_FILTER_STYLE)
    text = str(raw).strip().lower() if raw is not None else DEFAULT_FILTER_STYLE
    return text if text in FILTER_STYLES else DEFAULT_FILTER_STYLE


def filter_mode_enabled(mode: str, interactive=None) -> bool:
    """Does CU_SCREEN_FILTER actually turn the layer on in this session?"""
    if mode == "off":
        return False
    if mode == "on":
        return True
    if interactive is None:
        interactive = interactive_desktop() if IS_WINDOWS else False
    return bool(interactive)


def resolve_sound(sound=None, env=None) -> str:
    raw = sound if sound is not None else _env(env).get(ENV_SOUND)
    text = str(raw).strip().lower() if raw is not None else SOUND_CHOICES[0]
    return text if text in SOUND_CHOICES else DEFAULT_SOUND


def resolve_idle_s(value=None, env=None) -> float:
    raw = value if value is not None else _env(env).get(ENV_IDLE)
    if raw is None or not str(raw).strip():
        return DEFAULT_IDLE_S
    try:
        seconds = float(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_IDLE_S
    return max(IDLE_MIN_S, min(IDLE_MAX_S, seconds))


def resolve_fps(value=None, env=None) -> int:
    """Target animation fps: CU_INDICATOR_FPS, clamped 24..60; default 60."""
    raw = value if value is not None else _env(env).get(ENV_FPS)
    if raw is None or not str(raw).strip():
        return DEFAULT_FPS
    try:
        fps = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return DEFAULT_FPS
    return max(FPS_MIN, min(FPS_MAX, fps))


class _USEROBJECTFLAGS(ctypes.Structure):
    _fields_ = [("fInherit", wintypes.BOOL), ("fReserved", wintypes.BOOL), ("dwFlags", wintypes.DWORD)]


def interactive_desktop() -> bool:
    """Is this process attached to a *visible* window station?

    ``auto`` means "on when the user has a desktop to see it on".  Where the probe
    cannot answer (an odd handle, an API failure) it answers True on Windows: the
    indicator being drawn in a session nobody watches costs nothing, while silently
    disabling it is the failure this whole module exists to avoid.
    """
    if not IS_WINDOWS:
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetProcessWindowStation.restype = wintypes.HANDLE
        user32.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
        ]
        user32.GetUserObjectInformationW.restype = wintypes.BOOL
        hwinsta = user32.GetProcessWindowStation()
        if not hwinsta:
            return True
        flags = _USEROBJECTFLAGS()
        needed = wintypes.DWORD(0)
        ok = user32.GetUserObjectInformationW(
            hwinsta, UOI_FLAGS, ctypes.byref(flags), ctypes.sizeof(flags), ctypes.byref(needed)
        )
        if not ok:
            return True
        return bool(int(flags.dwFlags) & WSF_VISIBLE)
    except Exception:
        return True


# =========================================================================
# Geometry: rcMonitor vs rcWork, window layout and taskbar safety
# =========================================================================

class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


def esc_toggle_requested(
    nCode: int,
    wParam: int,
    vkCode: int,
    visible: bool,
    already_down: bool,
    injected: bool = False,
) -> bool:
    """Esc toggles control while visible: stop the AI, or hand it back.

    The banner promises both directions ("Esc 停止" / "再按 Esc 交还"), so the
    state is not consulted -- ``PanicHotkey.toggle`` flips ai<->user itself.
    Auto-repeat never re-toggles (a held key would flip once per repeat) and
    every key, Esc included, is still passed through: the hook never swallows.
    A synthesized (SendInput) Esc is never a human press: an injected key must
    not be able to flip the panic state.
    """
    if injected:
        return False
    if int(nCode) != 0 or not visible or already_down:
        return False
    if int(wParam) not in (WM_KEYDOWN, WM_SYSKEYDOWN):
        return False
    return int(vkCode) == VK_ESCAPE


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HANDLE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


_geo_user32 = None
_geo_lock = threading.Lock()


def _geometry_user32():
    """One cached user32 for the hot geometry path (called once per pulse now)."""
    global _geo_user32
    with _geo_lock:
        if _geo_user32 is None:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.MonitorFromPoint.argtypes = [_POINT, wintypes.DWORD]
            user32.MonitorFromPoint.restype = wintypes.HANDLE
            user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
            user32.GetMonitorInfoW.restype = wintypes.BOOL
            user32.GetSystemMetrics.argtypes = [ctypes.c_int]
            user32.GetSystemMetrics.restype = ctypes.c_int
            _geo_user32 = user32
        return _geo_user32


def _valid_rect(rect) -> bool:
    if not rect:
        return False
    left, top, right, bottom = (int(v) for v in rect)
    return right > left and bottom > top


def monitor_geometry_at(x=None, y=None) -> dict | None:
    """``{"monitor": rect, "work": rect}`` for the monitor containing (x, y).

    ``rcMonitor`` is the full display; ``rcWork`` excludes the taskbar (and other
    appbars).  Every window this module creates is laid out in ``rcWork``: that is
    what keeps the shell from treating us as a fullscreen app and hiding the
    taskbar.  Physical pixels, same coordinate space as ``capture`` (PMv2).
    """
    if not IS_WINDOWS:
        return None
    try:
        user32 = _geometry_user32()
        if x is None or y is None:
            hmon = user32.MonitorFromPoint(_POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
        else:
            hmon = user32.MonitorFromPoint(_POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST)
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            m = info.rcMonitor
            w = info.rcWork
            monitor = (int(m.left), int(m.top), int(m.right), int(m.bottom))
            work = (int(w.left), int(w.top), int(w.right), int(w.bottom))
            if not _valid_rect(work):
                work = monitor
            return {"monitor": monitor, "work": work}
        width = int(user32.GetSystemMetrics(0))
        height = int(user32.GetSystemMetrics(1))
        if width > 0 and height > 0:
            rect = (0, 0, width, height)
            return {"monitor": rect, "work": rect}
    except Exception:
        pass
    return None


def taskbar_bands(monitor, work) -> list[tuple[int, int, int, int]]:
    """The strips of ``monitor`` that ``rcWork`` excludes (taskbar/appbars)."""
    ml, mt, mr, mb = (int(v) for v in monitor)
    wl, wt, wr, wb = (int(v) for v in work)
    bands: list[tuple[int, int, int, int]] = []
    if wt > mt:
        bands.append((ml, mt, mr, wt))
    if wb < mb:
        bands.append((ml, wb, mr, mb))
    if wl > ml:
        bands.append((ml, mt, wl, mb))
    if wr < mr:
        bands.append((wr, mt, mr, mb))
    return bands


def rect_intersects(a, b) -> bool:
    al, at, ar, ab = (int(v) for v in a)
    bl, bt, br, bb = (int(v) for v in b)
    return min(ar, br) > max(al, bl) and min(ab, bb) > max(at, bt)


ABS_AUTOHIDE = 0x00000001
ABM_GETSTATE = 0x00000004


def parse_taskbar_state(flags) -> str:
    """``SHAppBarMessage(ABM_GETSTATE)`` flags -> visible|autohide|unknown."""
    if flags is None:
        return "unknown"
    try:
        value = int(flags)
    except (TypeError, ValueError):
        return "unknown"
    return "autohide" if value & ABS_AUTOHIDE else "visible"


class _APPBARDATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uCallbackMessage", wintypes.UINT),
        ("uEdge", wintypes.UINT),
        ("rc", _RECT),
        ("lParam", wintypes.LPARAM),
    ]


def taskbar_state() -> str:
    """Whether the shell taskbar is visible, auto-hidden, or not queryable.

    When it auto-hides, ``rcWork == rcMonitor`` and the bottom band sits in the
    reveal strip; the geometry is NOT changed for this (that would move the band
    off the screen edge), the state is only reported so the overlap is explicit.
    """
    if not IS_WINDOWS:
        return "unknown"
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.SHAppBarMessage.argtypes = [wintypes.DWORD, ctypes.POINTER(_APPBARDATA)]
        shell32.SHAppBarMessage.restype = ctypes.c_size_t
        data = _APPBARDATA()
        data.cbSize = ctypes.sizeof(_APPBARDATA)
        return parse_taskbar_state(int(shell32.SHAppBarMessage(ABM_GETSTATE, ctypes.byref(data))))
    except Exception:
        return "unknown"


def overlaps_taskbar(rects, monitor, work) -> bool:
    """True when any window rect enters the monitor-minus-work strips.

    In "monitor" frame mode this is EXPECTED: the 3px edge light lives inside the
    taskbar band by design.  ``taskbar_band_touched`` names the narrower fact.
    """
    bands = taskbar_bands(monitor, work)
    return any(rect_intersects(rect, band) for rect in rects for band in bands)


def ambient_keys(rects) -> list:
    """Every ambient window key: the work slice plus one slice per taskbar band."""
    return [key for key in rects if str(key).startswith("ambient_")]


def ambient_taskbar_keys(rects) -> list:
    return [key for key in rects if str(key).startswith("ambient_taskbar")]


def taskbar_band_touched(rects, monitor, work) -> str:
    """'ambient-full' when the same field covers the taskbar band, else 'none'."""
    if not taskbar_bands(monitor, work):
        return "none"
    return "ambient-full" if ambient_taskbar_keys(rects) else "none"


def window_rects(work, monitor=None, cursor=None) -> dict:
    """Four windows: work bloom, taskbar bloom, top banner, cursor glow.

    Both bloom windows are slices of ONE monitor-sized field, so there are no
    strip windows and no frame seams.  The normal layout never has a
    monitor-sized window; an auto-hidden taskbar (rcWork == monitor) is inset by
    one pixel so the shell's fullscreen detection stays closed.
    """
    ml, mt, mr, mb = (int(v) for v in (monitor or work))
    wl, wt, wr, wb = (int(v) for v in work)
    work_w = max(1, wr - wl)
    banner_w = min(BAR_W, max(180, work_w - 40))
    banner_h = BAR_H
    banner_left = wl + (work_w - banner_w) // 2
    banner_top = max(wt + 6, mt + BANNER_TOP)
    banner_top = min(banner_top, max(wt + 6, wb - banner_h - 6))
    banner_rect = (banner_left, banner_top, banner_left + banner_w, banner_top + banner_h)
    if cursor is None:
        cursor_x, cursor_y = (ml + mr) // 2, (mt + mb) // 2
    else:
        cursor_x, cursor_y = int(cursor[0]), int(cursor[1])
    half = CURSOR_SIZE // 2
    cursor_rect = (
        cursor_x - half,
        cursor_y - half,
        cursor_x - half + CURSOR_SIZE,
        cursor_y - half + CURSOR_SIZE,
    )
    ambient_work = (wl, wt, wr, wb)
    if ambient_work == (ml, mt, mr, mb):
        ambient_work = (wl, wt, max(wl + 1, wr - 1), max(wt + 1, wb - 1))
    rects = {
        AMBIENT_WORK_KEY: ambient_work,
        BANNER_KEY: banner_rect,
        CURSOR_GLOW_KEY: cursor_rect,
    }
    for index, band in enumerate(taskbar_bands(monitor, work)):
        key = AMBIENT_TASKBAR_KEY if index == 0 else f"{AMBIENT_TASKBAR_PREFIX}{index}"
        rects[key] = tuple(int(v) for v in band)
    return rects


def flow_phase(now: float, period_s: float = FLOW_PERIOD_S) -> float:
    return (float(now) % float(period_s)) / float(period_s)


def _edge_mask(width: int, height: int):
    """A soft 'distance from the monitor edge' mask: 255 at the rim, ~26 mid-screen.

    Built from four linear ramps and one 256-entry curve, so it costs a handful of
    C-level PIL ops per size instead of a Python loop per frame.
    """
    from PIL import Image, ImageChops

    width, height = max(1, int(width)), max(1, int(height))
    vertical = Image.new("L", (1, height))
    vertical.putdata([int(round(255 * y / max(1, height - 1))) for y in range(height)])
    down = vertical.resize((width, height), Image.BILINEAR)
    up = vertical.transpose(Image.FLIP_TOP_BOTTOM).resize((width, height), Image.BILINEAR)
    horizontal = Image.new("L", (width, 1))
    horizontal.putdata([int(round(255 * x / max(1, width - 1))) for x in range(width)])
    right = horizontal.resize((width, height), Image.BILINEAR)
    left = horizontal.transpose(Image.FLIP_LEFT_RIGHT).resize((width, height), Image.BILINEAR)
    near = ImageChops.darker(ImageChops.darker(left, right), ImageChops.darker(down, up))
    # near: 0 at the rim -> 255 at the farthest point from an edge.  Invert and
    # curve it so the glow is strongest at the rim and decays inward.
    return near.point(lambda value: int(round(255 * math.exp(-(value / 255.0) / 0.22))))


def ambient_field(width: int, height: int, t: float, seed: int):
    """A deterministic low-res plasma field (L, normalized 0..255).

    Soft blobs hug a seeded screen edge and slowly push inward and back out while
    pulsing, over a low-frequency sine base.  The result is multiplied by an edge
    mask, so the screen rim is strongest and the centre stays nearly clear.
    Same seed+t -> same image.
    """
    from PIL import Image, ImageChops, ImageOps

    width, height = max(1, int(width)), max(1, int(height))
    rng = random.Random(int(seed))
    edges = ("left", "right", "top", "bottom")
    blobs = []
    for _ in range(AMBIENT_BLOBS):
        blobs.append(
            {
                "edge": rng.choice(edges),
                "along": rng.uniform(0.15, 0.85),
                "depth": rng.uniform(0.02, 0.10),
                "push_p": rng.uniform(6.0, 12.0),
                "push_ph": rng.uniform(0, 2 * math.pi),
                "push_amp": rng.uniform(0.06, 0.16),
                "rad": rng.uniform(0.16, 0.30),
                "radp": rng.uniform(4.0, 9.0),
                "radph": rng.uniform(0, 2 * math.pi),
                "strength": rng.uniform(0.45, 0.95),
            }
        )
    phase_x = rng.uniform(0, 2 * math.pi)
    phase_y = rng.uniform(0, 2 * math.pi)
    bx = Image.new("L", (width, 1))
    bx.putdata([int(128 + 80 * math.sin(2 * math.pi * x / width * 1.5 + phase_x)) for x in range(width)])
    by = Image.new("L", (1, height))
    by.putdata([int(128 + 80 * math.sin(2 * math.pi * y / height * 1.2 + phase_y)) for y in range(height)])
    field = ImageChops.add(bx.resize((width, height)), by.resize((width, height)), 1.0, -128)

    sprite = ImageOps.invert(Image.radial_gradient("L"))
    for blob in blobs:
        depth = blob["depth"] + blob["push_amp"] * (
            0.5 + 0.5 * math.sin(2 * math.pi * t / blob["push_p"] + blob["push_ph"])
        )
        depth = min(0.45, max(0.0, depth))
        if blob["edge"] == "left":
            cx, cy = width * depth, height * blob["along"]
        elif blob["edge"] == "right":
            cx, cy = width * (1.0 - depth), height * blob["along"]
        elif blob["edge"] == "top":
            cx, cy = width * blob["along"], height * depth
        else:
            cx, cy = width * blob["along"], height * (1.0 - depth)
        radius = max(
            4,
            int(min(width, height) * blob["rad"] * (1 + 0.35 * math.sin(2 * math.pi * t / blob["radp"] + blob["radph"]))),
        )
        soft = sprite.resize((radius * 2, radius * 2), Image.BILINEAR)
        soft = soft.point(lambda value, strength=blob["strength"]: int(value * strength))
        layer = Image.new("L", (width, height), 0)
        layer.paste(soft, (int(cx) - radius, int(cy) - radius))
        field = ImageChops.add(field, layer)

    low, high = field.getextrema()
    if high <= low:
        return Image.new("L", (width, height), 0)
    normalized = field.point(lambda value: int(round(255 * (value - low) / float(high - low))))
    masked = ImageChops.multiply(normalized, _edge_mask(width, height))
    low, high = masked.getextrema()
    if high <= low:
        return Image.new("L", (width, height), 0)
    return masked.point(lambda value: int(round(255 * (value - low) / float(high - low))))


def bloom_alpha(distance_px: float) -> float:
    """The aurora bloom's alpha at a distance from the nearest screen edge.

    Two smooth exponential layers (a bright 70 px falloff and a 160 px faint
    halo) plus a low floor.  Monotonic, no hard cutoff anywhere.
    """
    distance = max(0.0, float(distance_px))
    narrow = math.exp(-distance / BLOOM_NARROW_PX)
    wide = math.exp(-distance / BLOOM_WIDE_PX)
    return BLOOM_BASE_ALPHA + BLOOM_EDGE_ALPHA * (
        BLOOM_NARROW_WEIGHT * narrow + BLOOM_WIDE_WEIGHT * wide
    )


def _distance_map(width: int, height: int):
    """L image: pixel distance to the nearest monitor edge (low-res pixels)."""
    from PIL import Image, ImageChops

    width, height = max(1, int(width)), max(1, int(height))
    horizontal = Image.new("L", (width, 1))
    horizontal.putdata([min(x, width - 1 - x) for x in range(width)])
    vertical = Image.new("L", (1, height))
    vertical.putdata([min(y, height - 1 - y) for y in range(height)])
    return ImageChops.darker(
        horizontal.resize((width, height)), vertical.resize((width, height))
    )


def _aurora_palette(phase: float, panic: bool = False):
    """Three 256-entry LUTs for the blue→cyan→violet (or amber) gradient."""
    stops = AURORA_PANIC_COLORS if panic else AURORA_COLORS
    count = len(stops)
    reds, greens, blues = [], [], []
    for index in range(256):
        position = (index / 255.0 * count + phase) % count
        lower = int(position)
        fraction = position - lower
        a = stops[lower % count]
        b = stops[(lower + 1) % count]
        reds.append(int(round(a[0] + (b[0] - a[0]) * fraction)))
        greens.append(int(round(a[1] + (b[1] - a[1]) * fraction)))
        blues.append(int(round(a[2] + (b[2] - a[2]) * fraction)))
    return reds, greens, blues


def ambient_rgba(
    width: int,
    height: int,
    t: float,
    seed: int,
    scale_px: float = 1.0,
    panic: bool = False,
):
    """Low-res aurora bloom RGBA: edge ~0.30, centre ~0.02..0.05.

    The plasma field supplies the local standing-wave breathing; the distance
    profile supplies the inward falloff; the palette supplies the slow
    blue→cyan→violet drift.
    """
    from PIL import Image, ImageChops

    field = ambient_field(width, height, 0.0 if panic else t, seed)
    distance = _distance_map(width, height)
    profile = distance.point(
        lambda value: int(round(255 * bloom_alpha(value * float(scale_px))))
    )
    local = field.point(lambda value: int(round(255 * (0.75 + 0.25 * value / 255.0))))
    alpha = ImageChops.multiply(profile, local)
    phase = 0.0 if panic else 0.18 * math.sin(2 * math.pi * t / FLOW_PERIOD_S)
    reds, greens, blues = _aurora_palette(phase, panic)
    color = Image.merge(
        "RGB",
        (field.point(reds), field.point(greens), field.point(blues)),
    ).convert("RGBA")
    color.putalpha(alpha)
    return color


def ambient_monitor_rgba(monitor, t: float, seed: int, panic: bool = False):
    """One continuous bloom for the WHOLE monitor, low-res then upscaled.

    The bloom windows are slices of THIS image, so their shared boundary is two
    adjacent pixels of the same picture (no second, independent field).
    """
    from PIL import Image

    mon_w = max(1, int(monitor[2]) - int(monitor[0]))
    mon_h = max(1, int(monitor[3]) - int(monitor[1]))
    low_w = max(1, min(AURORA_LOW_W, mon_w))
    low_h = max(1, int(round(low_w * mon_h / float(mon_w))))
    low = ambient_rgba(
        low_w,
        low_h,
        t,
        seed,
        scale_px=mon_w / float(low_w),
        panic=panic,
    )
    return low.resize((mon_w, mon_h), Image.BILINEAR)


def aurora_perimeter_profile(monitor, t: float, seed: int, panic: bool = False) -> list[int]:
    """Alpha sampled once around the monitor rim, clockwise from top-left.

    The bloom's local standing-wave lobes show up here; a marquee would make the
    single global maximum slide around this ring.
    """
    image = ambient_monitor_rgba(monitor, t, seed, panic=panic)
    alpha = image.getchannel("A")
    width, height = image.size
    if width <= 1 or height <= 1:
        return []
    return (
        [alpha.getpixel((x, 0)) for x in range(width)]
        + [alpha.getpixel((width - 1, y)) for y in range(height)]
        + [alpha.getpixel((x, height - 1)) for x in range(width - 1, -1, -1)]
        + [alpha.getpixel((0, y)) for y in range(height - 1, -1, -1)]
    )


def ambient_monitor_low(monitor, t: float, seed: int, panic: bool = False):
    """Low-res premultiplied BGRA for the whole monitor (the 60 fps source).

    The renderer produces ONLY this small image; the window thread stretches it
    with GDI.  Returns (bytes, (width, height)).
    """
    mon_w = max(1, int(monitor[2]) - int(monitor[0]))
    mon_h = max(1, int(monitor[3]) - int(monitor[1]))
    low_w = max(1, min(AURORA_LOW_W, mon_w))
    low_h = max(1, int(round(low_w * mon_h / float(mon_w))))
    image = ambient_rgba(
        low_w, low_h, t, seed, scale_px=mon_w / float(low_w), panic=panic
    )
    return _premultiplied_bgra(image), (low_w, low_h)


def ambient_boundary_delta(monitor, work, t: float, seed: int) -> int:
    """Max alpha difference between the two rows meeting at the taskbar top edge."""
    image = ambient_monitor_rgba(monitor, t, seed)
    left, _top, right, _bottom = (int(v) for v in monitor)
    top = int(work[3]) - int(monitor[1])
    if top <= 0 or top >= image.height:
        return 0
    worst = 0
    for x in range(0, max(1, right - left), max(1, (right - left) // 64)):
        a = image.getpixel((x, top - 1))[3]
        b = image.getpixel((x, top))[3]
        worst = max(worst, abs(a - b))
    return worst


def _resolve_font(size: int = 16):
    """First loadable font among the candidates, plus the path/error for snapshot().

    Returns ``(font, path, error)``: ``path`` is a candidate path or ``"default"``
    (Pillow's bitmap font when every CJK face is missing), and ``error`` names the
    last failure so a wrong-looking status bar has a cause in ``snapshot()``.
    """
    from PIL import ImageFont

    last_error = None
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size), path, None
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
    try:
        return ImageFont.load_default(), "default", last_error
    except Exception as exc:
        return None, "default", f"{type(exc).__name__}: {exc}"


def _soft_dot(color, size: int = DOT_SIZE, scale: int = 4):
    """A small anti-aliased dot (drawn 4x and downsampled; text stays 1:1)."""
    from PIL import Image, ImageDraw

    big = max(4, int(size) * max(1, int(scale)))
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse([0, 0, big - 1, big - 1], fill=color)
    return image.resize((int(size), int(size)), Image.LANCZOS)


def banner_text_metrics(width: int, height: int, text: str, font) -> dict:
    """Integer-pixel layout for the top banner (centred dot + 10 px gap + one line)."""
    from PIL import Image, ImageDraw

    width, height = max(1, int(width)), max(1, int(height))
    draw = ImageDraw.Draw(Image.new("RGBA", (width, height)))
    bbox = draw.textbbox((0, 0), text, font=font)
    text_w, text_h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    group_w = DOT_SIZE + DOT_TEXT_GAP + text_w
    dot_x = max(CARD_PAD, (width - group_w) // 2)
    text_x = dot_x + DOT_SIZE + DOT_TEXT_GAP
    return {
        "text_bbox": [int(value) for value in bbox],
        "text_x": text_x,
        "x": int(text_x - bbox[0]),
        "y": int((height - text_h) // 2 - bbox[1]),
        "dot": [int(dot_x), (height - DOT_SIZE) // 2, DOT_SIZE],
        "text_w": text_w,
        "text_h": text_h,
    }


def _rounded_bar(width: int, height: int, panic: bool, hotkey: str, armed: bool, font=None,
                 text_override: str | None = None):
    """Pre-render the Codex-style top banner: neutral dark capsule, no glow."""
    from PIL import Image, ImageDraw

    width, height = max(1, int(width)), max(1, int(height))
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    if panic:
        text = "已暂停：你已接管 · 再按 Esc 交还"
    elif text_override:
        text = str(text_override)
    elif armed:
        text = "Computer Use 正在操作 · Esc 停止"
    else:
        text = "Computer Use 正在操作 · 急停未生效（见 control_status）"
    font = font if font is not None else _resolve_font(13)[0]
    layout = banner_text_metrics(width, height, text, font)
    radius = min(BAR_RADIUS, max(2, height // 2 - 1))
    draw.rounded_rectangle(
        [0, 0, width - 1, height - 1],
        radius=radius,
        fill=PANIC_FILL if panic else BAR_FILL,
        outline=CARD_BORDER,
        width=1,
    )
    dot = _soft_dot(DOT_AMBER if panic else DOT_BLUE)
    image.alpha_composite(dot, (layout["dot"][0], (height - DOT_SIZE) // 2))
    draw.text(
        (layout["x"], layout["y"]),
        text,
        fill=TEXT_PANIC if panic else TEXT_PRIMARY,
        font=font,
    )
    return image


def _premultiplied_bgra(image) -> bytes:
    """RGBA -> premultiplied BGRA bytes, the layout a 32-bit top-down DIB expects."""
    from PIL import Image, ImageChops

    r, g, b, a = image.split()
    r = ImageChops.multiply(r, a)
    g = ImageChops.multiply(g, a)
    b = ImageChops.multiply(b, a)
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


# =========================================================================
# Sound: runtime-generated WAVs (pure helper exported for tests)
# =========================================================================

def write_tone_wav(path: str, tones: list[tuple[float, float]], rate: int = 44100, volume: float = 0.34) -> dict:
    """Write a mono 16-bit WAV of sequential sine tones, each a (freq_hz, ms) pair.

    A 5 ms linear envelope on both ends keeps the short blips from clicking.
    """
    frames = bytearray()
    samples = 0
    fade = max(1, int(rate * 0.005))
    for freq, ms in tones:
        count = max(1, int(rate * float(ms) / 1000.0))
        for i in range(count):
            env = 1.0
            if i < fade:
                env = i / float(fade)
            elif i > count - fade:
                env = max(0.0, (count - i) / float(fade))
            value = int(32767 * volume * env * math.sin(2 * math.pi * float(freq) * i / rate))
            frames += struct.pack("<h", max(-32768, min(32767, value)))
        samples += count
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(frames))
    return {"path": path, "samples": samples, "rate": rate, "bytes": len(frames)}


# =========================================================================
# Probe helpers (pure): did a captured frame contain the border?
# =========================================================================

def _is_border_blue(b: int, g: int, r: int) -> bool:
    """#4FC3FF / #D6F6FF blended over a background still reads blue-dominant."""
    return b > r + 30 and b > g + 20


def blue_introduced(before_raw: bytes, after_raw: bytes, width: int, height: int, rect=None) -> int:
    """Count pixels the overlay turned blue-dominant (changed + blue in `after`)."""
    stride = int(width) * 4
    if width <= 0 or height <= 0 or len(before_raw) != stride * height or len(after_raw) != len(before_raw):
        return 0
    if rect is None:
        left, top, right, bottom = 0, 0, width, height
    else:
        left, top, right, bottom = (int(v) for v in rect)
    left, top = max(0, left), max(0, top)
    right, bottom = min(width, right), min(height, bottom)
    count = 0
    for y in range(top, bottom):
        row = y * stride
        for x in range(left, right):
            offset = row + x * 4
            b1, g1, r1 = after_raw[offset], after_raw[offset + 1], after_raw[offset + 2]
            if not _is_border_blue(b1, g1, r1):
                continue
            b0, g0, r0 = before_raw[offset], before_raw[offset + 1], before_raw[offset + 2]
            if abs(b1 - b0) > 24 or abs(g1 - g0) > 24 or abs(r1 - r0) > 24:
                count += 1
    return count


def blue_stable_introduced(
    before_raw: bytes,
    first_raw: bytes,
    second_raw: bytes,
    width: int,
    height: int,
    min_area: int = 256,
) -> int:
    """Blue the overlay introduced, still present one frame later, as a blob.

    Three filters keep this measuring OUR overlay rather than the desktop: the
    pixel must be blue-shifted in BOTH captures (a clock tick or a one-frame
    animation appears in at most one), and the shifted pixels must form a
    connected blob of at least ``min_area`` pixels.  Every overlay feature is a
    large region (a 30 px frame strip is the narrowest), while the taskbar's own
    animated icons change a small patch -- which a bare per-pixel count reported
    as a leak.
    """
    stride = int(width) * 4
    if (
        width <= 0
        or height <= 0
        or len(before_raw) != stride * height
        or len(first_raw) != len(before_raw)
        or len(second_raw) != len(before_raw)
    ):
        return 0

    def shifted(offset: int) -> bool:
        b0, r0 = before_raw[offset], before_raw[offset + 2]
        dominance = b0 - r0
        for raw in (first_raw, second_raw):
            b, r = raw[offset], raw[offset + 2]
            if (b - b0) < 2 or (b - r) - dominance < 1:
                return False
        return True

    candidates = set()
    for y in range(height):
        row = y * stride
        for x in range(width):
            if shifted(row + x * 4):
                candidates.add(y * width + x)
    if not candidates:
        return 0
    if len(candidates) > 200_000:
        return len(candidates)  # a leak this large needs no component walk

    total = 0
    while candidates:
        seed = candidates.pop()
        stack = [seed]
        area = 1
        while stack:
            index = stack.pop()
            x = index % width
            neighbours = [index + width]
            if index >= width:
                neighbours.append(index - width)
            if x > 0:
                neighbours.append(index - 1)
            if x < width - 1:
                neighbours.append(index + 1)
            for neighbour in neighbours:
                if neighbour in candidates:
                    candidates.remove(neighbour)
                    stack.append(neighbour)
                    area += 1
        if area >= min_area:
            total += area
    return total


def rect_band_diff(
    before_raw: bytes,
    after_raw: bytes,
    width: int,
    height: int,
    rect,
    band: int = EDGE_PX,
) -> dict:
    """Compare the outer ``band`` px of ``rect`` (frame coordinates) in two BGRA
    frames.  Two numbers, because either alone can lie: ``changed`` counts any
    channel move (a taskbar clock can move without the border), and
    ``blue_before/after`` counts blue-dominant pixels (a blue wallpaper can be blue
    without the border).  The verdicts use the BLUE DELTA."""
    stride = int(width) * 4
    empty = {
        "band_pixels": 0, "changed": 0, "ratio": 0.0,
        "blue_before": 0, "blue_after": 0, "blue_delta": 0,
    }
    if width <= 0 or height <= 0 or len(before_raw) != stride * height or len(after_raw) != len(before_raw):
        return empty
    left, top, right, bottom = (int(v) for v in rect)
    left, top = max(0, left), max(0, top)
    right, bottom = min(width, right), min(height, bottom)
    if right <= left or bottom <= top:
        return empty
    changed = 0
    total = 0
    blue_before = 0
    blue_after = 0
    for y in range(height):
        in_rows = top <= y < bottom
        edge_row = in_rows and (y < top + band or y >= bottom - band)
        row = y * stride
        for x in range(width):
            if not in_rows:
                continue
            if not edge_row and not (left <= x < right and (x < left + band or x >= right - band)):
                continue
            offset = row + x * 4
            total += 1
            b0, g0, r0 = before_raw[offset], before_raw[offset + 1], before_raw[offset + 2]
            b1, g1, r1 = after_raw[offset], after_raw[offset + 1], after_raw[offset + 2]
            if abs(b0 - b1) > 16 or abs(g0 - g1) > 16 or abs(r0 - r1) > 16:
                changed += 1
            if _is_border_blue(b0, g0, r0):
                blue_before += 1
            if _is_border_blue(b1, g1, r1):
                blue_after += 1
    ratio = changed / float(total) if total else 0.0
    return {
        "band_pixels": total,
        "changed": changed,
        "ratio": round(ratio, 6),
        "blue_before": blue_before,
        "blue_after": blue_after,
        "blue_delta": blue_after - blue_before,
    }


def border_diff(before_raw: bytes, after_raw: bytes, width: int, height: int, band: int = EDGE_PX) -> dict:
    """Frame-edge wrapper kept for the existing unit tests and callers."""
    return rect_band_diff(before_raw, after_raw, width, height, (0, 0, width, height), band)


def border_was_captured(
    diff: dict,
    min_changed: int = 64,
    min_ratio: float = 0.002,
    min_blue: int = 500,
    min_blue_ratio: float = 0.05,
) -> bool:
    """Did the capture contain the border?  The blue delta is the evidence; the
    changed-pixel floor is only a fallback for a diff dict that predates it."""
    band = int(diff.get("band_pixels") or 0)
    if "blue_delta" in diff:
        return int(diff.get("blue_delta") or 0) >= max(min_blue_ratio * band, min_blue)
    changed = int(diff.get("changed") or 0)
    return changed >= max(min_ratio * band, min_changed)


def border_visible(
    diff: dict,
    min_changed: int = 64,
    min_ratio: float = 0.01,
    min_blue: int = 500,
    min_blue_ratio: float = 0.05,
) -> bool:
    """The probe's stricter test: BOTH the blue delta and the changed ratio must
    move.  A taskbar clock moves pixels without painting blue, and a wallpaper can
    be blue without moving — neither is the border, and a `true` verdict may not
    rest on either one alone."""
    band = int(diff.get("band_pixels") or 0)
    changed_ok = int(diff.get("changed") or 0) >= max(min_ratio * band, min_changed)
    blue_ok = int(diff.get("blue_delta") or 0) >= max(min_blue_ratio * band, min_blue)
    return changed_ok and blue_ok


def band_changed(diff: dict, min_changed: int = 64, min_ratio: float = 0.01) -> bool:
    """The band moved pixels.  This is the blue-background-safe half of the test:
    on a blue desktop the blue delta can be ~0 while the band is still painted."""
    band = int(diff.get("band_pixels") or 0)
    return int(diff.get("changed") or 0) >= max(min_ratio * band, min_changed)


def probe_band_present(diff: dict, control: dict | None = None) -> bool:
    """Probe decision helper.

    * No control: the positive control only needs "pixels moved" (a blue desktop
      must not fail `border_visible` just because its blue delta is zero).
    * With a control: a leak is detected by the blue test OR by the excluded frame
      changing at least half as many band pixels as the control (a blue background
      can hide the color but not the coverage).
    """
    if control is None:
        return band_changed(diff) or border_visible(diff)
    if border_visible(diff):
        return True
    if not band_changed(diff):
        return False
    seen_changed = int(control.get("changed") or 0)
    return int(diff.get("changed") or 0) >= max(64, seen_changed // 2)


def probe_decision(seen_diff: dict, excluded_diff: dict, suspend_ok: bool | None = None) -> str:
    """One pure verdict for the probe: not-painted / suspend-timeout / leaked / excluded."""
    if not probe_band_present(seen_diff):
        return "not-painted"
    if suspend_ok is False:
        return "suspend-timeout"
    if probe_band_present(excluded_diff, control=seen_diff):
        return "leaked"
    return "excluded"


# =========================================================================
# Session filter: pure rendering, topology, probe decision
# =========================================================================

def filter_monitor_rects(monitors=None) -> list[tuple[int, int, int, int]]:
    """One full-monitor rect per display (rcMonitor), handling negative origins.

    `monitors` is the [{"x","y","w","h"}] shape `capture.monitors()` returns.
    """
    if monitors is None:
        try:
            from . import capture

            monitors = capture.monitors()
        except Exception:
            monitors = []
    rects: list[tuple[int, int, int, int]] = []
    for mon in monitors or []:
        try:
            x, y = int(mon.get("x", 0)), int(mon.get("y", 0))
            w, h = int(mon.get("w", 0)), int(mon.get("h", 0))
        except Exception:
            continue
        if w > 0 and h > 0:
            rects.append((x, y, x + w, y + h))
    if rects:
        return rects
    geometry = monitor_geometry_at()
    if geometry:
        m = geometry["monitor"]
        return [(int(m[0]), int(m[1]), int(m[2]), int(m[3]))]
    return [(0, 0, 1280, 720)]


def render_filter_image(width: int, height: int, style: str = DEFAULT_FILTER_STYLE, paused: bool = False):
    """RGBA image for one monitor's session filter layer (pure, no Win32).

    aurora-tint: low-alpha cold-blue full-screen tint + 2 px warm-gold edge + banner
    minimal-edge: 2 px edge + banner only (no full-screen tint)
    high-visibility: stronger tint + edge + banner
    paused: amber edge + banner, no full-screen tint (the human needs clarity)
    """
    from PIL import Image, ImageDraw

    width, height = max(1, int(width)), max(1, int(height))
    style = style if style in FILTER_STYLES else DEFAULT_FILTER_STYLE
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    tint = FILTER_TINT_RGBA.get(style, FILTER_TINT_RGBA[DEFAULT_FILTER_STYLE])
    if not paused and tint[3] > 0:
        draw.rectangle([0, 0, width - 1, height - 1], fill=tint)
    edge = FILTER_EDGE_PAUSED_RGBA if paused else FILTER_EDGE_ACTIVE_RGBA
    for offset in range(FILTER_BORDER_PX):
        if width - 1 - offset <= offset or height - 1 - offset <= offset:
            break
        draw.rectangle(
            [offset, offset, width - 1 - offset, height - 1 - offset],
            outline=edge,
        )
    banner_w = max(120, min(FILTER_BANNER_W, width - 80))
    banner_h = min(FILTER_BANNER_H, max(16, height - 8))
    left = (width - banner_w) // 2
    top = min(FILTER_BANNER_TOP, max(0, height - banner_h - 4))
    if banner_w > 8 and banner_h > 4:
        draw.rounded_rectangle(
            [left, top, left + banner_w, top + banner_h],
            radius=min(FILTER_BANNER_RADIUS, banner_h // 2),
            fill=FILTER_BANNER_FILL,
            outline=FILTER_BANNER_BORDER,
        )
        dot = FILTER_DOT_PAUSED if paused else FILTER_DOT_ACTIVE
        cy = top + banner_h // 2
        draw.ellipse([left + 12, cy - 4, left + 19, cy + 3], fill=dot)
        text = FILTER_BANNER_PAUSED_TEXT if paused else FILTER_BANNER_ACTIVE_TEXT
        draw.text((left + 28, cy - 5), text, fill=FILTER_BANNER_TEXT)
    return image


def filter_frame_bytes(width: int, height: int, style: str = DEFAULT_FILTER_STYLE, paused: bool = False) -> bytes:
    """Premultiplied BGRA bytes ready for UpdateLayeredWindow."""
    return _premultiplied_bgra(render_filter_image(width, height, style, paused))


def _frame_filter_diff(before, after) -> dict:
    """Whole-frame BGRA diff of two capture.Frame values (all pixels, not a band)."""
    if before is None or after is None:
        return {"band_pixels": 0, "changed": 0, "ratio": 0.0, "blue_before": 0, "blue_after": 0, "blue_delta": 0}
    width, height = int(before.width), int(before.height)
    if int(after.width) != width or int(after.height) != height:
        return {"band_pixels": 0, "changed": 0, "ratio": 0.0, "blue_before": 0, "blue_after": 0, "blue_delta": 0}
    return rect_band_diff(
        before.raw, after.raw, width, height,
        (0, 0, width, height), max(width, height),
    )


def _filter_presence_threshold(baseline_changed: int = 0) -> int:
    return max(64, 3 * int(baseline_changed or 0) + 64)


def filter_signature_pixels(diff: dict, baseline_changed: int = 0) -> bool:
    """Did the filter's signature appear in this diff (above the desktop noise)?"""
    changed = int((diff or {}).get("changed") or 0)
    return changed >= _filter_presence_threshold(baseline_changed)


def filter_leaks_in_frame(frame_diff: dict, control_diff: dict, baseline_changed: int = 0) -> bool:
    """A capture counts as leaked only when it moved a comparable share of the
    pixels the positive control moved (a ticking clock is not a filter)."""
    control_changed = int((control_diff or {}).get("changed") or 0)
    floor = max(_filter_presence_threshold(baseline_changed), control_changed // 2)
    return int((frame_diff or {}).get("changed") or 0) >= floor


def filter_probe_decision(control_diff: dict, excluded_diff: dict, baseline_changed: int = 0) -> str:
    """One pure verdict for the session-filter probe.

    * ``not-painted`` — the positive control (affinity off) does not show the filter;
    * ``leaked``      — the excluded (AI) frame still shows it;
    * ``excluded``    — visible to the human, absent from the AI capture.
    """
    if not filter_signature_pixels(control_diff, baseline_changed):
        return "not-painted"
    if filter_leaks_in_frame(excluded_diff, control_diff, baseline_changed):
        return "leaked"
    return "excluded"


# =========================================================================
# Preview export (pure rendering; writes PNGs outside the repo)
# =========================================================================

def _preview_font(size: int = 16):
    font, _path, _error = _resolve_font(size)
    return font


def _draw_label(draw, xy, text: str, font, fill, fallback: str | None = None) -> None:
    try:
        draw.text(xy, text, fill=fill, font=font)
    except Exception:
        if fallback:
            try:
                draw.text(xy, fallback, fill=fill, font=font)
            except Exception:
                pass


PREVIEW_AMBIENT_SEED = 20261211


def _ambient_layer(rect, monitor_image, monitor):
    left = int(rect[0]) - int(monitor[0])
    top = int(rect[1]) - int(monitor[1])
    right = int(rect[2]) - int(monitor[0])
    bottom = int(rect[3]) - int(monitor[1])
    return monitor_image.crop((left, top, right, bottom))


def _cursor_glow_image(size: int = CURSOR_SIZE):
    """Soft blue radial glow (centre ~0.35 alpha) for the 84 px cursor window."""
    from PIL import Image, ImageOps

    size = max(8, int(size))
    mask = ImageOps.invert(Image.radial_gradient("L")).resize(
        (size, size), Image.BILINEAR
    )
    mask = mask.point(
        lambda value: int(round(255 * CURSOR_ALPHA * (value / 255.0) ** 1.4))
    )
    image = Image.new("RGBA", (size, size), (*AURORA_COLORS[0], 0))
    image.putalpha(mask)
    return image


def render_fullscreen_preview(
    width: int = 1280, height: int = 720, state: str | None = None, phase: float = 0.0
):
    """User view: desktop + low aurora bloom + top banner + cursor glow."""
    from PIL import Image, ImageDraw

    state = state if state is not None else taskbar_state()
    taskbar_h = 60
    work_h = height - taskbar_h
    monitor = (0, 0, width, height)
    work = (0, 0, width, work_h)
    rects = window_rects(work, monitor=monitor)

    image = Image.new("RGBA", (width, height), (24, 27, 33, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, work_h, width - 1, height - 1], fill=(12, 14, 18, 255))
    bloom = ambient_monitor_rgba(
        monitor, 3.0 + phase * FLOW_PERIOD_S, PREVIEW_AMBIENT_SEED
    )
    for key in ambient_keys(rects):
        image.alpha_composite(
            _ambient_layer(rects[key], bloom, monitor), (rects[key][0], rects[key][1])
        )
    # The runtime writes #E6B450 at alpha 217 straight into the DIB; preview it
    # as a real source-over composite so the 1 px line keeps that alpha.
    gold = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(gold).rectangle(
        [0, 0, width - 1, height - 1], outline=GOLD_RGBA, width=1
    )
    image.alpha_composite(gold)
    bl, bt, br, bb = rects[BANNER_KEY]
    banner = _rounded_bar(br - bl, bb - bt, False, HOTKEY_FALLBACK, True)
    image.alpha_composite(banner, (bl, bt))
    cl, ct, cr, cb = rects[CURSOR_GLOW_KEY]
    image.alpha_composite(_cursor_glow_image(), (cl, ct))

    font = _preview_font(15)
    small = _preview_font(13)
    _draw_label(
        draw, (14, 10),
        "AURORA USER VIEW · work+taskbar bloom · 4 windows",
        font, (220, 226, 235, 255),
        fallback="AURORA USER VIEW - work+taskbar bloom - 4 windows",
    )
    _draw_label(
        draw, (14, 32),
        f"taskbar_state={state} · bloom {AMBIENT_ALPHA_BASE:.2f}..{AMBIENT_ALPHA_MAX:.2f} · taskbar_lit=true",
        small, (255, 196, 120, 255),
        fallback=f"taskbar_state={state} · bloom {AMBIENT_ALPHA_BASE:.2f}..{AMBIENT_ALPHA_MAX:.2f} · taskbar_lit=true",
    )
    _draw_label(
        draw, (14, 78),
        "极光 bloom：外缘极淡、向内 60-160px 柔和渐隐；2px 暖金边框；任务栏同一场",
        small, (160, 215, 255, 255),
        fallback="aurora bloom: faint rim fading 60-160 px; 2px warm-gold edge; taskbar shares the field",
    )
    _draw_label(
        draw, (14, work_h + 12),
        "任务栏 60px（示意）—— 被同一场柔光染色，图标/时钟仍可见",
        font, (255, 156, 156, 255),
        fallback="TASKBAR (60px schematic) - tinted by the same bloom, icons stay visible",
    )
    return image


def render_ai_preview(width: int = 1280, height: int = 720):
    """The same moment as the user view, captured by the AI: zero overlay."""
    from PIL import Image, ImageDraw

    taskbar_h = 60
    work_h = height - taskbar_h
    image = Image.new("RGBA", (width, height), (24, 27, 33, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, work_h, width - 1, height - 1], fill=(12, 14, 18, 255))
    draw.line([(0, work_h), (width - 1, work_h)], fill=(90, 96, 108, 255), width=2)
    _draw_label(
        draw, (14, 14),
        "AI VIEW · 截图零蓝光（aurora bloom / banner / cursor 全部被排除）",
        _preview_font(16), (220, 226, 235, 255),
        fallback="AI VIEW - zero blue overlay in the capture",
    )
    return image


def _blue_pixel_count(image) -> int:
    count = 0
    rgba = image.convert("RGBA").tobytes()
    for i in range(0, len(rgba), 4):
        r, g, b, a = rgba[i], rgba[i + 1], rgba[i + 2], rgba[i + 3]
        if a > 40 and _is_border_blue(b, g, r):
            count += 1
    return count


def _changed_pixels(a, b) -> int:
    raw_a = a.convert("RGBA").tobytes()
    raw_b = b.convert("RGBA").tobytes()
    changed = 0
    for i in range(0, min(len(raw_a), len(raw_b)), 4):
        if raw_a[i : i + 3] != raw_b[i : i + 3]:
            changed += 1
    return changed


def _edge_metrics(image, channel: str = "A"):
    """Outer-row samples, their peak, and the value 10 px inward there.

    Evidence that the waves are edge-local and that the reach moves with the
    local brightness; a marquee would show one bright peak travelling instead.
    A composited preview keeps alpha at 255, so previews pass ``channel="B"``
    (the overlay's blue channel) to measure the painted edge instead.
    """
    plane = image.getchannel(channel)
    width, height = image.size
    if width <= 0 or height <= 0:
        return {"edge_alpha": [], "edge_peak": None, "reach_10": None}
    row = list(plane.tobytes()[:width])
    peak = max(range(width), key=row.__getitem__)
    depth = min(10, height - 1)
    return {
        "edge_alpha": [row[min(width - 1, int(f * width))] for f in (0.1, 0.35, 0.6, 0.85)],
        "edge_peak": [peak, row[peak]],
        "reach_10": plane.getpixel((peak, depth)),
    }


def export_previews(out_dir: str | None = None) -> dict:
    """Write the aurora user (two phases) and AI previews into TEMP.

    Filenames are fixed on purpose: the tester can diff them between runs.
    """
    base = os.path.abspath(out_dir or tempfile.gettempdir())
    os.makedirs(base, exist_ok=True)
    from . import dpi

    dpi.ensure_dpi_aware()
    from PIL import Image

    state = taskbar_state()
    full_size = render_fullscreen_preview(width=1920, height=1080, state=state, phase=0.0)
    full_late = render_fullscreen_preview(width=1920, height=1080, state=state, phase=0.55)
    user_path = os.path.join(base, "cu-indicator-preview-aurora-user.png")
    user_image = full_size.resize((1280, 720), Image.LANCZOS)
    user_image.save(user_path)
    user_late_path = os.path.join(base, "cu-indicator-preview-aurora-user-12.png")
    user_late_image = full_late.resize((1280, 720), Image.LANCZOS)
    user_late_image.save(user_late_path)
    ai_path = os.path.join(base, "cu-indicator-preview-aurora-ai.png")
    ai_image = render_ai_preview()
    ai_image.save(ai_path)
    full_work = (0, 0, 1920, 1020)
    full_monitor = (0, 0, 1920, 1080)
    full_rects = window_rects(full_work, monitor=full_monitor)
    bl, bt, br, bb = full_rects[BANNER_KEY]
    center_x = (bl + br) // 2
    banner_box = (center_x - 360, 0, center_x + 360, 110)
    banner_path = os.path.join(base, "cu-indicator-preview-codex-banner.png")
    full_size.crop(banner_box).save(banner_path)
    banner_font, banner_font_path, banner_font_error = _resolve_font(13)
    banner_text = "Computer Use 正在操作 · Esc 停止"
    banner_layout = banner_text_metrics(
        br - bl, bb - bt, banner_text, banner_font
    )
    cl, ct, cr, cb = full_rects[CURSOR_GLOW_KEY]
    cursor_center_x = (cl + cr) // 2
    cursor_center_y = (ct + cb) // 2
    cursor_box = (
        cursor_center_x - CURSOR_SIZE,
        cursor_center_y - CURSOR_SIZE,
        cursor_center_x + CURSOR_SIZE,
        cursor_center_y + CURSOR_SIZE,
    )
    cursor_path = os.path.join(base, "cu-indicator-preview-codex-cursor.png")
    full_size.crop(cursor_box).save(cursor_path)
    geometry = monitor_geometry_at() or {
        "monitor": (0, 0, 1920, 1080),
        "work": (0, 0, 1920, 1020),
    }
    monitor = geometry["monitor"]
    rects = window_rects(geometry["work"], monitor=monitor)
    bloom = ambient_monitor_rgba(monitor, 3.0, PREVIEW_AMBIENT_SEED)
    bloom_late = ambient_monitor_rgba(
        monitor, 3.0 + 0.55 * FLOW_PERIOD_S, PREVIEW_AMBIENT_SEED
    )
    alpha = bloom.getchannel("A")
    alpha_late = bloom_late.getchannel("A")
    centre_x = bloom.width // 2
    reach_now = [
        alpha.getpixel((centre_x, min(bloom.height - 1, distance)))
        for distance in BLOOM_REACH_SAMPLES
    ]
    reach_late = [
        alpha_late.getpixel((centre_x, min(bloom_late.height - 1, distance)))
        for distance in BLOOM_REACH_SAMPLES
    ]
    edge_now = _edge_metrics(bloom, "A")
    edge_late = _edge_metrics(bloom_late, "A")
    return {
        "user": {
            "path": user_path,
            "monitor": monitor,
            "work_area": geometry["work"],
            "frame_mode": "aurora",
            "taskbar_edge_px": TASKBAR_EDGE_PX,
            "taskbar_state": state,
            "window_count": len(rects),
            "ambient_windows": len(ambient_keys(rects)),
            "overlaps_taskbar": overlaps_taskbar(rects.values(), monitor, geometry["work"]),
            "taskbar_band_touched": taskbar_band_touched(rects, monitor, geometry["work"]),
            "taskbar_lit": bool(ambient_taskbar_keys(rects)),
            "user_view_blue_pixels": _blue_pixel_count(user_image),
            "user_late_path": user_late_path,
            "user_late_changed": _changed_pixels(user_image, user_late_image),
            "bloom_alpha": reach_now,
            "bloom_alpha_late": reach_late,
            "edge": edge_now,
            "edge_late": edge_late,
            "edge_peak_shift": (
                abs(edge_now["edge_peak"][0] - edge_late["edge_peak"][0])
                if edge_now.get("edge_peak") and edge_late.get("edge_peak")
                else None
            ),
            "ambient_boundary_delta": ambient_boundary_delta(
                monitor, geometry["work"], 3.0, PREVIEW_AMBIENT_SEED
            ),
            "gold_rgba": list(GOLD_RGBA),
        },
        "ai": {
            "path": ai_path,
            "ai_view_blue_pixels": _blue_pixel_count(ai_image),
        },
        "banner": {
            "path": banner_path,
            "box": list(banner_box),
            "size": [720, 110],
            "font": banner_font_path,
            "font_error": banner_font_error,
            "text_bbox": banner_layout["text_bbox"],
            "text_x": banner_layout["text_x"],
            "x": banner_layout["x"],
            "y": banner_layout["y"],
            "dot": banner_layout["dot"],
        },
        "cursor": {
            "path": cursor_path,
            "box": list(cursor_box),
            "size": [CURSOR_SIZE * 2, CURSOR_SIZE * 2],
        },
    }


# =========================================================================
# The indicator
# =========================================================================

class Indicator:
    """Owns the frame/status windows and the ambient slices; its own message loop.

    ``panic_state`` is a CALLABLE read on every frame (the server passes
    ``lambda: self.panic.snapshot()["state"]``) because the panic state belongs to
    ``safety.PanicHotkey`` — copying it here would be a second source of truth.
    """

    def __init__(
        self,
        *,
        panic_state=None,
        panic_armed=None,
        panic_toggle=None,
        hotkey=HOTKEY_FALLBACK,
        mode=None,
        sound=None,
        idle_s=None,
        env=None,
        filter_mode=None,
        filter_style=None,
        session_active=None,
        filter_paused=None,
        below_hwnd=None,
    ):
        source = _env(env)
        self._mode = resolve_mode(mode, source)
        self._sound_mode = resolve_sound(sound, source)
        self._idle_s = resolve_idle_s(idle_s, source)
        self._fps_target = resolve_fps(env=source)
        self._tick_ms = max(1, int(1000.0 / self._fps_target))
        # The session filter is opt-in for a bare Indicator (default off) so the
        # pulse-indicator unit surface is unchanged; the server/backend passes
        # the CU_SCREEN_FILTER-resolved value (default auto) explicitly.
        if filter_mode is None:
            self._filter_mode = resolve_filter_mode(None, source) if ENV_FILTER in source else "off"
        else:
            self._filter_mode = resolve_filter_mode(filter_mode, source)
        self._filter_style = resolve_filter_style(filter_style, source)
        self._session_active = session_active if callable(session_active) else (lambda: False)
        self._filter_paused = filter_paused if callable(filter_paused) else (lambda: False)
        # HWND the filter must stay BELOW (the pulse indicator's banner/bloom). The
        # server wires this across the two Indicator instances.
        self._below_hwnd = below_hwnd if callable(below_hwnd) else (lambda: None)
        self._panic_state = panic_state if callable(panic_state) else (lambda: "ai")
        self._panic_armed = panic_armed if callable(panic_armed) else (lambda: True)
        self._panic_toggle = panic_toggle if callable(panic_toggle) else None
        self._esc_hook = None
        self._esc_proc_cb = None
        self._esc_down = False
        self._hotkey = hotkey if callable(hotkey) else (lambda: str(hotkey or HOTKEY_FALLBACK))

        self._lock = threading.Lock()
        self._gate_lock = threading.Lock()
        # Serialises "decide + show/hide" for the session filter across the
        # window thread (200 ms tick) and caller threads (filter_hide_now).
        self._filter_op_lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._user32 = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._hide_ack = threading.Event()
        self._show_ack = threading.Event()
        self._showing_evt = threading.Event()
        self._visible_evt = threading.Event()
        self._suspended = False
        self._starting = False

        self._error: str | None = None
        self._paint_error: str | None = None
        self._sound_error: str | None = None
        self._font_path: str | None = None
        self._font_error: str | None = None
        self._stop_requested = False
        self._running = False
        self._display_state = "hidden"
        self._capture_mode = "off"
        self._capture_excluded = "unknown"
        self._affinity: int | None = None
        self._affinity_readbacks: list = []

        self._pulses = 0
        self._shows = 0
        self._hides = 0
        self._capture_suspends = 0
        self._capture_timeouts = 0
        self._last_pulse = 0.0
        self._pulse_gen = 0
        self._target: tuple[int, int] | None = None
        self._monitor_rect: tuple[int, int, int, int] | None = None
        self._work_rect: tuple[int, int, int, int] | None = None
        self._overlaps_taskbar = False
        self._taskbar_band_touched = "none"
        self._taskbar_state = "unknown"
        self._taskbar_lit = False
        self._ambient_keys: list = []
        self._ambient_seed = random.SystemRandom().randrange(1, 1 << 30)
        self._timer_period = False
        self._winmm = None
        self._ambient_generation = 0
        self._ambient_variant = "action"
        self._ambient_want_panic = False
        self._ambient_frame = None
        self._ambient_src = None
        self._last_ambient_alpha = -1
        self._last_pill_alpha = -1
        self._last_pill_variant = None
        self._frame_ms = deque(maxlen=120)
        self._blit_stamps = deque(maxlen=120)
        self._ambient_dropped = 0
        self._ambient_cond = threading.Condition()
        self._ambient_thread_lock = threading.Lock()
        self._ambient_thread: threading.Thread | None = None
        self._ambient_result = None
        self._ambient_stop = False
        self._flow_phase = 0.0

        self._enabled = False
        self._filter_enabled = False
        if not IS_WINDOWS:
            self._error = "not-windows"
        else:
            if self._mode == "off":
                self._enabled = False
            elif self._mode == "on":
                self._enabled = True
            elif self._mode == "filter-only":
                self._enabled = False
            else:
                self._enabled = interactive_desktop()
                if not self._enabled:
                    self._error = "not-interactive-desktop"
            self._filter_enabled = filter_mode_enabled(self._filter_mode)

        # --- thread-owned (never touched from another thread) --------------
        self._hwnd = None  # top window, kept for the old single-window contract
        self._windows: dict = {}
        self._gdi32 = None
        self._kernel32 = None
        self._screen_dc = None
        self._surfaces: dict = {}
        self._rects: dict = {}
        self._frames: dict = {}
        self._frame_pick: dict = {}
        self._variant = None
        self._show_since = 0.0
        self._seen_gen = 0
        self._panic_deadline: float | None = None
        self._timer_id = 0
        self._watch_timer_id = 0
        self._wavs: dict = {}
        # P3-C: temporary confirmation summary shown in the banner while waiting
        # for the human's physical approve/deny hotkey (None = default text).
        self._banner_override: str | None = None
        self._banner_dirty = False
        self._paint_failed = False
        self._resume_silent = False
        self._font = None
        self._last_panic = "ai"
        self._forced_hide_at: float | None = None
        self._hide_failures = 0

        # --- session filter layer (thread-owned windows/surfaces) ----------
        self._filter_windows: dict = {}
        self._filter_surfaces: dict = {}
        self._filter_rects: dict = {}
        self._filter_frames: dict = {}
        self._filter_visible = False
        self._filter_session_off = True
        self._filter_probe_force = False
        self._filter_painted_paused: bool | None = None
        self._filter_capture_mode = "unknown" if self._filter_enabled else "off"
        self._filter_capture_excluded = "unknown"
        self._filter_affinity = None
        self._filter_affinity_readbacks: list = []
        self._filter_timer_id = 0

        if self._enabled:
            self._capture_mode = "unknown"

    # -- public API --------------------------------------------------------
    def start(self) -> dict:
        """Start the window thread (idempotent, safe to call concurrently).

        The alive branch must NOT call ``snapshot()`` while holding ``_lock``:
        ``snapshot()`` takes the same non-reentrant lock, and a second ``start()``
        used to hang forever on that self-deadlock.
        """
        owned = False
        try:
            if not self._enabled and not self._filter_enabled:
                return self.snapshot()
            if IS_WINDOWS and not self._timer_period:
                try:
                    winmm = ctypes.WinDLL("winmm")
                    if winmm.timeBeginPeriod(1) == 0:
                        self._winmm = winmm
                        self._timer_period = True
                except Exception:
                    self._timer_period = False
            with self._lock:
                thread = self._thread
                already = bool(thread is not None and (thread.is_alive() or self._starting))
                if not already:
                    self._starting = True
                    owned = True
                    self._ready.clear()
                    self._stop_requested = False
                    self._forced_hide_at = None
                    self._last_panic = "ai"
                    thread = threading.Thread(target=self._run, name="computeruse-indicator", daemon=True)
                    self._thread = thread
                    # Start under the lock: _run's entry check takes the same lock,
                    # so a concurrent stop() cannot interleave before it reads
                    # _stop_requested (and the start can never begin after a stop
                    # that already returned).
                    thread.start()
            if already:
                return self.snapshot()
            self._ready.wait(3.0)
        except Exception as exc:
            with self._lock:
                self._error = f"{type(exc).__name__}: {exc}"
        finally:
            if owned:
                with self._lock:
                    self._starting = False
        return self.snapshot()

    def set_banner_text(self, text: str | None) -> None:
        """Temporarily override the banner text (None restores the default).

        The frame surface belongs to the indicator window thread: when that
        thread runs the re-render is posted to it (never done on the caller's
        thread); with no thread (mode off / not started) there is no surface
        to re-render and only the override is stored.
        """
        with self._lock:
            self._banner_override = (str(text) if text else None)
            self._banner_dirty = True
        if self._thread_id:
            self._post(WM_APP_PULSE)
            return
        try:
            self._render_frames()
            self._frame_pick.pop(BANNER_KEY, None)
        except Exception:
            pass

    def clear_banner_text(self) -> None:
        self.set_banner_text(None)

    def show_banner_now(self, text: str | None = None) -> None:
        """Show the banner immediately with (optional) override text.

        A confirmation wait can outlive the idle hide, so this refreshes the
        pulse clock AND posts the re-render + show to the window thread.
        """
        try:
            with self._lock:
                if text is not None:
                    self._banner_override = str(text) if text else None
                self._banner_dirty = True
                self._last_pulse = time.monotonic()
                self._pulse_gen += 1
                self._pulses += 1
            if self._thread_id:
                self._post(WM_APP_PULSE)
                return
            self._render_frames()
            self._frame_pick.pop(BANNER_KEY, None)
        except Exception as exc:
            self._set_error(exc)

    def banner_text(self) -> str | None:
        with self._lock:
            return self._banner_override

    def play_confirm_tone(self) -> bool:
        """One short confirmation prompt tone (honours CU_INDICATOR_SOUND)."""
        if self._sound_mode == "off":
            return False
        try:
            if self._thread_id:
                # WAV bookkeeping belongs to the window thread; post it there.
                self._post(WM_APP_CONFIRM_TONE)
            else:
                self._play("confirm")
            return True
        except Exception:
            return False

    def pulse(self, x=None, y=None) -> None:
        """Show/reset the indicator for an action at (x, y); omit for the primary monitor."""
        if not self._enabled:
            return
        try:
            point = None
            if x is not None and y is not None:
                point = (int(x), int(y))
            with self._lock:
                self._last_pulse = time.monotonic()
                self._pulse_gen += 1
                self._pulses += 1
                self._target = point
            self._post(WM_APP_PULSE)
        except Exception as exc:
            self._set_error(exc)

    @property
    def window_handle(self) -> int | None:
        """The top band's HWND (None before start); kept for old callers."""
        return self._hwnd

    @property
    def window_handles(self) -> list[int]:
        """Every pulse/indicator layered window (snapshot under the lock)."""
        with self._lock:
            handles = list(self._windows.values())
            return handles or ([self._hwnd] if self._hwnd else [])

    @property
    def filter_window_handles(self) -> list[int]:
        """Every HWND of the session filter layer."""
        with self._lock:
            return [int(hwnd) for hwnd in self._filter_windows.values() if hwnd]

    def filter_topology(self) -> tuple:
        """The monitor rects the filter layer was built for (probe cache key)."""
        with self._lock:
            return tuple(sorted((int(k), tuple(v)) for k, v in self._filter_rects.items()))

    def snapshot(self) -> dict:
        armed = self._armed_now()
        with self._lock:
            frame_samples = list(self._frame_ms)
            blit_stamps = list(self._blit_stamps)
            frame_average = (
                sum(frame_samples) / len(frame_samples) if frame_samples else 0.0
            )
            if frame_samples:
                ordered = sorted(frame_samples)
                frame_p95 = ordered[int(len(ordered) * 0.95) - 1]
            else:
                frame_p95 = 0.0
            fps_actual = 0.0
            if len(blit_stamps) >= 2 and blit_stamps[-1] > blit_stamps[0]:
                fps_actual = (len(blit_stamps) - 1) / (blit_stamps[-1] - blit_stamps[0])
            if self._enabled and self._capture_mode == "hide":
                effective_capture = "hide"
            elif self._filter_enabled and self._filter_capture_mode == "hide":
                effective_capture = "hide"
            elif self._enabled and self._capture_mode != "off":
                effective_capture = self._capture_mode
            elif self._filter_enabled:
                effective_capture = self._filter_capture_mode
            else:
                effective_capture = self._capture_mode
            return {
                "enabled": self._enabled,
                "mode": self._mode,
                "running": self._running,
                "visible": self._visible_evt.is_set(),
                "state": self._display_state,
                "capture_mode": effective_capture,
                "filter_enabled": self._filter_enabled,
                "filter_style": self._filter_style,
                "filter_visible": self._filter_visible,
                "filter_capture_mode": self._filter_capture_mode,
                "filter_affinity": self._filter_affinity,
                "capture_excluded": self._capture_excluded,
                "affinity": self._affinity,
                "affinity_readbacks": list(self._affinity_readbacks),
                "hotkey": self._hotkey_text(),
                "panic_armed": armed,
                "idle_s": self._idle_s,
                "sound": self._sound_mode,
                "sound_error": self._sound_error,
                "font": self._font_path,
                "font_error": self._font_error,
                "paint_error": self._paint_error,
                "pulses": self._pulses,
                "shows": self._shows,
                "hides": self._hides,
                "capture_suspends": self._capture_suspends,
                "capture_timeouts": self._capture_timeouts,
                "hide_failures": self._hide_failures,
                "target": self._target,
                "monitor": list(self._monitor_rect) if self._monitor_rect else None,
                "work_area": list(self._work_rect) if self._work_rect else None,
                "overlaps_taskbar": self._overlaps_taskbar,
                "frame_mode": FRAME_MODE,
                "taskbar_edge_px": TASKBAR_EDGE_PX,
                "taskbar_band_touched": self._taskbar_band_touched,
                "taskbar_state": self._taskbar_state,
                "flow_phase": self._flow_phase,
                "ambient_windows": len(self._ambient_keys),
                "ambient_alpha_max": AMBIENT_ALPHA_MAX,
                "ambient_fps": self._fps_target,
                "ambient_fps_target": self._fps_target,
                "ambient_fps_actual": round(fps_actual, 1),
                "frame_ms_avg": round(frame_average, 1),
                "frame_ms_p95": round(frame_p95, 1),
                "dropped_frames": int(self._ambient_dropped),
                "taskbar_lit": self._taskbar_lit,
                "window_count": len(self._windows) or (1 if self._hwnd else 0),
                "error": self._error,
            }

    def stop(self, timeout_s: float = 2.0) -> None:
        """Stop the window thread and delete the generated WAVs. Never raises.

        The thread reference is cleared only when the thread is actually gone: a
        timed-out join used to leave `_thread=None` over a live thread, and the
        next `start()` would then spawn a second window thread.
        """
        thread = None
        try:
            with self._lock:
                self._stop_requested = True
            thread = self._thread
            if thread is not None and thread.is_alive():
                if not self._thread_id:
                    # The window thread may not have published its message queue
                    # yet; a PostThreadMessage now would be silently lost.
                    self._ready.wait(0.5)
                self._post(WM_APP_STOP)
                thread.join(timeout_s)
        except Exception as exc:
            self._set_error(exc)
        finally:
            with self._lock:
                if thread is None or not thread.is_alive():
                    self._thread = None
                self._suspended = False
                self._display_state = "hidden"
                self._forced_hide_at = None
                self._last_panic = "ai"
                self._filter_visible = False
                self._filter_probe_force = False
                self._filter_session_off = True
            self._visible_evt.clear()
            self._showing_evt.clear()
            self._stop_ambient_thread()
            if self._timer_period and self._winmm is not None:
                try:
                    self._winmm.timeEndPeriod(1)
                except Exception:
                    pass
                self._timer_period = False
            self._cleanup_wavs()

    # -- capture gate (used by server._shot in "hide" mode) ----------------
    def _capture_gate_mode(self) -> str:
        """Which capture mode governs the hide gate (pulse windows OR session filter)."""
        if not self._running:
            return "off"
        if self._enabled and self._capture_mode == "hide":
            return "hide"
        if self._filter_enabled and self._filter_capture_mode == "hide":
            return "hide"
        if self._enabled:
            return self._capture_mode
        if self._filter_enabled:
            return self._filter_capture_mode
        return "off"

    def suspend_capture(self) -> bool:
        """Hide every overlay window before a screen grab. Returns True when they
        are known hidden; the wait is bounded at ``SUSPEND_WAIT_S`` so a broken
        window thread can never stall an action.

        The suspend INTENT is set under the lock before the message is posted: a
        WM_APP_PULSE already queued behind this call must not be able to ShowWindow
        while the caller is taking its frame.  When the session filter fell back to
        ``hide`` mode its windows are in the SAME suspend set.
        """
        if not self._running or self._capture_gate_mode() != "hide":
            return False
        try:
            with self._lock:
                self._suspended = True
            if (
                not self._visible_evt.is_set()
                and not self._showing_evt.is_set()
                and not self._filter_visible
            ):
                return True
            with self._gate_lock:
                self._hide_ack.clear()
                self._post(WM_APP_SUSPEND)
                hidden = self._hide_ack.wait(SUSPEND_WAIT_S)
                with self._lock:
                    self._capture_suspends += 1
                    if not hidden:
                        self._capture_timeouts += 1
                return hidden
        except Exception as exc:
            self._set_error(exc)
            return False

    def resume_capture(self) -> bool:
        """Show the windows again after a screen grab; same 50 ms ceiling."""
        if not self._running or self._capture_gate_mode() != "hide":
            return False
        try:
            with self._lock:
                self._suspended = False
            with self._gate_lock:
                self._show_ack.clear()
                self._post(WM_APP_RESUME)
                shown = self._show_ack.wait(SUSPEND_WAIT_S)
                if not shown:
                    with self._lock:
                        self._capture_timeouts += 1
                return shown
        except Exception as exc:
            self._set_error(exc)
            return False

    # -- shared helpers ----------------------------------------------------
    def _set_error(self, exc: BaseException) -> None:
        with self._lock:
            self._error = f"{type(exc).__name__}: {exc}"

    def _hotkey_text(self) -> str:
        try:
            value = self._hotkey()
            return str(value) if value else HOTKEY_FALLBACK
        except Exception:
            return HOTKEY_FALLBACK

    def _armed_now(self) -> bool:
        try:
            return bool(self._panic_armed())
        except Exception:
            return False

    def _panic_now(self) -> str:
        try:
            return "user" if self._panic_state() == "user" else "ai"
        except Exception:
            return "ai"

    def _post(self, message: int) -> None:
        thread_id = self._thread_id
        if not thread_id:
            return
        try:
            user32 = self._user32
            if user32 is None:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.PostThreadMessageW.argtypes = [
                    wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
                ]
                user32.PostThreadMessageW.restype = wintypes.BOOL
                self._user32 = user32
            user32.PostThreadMessageW(int(thread_id), int(message), 0, 0)
        except Exception:
            pass

    # -- the window thread -------------------------------------------------
    def _run(self) -> None:
        my_thread_id = None
        try:
            from . import dpi

            dpi.ensure_dpi_aware()
            with self._lock:
                if self._stop_requested:
                    return
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._user32 = user32
            self._gdi32 = gdi32
            self._kernel32 = kernel32
            _configure_user32(user32)
            _configure_gdi32(gdi32)

            msg = wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
            self._thread_id = int(kernel32.GetCurrentThreadId())
            my_thread_id = self._thread_id
            with self._lock:
                if self._stop_requested:
                    # stop() may have landed before we published _thread_id (its
                    # first PostThreadMessage was a no-op).  Re-check now that the
                    # queue exists.
                    return

            self._create_windows(user32)
            if self._enabled:
                try:
                    # The expensive half (Pillow raster + premultiply + phase frames)
                    # belongs to start() and monitor changes (windows hidden first),
                    # never to a capture in flight.
                    self._prepare_surface()
                except Exception as exc:
                    self._set_error(exc)
            if self._filter_enabled:
                try:
                    self._prepare_filter_surfaces()
                except Exception as exc:
                    self._set_error(exc)
            with self._lock:
                self._running = True
            self._ready.set()
            if self._enabled:
                self._ensure_watch_timer()
            if self._filter_enabled:
                self._ensure_filter_timer()

            while True:
                ret = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if ret == 0 or ret == -1:
                    break
                if msg.message == WM_APP_STOP:
                    break
                try:
                    if msg.hWnd:
                        user32.TranslateMessage(ctypes.byref(msg))
                        user32.DispatchMessageW(ctypes.byref(msg))
                    else:
                        self._on_message(msg.message, int(msg.wParam))
                except Exception as exc:  # one bad frame must not kill the loop
                    self._set_error(exc)
        except Exception as exc:
            self._set_error(exc)
        finally:
            try:
                self._destroy_windows()
            except Exception:
                pass
            with self._lock:
                self._running = False
                self._display_state = "hidden"
            self._visible_evt.clear()
            if self._thread_id == my_thread_id:
                self._thread_id = None
            self._ready.set()

    def _on_message(self, message: int, wparam: int) -> None:
        if message == WM_APP_PULSE:
            self._on_pulse()
        elif message == WM_APP_SUSPEND:
            with self._lock:
                self._suspended = True
            hidden = False
            try:
                hidden = self._hide_windows(play_stop=False)
                if self._filter_enabled and self._filter_windows:
                    with self._filter_op_lock:
                        hidden = self._hide_filter_windows() and hidden
                self._kill_timer()
            finally:
                # An ack means "verified hidden", not "ShowWindow was called".
                if hidden:
                    self._hide_ack.set()
        elif message == WM_APP_RESUME:
            with self._lock:
                self._suspended = False
            # A capture pause is not the end of an action: re-show without the
            # start tone, or every screenshot in hide mode would beep.
            self._resume_silent = True
            try:
                self._tick()
                if self._filter_enabled:
                    self._filter_tick()
            finally:
                self._resume_silent = False
                self._show_ack.set()
        elif message == WM_APP_FRAME:
            self._tick()
        elif message == WM_APP_CONFIRM_TONE:
            self._play("confirm")
        elif message == WM_APP_FILTER_TICK:
            self._filter_tick()
        elif message == WM_APP_FILTER_ON:
            self._ensure_filter_timer()
            self._filter_tick()
        elif message == WM_APP_FILTER_OFF:
            with self._filter_op_lock:
                self._kill_filter_timer()
                if self._filter_enabled and self._filter_windows:
                    self._hide_filter_windows()
        elif message == WM_TIMER:
            if wparam == self._timer_id:
                self._tick()
            elif wparam == self._watch_timer_id:
                self._watch()
            elif self._filter_timer_id and wparam == self._filter_timer_id:
                self._filter_tick()

    # -- window creation / destruction ------------------------------------
    def _prepare_font(self) -> None:
        font, path, error = _resolve_font(14)
        self._font = font
        with self._lock:
            self._font_path = path
            self._font_error = error

    def _prepare_surface(self, geometry: dict | None = None) -> None:
        """Resolve the font, lay the three windows out and pre-render the pill.
        Called at start() and again on a monitor change — but the caller hides
        every window BEFORE this runs, so pre-rendering can never appear in a
        capture."""
        self._prepare_font()
        geom = geometry or monitor_geometry_at() or {
            "monitor": (0, 0, 1280, 720),
            "work": (0, 0, 1280, 672),
        }
        monitor, work = geom["monitor"], geom["work"]
        rects = window_rects(work, monitor=monitor)
        # SHAppBarMessage outside the lock: a shell call must not make snapshot()/start()
        # wait behind a Win32 query (N1).
        state = taskbar_state()
        with self._lock:
            self._monitor_rect = tuple(monitor)
            self._work_rect = tuple(work)
            self._overlaps_taskbar = overlaps_taskbar(rects.values(), monitor, work)
            self._taskbar_band_touched = taskbar_band_touched(rects, monitor, work)
            self._taskbar_state = state
            self._taskbar_lit = bool(ambient_taskbar_keys(rects))
            self._ambient_keys = ambient_keys(rects)
        self._reset_ambient()
        self._rects = rects
        stale = [key for key in self._windows if key not in rects]
        for key in stale:
            hwnd = self._windows.pop(key, None)
            if hwnd and self._user32 is not None:
                try:
                    self._user32.DestroyWindow(int(hwnd))
                except Exception:
                    pass
            self._destroy_surface(key)
        for key, rect in rects.items():
            self._ensure_window(key, rect)
            self._ensure_surface(key, rect)
        self._render_frames()
        # The first bloom frame is rendered HERE, while every window is still
        # hidden, so it costs a start-up millisecond instead of blocking the
        # message loop later; every following frame comes from the render thread.
        self._render_ambient_now()
        self._start_ambient_thread()
        self._hwnd = next(iter(self._windows.values()), None)
        self._apply_display_affinity()

    def _ensure_window(self, key: str, rect) -> None:
        user32 = self._user32
        if not user32:
            return
        if key not in self._windows:
            hwnd = user32.CreateWindowExW(
                self._ex_style,
                _WINDOW_CLASS,
                f"computeruse-indicator-{key}",
                WS_POPUP,
                int(rect[0]),
                int(rect[1]),
                max(1, int(rect[2]) - int(rect[0])),
                max(1, int(rect[3]) - int(rect[1])),
                None,
                None,
                self._hinst,
                None,
            )
            if not hwnd:
                raise OSError(f"CreateWindowExW({key}) failed err={ctypes.get_last_error()}")
            self._windows[key] = int(hwnd)
        self._move_window(key, rect)

    def _create_windows(self, user32) -> None:
        global _class_registered
        kernel32 = self._kernel32
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HANDLE
        hinst = kernel32.GetModuleHandleW(None)
        with _class_lock:
            if not _class_registered:
                wc = _WNDCLASSW()
                wc.style = 0
                wc.lpfnWndProc = ctypes.cast(user32.DefWindowProcW, ctypes.c_void_p)
                wc.hInstance = hinst
                wc.lpszClassName = _WINDOW_CLASS
                user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
                user32.RegisterClassW.restype = ctypes.c_ushort
                if not user32.RegisterClassW(ctypes.byref(wc)):
                    if ctypes.get_last_error() != ERROR_CLASS_ALREADY_EXISTS:
                        raise OSError(f"RegisterClassW failed err={ctypes.get_last_error()}")
                _class_registered = True
        self._hinst = hinst
        self._ex_style = (
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        )
        self._screen_dc = int(user32.GetDC(None) or 0) or None

    def _apply_display_affinity(self) -> None:
        user32 = self._user32
        hwnds = dict(self._windows)
        if not hwnds and self._hwnd:
            hwnds = {"top": self._hwnd}
        if not user32 or not hwnds:
            return
        try:
            user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
            user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user32.GetWindowDisplayAffinity.restype = wintypes.BOOL
        except Exception:
            pass
        readbacks: list = []
        for hwnd in hwnds.values():
            try:
                user32.SetWindowDisplayAffinity(int(hwnd), WDA_EXCLUDEFROMCAPTURE)
                value = wintypes.DWORD(0)
                got = bool(user32.GetWindowDisplayAffinity(int(hwnd), ctypes.byref(value)))
                readbacks.append(int(value.value) if got else None)
            except Exception:
                readbacks.append(None)
        known = [v for v in readbacks if v is not None]
        if any(v != WDA_EXCLUDEFROMCAPTURE for v in known):
            excluded: bool | str = False
        elif readbacks and len(known) == len(readbacks) and all(v == WDA_EXCLUDEFROMCAPTURE for v in known):
            excluded = True
        else:
            excluded = "unknown"
        common = known[0] if known and all(v == known[0] for v in known) else None
        with self._lock:
            self._affinity_readbacks = list(readbacks)
            self._affinity = common
            self._capture_excluded = excluded
            # A readback that is not True cannot be trusted to keep the bands out
            # of a capture, so the hide path takes over (unknown included — safer).
            self._capture_mode = "affinity" if excluded is True else "hide"

    # -- session filter layer (mode="filter-only" or alongside the pulse) ---
    def _prepare_filter_surfaces(self) -> None:
        rects = filter_monitor_rects()
        old = set(self._filter_rects)
        self._filter_rects = {index: tuple(int(v) for v in rect) for index, rect in enumerate(rects)}
        for index in old - set(self._filter_rects):
            hwnd = self._filter_windows.pop(index, None)
            if hwnd and self._user32 is not None:
                try:
                    self._user32.DestroyWindow(int(hwnd))
                except Exception:
                    pass
            self._destroy_filter_surface(index)
        for index, rect in self._filter_rects.items():
            self._ensure_filter_window(index, rect)
            self._ensure_filter_surface(index, rect)
        self._apply_filter_affinity()
        self._filter_visible = False
        self._filter_painted_paused = None

    def _ensure_filter_window(self, index: int, rect) -> None:
        user32 = self._user32
        if not user32:
            return
        key = f"{FILTER_KEY_PREFIX}{index}"
        hwnd = self._filter_windows.get(index)
        width = max(1, int(rect[2]) - int(rect[0]))
        height = max(1, int(rect[3]) - int(rect[1]))
        if hwnd is None:
            hwnd = user32.CreateWindowExW(
                self._ex_style, _WINDOW_CLASS, key, WS_POPUP,
                int(rect[0]), int(rect[1]), width, height,
                None, None, self._hinst, None,
            )
            if not hwnd:
                raise OSError(f"CreateWindowExW({key}) failed err={ctypes.get_last_error()}")
            self._filter_windows[index] = int(hwnd)
        else:
            user32.SetWindowPos(
                int(hwnd), ctypes.c_void_p(HWND_TOPMOST),
                int(rect[0]), int(rect[1]), width, height, SWP_NOACTIVATE,
            )

    def _ensure_filter_surface(self, index: int, rect) -> None:
        surface = self._filter_surfaces.get(index)
        width = max(1, int(rect[2]) - int(rect[0]))
        height = max(1, int(rect[3]) - int(rect[1]))
        if surface and surface["width"] == width and surface["height"] == height:
            surface["rect"] = tuple(int(v) for v in rect)
            return
        self._destroy_filter_surface(index)
        gdi32 = self._gdi32
        if not gdi32 or not self._screen_dc:
            raise OSError("no screen DC for the session filter windows")
        info = _BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        info.bmiHeader.biWidth = width
        info.bmiHeader.biHeight = -height
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        dib = gdi32.CreateDIBSection(int(self._screen_dc), ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not dib or not bits.value:
            raise OSError("CreateDIBSection failed")
        mem_dc = gdi32.CreateCompatibleDC(int(self._screen_dc))
        if not mem_dc:
            gdi32.DeleteObject(int(dib))
            raise OSError("CreateCompatibleDC failed")
        if not gdi32.SelectObject(int(mem_dc), int(dib)):
            gdi32.DeleteDC(int(mem_dc))
            gdi32.DeleteObject(int(dib))
            raise OSError("SelectObject(DIB) failed")
        self._filter_surfaces[index] = {
            "rect": tuple(int(v) for v in rect),
            "width": width,
            "height": height,
            "dib": int(dib),
            "mem_dc": int(mem_dc),
            "bits": bits,
        }

    def _destroy_filter_surface(self, index: int) -> None:
        surface = self._filter_surfaces.pop(index, None)
        gdi32 = self._gdi32
        if not surface or gdi32 is None:
            return
        try:
            gdi32.DeleteDC(int(surface["mem_dc"]))
        except Exception:
            pass
        try:
            gdi32.DeleteObject(int(surface["dib"]))
        except Exception:
            pass

    def _apply_filter_affinity(self) -> None:
        user32 = self._user32
        hwnds = list(self._filter_windows.values())
        if not user32 or not hwnds:
            return
        try:
            user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
            user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user32.GetWindowDisplayAffinity.restype = wintypes.BOOL
        except Exception:
            pass
        readbacks: list = []
        for hwnd in hwnds:
            try:
                user32.SetWindowDisplayAffinity(int(hwnd), WDA_EXCLUDEFROMCAPTURE)
                value = wintypes.DWORD(0)
                got = bool(user32.GetWindowDisplayAffinity(int(hwnd), ctypes.byref(value)))
                readbacks.append(int(value.value) if got else None)
            except Exception:
                readbacks.append(None)
        known = [v for v in readbacks if v is not None]
        if any(v != WDA_EXCLUDEFROMCAPTURE for v in known):
            excluded: bool | str = False
        elif readbacks and len(known) == len(readbacks) and all(v == WDA_EXCLUDEFROMCAPTURE for v in known):
            excluded = True
        else:
            excluded = "unknown"
        common = known[0] if known and all(v == known[0] for v in known) else None
        with self._lock:
            self._filter_affinity_readbacks = list(readbacks)
            self._filter_affinity = common
            self._filter_capture_excluded = excluded
            self._filter_capture_mode = "affinity" if excluded is True else "hide"

    def filter_set_affinity_enabled(self, enabled: bool) -> list:
        """Probe helper: turn WDA off (positive control) or back on."""
        user32 = self._user32
        if user32 is None:
            return []
        target = WDA_EXCLUDEFROMCAPTURE if enabled else 0
        readbacks: list = []
        for hwnd in list(self._filter_windows.values()):
            try:
                user32.SetWindowDisplayAffinity(int(hwnd), target)
                value = wintypes.DWORD(0)
                got = bool(user32.GetWindowDisplayAffinity(int(hwnd), ctypes.byref(value)))
                readbacks.append(int(value.value) if got else None)
            except Exception:
                readbacks.append(None)
        if enabled:
            self._apply_filter_affinity()
        return readbacks

    def _filter_frame_for(self, index: int, paused: bool) -> bytes | None:
        surface = self._filter_surfaces.get(index)
        if not surface:
            return None
        key = (surface["width"], surface["height"], self._filter_style, bool(paused))
        data = self._filter_frames.get(key)
        if data is None:
            data = filter_frame_bytes(surface["width"], surface["height"], self._filter_style, bool(paused))
            self._filter_frames[key] = data
        return data

    def _paint_filter(self, paused: bool) -> None:
        user32 = self._user32
        if not user32 or not self._filter_visible:
            return
        if self._filter_painted_paused == paused:
            return
        for index in list(self._filter_windows):
            hwnd = self._filter_windows.get(index)
            surface = self._filter_surfaces.get(index)
            if not hwnd or not surface:
                continue
            data = self._filter_frame_for(index, paused)
            if not data:
                continue
            ctypes.memmove(surface["bits"].value, data, len(data))
            rect = surface["rect"]
            blend = _BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            pt_dst = _POINT(int(rect[0]), int(rect[1]))
            size = _SIZE(surface["width"], surface["height"])
            pt_src = _POINT(0, 0)
            ok = user32.UpdateLayeredWindow(
                int(hwnd), int(self._screen_dc),
                ctypes.byref(pt_dst), ctypes.byref(size),
                int(surface["mem_dc"]), ctypes.byref(pt_src), 0,
                ctypes.byref(blend), ULW_ALPHA,
            )
            if not ok and not self._paint_failed:
                self._paint_failed = True
                self._paint_error = f"UpdateLayeredWindow(filter{index}) failed err={ctypes.get_last_error()}"
                self._set_error(OSError(self._paint_error))
        self._filter_painted_paused = paused

    def _show_filter_windows(self) -> bool:
        user32 = self._user32
        if not user32 or not self._filter_windows:
            return False
        for hwnd in list(self._filter_windows.values()):
            try:
                user32.ShowWindow(int(hwnd), SW_SHOWNOACTIVATE)
                user32.SetWindowPos(
                    int(hwnd), ctypes.c_void_p(HWND_TOPMOST), 0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                )
            except Exception as exc:
                self._set_error(exc)
        # The tint sits BELOW the indicator banner/bloom so banner text stays crisp.
        # The banner may belong to ANOTHER Indicator instance (the server runs a
        # pulse indicator + this filter-only pump), hence the `_below_hwnd` hook.
        below = 0
        try:
            below = int(self._below_hwnd() or 0)
        except Exception:
            below = 0
        if not below:
            below = int(self._windows.get(BANNER_KEY) or 0)
        if below:
            for hwnd in list(self._filter_windows.values()):
                try:
                    user32.SetWindowPos(
                        int(hwnd), ctypes.c_void_p(int(below)), 0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                    )
                except Exception:
                    pass
        verified = True
        for hwnd in list(self._filter_windows.values()):
            try:
                if not user32.IsWindowVisible(int(hwnd)):
                    verified = False
            except Exception:
                verified = False
        if verified:
            self._filter_visible = True
        return verified

    def _hide_filter_windows(self) -> bool:
        user32 = self._user32
        hwnds = list(self._filter_windows.values())
        if not user32 or not hwnds:
            self._filter_visible = False
            return True
        verified = True
        for hwnd in hwnds:
            try:
                user32.ShowWindow(int(hwnd), SW_HIDE)
            except Exception:
                verified = False
        for hwnd in hwnds:
            try:
                if user32.IsWindowVisible(int(hwnd)):
                    verified = False
            except Exception:
                verified = False
        if verified:
            self._filter_visible = False
        return verified

    def _session_filter_active_now(self) -> bool:
        try:
            return bool(self._session_active())
        except Exception:
            return False

    def _filter_paused_now(self) -> bool:
        try:
            return bool(self._filter_paused()) or self._panic_now() == "user"
        except Exception:
            return self._panic_now() == "user"

    def _filter_tick(self) -> None:
        """200 ms visibility loop: the filter shows only while the session is ACTIVE.

        The decide + show/hide step runs under `_filter_op_lock` so a concurrent
        filter_hide_now() cannot be undone by a tick that read the old flags.
        """
        if not self._filter_enabled or not self._filter_windows or not self._user32:
            return
        with self._filter_op_lock:
            with self._lock:
                suspended = self._suspended
                session_off = self._filter_session_off
                probe = self._filter_probe_force
            want = probe or ((not session_off) and (not suspended) and self._session_filter_active_now())
            if want:
                if not self._filter_visible:
                    self._show_filter_windows()
                paused = False if probe else self._filter_paused_now()
                self._paint_filter(paused)
            else:
                if self._filter_visible:
                    self._hide_filter_windows()

    def overlay_banner_hwnd(self) -> int:
        """The pulse banner window's HWND (0 before start); used for filter Z-order."""
        try:
            return int(self._windows.get(BANNER_KEY) or 0)
        except Exception:
            return 0

    def _ensure_filter_timer(self) -> None:
        user32 = self._user32
        if user32 is None or self._filter_timer_id:
            return
        try:
            user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, wintypes.LPVOID]
            user32.SetTimer.restype = ctypes.c_size_t
            self._filter_timer_id = int(user32.SetTimer(None, 0, FILTER_WATCH_MS, None))
            if not self._filter_timer_id:
                self._set_error(OSError("SetTimer(filter) failed"))
        except Exception as exc:
            self._set_error(exc)

    def _kill_filter_timer(self) -> None:
        user32 = self._user32
        if user32 is not None and self._filter_timer_id:
            try:
                user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
                user32.KillTimer.restype = wintypes.BOOL
                user32.KillTimer(None, int(self._filter_timer_id))
            except Exception:
                pass
        self._filter_timer_id = 0

    # public filter controls (called from the server/backend thread) --------
    def filter_session_on(self) -> None:
        with self._lock:
            self._filter_session_off = False
        # The window thread re-arms the 200 ms timer it killed on hide, then ticks.
        self._post(WM_APP_FILTER_ON)

    def filter_hide_now(self) -> bool:
        """Hide the filter windows immediately from ANY caller thread."""
        with self._filter_op_lock:
            with self._lock:
                self._filter_session_off = True
                self._filter_probe_force = False
            if self._user32 is None:
                self._filter_visible = False
                ok = True
            else:
                ok = self._hide_filter_windows()
            self._kill_filter_timer()
        self._post(WM_APP_FILTER_OFF)
        return ok

    def filter_probe_begin(self) -> None:
        with self._lock:
            self._filter_probe_force = True
        self._post(WM_APP_FILTER_TICK)

    def filter_probe_end(self) -> None:
        with self._lock:
            self._filter_probe_force = False
        self._post(WM_APP_FILTER_TICK)

    def filter_set_capture_mode(self, mode: str) -> None:
        with self._lock:
            self._filter_capture_mode = mode if mode in ("affinity", "hide", "off") else "off"

    def _destroy_windows(self) -> None:
        user32 = self._user32
        self._uninstall_esc_hook()
        self._stop_ambient_thread()
        self._destroy_ambient_source()
        self._kill_timer()
        self._kill_watch_timer()
        self._kill_filter_timer()
        for key in list(self._windows):
            self._destroy_surface(key)
        for index in list(self._filter_surfaces):
            self._destroy_filter_surface(index)
        if user32 is not None:
            for hwnd in list(self._windows.values()) + list(self._filter_windows.values()):
                try:
                    user32.DestroyWindow(int(hwnd))
                except Exception:
                    pass
            try:
                if self._screen_dc:
                    user32.ReleaseDC(None, int(self._screen_dc))
            except Exception:
                pass
        self._windows = {}
        self._filter_windows = {}
        self._hwnd = None
        self._screen_dc = None
        self._filter_visible = False

    # -- surfaces ----------------------------------------------------------
    def _move_window(self, key: str, rect) -> None:
        user32 = self._user32
        hwnd = self._windows.get(key)
        if not user32 or not hwnd:
            return
        user32.SetWindowPos(
            int(hwnd),
            ctypes.c_void_p(HWND_TOPMOST),
            int(rect[0]),
            int(rect[1]),
            max(1, int(rect[2]) - int(rect[0])),
            max(1, int(rect[3]) - int(rect[1])),
            SWP_NOACTIVATE,
        )
        surface = self._surfaces.get(key)
        if surface is not None:
            surface["rect"] = tuple(int(v) for v in rect)

    def _ensure_surface(self, key: str, rect) -> None:
        surface = self._surfaces.get(key)
        width = max(1, int(rect[2]) - int(rect[0]))
        height = max(1, int(rect[3]) - int(rect[1]))
        if surface and surface["width"] == width and surface["height"] == height:
            surface["rect"] = tuple(rect)
            return
        self._destroy_surface(key)
        gdi32 = self._gdi32
        if not gdi32 or not self._screen_dc:
            raise OSError("no screen DC for the layered windows")
        info = _BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        info.bmiHeader.biWidth = width
        info.bmiHeader.biHeight = -height  # top-down, so the byte order matches PIL
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = 0  # BI_RGB
        bits = ctypes.c_void_p()
        dib = gdi32.CreateDIBSection(int(self._screen_dc), ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not dib or not bits.value:
            raise OSError("CreateDIBSection failed")
        mem_dc = gdi32.CreateCompatibleDC(int(self._screen_dc))
        if not mem_dc:
            gdi32.DeleteObject(int(dib))
            raise OSError("CreateCompatibleDC failed")
        if not gdi32.SelectObject(int(mem_dc), int(dib)):
            gdi32.DeleteDC(int(mem_dc))
            gdi32.DeleteObject(int(dib))
            raise OSError("SelectObject(DIB) failed")
        self._surfaces[key] = {
            "rect": tuple(rect),
            "width": width,
            "height": height,
            "dib": int(dib),
            "mem_dc": int(mem_dc),
            "bits": bits,
        }
        self._frame_pick.pop(key, None)

    def _destroy_surface(self, key: str) -> None:
        surface = self._surfaces.pop(key, None)
        self._frames.pop(key, None)
        self._frame_pick.pop(key, None)
        gdi32 = self._gdi32
        if not surface or gdi32 is None:
            return
        try:
            gdi32.DeleteDC(int(surface["mem_dc"]))
        except Exception:
            pass
        try:
            gdi32.DeleteObject(int(surface["dib"]))
        except Exception:
            pass

    # -- ambient renderer: off the window thread ---------------------------
    def _start_ambient_thread(self) -> None:
        with self._ambient_thread_lock:
            if self._ambient_thread is not None and self._ambient_thread.is_alive():
                return
            self._ambient_stop = False
            with self._ambient_cond:
                self._ambient_result = None
            thread = threading.Thread(
                target=self._ambient_loop, name="computeruse-ambient", daemon=True
            )
            self._ambient_thread = thread
            thread.start()

    def _stop_ambient_thread(self) -> None:
        with self._ambient_thread_lock:
            thread = self._ambient_thread
            self._ambient_thread = None
            self._ambient_stop = True
        if thread is None:
            return
        with self._ambient_cond:
            self._ambient_cond.notify_all()
        if thread is not threading.current_thread():
            thread.join(2.0)

    def _reset_ambient(self) -> None:
        with self._ambient_cond:
            self._ambient_generation += 1
            self._ambient_result = None

    def _take_ambient_frame(self):
        with self._ambient_cond:
            result = self._ambient_result
            self._ambient_result = None
        if result is None:
            return None
        generation, variant, stamp, data, size, render_ms = result
        if generation != self._ambient_generation:
            return None
        self._ambient_variant = variant
        return stamp, data, size, render_ms

    def _render_ambient_now(self, panic: bool = False) -> None:
        """Render the first low-res bloom synchronously (windows are hidden)."""
        monitor = self._monitor_rect
        if not monitor or not self._ambient_keys:
            return
        try:
            stamp = time.monotonic()
            data, size = ambient_monitor_low(monitor, stamp, self._ambient_seed, panic=panic)
            self._ambient_frame = (stamp, data, size, 0.0)
            self._ambient_variant = "panic" if panic else "action"
            self._last_ambient_alpha = -1
        except Exception as exc:
            self._set_error(exc)

    def _ambient_loop(self) -> None:
        target = 1.0 / max(1, self._fps_target)
        while True:
            with self._ambient_cond:
                if self._ambient_stop:
                    return
            if not self._visible_evt.is_set() or self._suspended:
                time.sleep(0.02)
                continue
            monitor = self._monitor_rect
            if not monitor:
                time.sleep(0.02)
                continue
            started = time.perf_counter()
            stamp = time.monotonic()
            panic = bool(self._ambient_want_panic)
            try:
                data, size = ambient_monitor_low(
                    monitor, stamp, self._ambient_seed, panic=panic
                )
            except Exception as exc:
                self._set_error(exc)
                time.sleep(0.05)
                continue
            render_ms = (time.perf_counter() - started) * 1000.0
            with self._ambient_cond:
                if self._ambient_stop:
                    return
                if self._ambient_result is not None:
                    self._ambient_dropped += 1
                self._ambient_result = (
                    self._ambient_generation,
                    "panic" if panic else "action",
                    stamp,
                    data,
                    size,
                    render_ms,
                )
            self._post(WM_APP_FRAME)
            remaining = target - (time.perf_counter() - started)
            if remaining > 0:
                time.sleep(remaining)

    def _ensure_ambient_source(self, size):
        """One low-res DIB shared by every bloom window (the StretchBlt source)."""
        gdi32 = self._gdi32
        screen_dc = self._screen_dc
        width = max(1, int(size[0]))
        height = max(1, int(size[1]))
        source = self._ambient_src
        if (
            source
            and source["width"] == width
            and source["height"] == height
        ):
            return source
        self._destroy_ambient_source()
        if not gdi32 or not screen_dc:
            return None
        info = _BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        info.bmiHeader.biWidth = width
        info.bmiHeader.biHeight = -height
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        dib = gdi32.CreateDIBSection(
            int(screen_dc), ctypes.byref(info), 0, ctypes.byref(bits), None, 0
        )
        if not dib or not bits.value:
            raise OSError("CreateDIBSection(ambient source) failed")
        mem_dc = gdi32.CreateCompatibleDC(int(screen_dc))
        if not mem_dc:
            gdi32.DeleteObject(int(dib))
            raise OSError("CreateCompatibleDC(ambient source) failed")
        if not gdi32.SelectObject(int(mem_dc), int(dib)):
            gdi32.DeleteDC(int(mem_dc))
            gdi32.DeleteObject(int(dib))
            raise OSError("SelectObject(ambient source) failed")
        gdi32.StretchBlt.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.DWORD,
        ]
        gdi32.StretchBlt.restype = wintypes.BOOL
        gdi32.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdi32.SetStretchBltMode.restype = ctypes.c_int
        gdi32.SetBrushOrgEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        gdi32.SetBrushOrgEx.restype = wintypes.BOOL
        self._ambient_src = {
            "width": width,
            "height": height,
            "dib": int(dib),
            "mem_dc": int(mem_dc),
            "bits": bits,
        }
        return self._ambient_src

    def _destroy_ambient_source(self) -> None:
        source = self._ambient_src
        self._ambient_src = None
        gdi32 = self._gdi32
        if not source or gdi32 is None:
            return
        try:
            gdi32.DeleteDC(int(source["mem_dc"]))
        except Exception:
            pass
        try:
            gdi32.DeleteObject(int(source["dib"]))
        except Exception:
            pass

    def _blit_ambient(self, stamp: float, data: bytes, size, alpha: int, measure: bool = True) -> None:
        """Window thread: memmove the low-res frame, GDI-stretch, UpdateLayeredWindow."""
        user32 = self._user32
        gdi32 = self._gdi32
        monitor = self._monitor_rect
        if not user32 or not gdi32 or not monitor or not data:
            return
        source = self._ensure_ambient_source(size)
        if source is None:
            return
        ctypes.memmove(source["bits"].value, data, len(data))
        low_w = source["width"]
        low_h = source["height"]
        mon_w = max(1, int(monitor[2]) - int(monitor[0]))
        mon_h = max(1, int(monitor[3]) - int(monitor[1]))
        started = time.perf_counter()
        alpha = max(0, min(255, int(alpha)))
        for key in list(self._ambient_keys):
            rect = self._rects.get(key)
            surface = self._surfaces.get(key)
            hwnd = self._windows.get(key)
            if not rect or not surface or not hwnd:
                continue
            left = int(rect[0]) - int(monitor[0])
            top = int(rect[1]) - int(monitor[1])
            right = int(rect[2]) - int(monitor[0])
            bottom = int(rect[3]) - int(monitor[1])
            sx = max(0, min(low_w - 1, int(round(left * low_w / float(mon_w)))))
            sy = max(0, min(low_h - 1, int(round(top * low_h / float(mon_h)))))
            sw = max(1, int(round((right - left) * low_w / float(mon_w))))
            sh = max(1, int(round((bottom - top) * low_h / float(mon_h))))
            sw = min(sw, low_w - sx)
            sh = min(sh, low_h - sy)
            mem_dc = ctypes.c_void_p(int(surface["mem_dc"]))
            gdi32.SetStretchBltMode(mem_dc, COLORONCOLOR)
            gdi32.SetBrushOrgEx(mem_dc, 0, 0, None)
            gdi32.StretchBlt(
                mem_dc,
                0,
                0,
                surface["width"],
                surface["height"],
                ctypes.c_void_p(int(source["mem_dc"])),
                sx,
                sy,
                sw,
                sh,
                SRCCOPY,
            )
            self._paint_gold_edge(surface, rect, monitor)
            blend = _BLENDFUNCTION(AC_SRC_OVER, 0, alpha, AC_SRC_ALPHA)
            pt_dst = _POINT(int(rect[0]), int(rect[1]))
            size_dst = _SIZE(surface["width"], surface["height"])
            pt_src = _POINT(0, 0)
            ok = user32.UpdateLayeredWindow(
                int(hwnd),
                int(self._screen_dc),
                ctypes.byref(pt_dst),
                ctypes.byref(size_dst),
                mem_dc,
                ctypes.byref(pt_src),
                0,
                ctypes.byref(blend),
                ULW_ALPHA,
            )
            if not ok and not self._paint_failed:
                self._paint_failed = True
                self._paint_error = f"UpdateLayeredWindow({key}) failed err={ctypes.get_last_error()}"
                self._set_error(OSError(self._paint_error))
        total_ms = (time.monotonic() - stamp) * 1000.0
        with self._lock:
            if measure:
                self._frame_ms.append(max(0.0, total_ms))
                self._blit_stamps.append(time.monotonic())
        self._last_ambient_alpha = alpha

    def _paint_gold_edge(self, surface, rect, monitor) -> None:
        """2 px warm-gold line on the physical monitor edges, inside the DIB."""
        bits = surface["bits"].value
        width = surface["width"]
        height = surface["height"]
        stride = width * 4
        ml, mt, mr, mb = (int(v) for v in monitor)
        left, top, right, bottom = (int(v) for v in rect)
        # BGRA, premultiplied: #E6B450 at alpha 217/255 (~0.85).
        pixel = bytes((68, 153, 196, 217))
        if top <= mt + 1:
            ctypes.memmove(bits, pixel * (width * 2), stride * 2)
        if bottom >= mb - 1:
            ctypes.memmove(bits + (height - 2) * stride, pixel * (width * 2), stride * 2)
        if left <= ml + 1:
            for y in range(height):
                ctypes.memmove(bits + y * stride, pixel * 2, 8)
        if right >= mr - 1:
            offset = (width - 2) * 4
            for y in range(height):
                ctypes.memmove(bits + y * stride + offset, pixel * 2, 8)

    def _place_cursor_glow(self) -> None:
        """Follow GetCursorPos every frame; never touches the real cursor."""
        user32 = self._user32
        if not user32:
            return
        try:
            point = _POINT()
            if not user32.GetCursorPos(ctypes.byref(point)):
                return
            x, y = int(point.x), int(point.y)
        except Exception:
            return
        half = CURSOR_SIZE // 2
        rect = (x - half, y - half, x - half + CURSOR_SIZE, y - half + CURSOR_SIZE)
        if self._rects.get(CURSOR_GLOW_KEY) == rect:
            return
        self._rects[CURSOR_GLOW_KEY] = rect
        self._move_window(CURSOR_GLOW_KEY, rect)

    def _render_frames(self) -> None:
        if not self._rects or BANNER_KEY not in self._rects:
            return
        bl, bt, br, bb = self._rects[BANNER_KEY]
        banner_w = max(1, br - bl)
        banner_h = max(1, bb - bt)
        with self._lock:
            override = self._banner_override
        self._frames[BANNER_KEY] = {
            "action": [_pill_bytes(banner_w, banner_h, False, self._hotkey_text(), self._armed_now(), self._font,
                                   text_override=override)],
            "panic": [_pill_bytes(banner_w, banner_h, True, self._hotkey_text(), True, self._font,
                                  text_override=override)],
        }
        glow = _premultiplied_bgra(_cursor_glow_image())
        self._frames[CURSOR_GLOW_KEY] = {"action": [glow], "panic": [glow]}

    def _update_window(self, key: str, alpha: int, variant: str, phase_index: int) -> None:
        user32 = self._user32
        surface = self._surfaces.get(key)
        hwnd = self._windows.get(key)
        frames = self._frames.get(key)
        if not user32 or not hwnd or not surface or not frames:
            return
        frames_for_variant = frames.get(variant) or frames.get("action")
        if not frames_for_variant:
            return
        index = phase_index % len(frames_for_variant)
        pick = (variant, index)
        if self._frame_pick.get(key) != pick:
            data = frames_for_variant[index]
            ctypes.memmove(surface["bits"].value, data, len(data))
            self._frame_pick[key] = pick
        rect = surface["rect"]
        blend = _BLENDFUNCTION(AC_SRC_OVER, 0, max(0, min(255, int(alpha))), AC_SRC_ALPHA)
        pt_dst = _POINT(int(rect[0]), int(rect[1]))
        size = _SIZE(surface["width"], surface["height"])
        pt_src = _POINT(0, 0)
        ok = user32.UpdateLayeredWindow(
            int(hwnd),
            int(self._screen_dc),
            ctypes.byref(pt_dst),
            ctypes.byref(size),
            int(surface["mem_dc"]),
            ctypes.byref(pt_src),
            0,
            ctypes.byref(blend),
            ULW_ALPHA,
        )
        if not ok and not self._paint_failed:
            self._paint_failed = True
            self._paint_error = f"UpdateLayeredWindow({key}) failed err={ctypes.get_last_error()}"
            self._set_error(OSError(self._paint_error))

    # -- showing / hiding --------------------------------------------------
    def _install_esc_hook(self) -> None:
        """WH_KEYBOARD_LL on the window thread while visible; Esc never swallowed."""
        user32 = self._user32
        if not user32 or self._esc_hook is not None:
            return
        try:
            if self._esc_proc_cb is None:
                self._esc_proc_cb = HOOKPROC(self._esc_callback)
            user32.SetWindowsHookExW.argtypes = [
                ctypes.c_int,
                HOOKPROC,
                wintypes.HINSTANCE,
                wintypes.DWORD,
            ]
            user32.SetWindowsHookExW.restype = ctypes.c_void_p
            user32.CallNextHookEx.argtypes = [
                ctypes.c_void_p,
                ctypes.c_int,
                wintypes.WPARAM,
                wintypes.LPARAM,
            ]
            user32.CallNextHookEx.restype = ctypes.c_ssize_t
            hook = user32.SetWindowsHookExW(
                WH_KEYBOARD_LL, self._esc_proc_cb, self._hinst, 0
            )
            if hook:
                self._esc_hook = hook
            else:
                self._set_error(OSError(f"SetWindowsHookExW failed err={ctypes.get_last_error()}"))
        except Exception as exc:
            self._set_error(exc)

    def _uninstall_esc_hook(self) -> None:
        hook = self._esc_hook
        self._esc_hook = None
        self._esc_down = False
        user32 = self._user32
        if hook and user32:
            try:
                user32.UnhookWindowsHookEx(hook)
            except Exception:
                pass

    def _esc_callback(self, nCode, wParam, lParam):
        """Esc -> panic.toggle() while visible; EVERY key is passed through."""
        try:
            if nCode == 0:
                keyboard = ctypes.cast(
                    ctypes.c_void_p(lParam), ctypes.POINTER(KBDLLHOOKSTRUCT)
                ).contents
                vk = int(keyboard.vkCode)
                flags = int(keyboard.flags)
                injected = bool(flags & (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED))
                if vk == VK_ESCAPE and not injected and (
                    flags & LLKHF_UP or int(wParam) == 0x0101
                ):
                    self._esc_down = False
                elif esc_toggle_requested(
                    int(nCode),
                    int(wParam),
                    vk,
                    self._visible_evt.is_set(),
                    self._esc_down,
                    injected,
                ):
                    # One physical (non-injected) press = one toggle; keydown
                    # repeats keep the flag set so holding Esc cannot flip
                    # control back and forth, and an injected Esc does nothing.
                    self._esc_down = True
                    if self._panic_toggle is not None:
                        self._panic_toggle()
        except Exception:
            pass
        try:
            return self._user32.CallNextHookEx(None, nCode, wParam, lParam)
        except Exception:
            return 0

    def _show_windows(self) -> None:
        user32 = self._user32
        if not user32 or not self._windows or self._visible_evt.is_set():
            return
        with self._lock:
            if self._suspended:
                return  # a grab is in flight: the suspend intent wins over a pulse
            # Mark "show in progress" BEFORE the loop so a concurrent
            # suspend_capture() cannot read visible=false mid-loop and return
            # while the windows are actually appearing.
            self._showing_evt.set()
        try:
            for hwnd in list(self._windows.values()):
                try:
                    user32.ShowWindow(int(hwnd), SW_SHOWNOACTIVATE)
                    user32.SetWindowPos(
                        int(hwnd), ctypes.c_void_p(HWND_TOPMOST), 0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                    )
                except Exception as exc:
                    self._set_error(exc)
        finally:
            with self._lock:
                racing = self._suspended
            if racing:
                # A suspend landed while we were showing: undo the show rather
                # than claim visible next to a capture.
                self._hide_windows(play_stop=False)
            else:
                self._show_since = time.monotonic()
                self._visible_evt.set()
                self._install_esc_hook()
                with self._lock:
                    self._shows += 1
                if not self._resume_silent:
                    self._play("start")
            self._showing_evt.clear()

    def _hide_windows(self, play_stop: bool) -> bool:
        """Hide every window and VERIFY it, not just issue ShowWindow(HIDE).

        ``_visible_evt`` is cleared ONLY when the verification passed: otherwise
        ``suspend_capture``'s not-visible fast path would return True on a frame
        where every window is still visible (B3).
        """
        user32 = self._user32
        was_visible = self._visible_evt.is_set()
        hwnds = list(self._windows.values())
        verified = True
        if user32 is None:
            verified = False
        else:
            for hwnd in hwnds:
                try:
                    user32.ShowWindow(int(hwnd), SW_HIDE)
                except Exception:
                    verified = False
            for hwnd in hwnds:
                try:
                    if user32.IsWindowVisible(int(hwnd)):
                        verified = False
                except Exception:
                    verified = False
        if verified:
            self._visible_evt.clear()
            self._uninstall_esc_hook()
            if was_visible:
                with self._lock:
                    self._hides += 1
            with self._lock:
                self._display_state = "hidden"
        else:
            with self._lock:
                self._hide_failures += 1
        if play_stop and was_visible and verified:
            self._play("stop")
        return verified

    # -- timers / lifecycle ------------------------------------------------
    def _on_pulse(self) -> None:
        with self._lock:
            target = self._target
            suspended = self._suspended
            dirty = self._banner_dirty
            self._banner_dirty = False
        if dirty:
            # The banner override changed: re-rasterise on THIS (window) thread.
            try:
                self._render_frames()
                self._frame_pick.pop(BANNER_KEY, None)
                self._last_pill_alpha = -1
                self._last_pill_variant = None
            except Exception as exc:
                self._set_error(exc)
        self._forced_hide_at = None
        if not self._windows:
            return
        geom = monitor_geometry_at(*(target or (None, None))) or {
            "monitor": self._monitor_rect or (0, 0, 1280, 720),
            "work": self._work_rect or (0, 0, 1280, 672),
        }
        if tuple(geom["monitor"]) != tuple(self._monitor_rect or ()) or tuple(geom["work"]) != tuple(self._work_rect or ()):
            # A monitor change re-rasterises every strip.  Hide first: with the
            # hide fallback a capture taken during that 0.4-0.7 s would otherwise
            # contain the half-built frame.  The normal show path below re-shows
            # only after the render completes.
            try:
                self._hide_windows(play_stop=False)
            except Exception as exc:
                self._set_error(exc)
            try:
                self._prepare_surface(geom)
            except Exception as exc:
                self._set_error(exc)
        if not suspended:
            if not self._visible_evt.is_set():
                self._show_windows()
            self._ensure_timer()
        self._tick()

    def _ensure_timer(self) -> None:
        user32 = self._user32
        if user32 is None or self._timer_id:
            return
        try:
            user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, wintypes.LPVOID]
            user32.SetTimer.restype = ctypes.c_size_t
            self._timer_id = int(user32.SetTimer(None, 0, self._tick_ms, None))
            if not self._timer_id:
                self._set_error(OSError("SetTimer failed"))
        except Exception as exc:
            self._set_error(exc)

    def _kill_timer(self) -> None:
        user32 = self._user32
        if user32 is not None and self._timer_id:
            try:
                user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
                user32.KillTimer.restype = wintypes.BOOL
                user32.KillTimer(None, int(self._timer_id))
            except Exception:
                pass
        self._timer_id = 0

    def _ensure_watch_timer(self) -> None:
        user32 = self._user32
        if user32 is None or self._watch_timer_id:
            return
        try:
            user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, wintypes.LPVOID]
            user32.SetTimer.restype = ctypes.c_size_t
            self._watch_timer_id = int(user32.SetTimer(None, 0, WATCH_MS, None))
            if not self._watch_timer_id:
                self._set_error(OSError("SetTimer(watch) failed"))
        except Exception as exc:
            self._set_error(exc)

    def _kill_watch_timer(self) -> None:
        user32 = self._user32
        if user32 is not None and self._watch_timer_id:
            try:
                user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
                user32.KillTimer.restype = wintypes.BOOL
                user32.KillTimer(None, int(self._watch_timer_id))
            except Exception:
                pass
        self._watch_timer_id = 0

    def _watch(self) -> None:
        """Panic feedback while the frame is idle.

        The animation timer only runs while the frame is visible, so without this
        watcher a hotkey pressed after the fade-out had no on-screen answer at all —
        the README promises the amber "you took over" state, so the state change is
        the trigger, not a pulse.
        """
        now = time.monotonic()
        panic = self._panic_now()
        if panic == self._last_panic:
            return
        self._last_panic = panic
        with self._lock:
            suspended = self._suspended
            last = self._last_pulse
            gen = self._pulse_gen
        if panic == "user":
            self._seen_gen = gen  # a forced show is not a fresh pulse
            with self._lock:
                self._panic_deadline = now + PANIC_SHOW_S
            self._forced_hide_at = None
            if not suspended:
                # Forced by a panic toggle, not by an action: no "start" tone.
                self._resume_silent = True
                try:
                    self._tick()
                finally:
                    self._resume_silent = False
        else:
            with self._lock:
                self._panic_deadline = None
            recent = last > 0.0 and (now - last) <= PANIC_RELEASE_BLUE_S
            if suspended:
                return
            if recent:
                self._tick()
            elif self._visible_evt.is_set():
                # "otherwise fade out" — an abrupt disappearance is not the promise.
                self._forced_hide_at = now + FADE_OUT_S
                self._ensure_timer()
                self._tick()

    def _tick(self) -> None:
        now = time.monotonic()
        panic = self._panic_now()
        with self._lock:
            last = self._last_pulse
            gen = self._pulse_gen
            suspended = self._suspended
            # An override is a pending human question (confirmation wait): it
            # holds the banner visible past the idle fade until it is cleared.
            held = bool(self._banner_override)

        forced = self._forced_hide_at
        if forced is not None and now >= forced:
            self._forced_hide_at = None
            if self._visible_evt.is_set():
                self._hide_windows(play_stop=False)
            self._kill_timer()
            return
        if forced is not None and panic == "user":
            self._forced_hide_at = None
            forced = None

        if panic == "user":
            # Panic is shown for a fixed window, then the frame gets out of the
            # way; a fresh pulse (the refusal path) re-arms it.  No flow: amber.
            if gen != self._seen_gen:
                self._seen_gen = gen
                self._panic_deadline = now + PANIC_SHOW_S
            if self._panic_deadline is None:
                self._panic_deadline = now + PANIC_SHOW_S
            active = now < self._panic_deadline
            variant = "panic"
            phase = 0.0
            fade = 1.0
            breath = 1.0
        else:
            self._panic_deadline = None
            idle_end = last + self._idle_s
            active = held or ((last > 0.0) and (now < idle_end + FADE_OUT_S))
            variant = "action"
            phase = flow_phase(now)
            fade = 1.0
            breath = BREATH_MIN + (1.0 - BREATH_MIN) * (
                0.5 + 0.5 * math.sin(2 * math.pi * (now % BREATH_PERIOD_S) / BREATH_PERIOD_S)
            )
            if not held and active and now >= idle_end:
                fade = max(0.0, 1.0 - ((now - idle_end) / FADE_OUT_S))

        if forced is not None:
            active = True
            variant = "action"
            phase = flow_phase(now)
            fade = max(0.0, min(1.0, (forced - now) / FADE_OUT_S))
            breath = BREATH_MIN

        with self._lock:
            self._flow_phase = phase

        if not active or suspended:
            if self._visible_evt.is_set():
                self._hide_windows(play_stop=not suspended)
            self._kill_timer()
            return

        if not self._visible_evt.is_set():
            self._show_windows()
        self._ensure_timer()
        fade_in = 1.0
        if self._show_since:
            fade_in = min(1.0, max(0.0, (now - self._show_since) / FADE_IN_S))
        alpha = int(round(255 * breath * fade_in * fade))
        if (
            self._last_pill_variant != variant
            or abs(alpha - self._last_pill_alpha) >= 2
        ):
            self._update_window(BANNER_KEY, alpha, variant, 0)
            self._last_pill_alpha = alpha
            self._last_pill_variant = variant
        self._place_cursor_glow()
        self._update_window(CURSOR_GLOW_KEY, int(round(255 * fade_in * fade)), "action", 0)
        ambient_variant = "panic" if variant == "panic" else "action"
        self._ambient_want_panic = ambient_variant == "panic"
        fresh = self._take_ambient_frame()
        if fresh is not None:
            self._ambient_frame = fresh
        ambient_alpha = int(round(255 * fade_in * fade))
        frame = self._ambient_frame
        if frame is not None and (
            fresh is not None or ambient_alpha != self._last_ambient_alpha
        ):
            stamp, data, size, _render_ms = frame
            self._blit_ambient(stamp, data, size, ambient_alpha, measure=fresh is not None)
        with self._lock:
            self._display_state = "panic" if variant == "panic" and active else ("active" if active else "hidden")

    # -- sound -------------------------------------------------------------
    def _ensure_wavs(self) -> None:
        if self._sound_mode == "off":
            return
        base = os.path.join(tempfile.gettempdir(), f"computeruse-indicator-{os.getpid()}")
        try:
            if "start" not in self._wavs:
                path = base + ".wav"
                write_tone_wav(path, [(660.0, 60.0), (880.0, 60.0)])
                self._wavs["start"] = path
            if self._sound_mode == "both" and "stop" not in self._wavs:
                path = base + "-stop.wav"
                write_tone_wav(path, [(520.0, 50.0)])
                self._wavs["stop"] = path
            if "confirm" not in self._wavs:
                path = base + "-confirm.wav"
                write_tone_wav(path, [(880.0, 55.0), (1175.0, 70.0)])
                self._wavs["confirm"] = path
        except Exception as exc:
            with self._lock:
                self._sound_error = f"{type(exc).__name__}: {exc}"

    def _play(self, kind: str) -> None:
        if self._sound_mode == "off":
            return
        if kind == "stop" and self._sound_mode != "both":
            return
        try:
            self._ensure_wavs()
            path = self._wavs.get(kind)
            if not path:
                return
            import winsound

            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except Exception as exc:
            with self._lock:
                self._sound_error = f"{type(exc).__name__}: {exc}"

    def _cleanup_wavs(self) -> None:
        for path in list(self._wavs.values()):
            try:
                os.remove(path)
            except Exception:
                pass  # a WAV left behind is small; a raising stop() is not
        self._wavs = {}


def _pill_bytes(width: int, height: int, panic: bool, hotkey: str, armed: bool, font=None,
                text_override: str | None = None) -> bytes:
    return _premultiplied_bgra(
        _rounded_bar(width, height, panic, hotkey, armed, font=font,
                     text_override=text_override)
    )


# =========================================================================
# Win32 prototypes
# =========================================================================

def _configure_user32(user32) -> None:
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HANDLE, wintypes.HANDLE, wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
    user32.RegisterClassW.restype = ctypes.c_ushort
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT
    ]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.UpdateLayeredWindow.argtypes = [
        wintypes.HWND, wintypes.HDC, ctypes.POINTER(_POINT), ctypes.POINTER(_SIZE),
        wintypes.HDC, ctypes.POINTER(_POINT), wintypes.DWORD,
        ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD,
    ]
    user32.UpdateLayeredWindow.restype = wintypes.BOOL


def _configure_gdi32(gdi32) -> None:
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC, ctypes.POINTER(_BITMAPINFO), wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HANDLE
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
    gdi32.SelectObject.restype = wintypes.HANDLE
    gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL

# =========================================================================
# Session filter backend (the FilterBackend the server wires)
# =========================================================================

class SessionFilterBackend:
    """The server's FilterBackend: an Indicator filter pump + positive-control probe.

    Contract (session.FilterBackend):
      start_session_filter() -> {ok, enabled, backend, capture_mode, style, affinity}
                                or {ok: False, error, leak?}
      hide_session_filter()  -> {ok, hidden}
      status()               -> five keys + active/probe/error
    """

    name = "indicator-overlay"

    def __init__(
        self,
        *,
        mode=None,
        style=None,
        env=None,
        session_active=None,
        paused=None,
        pump_factory=None,
        grab=None,
        sleep=time.sleep,
        interactive=None,
        below_hwnd=None,
    ):
        source = _env(env)
        self._mode = resolve_filter_mode(mode, source)
        self._style = resolve_filter_style(style, source)
        self._session_active = session_active if callable(session_active) else (lambda: False)
        self._paused = paused if callable(paused) else (lambda: False)
        self._below_hwnd = below_hwnd if callable(below_hwnd) else (lambda: 0)
        self._pump_factory = pump_factory or self._build_pump
        self._pump = None
        self._grab = grab
        self._sleep = sleep
        self._interactive = interactive
        self._active = False
        self._probe = None
        self._probe_key = None
        self._error = None
        self._capture_mode = "off"

    def _is_interactive(self) -> bool:
        if self._interactive is not None:
            return bool(self._interactive)
        return bool(IS_WINDOWS and interactive_desktop())

    def _build_pump(self):
        return Indicator(
            mode="filter-only",
            filter_mode=self._mode,
            filter_style=self._style,
            session_active=self._session_active,
            filter_paused=self._paused,
            below_hwnd=self._below_hwnd,
        )

    def _default_grab(self, region=None, display=None):
        from . import capture

        return capture.grab(region=region, display=display)

    def _do_grab(self, region=None):
        fn = self._grab or self._default_grab
        try:
            return fn(region=region)
        except TypeError:
            return fn()

    def _enabled_by_config(self) -> bool:
        if self._mode == "off":
            return False
        if self._mode == "on":
            return True
        return self._is_interactive()

    def window_handles(self) -> list[int]:
        pump = self._pump
        if pump is None:
            return []
        try:
            return [int(h) for h in (getattr(pump, "filter_window_handles", None) or []) if h]
        except Exception:
            return []

    def capture_guard(self):
        """The pump when the filter fell back to hide mode (server._shot guard)."""
        pump = self._pump
        if pump is None or not self._active:
            return None
        try:
            snap = pump.snapshot()
        except Exception:
            return None
        return pump if snap.get("filter_capture_mode") == "hide" else None

    def _current_topology(self, pump) -> tuple:
        """Fresh monitor topology for a real pump (fake pumps answer their own)."""
        try:
            if isinstance(pump, Indicator):
                return tuple((i, tuple(r)) for i, r in enumerate(filter_monitor_rects()))
            return tuple(pump.filter_topology())
        except Exception:
            return ()

    def _pump_visible(self, pump) -> bool:
        try:
            snap = pump.snapshot()
        except Exception:
            return False
        return bool(isinstance(snap, dict) and snap.get("filter_visible"))

    def _ensure_probe_visible(self, pump) -> None:
        """Ask the pump to show the filter and poll its own visible flag."""
        pump.filter_probe_begin()
        for _ in range(6):
            if self._pump_visible(pump):
                return
            self._sleep(0.05)
        self._sleep(0.05)

    def _noise_pair(self) -> tuple[object, int]:
        """Two adjacent frames right before a comparison: (reference, changed).
        A desktop animation shows up in this pair and raises the noise threshold."""
        first = self._do_grab()
        second = self._do_grab()
        return second, int(_frame_filter_diff(first, second).get("changed") or 0)

    def _take_excluded(self, pump, base_noise: int) -> tuple[object, int]:
        pump.filter_set_affinity_enabled(True)
        self._sleep(0.05)
        excluded = self._do_grab()
        excluded_next = self._do_grab()
        pair = int(_frame_filter_diff(excluded, excluded_next).get("changed") or 0)
        return excluded, max(int(base_noise or 0), pair)

    def _run_probe(self, pump) -> dict:
        topology = self._current_topology(pump)
        key = (topology, self._style)
        if self._probe is not None and self._probe_key == key and self._probe.get("verdict") == "true":
            return dict(self._probe, cached=True)
        reference, base_noise = self._noise_pair()
        self._ensure_probe_visible(pump)
        at = time.strftime("%Y-%m-%dT%H:%M:%S")
        decision = "not-painted"
        control_diff: dict = {"changed": 0}
        for attempt in (1, 2):
            pump.filter_set_affinity_enabled(False)
            self._sleep(0.05)
            control = self._do_grab()
            control_diff = _frame_filter_diff(reference, control)
            excluded, noise = self._take_excluded(pump, base_noise)
            excluded_diff = _frame_filter_diff(reference, excluded)
            decision = filter_probe_decision(control_diff, excluded_diff, noise)
            if decision != "leaked":
                break
            if attempt == 1:
                # Retry once before believing a leak: a full-screen animation can
                # look like one for a single sample.
                pump.filter_probe_end()
                self._sleep(0.03)
                self._ensure_probe_visible(pump)
        if decision == "not-painted":
            pump.filter_probe_end()
            result = {
                "verdict": "false", "reason": "filter-unavailable", "decision": decision,
                "capture_mode": "affinity", "at": at, "cached": False,
            }
            self._probe, self._probe_key = result, key
            return result
        try:
            snap = pump.snapshot()
            pump_mode = snap.get("filter_capture_mode") if isinstance(snap, dict) else None
        except Exception:
            pump_mode = None
        capture_mode = "hide" if pump_mode == "hide" else "affinity"
        if decision == "leaked":
            pump.filter_set_capture_mode("hide")
            pump.filter_probe_end()
            pump.filter_hide_now()
            leaked_hidden = False
            for _attempt in (1, 2):
                self._sleep(0.05)
                hidden = self._do_grab()
                hidden_next = self._do_grab()
                pair = int(_frame_filter_diff(hidden, hidden_next).get("changed") or 0)
                noise = max(int(base_noise or 0), pair)
                if filter_leaks_in_frame(_frame_filter_diff(reference, hidden), control_diff, noise):
                    leaked_hidden = True
                    continue
                leaked_hidden = False
                break
            if leaked_hidden:
                result = {
                    "verdict": "false", "reason": "filter-capture-leak", "decision": "leaked",
                    "capture_mode": "hide", "at": at, "cached": False,
                }
                self._probe, self._probe_key = result, key
                return result
            capture_mode = "hide"
        pump.filter_probe_end()
        result = {
            "verdict": "true", "reason": None, "decision": "excluded",
            "capture_mode": capture_mode, "at": at, "cached": False,
        }
        self._probe, self._probe_key = result, key
        return result

    def start_session_filter(self) -> dict:
        if not self._enabled_by_config():
            reason = "filter-off" if self._mode == "off" else "not-interactive-desktop"
            self._capture_mode = "off"
            return {
                "ok": True, "enabled": False, "backend": self.name, "capture_mode": "off",
                "style": self._style, "affinity": None, "reason": reason, "probe": self._probe,
            }
        try:
            if self._pump is not None and isinstance(self._pump, Indicator):
                # Display topology change: rebuild the windows and re-run the probe.
                fresh = tuple((i, tuple(r)) for i, r in enumerate(filter_monitor_rects()))
                try:
                    built = tuple(self._pump.filter_topology())
                except Exception:
                    built = ()
                if fresh != built:
                    try:
                        self._pump.stop()
                    except Exception:
                        pass
                    self._pump = None
                    self._probe_key = None
            if self._pump is None:
                self._pump = self._pump_factory()
            snap = self._pump.start()
            if not snap.get("running"):
                self._active = False
                return {
                    "ok": False, "enabled": False, "backend": self.name,
                    "error": snap.get("error") or "session filter pump did not start",
                }
            probe = self._run_probe(self._pump)
            if probe.get("verdict") != "true":
                self._active = False
                self._capture_mode = probe.get("capture_mode") or "off"
                self._error = probe.get("reason")
                try:
                    self._pump.filter_hide_now()
                except Exception:
                    pass
                return {
                    "ok": False, "enabled": False, "backend": self.name, "style": self._style,
                    "capture_mode": self._capture_mode,
                    "error": probe.get("reason") or "session filter probe failed",
                    "leak": probe.get("reason") == "filter-capture-leak",
                    "probe": probe,
                }
            capture_mode = probe.get("capture_mode") or "affinity"
            try:
                self._pump.filter_set_capture_mode(capture_mode)
                self._pump.filter_session_on()
            except Exception:
                pass
            self._active = True
            self._capture_mode = capture_mode
            self._error = None
            pump_snap = self._pump.snapshot() if hasattr(self._pump, "snapshot") else {}
            affinity = pump_snap.get("filter_affinity") if isinstance(pump_snap, dict) else None
            return {
                "ok": True, "enabled": True, "backend": self.name, "capture_mode": capture_mode,
                "style": self._style, "affinity": affinity, "probe": probe,
            }
        except Exception as exc:
            self._active = False
            self._error = f"{type(exc).__name__}: {exc}"
            return {"ok": False, "enabled": False, "backend": self.name, "error": self._error}

    def hide_session_filter(self) -> dict:
        self._active = False
        self._capture_mode = "off"
        pump = self._pump
        if pump is None:
            return {"ok": True, "hidden": True}
        try:
            ok = bool(pump.filter_hide_now())
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            return {"ok": False, "hidden": False, "error": self._error}
        return {"ok": ok, "hidden": ok}

    def status(self) -> dict:
        pump = self._pump
        snap = {}
        if pump is not None:
            try:
                snap = pump.snapshot()
            except Exception:
                snap = {}
        if not isinstance(snap, dict):
            snap = {}
        out = {
            "enabled": bool(self._active),
            "backend": self.name,
            "capture_mode": self._capture_mode if self._active else "off",
            "style": self._style,
            "affinity": snap.get("filter_affinity"),
            "active": bool(self._active),
            "probe": dict(self._probe) if self._probe else None,
        }
        if self._error:
            out["error"] = self._error
        return out

    def close(self) -> None:
        pump = self._pump
        self._pump = None
        self._active = False
        self._capture_mode = "off"
        if pump is not None:
            try:
                pump.stop()
            except Exception:
                pass
