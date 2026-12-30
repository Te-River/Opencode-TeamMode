"""MCP stdio server: TOOL_SPECS declares the tools, one place where every reply is assembled.

Transport: newline-delimited JSON-RPC 2.0 over stdio — one JSON object per line
in, one per line out.  **stdout carries protocol bytes only.**  A dependency
that prints once corrupts the stream, so `serve()` captures the real stdout
buffer and then rebinds `sys.stdout` to stderr; everything the server wants to
say goes to stderr or into the audit directory.

The reply discipline is the product.  A mutating tool answers with
`before_sha1` / `after_sha1` / `changed_pixels_pct` / `verdict`, and
`verdict: "no-observable-change"` is a successful call (`ok: true`) that names
the next move — it is never an error and never the word "clicked".  Refusals
carry `refused` and no `verdict`, because a refusal did not measure anything.
"""

from __future__ import annotations

import base64
import io
import json
import platform
import sys
import time
import traceback
from datetime import datetime

from . import SERVER_NAME, __version__, audit as audit_mod, capture, diff, dpi, indicator as indicator_mod, input as input_mod, safety

DEFAULT_BUDGET = 200
DEFAULT_TTL_DAYS = 7

_UNSET = object()

IMAGE_QUALITY = 70
IMAGE_MAX_BYTES = 400 * 1024
THUMB_MAX_WIDTH = 640
PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
NEWEST_PROTOCOL = PROTOCOL_VERSIONS[-1]

HINT_NO_CHANGE = (
    "屏幕没有可观测变化。先重新 screenshot 确认焦点窗口与坐标，再换坐标、改用 key，"
    "或把 settle_ms 调大后重试。"
)
HINT_BUDGET = (
    "动作预算已用尽（{used}/{limit}）。只读工具仍可用；恢复的唯一方式是让人重启本 MCP 服务器"
    "（或改 --budget 后重跑安装器），本进程内不会重置。"
)
HINT_FOCUS = (
    "焦点窗口标题不含 expect_title，未注入任何输入。先 screenshot 读 active_window.title，"
    "再把它的子串作为 expect_title 重试。"
)
HINT_ELEVATION = "目标窗口的完整性级别高于本进程，注入不会落地。请人类接管，或换一个非提权目标。"
HINT_SECURE = "UAC/锁屏安全桌面正开着：只有 Windows 进程能访问它，抓屏与注入都到不了。只能由人类回答。"

# An attachment was withheld: what the reply says, and what it must never be read
# as.  Frame 0 is missing from these lines on purpose — the frame WAS captured and
# IS on disk; only its copy in the reply is gone.  Attributing that to the screen
# (「画面是空白」/「没有变化」) is the misattribution this package counts as a defect.
_BUDGET_TAIL = (
    "屏幕内容照常抓取并落盘：用 read 打开 path，或直接比较 sha1 确认画面。"
    "未附图既不表示画面空白，也不表示屏幕没有变化。"
    "要恢复附图：让人把 CU_IMAGE_BUDGET_BYTES 调大（0 = 不设上限）后重启本 MCP 服务器，本进程内不会重置。"
)


def note_repeat_frame(sha1: str) -> str:
    """A frame identical to the one just attached for THIS target is not attached twice."""
    return (
        f"与上一帧相同，未重复附图（sha1={sha1}）。"
        "要看到别的画面：换 window/region 再截，或让屏幕真的变化；"
        "要看清细节：直接 read 上面的 PNG 路径。" + _BUDGET_TAIL
    )


def note_image_budget(ledger, wanted_bytes: int) -> str:
    """The budget line, with its own numbers: attached count, bytes sent, the cap."""
    if ledger.exhausted:
        head = (
            f"未附图：本进程附图预算已用完（已发 {ledger.attached} 张 / {ledger.bytes_sent} 字节，"
            f"上限 {ledger.limit} 字节；这一帧的 JPEG 需要 {wanted_bytes} 字节）。"
        )
    else:
        head = (
            f"未附图：本进程附图预算放不下这一帧（已发 {ledger.attached} 张 / {ledger.bytes_sent} 字节，"
            f"剩余 {ledger.remaining_bytes()} 字节 < 需要的 {wanted_bytes} 字节，上限 {ledger.limit} 字节）。"
        )
    return head + _BUDGET_TAIL


class ToolFailure(Exception):
    """A real failure (bad args, capture unavailable) — reported as isError."""


# =========================================================================
# Tool surface
# =========================================================================

_OBJECT = "object"

TOOL_SPECS: list[dict] = [
    {
        "name": "screenshot",
        "description": (
            "Capture the desktop → PNG path + sha1 + active window; click/scroll/drag use THESE pixels. "
            "include_image:false by default — an attached JPEG is re-sent on every later turn, so pass "
            "true only if your model reads images AND you must SEE the layout. Path + sha1 are enough "
            "to confirm an action landed. A frame identical to the one just attached is not attached "
            "twice, and attachments share a per-process byte budget (CU_IMAGE_BUDGET_BYTES); an omitted "
            "attachment names which rule stopped it — never that the screen was blank."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "properties": {
                "display": {"type": "integer", "minimum": 0, "description": "0-based display index; omit for all displays"},
                "region": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 4,
                    "maxItems": 4,
                    "description": "[left, top, right, bottom] in virtual-screen pixels; overrides display",
                },
                "include_image": {"type": "boolean", "default": False},
                "max_width": {"type": "integer", "minimum": 320, "maximum": 3840, "default": 1280},
            },
        },
    },
    {
        "name": "click",
        "description": (
            "Click at capture pixel (x,y) → before/after sha1 + verdict. modifiers (ctrl/shift/alt/"
            "win) are held for the duration of the click and released in a finally. "
            "'no-observable-change' is not an error: the screen did not move, so re-screenshot or "
            "change the target; do not repeat the same click."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["x", "y"],
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "clicks": {"type": "integer", "enum": [1, 2], "default": 1},
                "modifiers": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["ctrl", "shift", "alt", "win"]},
                    "maxItems": 4,
                    "uniqueItems": True,
                    "default": [],
                    "description": "modifier keys held around the click (duplicates are collapsed); released even if the click throws",
                },
                "settle_ms": {"type": "integer", "minimum": 0, "maximum": 2000, "default": 250},
            },
        },
    },
    {
        "name": "type_text",
        "description": (
            "Type text into the focused control; expect_title (substring of the window title) is "
            "REQUIRED — on mismatch nothing is typed and the call is refused with focus-mismatch. "
            "Screenshot first and pass the active window title you saw; the text is never echoed back."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["text", "expect_title"],
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": 4000},
                "expect_title": {"type": "string", "minLength": 1, "maxLength": 200},
                "interval_ms": {"type": "integer", "minimum": 0, "maximum": 200, "default": 0},
            },
        },
    },
    {
        "name": "key",
        "description": (
            "Press a key combo in the focused window ('ctrl+s', 'alt+Tab'); expect_title REQUIRED, "
            "checked exactly like type_text. Prefer it over type_text for shortcuts."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["keys", "expect_title"],
            "properties": {
                "keys": {"type": "string", "minLength": 1, "maxLength": 64},
                "expect_title": {"type": "string", "minLength": 1, "maxLength": 200},
                "repeat": {"type": "integer", "minimum": 1, "maximum": 10, "default": 1},
            },
        },
    },
    {
        "name": "scroll",
        "description": (
            "Wheel at capture pixel (x,y); delta 120 = one notch. Vertical: positive scrolls up. "
            "horizontal:true uses MOUSEEVENTF_HWHEEL, where positive delta scrolls RIGHT. Same "
            "verdict shape as click."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["x", "y", "delta"],
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "delta": {"type": "integer", "minimum": -1200, "maximum": 1200},
                "horizontal": {"type": "boolean", "default": False, "description": "true = horizontal wheel; positive delta scrolls right"},
                "settle_ms": {"type": "integer", "minimum": 0, "maximum": 2000, "default": 250},
            },
        },
    },
    {
        "name": "drag",
        "description": (
            "Drag from [x,y] to [x,y] with the chosen button; both are capture pixels. The button is "
            "released in a finally, so a failed move never leaves it held. Same verdict shape as click."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["from", "to"],
            "properties": {
                "from": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                "to": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "duration_ms": {"type": "integer", "minimum": 50, "maximum": 2000, "default": 300},
                "settle_ms": {"type": "integer", "minimum": 0, "maximum": 2000, "default": 250},
            },
        },
    },
    {
        "name": "list_windows",
        "description": (
            "List visible top-level windows (READ-ONLY: no action budget, no audit row, never takes "
            "focus). pattern filters by case-insensitive title substring; the generic window: "
            "argument is an EXTRA title filter, not a focus target. Call this before click/"
            "focus_window so hwnd/title/rect come from the live desktop instead of a guess."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "properties": {
                "pattern": {"type": "string", "minLength": 1, "maxLength": 200},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
            },
        },
    },
    {
        "name": "focus_window",
        "description": (
            "Bring a visible window to the foreground (MUTATING: counts against the action budget, "
            "writes an audit row, and the indicator pulses at its centre). The target is the matching "
            "window that is ALREADY foreground if any, else the largest match. Answers "
            "focus_before/focus_after/focused plus the usual before/after change verdict; "
            "window: is accepted as the title when title is omitted and the tool focuses it directly."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["title"],
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 200},
                "settle_ms": {"type": "integer", "minimum": 0, "maximum": 2000, "default": 250},
            },
        },
    },
    {
        "name": "move",
        "description": (
            "Move the pointer to capture pixel (x,y) — a HOVER, never a click. The pixel verdict does "
            "NOT apply (screen capture never contains the cursor), so the answer is cursor_before/"
            "cursor_after/moved. MUTATING: counts against the action budget and writes an audit row; "
            "it never focuses a window and ignores window:."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["x", "y"],
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
            },
        },
    },
    {
        "name": "wait",
        "description": (
            "Wait without acting (READ-ONLY: no action budget, no audit row, never takes focus). ms "
            "(0..10000) sleeps that long. Or give window (case-insensitive title substring; also "
            "accepted as the generic window: argument) with timeout_ms: it polls every 150 ms until "
            "that window appears, and foreground:true additionally requires it to be the foreground "
            "window. Pass either ms or window, not both."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "properties": {
                "ms": {"type": "integer", "minimum": 0, "maximum": 10000},
                "timeout_ms": {"type": "integer", "minimum": 100, "maximum": 30000, "default": 10000},
                "foreground": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "control_status",
        "description": (
            "Budget + panic + cursor + foreground + monitors + indicator + audit path. Read-only, "
            "no arguments; the ONLY authoritative budget reading, and the first call when you are "
            "unsure what state the desktop is in."
        ),
        "inputSchema": {"type": _OBJECT, "additionalProperties": False, "properties": {}},
    },
]

# `window:` is accepted by EVERY tool and honoured in exactly ONE place
# (`call_tool`), so adding it here keeps the hand-written schemas from drifting.
# The description is short on purpose: the Code Mode catalog only shows the first
# ~120 characters of a TOOL description, but a property's description is shown in
# the schema, so this text does reach the model.
for _spec in TOOL_SPECS:
    _spec["inputSchema"]["properties"]["window"] = {
        "type": "string",
        "minLength": 1,
        "maxLength": 200,
        "description": "substring of a window title; scopes this call to that window (screenshot crops to it, mutating tools focus it and restore the previous foreground window afterwards)",
    }

# The generic sentence above is true for click/type_text/key/scroll/drag and wrong
# for every tool that must never focus, or that uses the argument as a target
# rather than as a scope.  Each override names what THIS tool does with it.
_WINDOW_DESCRIPTION_OVERRIDES = {
    "screenshot": "crop the screenshot to the largest window whose title contains this substring; reading never takes focus",
    "control_status": "accepted and IGNORED — control_status never focuses or filters anything",
    "list_windows": "an EXTRA case-insensitive title filter, ANDed with pattern; never focuses",
    "wait": "the window to wait for (case-insensitive title substring); it implies the polling path",
    "move": "accepted and IGNORED — move targets x/y and never focuses",
    "focus_window": "used as the target title when title is omitted; this tool focuses that window itself",
}
for _name, _description in _WINDOW_DESCRIPTION_OVERRIDES.items():
    next(_t for _t in TOOL_SPECS if _t["name"] == _name)["inputSchema"]["properties"]["window"]["description"] = _description

# Tools that consume the action budget and write an audit row.  The two new
# read-only tools are in READ_ONLY, not here: they must not count against the
# budget, and a set that includes them would make "mutating" a lie.
# (5 original + focus_window + move = 7.)
MUTATING = {"click", "type_text", "key", "scroll", "drag", "focus_window", "move"}
READ_ONLY = {"screenshot", "control_status", "list_windows", "wait"}

# `window:` is handled in exactly ONE place (`call_tool`).  These tools receive it
# untouched and must never be focused/restored by the generic wrapper.
NO_FOCUS = {"screenshot", "control_status", "list_windows", "wait", "move"}


# =========================================================================
# Argument validation (additionalProperties:false has to be enforced HERE —
# an MCP client forwards whatever the model sent, it does not police it)
# =========================================================================

def validate(schema: dict, value, path: str = "args") -> list[str]:
    errors: list[str] = []
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(value, dict):
            return [f"{path}: expected object"]
        props = schema.get("properties") or {}
        for key in value:
            if schema.get("additionalProperties") is False and key not in props:
                errors.append(f"{path}.{key}: unknown field")
        for key in schema.get("required") or []:
            if key not in value:
                errors.append(f"{path}.{key}: required")
        for key, sub in props.items():
            if key in value:
                errors.extend(validate(sub, value[key], f"{path}.{key}"))
        return errors
    if expected == "array":
        if not isinstance(value, list):
            return [f"{path}: expected array"]
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: needs >= {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: needs <= {schema['maxItems']} items")
        item_schema = schema.get("items")
        if item_schema:
            for i, item in enumerate(value):
                errors.extend(validate(item_schema, item, f"{path}[{i}]"))
        return errors
    if expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return [f"{path}: expected integer"]
    elif expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return [f"{path}: expected number"]
    elif expected == "string":
        if not isinstance(value, str):
            return [f"{path}: expected string"]
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: needs >= {schema['minLength']} chars")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: needs <= {schema['maxLength']} chars")
    elif expected == "boolean":
        if not isinstance(value, bool):
            return [f"{path}: expected boolean"]

    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: must be one of {schema['enum']}")
    if expected in ("integer", "number") and isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: needs >= {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: needs <= {schema['maximum']}")
    return errors


# =========================================================================
# Small image helpers
# =========================================================================

def _resample():
    from PIL import Image

    try:
        return Image.Resampling.LANCZOS
    except AttributeError:  # pragma: no cover
        return Image.LANCZOS


def fit_width(image, max_width: int):
    if image.width <= max_width:
        return image
    ratio = max_width / float(image.width)
    return image.resize((int(max_width), max(1, int(round(image.height * ratio)))), _resample())


def encode_jpeg(image, max_width: int, quality: int = IMAGE_QUALITY, limit: int = IMAGE_MAX_BYTES):
    """Downscale + re-encode until the JPEG fits `limit`. Returns (bytes|None, detail)."""
    img = fit_width(image.convert("RGB"), max_width)
    for q in (quality, 60, 50, 40, 35):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q, optimize=True)
        data = buf.getvalue()
        if len(data) <= limit:
            return data, {"width": img.width, "height": img.height, "quality": q, "bytes": len(data)}
        for width in (960, 800, 640, 480, 320):
            if img.width <= width:
                continue
            smaller = fit_width(img, width)
            small_buf = io.BytesIO()
            smaller.save(small_buf, "JPEG", quality=q, optimize=True)
            small = small_buf.getvalue()
            if len(small) <= limit:
                return small, {"width": smaller.width, "height": smaller.height, "quality": q, "bytes": len(small)}
    return None, {"reason": "could not get under the byte limit even at 320px"}


def _one_line(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _content(payload: dict) -> dict:
    return {"content": [{"type": "text", "text": _one_line(payload)}], "isError": False}


def _resolve_window(name: str, exclude_hwnd: int = 0, exclude_hwnds=None) -> dict:
    """One window for a `window:` argument.  Zero matches is an ANSWER, not a
    crash (the caller gets the title it should re-read); the LARGEST match wins,
    because a dialog's owner is the whole app and the dialog is usually the
    child the caller means.  `exclude_hwnd` / `exclude_hwnds` keep our own overlay
    (all five windows) out of scope: it is visible, and cropping/focusing it would
    be absurd."""
    target = (name or "").strip()
    if not target:
        raise ToolFailure("window-empty: pass a substring of the window title")
    hits = input_mod.find_windows(target, limit=64)
    excluded: set = set()
    if exclude_hwnd:
        excluded.add(int(exclude_hwnd))
    if exclude_hwnds:
        try:
            excluded |= {int(hwnd) for hwnd in exclude_hwnds if hwnd}
        except Exception:
            pass
    if excluded:
        hits = [win for win in hits if int(win.get("hwnd") or 0) not in excluded]
    if not hits:
        raise ToolFailure(
            f"window-not-found: no visible window title contains {target!r}. "
            "Screenshot first and read active_window, or pass a shorter substring."
        )
    return hits[0]


def _active_window() -> dict | None:
    win = input_mod.foreground_window()
    if not win:
        return None
    return {"title": win["title"], "process": win["process"], "rect": win["rect"]}


def _safe_call(fn, *args):
    """(value, error): a read-only probe must not take control_status down."""
    try:
        return fn(*args), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _focus_row(win: dict | None) -> dict | None:
    """The window fields a focus verdict is made of."""
    if not win:
        return None
    return {key: win.get(key) for key in ("hwnd", "title", "process", "pid", "rect")}


def _foreground_summary(win: dict | None) -> dict | None:
    if not win:
        return None
    return {key: win.get(key) for key in ("title", "process", "pid", "rect")}


def _list_row(win: dict, foreground_hwnd: int = 0) -> dict:
    row = _focus_row(win) or {}
    row["foreground"] = int(row.get("hwnd") or 0) == int(foreground_hwnd or 0)
    return row


# =========================================================================
# Server
# =========================================================================

def _stderr_log(message: str) -> None:
    try:
        sys.stderr.write(f"[computeruse] {message}\n")
        sys.stderr.flush()
    except Exception:
        pass


class ComputerUseServer:
    def __init__(
        self,
        budget: int = DEFAULT_BUDGET,
        ttl_days: int = DEFAULT_TTL_DAYS,
        audit_root: str | None = None,
        log=_stderr_log,
        image_ledger: capture.ImageLedger | None = None,
        indicator=_UNSET,
        indicator_mode: str | None = None,
        indicator_sound: str | None = None,
    ):
        self.budget = safety.ActionBudget(budget)
        self.panic = safety.PanicHotkey()
        self.audit = audit_mod.AuditTrail(root=audit_root, ttl_days=ttl_days)
        # Attached images are the only output that costs the CALLER's context again
        # on every later turn, so they carry their own per-process budget. Defaults
        # to the process singleton; a caller (or a test) may hand in a fresh one.
        self.images = image_ledger if image_ledger is not None else capture.image_ledger()
        # The indicator is the "who is driving" courtesy. `indicator` is injectable
        # (a fake in tests, or None to disable it entirely); the default builds the
        # real one, whose panic STATE is read through the callback so it can never
        # become a second copy of safety.PanicHotkey's truth.
        if indicator is _UNSET:
            indicator = indicator_mod.Indicator(
                panic_state=lambda: self.panic.snapshot()["state"],
                panic_armed=lambda: self.panic.snapshot()["armed"],
                panic_toggle=self.panic.toggle,
                hotkey=lambda: self.panic.snapshot()["hotkey"],
                mode=indicator_mode,
                sound=indicator_sound,
            )
        self.indicator = indicator
        self._log = log
        self._started = False

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self._started:
            return
        state = dpi.ensure_dpi_aware()
        self._log(f"start sid={self.audit.sid} dpi_aware={state['dpi_aware']} method={state['method']}")
        if not state["dpi_aware"]:
            self._log(f"WARNING dpi awareness not set: {state['error']}")
        hotkey = self.panic.start()
        if not hotkey["armed"]:
            self._log(f"WARNING panic hotkey not armed: {hotkey['error']}")
        if self.indicator is not None:
            indicator_state = self.indicator.start()
            self._log(
                f"indicator enabled={indicator_state.get('enabled')} mode={indicator_state.get('mode')} "
                f"capture_mode={indicator_state.get('capture_mode')} "
                f"capture_excluded={indicator_state.get('capture_excluded')} "
                f"error={indicator_state.get('error')}"
            )
        self.audit.sweep()
        self._log(f"audit dir={self.audit.action_dir}")
        self._started = True

    def shutdown(self) -> None:
        # The indicator goes first: it draws over the very desktop the audit sweep
        # and the panic teardown are about to touch, and its thread reads panic state.
        if self.indicator is not None:
            try:
                self.indicator.stop()
            except Exception:
                pass
        self.panic.stop()
        sweep = self.audit.sweep()
        snap = self.images.snapshot()
        self._log(
            f"shutdown budget={self.budget.used}/{self.budget.limit} sweep_removed={sweep['removed']} "
            f"images={snap['attached']}/{snap['bytes_sent']}B limit={snap['limit']} "
            f"deduped={snap['deduped']} skipped_budget={snap['skipped_budget']}"
        )
        capture.close()

    # -- capture -----------------------------------------------------------
    def _indicator_capture_mode(self) -> str:
        indicator = self.indicator
        if indicator is None:
            return "off"
        try:
            return str(indicator.snapshot().get("capture_mode") or "unknown")
        except Exception:
            return "unknown"

    def _indicator_timeouts(self) -> int:
        indicator = self.indicator
        if indicator is None:
            return 0
        try:
            return int(indicator.snapshot().get("capture_timeouts") or 0)
        except Exception:
            return 0

    def _shot(self, region=None, display=None):
        """Grab a frame and say whether the indicator could have leaked into it.

        Returns ``(frame, image, clean, reason)``.  ``clean`` is False only in the
        hide fallback when every window could not be verified hidden after one
        retry; ``reason`` is one of ``timeout`` / ``not-running`` / ``error`` so the
        envelope can name the actual cause instead of guessing "timeout".
        """
        indicator = self.indicator
        clean = True
        reason = None
        if indicator is not None and self._indicator_capture_mode() == "hide":
            clean = False
            for _ in range(2):  # first attempt + one retry
                try:
                    if indicator.suspend_capture():
                        clean = True
                        reason = None
                        break
                except Exception:
                    reason = "error"
            if not clean and reason is None:
                try:
                    running = bool(indicator.snapshot().get("running"))
                except Exception:
                    running = False
                reason = "timeout" if running else "not-running"
        try:
            frame = capture.grab(region=region, display=display)
        finally:
            if indicator is not None:
                try:
                    indicator.resume_capture()
                except Exception:
                    pass
        return frame, frame.to_image(), clean, reason

    def _budget_block(self) -> dict:
        return {k: self.budget.snapshot()[k] for k in ("used", "limit", "exhausted")}

    def _hint_user_control(self) -> str:
        """The refusal names the hotkey that ACTUALLY armed (the ladder may have
        fallen back from F12 to F11/F10), never a hard-coded first choice."""
        hotkey = self.panic.snapshot()["hotkey"]
        return (
            f"人类已通过急停热键收回控制权（state=user）。只有人类再按一次 {hotkey} 才能交回；"
            "本工具没有解除参数。"
        )

    def _indicate(self, elevation_xy: tuple[int, int] | None = None) -> None:
        """Show the indicator for the monitor about to receive the action.

        Best-effort by design: the indicator is a courtesy, never a reason an
        injected click fails.  Coordinates prefer the tool's own target
        (`elevation_xy`) and fall back to the live cursor, exactly the two points
        the action itself is anchored to.
        """
        indicator = self.indicator
        if indicator is None:
            return
        try:
            if elevation_xy is not None:
                indicator.pulse(int(elevation_xy[0]), int(elevation_xy[1]))
                return
            cursor = input_mod.cursor_pos()
            indicator.pulse(int(cursor["x"]), int(cursor["y"]))
        except Exception:
            try:
                indicator.pulse()
            except Exception:
                pass

    def _focus_pulse_point(self) -> tuple[int, int] | None:
        """Centre of the FOREGROUND window, for type_text/key.

        Those tools inject into whatever is focused and have no coordinate of their
        own; pulsing at the cursor would light the monitor the mouse happens to be
        on, which may be the wrong screen entirely (m7).
        """
        try:
            rect = (input_mod.foreground_window() or {}).get("rect") or []
            if len(rect) == 4:
                return ((int(rect[0]) + int(rect[2])) // 2, (int(rect[1]) + int(rect[3])) // 2)
        except Exception:
            pass
        return None

    # -- refusals ----------------------------------------------------------
    def _refuse(self, action: str, refused: str, args_echo: dict, hint: str, extra: dict | None = None, redact_from: dict | None = None) -> dict:
        envelope = {
            "ok": False,
            "refused": refused,
            "action": action,
            "action_id": None,
            "args_echo": args_echo,
            "budget": self._budget_block(),
            "hint": hint,
        }
        if extra:
            envelope.update(extra)
        self.audit.append(
            {
                "ts": datetime.now().isoformat(timespec="milliseconds"),
                "action_id": None,
                "action": action,
                "args_echo": audit_mod.redact_args(action, redact_from if redact_from is not None else args_echo),
                "before_sha1": None,
                "after_sha1": None,
                "changed_pixels_pct": None,
                "refused": refused,
                # A refusal answers the model with the live title (it needs it
                # to retry); the ROW keeps only the fingerprint, because that
                # title is the window's content as often as it is its name.
                "focus": audit_mod.redact_focus((extra or {}).get("focus")),
                "duration_ms": 0,
                "budget_used": self.budget.snapshot()["used"],
            }
        )
        return envelope

    # -- the mutating pipeline --------------------------------------------
    def _mutate(
        self,
        *,
        action: str,
        args_echo: dict,
        inject,
        settle_ms: int,
        display: int | None = None,
        region: list[int] | None = None,
        expect_title: str | None = None,
        elevation_xy: tuple[int, int] | None = None,
        pulse_xy: tuple[int, int] | None = None,
        redact_from: dict | None = None,
    ) -> dict:
        started = time.perf_counter()

        # 1) human holds the panic toggle
        if self.panic.state != "ai":
            # The refusal also re-arms the indicator in its amber "you have taken
            # over" state, so the human sees WHY nothing is being injected.
            self._indicate(pulse_xy if pulse_xy is not None else elevation_xy)
            return self._refuse(action, "user-took-control", args_echo, self._hint_user_control(), {"state": self.panic.snapshot()})

        # 2) the input desktop is not ours (UAC / lock screen)
        probe = safety.secure_desktop_probe()
        if probe["active"]:
            return self._refuse(action, "secure-desktop", args_echo, HINT_SECURE, {"detail": probe["reason"]})

        # 3) first frame — as early as the pre-checks allow
        timeouts_before = self._indicator_timeouts()
        first_frame, first_img, first_clean, first_reason = self._shot(region, display)
        if diff.is_black(first_img):
            # A second, frame-based secure-desktop signal. Checked BEFORE the
            # budget is charged so a locked session never burns the user's
            # 200 actions.
            black_probe = safety.secure_desktop_probe(frame_image=first_img)
            if black_probe["active"]:
                return self._refuse(action, "secure-desktop", args_echo, HINT_SECURE, {"detail": black_probe["reason"]})

        # 4) elevated target window
        if elevation_xy is not None:
            elevation = safety.target_elevation(*elevation_xy)
            if elevation["verdict"] == "elevated":
                return self._refuse(
                    action,
                    "needs-elevation",
                    args_echo,
                    HINT_ELEVATION,
                    {"detail": elevation["detail"], "target": elevation["target"]},
                )

        # 5) focus gate — the cheapest way to stop "typed into the wrong window"
        focus = input_mod.foreground_window()
        if expect_title is not None:
            title = (focus or {}).get("title") or ""
            if expect_title.casefold() not in title.casefold():
                return self._refuse(
                    action,
                    "focus-mismatch",
                    args_echo,
                    HINT_FOCUS,
                    {"focus": {"title": title, "process": (focus or {}).get("process")}, "expect_title": expect_title},
                    redact_from=redact_from,
                )

        # 6) the frame the change is measured FROM, plus this desktop's idle
        #    noise floor: two consecutive captures with nothing injected between
        #    them. Sampled per action because a live desktop is never static.
        before_frame, before_img, before_clean, before_reason = self._shot(region, display)
        if first_clean and before_clean:
            baseline = diff.compare(first_img, before_img)
            floor = diff.noise_floor(baseline["changed_pixels_pct"])
        else:
            baseline = {"changed_pixels_pct": None}
            floor = None

        # 7) budget — consumed before the injection, never after
        if not self.budget.try_consume():
            snapshot = self.budget.snapshot()
            return self._refuse(action, "budget-exhausted", args_echo, HINT_BUDGET.format(**snapshot), {"budget": snapshot})

        # 8) inject — with the indicator showing WHERE, on the monitor the action
        #    actually targets (the elevation point when the tool has one, else the
        #    live cursor).
        action_id = self.audit.next_action_id()
        self._indicate(pulse_xy if pulse_xy is not None else elevation_xy)
        injection_error = None
        try:
            inject()
        except Exception as exc:
            injection_error = f"{type(exc).__name__}: {exc}"

        # 9) settle, then the after-frame
        if settle_ms:
            time.sleep(settle_ms / 1000.0)
        after_frame, after_img, after_clean, after_reason = self._shot(region, display)

        clean = first_clean and before_clean and after_clean
        reason = first_reason or before_reason or after_reason
        if clean:
            reason = None
        if clean:
            comparison = diff.compare(before_img, after_img)
            verdict = diff.verdict(comparison["changed_pixels_pct"], floor)
        else:
            # A frame that may contain our own border cannot testify about what
            # changed on the desktop; a numeric verdict here would be a guess.
            comparison = {"changed_pixels_pct": None}
            verdict = "capture-contaminated"

        # The envelope reports THIS action's timeout delta, not the process-wide
        # cumulative count (a previous action's timeout is not this frame's cause).
        capture_timeouts = max(0, self._indicator_timeouts() - timeouts_before) if not clean else 0

        frames = {
            "before": self.audit.save_frame(before_img, action_id, "before"),
            "after": self.audit.save_frame(after_img, action_id, "after"),
        }

        duration_ms = int(round((time.perf_counter() - started) * 1000))
        audit_info = self.audit.append(
            {
                "ts": datetime.now().isoformat(timespec="milliseconds"),
                "action_id": action_id,
                "action": action,
                "args_echo": audit_mod.redact_args(action, redact_from if redact_from is not None else args_echo),
                "before_sha1": before_frame.sha1,
                "after_sha1": after_frame.sha1,
                "changed_pixels_pct": comparison["changed_pixels_pct"],
                "baseline_pct": baseline["changed_pixels_pct"],
                "noise_floor_pct": floor,
                "verdict": verdict,
                "capture_contaminated": not clean,
                "capture_timeouts": capture_timeouts,
                "capture_reason": reason,
                "focus": audit_mod.redact_focus(focus),
                "duration_ms": duration_ms,
                "budget_used": self.budget.snapshot()["used"],
                "frames": frames,
                "injection_error": injection_error,
            }
        )

        envelope = {
            "ok": injection_error is None,
            "action_id": action_id,
            "action": action,
            "args_echo": args_echo,
            "before_sha1": before_frame.sha1,
            "after_sha1": after_frame.sha1,
            "changed_pixels_pct": comparison["changed_pixels_pct"],
            # The verdict's own evidence: what this desktop does when nothing
            # happens, and the bar the change had to clear.
            "baseline_pct": baseline["changed_pixels_pct"],
            "noise_floor_pct": floor,
            "verdict": verdict,
            "capture_contaminated": not clean,
            "capture_timeouts": capture_timeouts,
            "capture_reason": reason,
            "target": {
                "rect": [
                    before_frame.left,
                    before_frame.top,
                    before_frame.left + before_frame.width,
                    before_frame.top + before_frame.height,
                ],
                "display": int(display or 0),
            },
            "focus": {"title": (focus or {}).get("title"), "process": (focus or {}).get("process")},
            "budget": self._budget_block(),
            "settle_ms": settle_ms,
            "duration_ms": duration_ms,
            "audit": audit_info,
            "hint": None,
        }
        if injection_error:
            envelope["ok"] = False
            envelope["injection_error"] = injection_error
            envelope["hint"] = "注入失败，什么都没有发生：" + injection_error
        elif not clean:
            reason_text = {
                "timeout": "hide 模式 suspend 超时",
                "not-running": "指示器线程未运行，窗口无法隐藏",
                "error": "抓屏前隐藏指示器失败",
            }.get(reason, "抓屏前隐藏指示器失败")
            envelope["hint"] = (
                f"本帧可能含指示器边框（{reason_text}；本轮 capture_timeouts={capture_timeouts}），"
                "因此没有给像素 verdict。画面内容仍已落盘；先看 control_status.indicator，"
                "再重试，或用 screenshot 复核。"
            )
        elif verdict == "no-observable-change":
            envelope["hint"] = HINT_NO_CHANGE
        return envelope

    # -- tools -------------------------------------------------------------
    def _attach_key(self, frame, display, max_width: int) -> str:
        """What "the same frame" means: this exact crop, at this exact scale.

        The key deliberately carries the rect rather than just the sha1, because
        two windows showing the same pixels are not the same fact — a global
        last-frame cache would let one window silence another's image.
        """
        return (
            f"{frame.left},{frame.top},{frame.width},{frame.height}"
            f"|display={int(display or 0)}|max_width={int(max_width)}"
        )

    def _screenshot(self, args: dict) -> dict:
        region = args.get("region")
        display = args.get("display")
        include_image = bool(args.get("include_image", False))
        max_width = int(args.get("max_width", 1280))

        timeouts_before = self._indicator_timeouts()
        frame, image, clean, reason = self._shot(region, display)
        action_id = self.audit.next_action_id()
        png_path = self.audit.save_shot(image, action_id)

        thumb_image = fit_width(image, THUMB_MAX_WIDTH)
        thumb_path = self.audit.save_thumb(thumb_image, action_id)

        report = dpi.dpi_report()
        active = _active_window()
        text = {
            "ok": True,
            "path": png_path,
            "sha1": frame.sha1,
            "width": frame.width,
            "height": frame.height,
            "rect": [frame.left, frame.top, frame.left + frame.width, frame.top + frame.height],
            "scale": report["scale"],
            "dpi": report["dpi"],
            "virtual_screen": capture.virtual_screen(),
            "active_window": active,
            "cursor": input_mod.cursor_pos(),
            "thumb": {"path": thumb_path, "width": thumb_image.width, "height": thumb_image.height} if thumb_path else None,
            "display": int(display or 0),
        }

        if diff.is_black(image):
            # Never let a black frame read as "the window was empty": say which
            # mechanism is responsible.
            probe = safety.secure_desktop_probe(frame_image=image)
            text["blank"] = True
            text["blank_reason"] = (
                f"整帧全黑，且安全桌面探测命中（{probe['reason']}）：抓屏到不了那个桌面。"
                if probe["active"]
                else "整帧全黑，但安全桌面探测未命中：会话可能已锁定，或该显示器关闭。"
            )
        if not clean:
            capture_timeouts = max(0, self._indicator_timeouts() - timeouts_before)
            reason_text = {
                "timeout": "hide 模式 suspend 超时",
                "not-running": "指示器线程未运行，窗口无法隐藏",
                "error": "抓屏前隐藏指示器失败",
            }.get(reason, "抓屏前隐藏指示器失败")
            text["capture_contaminated"] = True
            text["capture_timeouts"] = capture_timeouts
            text["capture_reason"] = reason
            text["capture_note"] = (
                f"本帧可能含指示器边框（{reason_text}；本轮 capture_timeouts={capture_timeouts}）："
                "解读画面时先排除边框；这不是“屏幕本来如此”。可重试，或先看 control_status.indicator。"
            )

        # Read-only is not unaudited: the tool that can put a whole screen on
        # disk writes a row like every mutating tool.  The row names its files
        # RELATIVE to the audit dir (an absolute path would name the user's
        # folders for no reviewer benefit), never carries the decoded image, and
        # fingerprints the window title like every other row.
        audit_info = self.audit.append(
            {
                "ts": datetime.now().isoformat(timespec="milliseconds"),
                "action_id": action_id,
                "action": "screenshot",
                "args_echo": audit_mod.redact_args(
                    "screenshot",
                    {"region": region, "display": display, "include_image": include_image, "max_width": max_width},
                ),
                "sha1": frame.sha1,
                "width": frame.width,
                "height": frame.height,
                "rect": [frame.left, frame.top, frame.left + frame.width, frame.top + frame.height],
                "display": int(display or 0),
                "scale": report["scale"],
                "dpi": report["dpi"],
                "shot": f"shots/{action_id}.png" if png_path else None,
                "thumb": f"shots/{action_id}-thumb.jpg" if thumb_path else None,
                "blank": bool(text.get("blank", False)),
                "capture_contaminated": not clean,
                "capture_reason": reason,
                "active_window": audit_mod.redact_focus(active),
                "budget_used": self.budget.snapshot()["used"],
            }
        )
        text["audit"] = audit_info

        content = [{"type": "text", "text": _one_line(text)}]
        if include_image:
            key = self._attach_key(frame, display, max_width)
            if self.images.is_repeat(key, frame.sha1):
                # Nothing was encoded and nothing rides the reply, so NOTHING is
                # charged: the budget counts bytes the model actually received.
                self.images.note_deduped()
                text["image_omitted"] = note_repeat_frame(frame.sha1)
                text["image_omitted_reason"] = "repeat-frame"
            else:
                data, detail = encode_jpeg(image, max_width)
                if data is None:
                    text["image_omitted"] = f"超过 {IMAGE_MAX_BYTES} 字节，用 read 打开 thumb 路径"
                    text["image_omitted_reason"] = "too-large"
                elif not self.images.affordable(len(data)):
                    self.images.note_budget_skip()
                    text["image_omitted"] = note_image_budget(self.images, len(data))
                    text["image_omitted_reason"] = "budget"
                else:
                    self.images.note_attached(key, frame.sha1, len(data))
                    text["image"] = detail
                    content.append({"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/jpeg"})
            content[0]["text"] = _one_line(text)
        return {"content": content, "isError": False}

    def _audit_usage(self) -> dict:
        """`AuditTrail.usage()` — consumed defensively, because this reply is the only
        authoritative budget reading and it must not fail over another module's API.

        `usage()` is owned by audit.py (keys: bytes / cap_bytes / ttl_days /
        evicted_runs / evicted_bytes).  Where it is missing, throws, or answers with
        something that is not an object, the line says `audit usage: unavailable`
        and carries the reason: control_status never raises, and an absent number is
        never printed as a zero.
        """
        keys = ("bytes", "cap_bytes", "ttl_days", "evicted_runs", "evicted_bytes")
        try:
            fn = getattr(self.audit, "usage", None)
            if not callable(fn):
                return {"available": False, "note": "audit usage: unavailable（AuditTrail 没有 usage()）"}
            raw = fn()
        except Exception as exc:  # a throwing sibling cannot take the read-only tool down
            return {"available": False, "note": f"audit usage: unavailable（usage() 抛出 {type(exc).__name__}）"}
        if not isinstance(raw, dict):
            return {"available": False, "note": "audit usage: unavailable（usage() 没有返回对象）"}
        out: dict = {"available": True}
        for key in keys:
            value = raw.get(key)
            ok_number = isinstance(value, (int, float)) and not isinstance(value, bool)
            out[key] = int(value) if ok_number else None
        return out

    def _control_status(self, _args: dict) -> dict:
        report = dpi.dpi_report()
        probe = safety.secure_desktop_probe()
        budget = self.budget.snapshot()
        panic = self.panic.snapshot()
        if panic["state"] != "ai":
            verdict = "user-took-control"
        elif budget["exhausted"]:
            verdict = "budget-exhausted"
        else:
            verdict = "ready"
        import mss
        from PIL import __version__ as pillow_version

        cursor, cursor_error = _safe_call(input_mod.cursor_pos)
        foreground, foreground_error = _safe_call(input_mod.foreground_window)
        monitors, monitors_error = _safe_call(capture.monitors)
        probe_errors = {
            name: error
            for name, error in (
                ("cursor", cursor_error),
                ("foreground", foreground_error),
                ("monitors", monitors_error),
            )
            if error
        }

        text = {
            "ok": True,
            "state": panic["state"],
            "verdict": verdict,
            "panic_hotkey": panic["hotkey"],
            "panic_armed": panic["armed"],
            "panic_count": panic["panic_count"],
            "panic_error": panic["error"],
            "budget": budget,
            # 附图治理的权威读数：发过几张 / 多少字节 / 上限 / 被去重几次 / 被预算挡下几次。
            "image_attachments": self.images.snapshot(),
            "indicator": self.indicator.snapshot() if self.indicator is not None else None,
            # The live desktop, read-only: where the pointer is, what owns the
            # foreground, and the monitor geometry presentation uses.
            "cursor": cursor,
            "foreground": _foreground_summary(foreground),
            "monitors": monitors,
            "audit_dir": str(self.audit.action_dir),
            "audit_bytes": self.audit.total_bytes(),
            "audit_usage": self._audit_usage(),
            "last_sweep": self.audit.last_sweep,
            "secure_desktop": probe["active"],
            "runtime": {
                "python": platform.python_version(),
                "mss": getattr(mss, "__version__", "unknown"),
                "pillow": pillow_version,
                "dpi_aware": report["dpi_aware"],
                "dpi": report["dpi"],
                "scale": report["scale"],
                "dpi_method": report["method"],
            },
            "session": self.audit.sid,
            "version": __version__,
        }
        if probe_errors:
            text["probe_errors"] = probe_errors
        return {"content": [{"type": "text", "text": _one_line(text)}], "isError": False}

    # -- the extended tool surface -----------------------------------------
    def _own_indicator_hwnds(self) -> set[int]:
        """Every HWND of our own overlay — all five, not just the top band."""
        indicator = self.indicator
        if indicator is None:
            return set()
        handles = None
        try:
            value = getattr(indicator, "window_handles", None)
            handles = value() if callable(value) else value
        except Exception:
            handles = None
        if handles:
            try:
                return {int(hwnd) for hwnd in handles if hwnd}
            except Exception:
                pass
        try:
            hwnd = int(getattr(indicator, "window_handle", 0) or 0)
            return {hwnd} if hwnd else set()
        except Exception:
            return set()

    def _list_windows(self, args: dict) -> dict:
        limit = int(args.get("limit", 8))
        filters: list[str] = []
        for key in ("pattern", "window"):
            raw = args.get(key)
            if raw is not None and str(raw).strip():
                filters.append(str(raw).strip().lower())
        if filters:
            # find_windows takes one needle; a second substring is ANDed on the
            # same enumeration so `window:` is an extra filter, never a focus.
            rows = input_mod.find_windows(filters[0], limit=64)
        else:
            rows = input_mod.visible_windows(limit=64)
        rows = [win for win in rows if all(needle in (win.get("title") or "").lower() for needle in filters)]
        own = self._own_indicator_hwnds()
        if own:
            rows = [win for win in rows if int(win.get("hwnd") or 0) not in own]
        foreground = input_mod.foreground_window()
        fg_hwnd = int((foreground or {}).get("hwnd") or 0)
        windows = [_list_row(win, fg_hwnd) for win in rows[:limit]]
        text = {
            "ok": True,
            "count": len(windows),
            "filters": filters,
            "foreground": _foreground_summary(foreground),
            "windows": windows,
        }
        return {"content": [{"type": "text", "text": _one_line(text)}], "isError": False}

    def _focus_window(self, args: dict) -> dict:
        title = str(args["title"])
        settle_ms = int(args.get("settle_ms", 250))
        own = self._own_indicator_hwnds()
        foreground_before = input_mod.foreground_window()
        fg_hwnd = int((foreground_before or {}).get("hwnd") or 0)
        # Foreground FIRST — even a small foreground window that the top-8 match
        # list would not contain is still the right target.  Then largest match.
        if (
            foreground_before
            and title.casefold() in (foreground_before.get("title") or "").casefold()
            and fg_hwnd not in own
        ):
            target = foreground_before
        else:
            matches = [
                win
                for win in input_mod.find_windows(title, limit=64)
                if int(win.get("hwnd") or 0) not in own
            ]
            if not matches:
                raise ToolFailure(
                    f"window-not-found: no visible window title contains {title!r}. "
                    "Call list_windows first and pass a substring of a live title."
                )
            target = matches[0]
        rect = target.get("rect") or [0, 0, 0, 0]
        center = ((int(rect[0]) + int(rect[2])) // 2, (int(rect[1]) + int(rect[3])) // 2)
        envelope = self._mutate(
            action="focus_window",
            args_echo={"title": title, "hwnd": int(target.get("hwnd") or 0)},
            inject=lambda: input_mod.focus_window(int(target["hwnd"])),
            settle_ms=settle_ms,
            elevation_xy=center,
            redact_from=args,
        )
        foreground_after = input_mod.foreground_window()
        envelope["window"] = _focus_row(target)
        envelope["focus_before"] = _focus_row(foreground_before)
        envelope["focus_after"] = _focus_row(foreground_after)
        envelope["focused"] = bool(
            foreground_after
            and int(foreground_after.get("hwnd") or 0) == int(target.get("hwnd") or 0)
        )
        if not envelope["focused"] and not envelope.get("injection_error"):
            envelope["hint"] = (
                "focus_window 返回后前台仍是另一个窗口（focused=false）：目标可能拒绝激活，"
                "或用户在动作期间切换了焦点。用 control_status.foreground 复核，不要假定已聚焦。"
            )
        return {"content": [{"type": "text", "text": _one_line(envelope)}], "isError": False}

    def _move(self, args: dict) -> dict:
        """Pointer hover: panic/secure-desktop pre-checks + budget, no pixel verdict."""
        x, y = int(args["x"]), int(args["y"])
        args_echo = {"x": x, "y": y}
        if self.panic.state != "ai":
            self._indicate((x, y))
            return _content(
                self._refuse("move", "user-took-control", args_echo, self._hint_user_control(), {"state": self.panic.snapshot()})
            )
        probe = safety.secure_desktop_probe()
        if probe["active"]:
            return _content(
                self._refuse("move", "secure-desktop", args_echo, HINT_SECURE, {"detail": probe["reason"]})
            )
        if not self.budget.try_consume():
            snapshot = self.budget.snapshot()
            return _content(
                self._refuse("move", "budget-exhausted", args_echo, HINT_BUDGET.format(**snapshot), {"budget": snapshot})
            )

        started = time.perf_counter()
        action_id = self.audit.next_action_id()
        self._indicate((x, y))
        cursor_before = input_mod.cursor_pos()
        injection_error = None
        try:
            input_mod.move_to(x, y)
        except Exception as exc:
            injection_error = f"{type(exc).__name__}: {exc}"
        cursor_after = input_mod.cursor_pos()
        moved = (int(cursor_before.get("x", 0)), int(cursor_before.get("y", 0))) != (
            int(cursor_after.get("x", 0)),
            int(cursor_after.get("y", 0)),
        )
        duration_ms = int(round((time.perf_counter() - started) * 1000))
        audit_info = self.audit.append(
            {
                "ts": datetime.now().isoformat(timespec="milliseconds"),
                "action_id": action_id,
                "action": "move",
                "args_echo": audit_mod.redact_args("move", args_echo),
                "cursor_before": cursor_before,
                "cursor_after": cursor_after,
                "moved": moved,
                "duration_ms": duration_ms,
                "budget_used": self.budget.snapshot()["used"],
                "injection_error": injection_error,
            }
        )
        envelope = {
            "ok": injection_error is None,
            "action_id": action_id,
            "action": "move",
            "args_echo": args_echo,
            "cursor_before": cursor_before,
            "cursor_after": cursor_after,
            "moved": moved,
            "budget": self._budget_block(),
            "duration_ms": duration_ms,
            "audit": audit_info,
            "hint": None,
        }
        if injection_error:
            envelope["ok"] = False
            envelope["injection_error"] = injection_error
            envelope["hint"] = "注入失败，光标没有移动：" + injection_error
        elif not moved:
            envelope["hint"] = "光标已在目标位置，或系统没有移动它。光标移动没有像素 verdict；这不是失败。"
        return _content(envelope)

    def _wait(self, args: dict) -> dict:
        has_ms = args.get("ms") is not None
        window = args.get("window")
        if has_ms and window:
            raise ToolFailure("args: pass either ms or window (with timeout_ms), not both")
        if has_ms:
            ms = int(args["ms"])
            started = time.perf_counter()
            if ms:
                time.sleep(ms / 1000.0)
            waited = int(round((time.perf_counter() - started) * 1000))
            text = {"ok": True, "mode": "sleep", "requested_ms": ms, "waited_ms": waited}
            return {"content": [{"type": "text", "text": _one_line(text)}], "isError": False}
        if not window:
            raise ToolFailure("args: pass ms (0..10000), or window (substring) with optional timeout_ms")

        pattern = str(window)
        timeout_ms = int(args.get("timeout_ms", 10000))
        require_foreground = bool(args.get("foreground", False))
        own = self._own_indicator_hwnds()
        started = time.monotonic()
        deadline = started + timeout_ms / 1000.0
        polls = 0
        hit = None
        while True:
            polls += 1
            matches = [
                win
                for win in input_mod.find_windows(pattern, limit=64)
                if int(win.get("hwnd") or 0) not in own
            ]
            if require_foreground:
                foreground = input_mod.foreground_window()
                fg_hwnd = int((foreground or {}).get("hwnd") or 0)
                hit = next(
                    (win for win in matches if fg_hwnd and int(win.get("hwnd") or 0) == fg_hwnd),
                    None,
                )
                # The foreground window may be outside find_windows' area cap;
                # its own title still satisfies "appeared AND is foreground".
                if (
                    hit is None
                    and foreground
                    and fg_hwnd not in own
                    and pattern.casefold() in (foreground.get("title") or "").casefold()
                ):
                    hit = foreground
            else:
                hit = matches[0] if matches else None
            now = time.monotonic()
            if hit is not None or now >= deadline:
                break
            time.sleep(min(0.15, max(0.0, deadline - now)))

        waited = int(round((time.monotonic() - started) * 1000))
        foreground_now = input_mod.foreground_window()
        text = {
            "ok": True,
            "mode": "window",
            "found": hit is not None,
            "pattern": pattern,
            "waited_ms": max(0, waited),
            "polls": polls,
            "timeout_ms": timeout_ms,
            "foreground_required": require_foreground,
            "window": _list_row(hit, int((foreground_now or {}).get("hwnd") or 0)) if hit else None,
        }
        if hit is None:
            text["hint"] = "这段时间里没有等到匹配窗口；可以调大 timeout_ms，这不是错误。"
        return {"content": [{"type": "text", "text": _one_line(text)}], "isError": False}

    def call_tool(self, name: str, args: dict) -> dict:
        """WINDOW SCOPE — the one place `window:` is honoured.

        The default semantic is "this call is about that window": focus it, run the
        tool, then put the previous foreground window back.  Three deliberate
        exceptions keep the same argument from causing the wrong action:

        * ``screenshot`` CROPS to the window instead of focusing it;
        * ``NO_FOCUS`` tools (control_status / list_windows / wait / move) receive
          ``window:`` untouched — as a filter, a wait target, or not at all — and
          are never focused;
        * ``focus_window`` uses ``window:`` as its title (when ``title`` is absent)
          and does the focusing itself; the generic focus-then-restore wrapper
          would immediately undo it.
        """
        if not isinstance(args, dict) or not args.get("window"):
            return self._dispatch_tool(name, args)
        window = str(args["window"])
        rest = {k: v for k, v in args.items() if k != "window"}
        if name == "screenshot":
            target = _resolve_window(window, exclude_hwnds=self._own_indicator_hwnds())
            rest["region"] = target["rect"]
            rest.pop("display", None)
            return self._dispatch_tool(name, rest)
        if name == "focus_window":
            rest.setdefault("title", window)
            return self._dispatch_tool(name, rest)
        if name in NO_FOCUS:
            return self._dispatch_tool(name, args)
        target = _resolve_window(window, exclude_hwnds=self._own_indicator_hwnds())
        previous = input_mod.foreground_window()
        input_mod.focus_window(int(target["hwnd"]))
        try:
            return self._dispatch_tool(name, rest)
        finally:
            # Best effort, and deliberately not an error path: if the user
            # grabbed the mouse mid-call we do not fight them for the focus.
            if previous and previous.get("hwnd"):
                input_mod.focus_window(int(previous["hwnd"]))

    def _dispatch_tool(self, name: str, args: dict) -> dict:
        spec = next((t for t in TOOL_SPECS if t["name"] == name), None)
        if spec is None:
            raise ToolFailure(f"unknown tool: {name}")
        # The contract table is production code, not a test-only list: every tool
        # must be classified as budget-consuming or read-only.
        assert name in MUTATING or name in READ_ONLY, f"{name} is missing from the tool contract sets"
        errors = validate(spec["inputSchema"], args)
        if errors:
            raise ToolFailure("; ".join(errors))

        self.start()

        if name == "screenshot":
            return self._screenshot(args)
        if name == "control_status":
            return self._control_status(args)
        if name == "list_windows":
            return self._list_windows(args)
        if name == "wait":
            return self._wait(args)
        if name == "move":
            return self._move(args)
        if name == "focus_window":
            return self._focus_window(args)

        settle_ms = int(args.get("settle_ms", 250))
        if name == "click":
            x, y = int(args["x"]), int(args["y"])
            button = args.get("button", "left")
            clicks = int(args.get("clicks", 1))
            modifiers: list[str] = []
            for raw in args.get("modifiers") or []:
                key = str(raw).strip().lower()
                if key not in modifiers:
                    modifiers.append(key)
            envelope = self._mutate(
                action="click",
                args_echo={"x": x, "y": y, "button": button, "clicks": clicks, "modifiers": modifiers},
                inject=lambda: input_mod.click(x, y, button, clicks, modifiers),
                settle_ms=settle_ms,
                elevation_xy=(x, y),
                redact_from=args,
            )
        elif name == "type_text":
            text_value = args["text"]
            expect = args["expect_title"]
            interval = int(args.get("interval_ms", 0))
            delivery: dict = {}
            envelope = self._mutate(
                action="type_text",
                # The text itself is never echoed: it is a password as often as
                # it is prose, and 4000 chars of it would also be a token bomb.
                args_echo={"text_len": len(text_value), "expect_title": expect, "interval_ms": interval},
                inject=lambda: delivery.update(input_mod.type_text_focused(text_value, interval)),
                settle_ms=settle_ms,
                expect_title=expect,
                pulse_xy=self._focus_pulse_point(),
                redact_from=args,
            )
            # Which delivery path actually ran, and into what. "typed" without
            # this is the unverifiable claim this package exists to avoid.
            if delivery:
                envelope["delivery"] = delivery
            return {"content": [{"type": "text", "text": _one_line(envelope)}], "isError": False}
        elif name == "key":
            keys = args["keys"]
            expect = args["expect_title"]
            repeat = int(args.get("repeat", 1))
            input_mod.vk_for(keys.split("+")[-1].strip() or keys)  # fail fast on an unknown key name
            envelope = self._mutate(
                action="key",
                args_echo={"keys": keys, "expect_title": expect, "repeat": repeat},
                inject=lambda: input_mod.press(keys, repeat),
                settle_ms=settle_ms,
                expect_title=expect,
                pulse_xy=self._focus_pulse_point(),
                redact_from=args,
            )
        elif name == "scroll":
            x, y = int(args["x"]), int(args["y"])
            delta = int(args["delta"])
            horizontal = bool(args.get("horizontal", False))
            envelope = self._mutate(
                action="scroll",
                args_echo={"x": x, "y": y, "delta": delta, "horizontal": horizontal},
                inject=lambda: input_mod.scroll(x, y, delta, horizontal),
                settle_ms=settle_ms,
                elevation_xy=(x, y),
                redact_from=args,
            )
        elif name == "drag":
            frm = [int(v) for v in args["from"]]
            to = [int(v) for v in args["to"]]
            duration = int(args.get("duration_ms", 300))
            button = args.get("button", "left")
            envelope = self._mutate(
                action="drag",
                args_echo={"from": frm, "to": to, "duration_ms": duration, "button": button},
                inject=lambda: input_mod.drag((frm[0], frm[1]), (to[0], to[1]), duration, button),
                settle_ms=settle_ms,
                elevation_xy=(frm[0], frm[1]),
                redact_from=args,
            )
        else:  # pragma: no cover - the shared _mutate block and TOOL_SPECS are kept in sync
            raise ToolFailure(f"unhandled tool: {name}")

        return {"content": [{"type": "text", "text": _one_line(envelope)}], "isError": False}

    # -- JSON-RPC ----------------------------------------------------------
    def handle(self, message: dict) -> dict | None:
        if not isinstance(message, dict):
            return _error_response(None, -32600, "invalid request: not an object")
        method = message.get("method")
        request_id = message.get("id")
        is_notification = "id" not in message
        params = message.get("params") or {}

        if is_notification:
            # notifications/initialized, notifications/cancelled, ... : never answered
            return None

        try:
            if method == "initialize":
                params = params if isinstance(params, dict) else {}
                client = params.get("clientInfo") or {}
                self._log(f"initialize client={client.get('name')} version={client.get('version')} protocol={params.get('protocolVersion')}")
                wanted = params.get("protocolVersion")
                protocol = wanted if wanted in PROTOCOL_VERSIONS else NEWEST_PROTOCOL
                return _result(
                    request_id,
                    {
                        "protocolVersion": protocol,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": SERVER_NAME, "version": __version__},
                        "instructions": (
                            "11 tools, all under tools['computeruse']. Start with screenshot(): it returns "
                            "the PNG path, sha1 and the active window, and ITS pixel space is the coordinate "
                            "space for click / scroll / drag. type_text and key REQUIRE expect_title (a "
                            "substring of the foreground window title) — a mismatch refuses and types "
                            "nothing. Every mutating call answers verdict 'changed', "
                            "'no-observable-change', or 'capture-contaminated'; the second means the screen "
                            "did not move (not a failure), and the third means the indicator could not be "
                            "verified hidden so no pixel verdict is given (read capture_reason/capture_timeouts "
                            "and retry). include_image:true "
                            "attaches a JPEG that is re-sent on every later turn — use it only when you must "
                            "SEE the layout; a frame identical to the one just attached is not attached twice, "
                            "and attachments share a per-process byte budget (CU_IMAGE_BUDGET_BYTES). When the "
                            "reply carries no image it names which rule stopped it — read path + sha1 instead of "
                            "assuming a blank screen. control_status() reports the action budget (200 mutating "
                            "actions per process), the attached-image counters, the panic state and the audit path."
                        ),
                    },
                )
            if method == "ping":
                return _result(request_id, {})
            if method == "tools/list":
                return _result(request_id, {"tools": TOOL_SPECS})
            if method == "tools/call":
                if not isinstance(params, dict):
                    return _error_response(request_id, -32602, "invalid params")
                name = params.get("name")
                arguments = params.get("arguments") or {}
                if not isinstance(name, str):
                    return _error_response(request_id, -32602, "params.name must be a string")
                if not isinstance(arguments, dict):
                    return _error_response(request_id, -32602, "params.arguments must be an object")
                try:
                    result = self.call_tool(name, arguments)
                except ToolFailure as exc:
                    return _result(
                        request_id, {"content": [{"type": "text", "text": f"error: {exc}"}], "isError": True}
                    )
                return _result(request_id, result)
            if method in ("resources/list", "prompts/list", "resources/templates/list"):
                return _error_response(request_id, -32601, f"method not supported: {method}")
            return _error_response(request_id, -32601, f"method not found: {method}")
        except ToolFailure as exc:
            return _error_response(request_id, -32603, str(exc))
        except Exception as exc:  # never let one bad call take the server down
            self._log(f"unhandled error in {method}: {type(exc).__name__}: {exc}")
            self._log(traceback.format_exc())
            return _error_response(request_id, -32603, f"{type(exc).__name__}: {exc}")


def _result(request_id, result) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error_response(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def serve(server: ComputerUseServer, stdin=None, stdout=None) -> int:
    """Read newline-delimited JSON-RPC from stdin, answer on stdout."""
    in_stream = stdin if stdin is not None else getattr(sys.stdin, "buffer", None)
    out_stream = stdout if stdout is not None else getattr(sys.stdout, "buffer", None)
    if in_stream is None or out_stream is None:
        raise SystemExit("computeruse: stdio is not available")

    # Any stray print from a dependency must not corrupt the protocol stream.
    try:
        sys.stdout = sys.stderr
    except Exception:
        pass

    while True:
        raw = in_stream.readline()
        if not raw:  # EOF on both bytes and text streams
            break
        line = raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            response = _error_response(None, -32700, f"parse error: {exc}")
        else:
            try:
                response = server.handle(message)
            except Exception as exc:  # handle() is defensive; this is belt and braces
                server._log(f"handle() raised {type(exc).__name__}: {exc}")
                response = _error_response(message.get("id") if isinstance(message, dict) else None, -32603, str(exc))
        if response is None:
            continue
        out_stream.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
        out_stream.flush()
    return 0
