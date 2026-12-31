"""Native window capture backends + occlusion detection (P1-B, ctypes only).

`screen-crop` is the existing mss rectangle crop (fast path).  It has one
honest weakness: `mss` grabs the composited desktop, so when another window sits
above the target the crop contains that window's pixels.  `window_occlusion`
measures that with the EnumWindows Z-order and `PrintWindow` gives a window-only
bitmap that does not depend on Z-order at all.

`PrintWindow` is a synchronous call that sends WM_PRINT to the target window's
thread: a hung target can park the calling thread inside GDI forever.  It must
therefore only ever run on a dedicated worker thread with a timeout, and a
worker that times out is quarantined (never reused) — the MCP loop keeps
serving.  A failed / all-black / all-white bitmap is NEVER returned as window
content: `print_window_attempt` reports why and the caller falls back to
`screen-crop` with `print_window_failed`.

WGC (`Windows.Graphics.Capture`) is deliberately not implemented here.
"""

from __future__ import annotations

import ctypes
import hashlib
import queue
import sys
import threading
import time
from ctypes import wintypes

from .capture import Frame

IS_WINDOWS = sys.platform == "win32"

# PrintWindow flags.  MS Learn's PrintWindow parameter table documents only
# PW_CLIENTONLY (0x1); `flags=0` is the documented whole-window call (client
# only would drop the non-client frame, so it is not used).
# PW_RENDERFULLCONTENT (0x2) is the community-standard value that makes GPU /
# DirectComposition / Chromium windows render instead of coming back blank —
# it is NOT listed in the current MS Learn parameter table, so it is tried as
# a second probe only, after the documented flags=0.
PW_RENDERFULLCONTENT = 0x00000002

PRINT_WINDOW_TIMEOUT_MS = 1500

# Occlusion thresholds, tuned against real desktop geometry.  Noise that used
# to read as "covered" on every maximised window: 1x1 helper windows, the
# taskbar overhanging the target rect by a few pixels, cloaked WinRT hosts, and
# the invisible DWM resize border around GetWindowRect.  A higher window is an
# occluder only when it is at least MIN_OCCLUDER_EDGE on each side AND its
# intersection covers >= OCCLUSION_MIN_FRACTION of the target's visible area.
MIN_OCCLUDER_EDGE = 32
OCCLUSION_MIN_FRACTION = 0.02
# Shell chrome (taskbar / desktop / wallpaper host) is not an application window
# covering the target; excluding it keeps a taskbar overhang from contaminating
# every maximised-window verdict.
SHELL_CLASS_NAMES = frozenset({
    "shell_traywnd",
    "shell_secondarytraywnd",
    "progman",
    "workerw",
})
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14


# =========================================================================
# Pure geometry / Z-order (no Win32 call, unit-testable)
# =========================================================================


def _valid_rect(rect) -> bool:
    try:
        left, top, right, bottom = (int(v) for v in rect)
    except Exception:
        return False
    return right > left and bottom > top


def rects_intersect(a, b) -> bool:
    """True when two [left, top, right, bottom] rects share interior area."""
    return intersection_area(a, b) > 0


def intersection_area(a, b) -> int:
    """Interior overlap area in square pixels (0 when disjoint/invalid)."""
    if not _valid_rect(a) or not _valid_rect(b):
        return 0
    width = min(int(a[2]), int(b[2])) - max(int(a[0]), int(b[0]))
    height = min(int(a[3]), int(b[3])) - max(int(a[1]), int(b[1]))
    return max(0, width) * max(0, height)


def _rect_area(rect) -> int:
    if not _valid_rect(rect):
        return 0
    return (int(rect[2]) - int(rect[0])) * (int(rect[3]) - int(rect[1]))


def find_occluders(target_hwnd: int, target_rect, z_windows, own_hwnds=()) -> dict:
    """Evaluate a target's occlusion against a top-to-bottom Z-order list.

    Returns `{"target_found", "target_visible", "occluders", "occluded_fraction"}`.
    Only windows ABOVE the target count; our own overlay HWNDs, cloaked, hidden
    and minimized windows are skipped, as are shell chrome classes and tiny
    (< MIN_OCCLUDER_EDGE) helper windows.  A window is an occluder only when
    its intersection covers >= OCCLUSION_MIN_FRACTION of the target's area.
    `occluded_fraction` is the max fraction over ALL eligible candidates (even
    sub-threshold ones) so a reviewer can see near-misses and tune the cut.
    """
    target_hwnd = int(target_hwnd or 0)
    own = set()
    try:
        own = {int(h) for h in (own_hwnds or ()) if h}
    except Exception:
        own = set()
    result = {
        "target_found": False,
        "target_visible": False,
        "occluders": [],
        "occluded_fraction": 0.0,
    }
    target_area = _rect_area(target_rect)
    if not target_hwnd or target_area <= 0:
        return result
    max_fraction = 0.0
    occluders: list[dict] = []
    for win in z_windows or ():
        try:
            hwnd = int(win.get("hwnd") or 0)
        except Exception:
            continue
        if hwnd == target_hwnd:
            result["target_found"] = True
            result["target_visible"] = not (
                win.get("visible") is False
                or win.get("minimized")
                or win.get("cloaked") is True
            )
            result["occluders"] = occluders
            result["occluded_fraction"] = round(max_fraction, 4)
            return result
        if not hwnd or hwnd in own:
            continue
        if win.get("visible") is False or win.get("minimized") or win.get("cloaked") is True:
            continue
        cls = str(win.get("class") or "").casefold()
        if cls in SHELL_CLASS_NAMES:
            continue
        rect = win.get("rect")
        if not _valid_rect(rect):
            continue
        area = intersection_area(target_rect, rect)
        if area <= 0:
            continue
        fraction = area / float(target_area)
        if fraction > max_fraction:
            max_fraction = fraction
        width = int(rect[2]) - int(rect[0])
        height = int(rect[3]) - int(rect[1])
        if width < MIN_OCCLUDER_EDGE or height < MIN_OCCLUDER_EDGE:
            continue
        if fraction < OCCLUSION_MIN_FRACTION:
            continue
        occluders.append(
            {
                "hwnd": hwnd,
                "process": win.get("process"),
                "class": win.get("class") or "",
                "rect": [int(v) for v in rect],
                "occluded_fraction": round(fraction, 4),
            }
        )
    result["occluders"] = occluders
    result["occluded_fraction"] = round(max_fraction, 4)
    return result


def _occlusion_blank(error: str) -> dict:
    return {
        "occlusion_free": None,
        "target_found": False,
        "target_visible": None,
        "occluded_by": [],
        "occluded_fraction": None,
        "error": error,
    }


def window_occlusion(hwnd: int, rect, *, own_hwnds=(), z_windows=None) -> dict:
    """Measure whether a higher-Z window covers the target's visible frame.

    `occlusion_free`: True (visible target, no qualifying occluder), False
    (occluded), None (unknown — enumeration failed, the target is absent from
    the Z-order, or the target is hidden/minimized; unknown is never reported
    as free).  `error` names which case, and `occluded_fraction` is the max
    intersection fraction seen (None when unmeasured).
    """
    if not IS_WINDOWS:
        return _occlusion_blank("not-windows")
    if not rect:
        rect = visible_window_rect(hwnd)
    if not rect:
        return _occlusion_blank("no-rect")
    try:
        windows = enumerate_z_windows() if z_windows is None else z_windows
    except Exception as exc:
        return _occlusion_blank(f"{type(exc).__name__}: {exc}")
    evaluated = find_occluders(hwnd, rect, windows, own_hwnds)
    if not evaluated["target_found"]:
        out = _occlusion_blank("target-not-in-z-order")
        out["target_visible"] = False
        out["occluded_fraction"] = evaluated["occluded_fraction"]
        return out
    if not evaluated["target_visible"]:
        out = _occlusion_blank("target-not-visible")
        out["target_found"] = True
        out["target_visible"] = False
        return out
    occluders = evaluated["occluders"]
    for item in occluders:
        if item.get("process") is None:
            item["process"] = _process_for_hwnd(int(item.get("hwnd") or 0))
    return {
        "occlusion_free": not occluders,
        "target_found": True,
        "target_visible": True,
        "occluded_by": occluders[:8],
        "occluded_fraction": evaluated["occluded_fraction"],
        "error": None,
    }


# =========================================================================
# Win32 plumbing (read-only probes; prototypes must carry 64-bit handles)
# =========================================================================

_libs_cache = None


def _win_libs():
    global _libs_cache
    if _libs_cache is None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.GetWindowDC.argtypes = [wintypes.HWND]
        user32.GetWindowDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.ReleaseDC.restype = ctypes.c_int
        user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
        user32.PrintWindow.restype = wintypes.BOOL
        user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
        gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        gdi32.DeleteDC.restype = wintypes.BOOL
        gdi32.GetDIBits.argtypes = [
            wintypes.HDC,
            wintypes.HBITMAP,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.UINT,
        ]
        gdi32.GetDIBits.restype = ctypes.c_int
        _libs_cache = (user32, gdi32)
    return _libs_cache


_DWM_UNSET = object()
_dwm_cache = _DWM_UNSET


def _dwmapi():
    """dwmapi handle, or None when unavailable (fallback documented below)."""
    global _dwm_cache
    if _dwm_cache is not _DWM_UNSET:
        return _dwm_cache
    try:
        dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwm.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        dwm.DwmGetWindowAttribute.restype = ctypes.c_long
        _dwm_cache = dwm
    except Exception:
        _dwm_cache = None
    return _dwm_cache


def _visible_frame_rect(hwnd: int, user32=None, dwm=None):
    """Visible window bounds (DWMWA_EXTENDED_FRAME_BOUNDS, GetWindowRect fallback).

    GetWindowRect includes the invisible DWM resize border (about 8px per side
    on a maximised window), which fakes overlaps with neighbouring windows.
    """
    if user32 is None:
        user32, _ = _win_libs()
    if dwm is None:
        dwm = _dwmapi()
    if dwm is not None:
        rect = wintypes.RECT()
        try:
            hr = dwm.DwmGetWindowAttribute(
                hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
            )
        except Exception:
            hr = -1
        if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return [int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)]
    rect = wintypes.RECT()
    if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return [int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)]
    return None


def visible_window_rect(hwnd: int):
    """The target's visible frame, or None when neither DWM nor Win32 answers."""
    if not IS_WINDOWS or not int(hwnd or 0):
        return None
    try:
        return _visible_frame_rect(int(hwnd))
    except Exception:
        return None


def _is_cloaked(hwnd: int, dwm=None) -> bool:
    """DWMWA_CLOAKED read.  Unavailable/failed dwmapi answers False (fallback:
    the window stays a candidate occluder — conservative, never hides a real
    one)."""
    if dwm is None:
        dwm = _dwmapi()
    if dwm is None:
        return False
    cloaked = wintypes.DWORD(0)
    try:
        hr = dwm.DwmGetWindowAttribute(
            hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
    except Exception:
        return False
    if hr != 0:
        return False
    return bool(cloaked.value)


def enumerate_z_windows() -> list[dict]:
    """Top-level windows in EnumWindows Z-order (topmost first).

    DWM-cloaked windows (suspended UWP hosts, TextInputHost, shell flyouts) are
    dropped: they are invisible on the composited desktop and can never
    contaminate a screen crop.  If dwmapi is unavailable the filter is skipped
    (conservative fallback: cloaked windows stay candidates).  Rects prefer the
    visible frame bounds; titles are never read (`class` is, for the shell-class
    filter) and `process` is filled lazily for occluders only.
    """
    user32, _ = _win_libs()
    dwm = _dwmapi()
    out: list[dict] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        try:
            if _is_cloaked(int(hwnd), dwm):
                return True
            cls_buf = ctypes.create_unicode_buffer(256)
            cls_len = user32.GetClassNameW(hwnd, cls_buf, 256)
            out.append(
                {
                    "hwnd": int(hwnd),
                    "rect": _visible_frame_rect(hwnd, user32, dwm),
                    "visible": bool(user32.IsWindowVisible(hwnd)),
                    "minimized": bool(user32.IsIconic(hwnd)),
                    "class": cls_buf.value if cls_len > 0 else "",
                    "process": None,
                }
            )
        except Exception:
            pass
        return True

    user32.EnumWindows(_cb, 0)
    return out


def _process_for_hwnd(hwnd: int):
    try:
        user32, _ = _win_libs()
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        from .input import _process_name

        return _process_name(int(pid.value))
    except Exception:
        return None


# =========================================================================
# PrintWindow: dedicated worker thread + timeout + quarantine
# =========================================================================


class PrintWindowTimeout(TimeoutError):
    """The PrintWindow call did not return inside the timeout."""


class PrintWindowWorker:
    """One dedicated worker thread, one job at a time, hard per-job timeout.

    A job that times out leaves its thread wedged inside GDI: that thread is
    quarantined (never handed another job) and the next submit starts a fresh
    thread with a fresh queue.
    """

    def __init__(self, timeout_ms: int = PRINT_WINDOW_TIMEOUT_MS):
        self.timeout_s = max(0.01, int(timeout_ms) / 1000.0)
        self._lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self.quarantined = 0
        self.requests = 0

    def _ensure_thread_locked(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        q = queue.Queue()
        self._queue = q
        thread = threading.Thread(
            target=self._loop, args=(q,), name="computeruse-printwindow", daemon=True
        )
        self._thread = thread
        thread.start()

    def _loop(self, q: queue.Queue) -> None:
        while True:
            item = q.get()
            if item is None:
                return
            fn, done, box = item
            try:
                box["result"] = fn()
            except BaseException as exc:  # the caller gets the exception re-raised
                box["error"] = exc
            finally:
                done.set()

    def submit(self, fn, timeout_s: float | None = None):
        timeout = self.timeout_s if timeout_s is None else max(0.001, float(timeout_s))
        box: dict = {}
        done = threading.Event()
        with self._lock:
            self._ensure_thread_locked()
            q = self._queue
            thread = self._thread
            self.requests += 1
            q.put((fn, done, box))
        if not done.wait(timeout):
            dead_q = None
            with self._lock:
                # Only quarantine the generation THIS request was queued on: a
                # concurrent timeout may already have replaced a wedged worker,
                # and the fresh one must not be killed by the lagging caller.
                if self._queue is q and self._thread is thread:
                    self.quarantined += 1
                    self._thread = None
                    self._queue = queue.Queue()
                    dead_q = q
            if dead_q is not None:
                # Let the abandoned thread exit if it ever returns from GDI.
                try:
                    dead_q.put(None)
                except Exception:
                    pass
            raise PrintWindowTimeout("print-window-timeout")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def close(self) -> None:
        with self._lock:
            thread = self._thread
            q = self._queue
            self._thread = None
        try:
            q.put(None)
        except Exception:
            pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.2)


def blank_reason(image) -> str | None:
    """'all-black' / 'all-white' for a degenerate bitmap, else None.

    A bitmap PrintWindow never painted comes back uniform; returning it as the
    window's content would be a lie, so both extremes fall back to screen-crop.
    A truly black window pays one fallback — cheap next to reporting a blank
    frame as proof.
    """
    try:
        gray = image.convert("L")
        low, high = gray.getextrema()
    except Exception:
        return "image-invalid"
    if high <= 6:
        return "all-black"
    if low >= 250:
        return "all-white"
    return None


class _BitmapInfoHeader(ctypes.Structure):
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


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("bmiHeader", _BitmapInfoHeader), ("bmiColors", wintypes.DWORD * 3)]


def _print_window_pixels(hwnd: int, flags: int):
    """One synchronous PrintWindow grab.

    Returns `(image, None, (left, top))` on success, `(None, reason, None)` on
    failure.  MUST only be called on a `PrintWindowWorker` thread: PrintWindow
    blocks its caller while the target processes WM_PRINT.
    """
    if not IS_WINDOWS:
        return None, "not-windows", None
    try:
        user32, gdi32 = _win_libs()
    except Exception as exc:
        return None, f"win-libs-unavailable:{type(exc).__name__}", None
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None, "getwindowrect-failed", None
    left, top = int(rect.left), int(rect.top)
    width = int(rect.right) - left
    height = int(rect.bottom) - top
    if width <= 0 or height <= 0:
        return None, "empty-rect", None
    hdc_screen = user32.GetWindowDC(hwnd)
    if not hdc_screen:
        return None, "getwindowdc-failed", None
    hdc_mem = None
    hbmp = None
    old = None
    try:
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        if not hdc_mem:
            return None, "compatdc-failed", None
        hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
        if not hbmp:
            return None, "compatbitmap-failed", None
        old = gdi32.SelectObject(hdc_mem, hbmp)
        ok = user32.PrintWindow(hwnd, hdc_mem, int(flags))
        # GetDIBits refuses a bitmap that is still selected into a DC.
        if old:
            gdi32.SelectObject(hdc_mem, old)
            old = None
        if not ok:
            return None, "printwindow-returned-0", None
        header = _BitmapInfoHeader()
        header.biSize = ctypes.sizeof(_BitmapInfoHeader)
        header.biWidth = width
        header.biHeight = -height  # negative = top-down rows
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = 0  # BI_RGB
        info = _BitmapInfo()
        info.bmiHeader = header
        buf = ctypes.create_string_buffer(width * height * 4)
        lines = gdi32.GetDIBits(hdc_mem, hbmp, 0, height, buf, ctypes.byref(info), 0)
        if not lines:
            return None, "getdibits-failed", None
        from PIL import Image

        image = Image.frombytes("RGB", (width, height), buf.raw, "raw", "BGRX")
        return image, None, (left, top)
    except Exception as exc:
        return None, f"error:{type(exc).__name__}", None
    finally:
        try:
            if old:
                gdi32.SelectObject(hdc_mem, old)
        except Exception:
            pass
        if hbmp:
            try:
                gdi32.DeleteObject(hbmp)
            except Exception:
                pass
        if hdc_mem:
            try:
                gdi32.DeleteDC(hdc_mem)
            except Exception:
                pass
        try:
            user32.ReleaseDC(hwnd, hdc_screen)
        except Exception:
            pass


def print_window_attempt(hwnd: int, *, worker=None, timeout_s: float | None = None) -> dict:
    """Try PrintWindow flags=0, then flags=2 (PW_RENDERFULLCONTENT).

    Returns `{image, flags, left, top, failed, duration_ms}`.  `image` is a PIL
    Image on success; on failure `failed` carries `flags0:<reason>` /
    `flags2:<reason>` joined by ';' so the reply can say why screen-crop was
    used.  A timeout stops the second probe: a thread wedged in GDI will most
    likely wedge again and the caller is waiting.
    """
    started = time.perf_counter()
    result = {
        "image": None,
        "flags": None,
        "left": 0,
        "top": 0,
        "failed": None,
        "duration_ms": 0,
    }
    hwnd = int(hwnd or 0)
    if not IS_WINDOWS:
        result["failed"] = "not-windows"
        return result
    if not hwnd:
        result["failed"] = "no-hwnd"
        return result
    worker = worker or default_print_worker()
    reasons: list[str] = []
    for flags in (0, PW_RENDERFULLCONTENT):
        label = f"flags{flags}"
        try:
            image, reason, origin = worker.submit(
                lambda f=flags: _print_window_pixels(hwnd, f), timeout_s=timeout_s
            )
        except PrintWindowTimeout:
            reasons.append(f"{label}:timeout")
            break
        except Exception:
            reasons.append(f"{label}:worker-error")
            continue
        if image is None:
            reasons.append(f"{label}:{reason or 'failed'}")
            continue
        bad = blank_reason(image)
        if bad is not None:
            reasons.append(f"{label}:{bad}")
            continue
        left, top = (int(origin[0]), int(origin[1])) if origin else (0, 0)
        result.update(
            image=image,
            flags=flags,
            left=left,
            top=top,
            failed=None,
            duration_ms=int(round((time.perf_counter() - started) * 1000)),
        )
        return result
    result["failed"] = ";".join(reasons) or "failed"
    result["duration_ms"] = int(round((time.perf_counter() - started) * 1000))
    return result


def frame_from_image(image, left: int, top: int) -> Frame:
    """Wrap a window-level bitmap as a `Frame` (sha1 over the RGB bytes)."""
    rgb = image.convert("RGB")
    raw = rgb.tobytes()
    return Frame(
        raw=raw,
        width=int(rgb.width),
        height=int(rgb.height),
        left=int(left),
        top=int(top),
        sha1=hashlib.sha1(raw).hexdigest(),
        image=rgb,
    )


_print_worker: PrintWindowWorker | None = None
_print_worker_lock = threading.Lock()


def default_print_worker() -> PrintWindowWorker:
    global _print_worker
    with _print_worker_lock:
        if _print_worker is None:
            _print_worker = PrintWindowWorker()
        return _print_worker


def reset_print_worker() -> None:
    global _print_worker
    with _print_worker_lock:
        worker = _print_worker
        _print_worker = None
    if worker is not None:
        worker.close()
