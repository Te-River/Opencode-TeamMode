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
import hashlib
import io
import json
import os
import platform
import copy
import sys
import threading
import time
import traceback
from datetime import datetime

from . import SERVER_NAME, __version__, audit as audit_mod, capture, capture_backend as capture_backend_mod, confirmation as confirmation_mod, diff, dpi, indicator as indicator_mod, input as input_mod, native_input, postcondition as postcondition_mod, risk as risk_mod, safety, session as session_mod, uia as uia_mod, winevent as winevent_mod, workspace as workspace_mod

DEFAULT_BUDGET = 0
DEFAULT_TTL_DAYS = 7
# Poll interval of the CU_WORKSPACE_IDLE_S timer (seconds).
WORKSPACE_IDLE_POLL_S = 0.05

# `--fast` rolling baseline: reuse the previous action's after frame as this
# action's before frame ONLY when every condition still holds and it is fresh.
FAST_BASELINE_MAX_AGE_S = 2.0
SHARED_MODE_WARNING = (
    "shared mode (--shared / CU_SHARED=1): the controller mutex is bypassed — "
    "concurrent instances can interleave actions and pollute pixel verdict evidence; "
    "reserved-hotkey injection is still filtered by LLKHF_INJECTED"
)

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
HINT_COORD_BASIS_MISSING = (
    "coord_space='image' 需要该目标最近一次成功附图的基准：先 screenshot(include_image=true)"
    "（目标是窗口就传同一个 window:），再传刚看到的那张图上的像素坐标；或改用 coord_space='capture'。"
)
HINT_OCCLUDED_TARGET = (
    "目标窗口被更高 Z 序窗口遮挡（occluded-target-window）：这帧像素不能证明窗口内容的变化。"
    "用 screenshot(window=…, capture_backend='print-window') 重读画面，或依据 inspect 的 UIA 树判断结果。"
)
HINT_TARGET_NOT_VISIBLE = (
    "目标窗口当前不可见或已最小化（target-not-visible）：这帧像素不能证明窗口的内容或变化。"
    "先恢复/显示窗口（focus_window 或 wait window=…），或用 "
    "screenshot(window=…, capture_backend='print-window') 重读画面。"
)
HINT_OCCLUSION_UNKNOWN = (
    "无法判定目标窗口是否被遮挡（occlusion-unknown）：没有给像素 verdict。"
    "用 screenshot(window=…, capture_backend='print-window') 重读画面，"
    "或依据 inspect 的 UIA 树判断结果。"
)
HINT_BUDGET = (
    "The human-configured mutating-action budget is exhausted ({used}/{limit}). "
    "Read-only tools still work, and there is no reset in this process: the human must "
    "adjust --budget or restart this MCP server."
)
HINT_NOT_STARTED = "Call start() before any computeruse tool; stop() is always allowed."
HINT_WORKSPACE_NOT_ACTIVE = (
    "The active virtual desktop is not this session's bound agent desktop (or its id could not "
    "be read): nothing was done. workspace(action='enter') switches back to the bound desktop, "
    "workspace(action='status') is a read-only look, workspace(action='leave') returns to the "
    "user desktop, and stop() is never blocked."
)
HINT_WORKSPACE_UNAVAILABLE = (
    "The virtual desktop workspace is not available here (Windows-only COM "
    "IVirtualDesktopManager or COM initialisation failed, or workspace(enter) was called in a "
    "session that is not CU_EXECUTION_MODE=virtual-desktop): nothing was changed; continue on "
    "the current desktop."
)
HINT_WORKSPACE_UNVERIFIED = (
    "The virtual desktop switch could not be verified (the active desktop id was not readable "
    "back): nothing is assumed about where the desktop went; call workspace(action='status'), "
    "or stop() / start() to recover from an orphan workspace desktop."
)
HINT_WORKSPACE_SWITCH_FAILED = (
    "The virtual desktop switch did not reach the target desktop within the hotkey step limit "
    "(Win+Ctrl+D / Win+Ctrl+Right, at most 12 steps; a third-party shortcut may conflict): check "
    "workspace(action='status') and retry."
)
HINT_WORKSPACE_ERROR = (
    "The virtual desktop operation raised an error; nothing else was changed. Check "
    "workspace(action='status') and continue on the current desktop."
)
HINT_RESERVED_HOTKEY = (
    "This key combination is reserved for the human (panic ladder / confirmation / hand-off). "
    "Nothing was injected and the action budget was not charged; call stop(reason='need_human') "
    "if the human needs to take over."
)
HINT_HANDOFF = "Human is operating inside the parallel session. Do not retry mutating calls; wait for hand-back or ask the user."
HINT_OBSERVER = (
    "This session is an observer: another process holds the controller lease. "
    "Read-only tools and dry_run previews are allowed; a mutating call needs the controller."
)
HINT_FILTER = (
    "The session screen filter could not be enabled or could not prove it stays out of AI captures, "
    "and the fail-closed setting is on. The session was rolled back to IDLE; nothing is armed. "
    "The human can set CU_SCREEN_FILTER_FAIL_CLOSED=0 to allow a filter-less session, or CU_SCREEN_FILTER=off."
)
HINT_SENSITIVE_TARGET = (
    "The foreground window is a terminal; typing into a terminal is refused unless the human sets "
    "CU_ALLOW_TERMINAL_TYPING=1. Call stop(reason=\"need_human\") if that step needs the human."
)
HINT_FOCUS = (
    "焦点窗口标题不含 expect_title，未注入任何输入。先 screenshot 读 active_window.title，"
    "再把它的子串作为 expect_title 重试。"
)
HINT_ELEVATION = "目标窗口的完整性级别高于本进程，注入不会落地。请人类接管，或换一个非提权目标。"
HINT_PASSWORD_TARGET = (
    "Password fields are never scripted through set_value: ask the human to type it and hand over "
    "with stop(reason=\"need_human\")."
)
HINT_ELEMENT_STALE = (
    "The tree changed and the ref's RuntimeId is gone (a same ControlType/AutomationId candidate would "
    "have to be relocated): call inspect again and use the fresh ref — do not act on a look-alike."
)
HINT_ELEMENT_NOT_FOUND = "The ref no longer resolves to a live element: call inspect again to refresh refs."
HINT_ELEMENT_DISABLED = "The target element is disabled right now (IsEnabled=false); nothing was done."
HINT_ELEMENT_OCCLUDED = (
    "The element's centre point is covered by another window (WindowFromPoint is not the target window); "
    "nothing was clicked. Restore/focus the target window or use method='pattern'."
)
HINT_ELEMENT_OFFSCREEN = (
    "The target element is offscreen and could not be scrolled into view; nothing was clicked. "
    "Scroll/expand its container and inspect again."
)
HINT_UIA_WINDOW_MISMATCH = (
    "The ref belongs to a different window than the window: argument named. Call inspect for that window "
    "or drop window:."
)
HINT_SECURE = "UAC/锁屏安全桌面正开着：只有 Windows 进程能访问它，抓屏与注入都到不了。只能由人类回答。"
HINT_USER_INPUT_BUSY = (
    "Human physical input is active (typing / mouse button down) and the yield wait timed out: "
    "nothing was injected and the budget was not charged. Wait a moment before retrying, or use the "
    "background UIA tools (click_element pattern / set_value) instead of foreground SendInput."
)
HINT_USER_INTERRUPTED = (
    "A physical human key press or click was detected after this action started: the remaining "
    "input was stopped immediately (interrupted:'user-input'; nothing further was delivered). "
    "Read chars_sent_before_interrupt and check the result before retrying."
)
HINT_STOP_INTERRUPTED = (
    "stop() was called while this action was still delivering input: the remaining input was "
    "stopped immediately (interrupted:'stop', not a human key press). "
    "Read chars_sent_before_interrupt and re-check the target state before doing anything else."
)
HINT_SETTLE_INTERRUPTED = (
    "stop() woke the settle wait before settle_ms elapsed: the action WAS injected, but the "
    "after frame may still be mid-animation, so no pixel verdict is given "
    "(settle_interrupted:true; verify with screenshot)."
)
HINT_APP_NOT_ALLOWED = (
    "The target process is not allowed by the human's CU_APP_ALLOWLIST / CU_APP_DENYLIST "
    "(sensitive-target, reason=app-not-allowed); nothing was injected. Ask the human to allow it "
    "or call stop(reason=\"need_human\")."
)
HUMAN_YIELD_HOOK_WARNING = "human-yield hook unavailable"
YIELD_POLL_S = 0.03

# P3-B server-side risk grading: every `sensitive` refusal points at the human.
SENSITIVE_HANDOFF_NOTE = (
    " 请人类接管该步骤，或调用 stop(reason=\"need_human\") 交还控制权；"
    "sensitive 动作不会被确认热键放行。"
)
HINT_SENSITIVE_RISK = (
    "Server-side risk grading classified this action as sensitive ({reason}); it is always refused "
    "and human confirmation cannot unlock it."
)
HINT_PASSWORD_MANAGER = (
    "目标窗口是密码管理器进程/窗口，服务端拒绝驱动它。请人类自行输入凭据/2FA 并接管。"
)
HINT_CAPTCHA_RISK = (
    "目标是原生 CAPTCHA / 人机验证控件，服务端拒绝代做验证。请人类完成后接管。"
)
HINT_CONFIRMATION_UNAVAILABLE = (
    "Human confirmation hook is not armed; call stop() or ask the human to check "
    "keyboard hook / set CU_CONFIRM_RISK=0."
)
HINT_CONFIRMATION_TIMEOUT = (
    "Human physical confirmation timed out ({seconds}s; no Ctrl+Alt+Shift+F9); "
    "nothing was injected and the budget was not charged. Ask the human to confirm and retry, "
    "or set CU_CONFIRM_RISK=0."
)
HINT_CONFIRMATION_DENIED = (
    "Human pressed Ctrl+Alt+Shift+F8 (deny); nothing was injected and the budget was not charged. "
    "Do not retry blindly — ask the human whether to proceed."
)
HINT_CONFIRMATION_STALE = (
    "The approved confirmation bound a target/session snapshot that changed before execution "
    "(stale; {reason}); nothing was injected. Re-observe the target and retry."
)

# An attachment was withheld: what the reply says, and what it must never be read
# as.  Frame 0 is missing from these lines on purpose — the frame WAS captured and
# IS on disk; only its copy in the reply is gone.  Attributing that to the screen
# (「画面是空白」/「没有变化」) is the misattribution this package counts as a defect.
_BUDGET_TAIL = (
    "屏幕内容照常抓取并落盘：用 read 打开 path，或直接比较 sha1 确认画面。"
    "未附图既不表示画面空白，也不表示屏幕没有变化。"
    "这个字节额度属于当前 start() 会话：每次 start() 开启新会话都会重置本会话的附图计数（repeat-frame 去重始终保留）。"
    "要改上限：让人调整 CU_IMAGE_BUDGET_BYTES（0 = 不设上限）后重启本 MCP 服务器。"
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
            f"未附图：本会话附图预算已用完（已发 {ledger.attached} 张 / {ledger.bytes_sent} 字节，"
            f"上限 {ledger.limit} 字节；这一帧的 JPEG 需要 {wanted_bytes} 字节）。"
        )
    else:
        head = (
            f"未附图：本会话附图预算放不下这一帧（已发 {ledger.attached} 张 / {ledger.bytes_sent} 字节，"
            f"剩余 {ledger.remaining_bytes()} 字节 < 需要的 {wanted_bytes} 字节，上限 {ledger.limit} 字节）。"
        )
    return head + _BUDGET_TAIL


class ToolFailure(Exception):
    """A real failure (bad args, capture unavailable) — reported as isError."""


# =========================================================================
# Tool surface
# =========================================================================

_OBJECT = "object"

# P2-A `act`: controlled short batch.  The length cap is a static schema limit
# between observations, never a task-wide action cap; wait inside a batch is
# sleep-only and short so a batch cannot park the session on polling.
ACT_MAX_STEPS = 16
ACT_WAIT_MAX_MS = 2000
# Wall-clock cap for one batch (the host MCP call times out around 60 s; 16
# worst-case steps would blow past that): checked BEFORE each step; once spent,
# the remaining steps are skipped with stop_reason "batch-time-budget".
ACT_BATCH_WALL_BUDGET_S = 45.0
ACT_SUB_TOOLS = (
    "click", "click_element", "type_text", "key", "scroll",
    "set_value", "focus_window", "move", "wait",
)

TOOL_SPECS: list[dict] = [
    {
        "name": "start",
        "description": (
            "Start a computeruse session (idempotent). ALWAYS call start() before any other tool, "
            "and call stop() when the task finishes or needs the human. Answers session_seq, role, "
            "filter status and execution_mode."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "properties": {
                "label": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 80,
                    "description": "optional task label; kept in memory and only fingerprinted in the audit",
                },
            },
        },
    },
    {
        "name": "stop",
        "description": (
            "End the computeruse session: takes the session filter down and releases the controller "
            "lease. Always allowed (never gated by session/panic/budget). reason 'need_human' hands "
            "control back for 2FA, CAPTCHA, passwords or logins."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "properties": {
                "reason": {
                    "type": "string",
                    "enum": ["done", "abort", "need_human"],
                    "default": "done",
                },
            },
        },
    },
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
                "capture_backend": {
                    "type": "string",
                    "enum": ["auto", "screen-crop", "print-window"],
                    "default": "auto",
                    "description": "window capture backend for window:: auto = screen-crop, or PrintWindow when the target is occluded; screen-crop = mss crop + occlusion check; print-window = user32.PrintWindow then screen-crop fallback",
                },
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
                "coord_space": {
                    "type": "string",
                    "enum": ["capture", "image"],
                    "default": "capture",
                    "description": "capture = capture pixels (default); image = pixels on the last attached image for this target (server maps them; refuses coord-basis-missing without one)",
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
                "coord_space": {
                    "type": "string",
                    "enum": ["capture", "image"],
                    "default": "capture",
                    "description": "capture = capture pixels (default); image = pixels on the last attached image for this target (server maps them; refuses coord-basis-missing without one)",
                },
                "settle_ms": {"type": "integer", "minimum": 0, "maximum": 2000, "default": 250},
            },
        },
    },
    {
        "name": "drag",
        "description": (
            "Drag from [x,y] to [x,y] with the chosen button; both are capture pixels. Optional path "
            "adds intermediate waypoints (<=64) spaced along the whole route; coord_space='image' maps "
            "from/to/path from the last attached image. The button is released in a finally, so a "
            "failed move never leaves it held. Same verdict shape as click."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["from", "to"],
            "properties": {
                "from": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                "to": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                "path": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                    "maxItems": 64,
                    "description": "optional intermediate waypoints between from and to (<=64); steps are spaced along the whole polyline",
                },
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "coord_space": {
                    "type": "string",
                    "enum": ["capture", "image"],
                    "default": "capture",
                    "description": "capture = capture pixels (default); image = pixels on the last attached image for this target (from/to/path are all mapped)",
                },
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
                "coord_space": {
                    "type": "string",
                    "enum": ["capture", "image"],
                    "default": "capture",
                    "description": "capture = capture pixels (default); image = pixels on the last attached image for this target (server maps them; refuses coord-basis-missing without one)",
                },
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
    {
        "name": "workspace",
        "description": (
            "Virtual desktop workspace. action='enter' creates (or reuses the bound) agent virtual "
            "desktop and switches to it (charges 1 action budget); action='leave' switches back to "
            "the user desktop (never budget-charged and never refused by the budget); action='status' "
            "reads the desktop ids without changing anything. stop() leaves a workspace the session "
            "entered. action='enter' is only available when the session's execution mode is "
            "virtual-desktop (CU_EXECUTION_MODE=virtual-desktop); a coexist session refuses it with "
            "workspace-unavailable. action='leave' and action='status' work in every mode."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["enter", "leave", "status"]},
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 80,
                    "description": "optional workspace name: re-enter with the same name reuses the bound desktop, a different name creates a new one",
                },
            },
        },
    },
    {
        "name": "inspect",
        "description": (
            "Read-only UIA accessibility tree of a window (or a root_ref subtree): short refs (e1..), "
            "roles, names, automation ids, capture-pixel rects, patterns and tree_sha1 for change "
            "tracking. Password fields never return their value. Chromium/Electron may expose few "
            "nodes (hint names the coordinate path). Never takes focus; no action budget. tree_sha1 is "
            "the structure hash of the DEFAULT projection (max_depth 6, max_nodes 80, offscreen "
            "filtered, no control_types/root_ref); pass that value as expect_tree_sha1 to "
            "click_element/set_value — a sha from a filtered or root_ref snapshot will not match."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "properties": {
                "max_depth": {"type": "integer", "minimum": 0, "maximum": 16, "default": 6},
                "max_nodes": {"type": "integer", "minimum": 1, "maximum": 500, "default": 80},
                "control_types": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1, "maxLength": 40},
                    "maxItems": 24,
                    "description": "only return nodes whose role is one of these (e.g. ['Button','Edit'])",
                },
                "include_offscreen": {"type": "boolean", "default": False},
                "root_ref": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 32,
                    "description": "inspect inside this ref's subtree instead of the window root (from a truncated inspect)",
                },
                "annotate": {
                    "type": "boolean",
                    "default": False,
                    "description": "draw SoM-style ref annotations on the attached image copy",
                },
                "include_image": {"type": "boolean", "default": False},
                "max_width": {"type": "integer", "minimum": 320, "maximum": 3840, "default": 1280},
            },
        },
    },
    {
        "name": "click_element",
        "description": (
            "Click a UIA element by ref (from inspect). method='auto' prefers a native UIA Pattern "
            "(Invoke/Toggle/Select/ExpandCollapse — no mouse, no focus, no cursor move) and falls back to "
            "a coordinate point click only when needed; method='pattern' never touches the mouse and "
            "refuses when no pattern applies; method='point' scrolls an offscreen element into view and "
            "refuses when it is still offscreen or covered by another window. Elevated targets, disabled "
            "elements and stale refs are refused. Pass expect_tree_sha1 to detect a rebuilt element "
            "(element-stale) instead of clicking a look-alike."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["ref"],
            "properties": {
                "ref": {"type": "string", "minLength": 1, "maxLength": 32},
                "expect_tree_sha1": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "description": "tree_sha1 from a DEFAULT-argument inspect of the same window (non-default control_types/max_nodes/root_ref/include_offscreen shas do not match and report tree_changed:true)",
                },
                "method": {"type": "string", "enum": ["auto", "pattern", "point"], "default": "auto"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "clicks": {"type": "integer", "minimum": 1, "maximum": 2, "default": 1},
                "settle_ms": {"type": "integer", "minimum": 0, "maximum": 2000, "default": 250},
            },
        },
    },
    {
        "name": "set_value",
        "description": (
            "Set a UIA edit/combo value via ValuePattern.SetValue(text) — no keystrokes, so it bypasses "
            "TSF/IME. Refuses disabled, read-only, password fields and elevated targets. The value is read "
            "back in memory and reported as value_matches/value_len; the text is never echoed or audited."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["ref", "text"],
            "properties": {
                "ref": {"type": "string", "minLength": 1, "maxLength": 32},
                "text": {"type": "string", "maxLength": 4000},
                "expect_tree_sha1": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "description": "tree_sha1 from a DEFAULT-argument inspect of the same window (non-default control_types/max_nodes/root_ref/include_offscreen shas do not match and report tree_changed:true)",
                },
            },
        },
    },
    {
        "name": "act",
        "description": (
            "Run a controlled short batch of steps sequentially (max 16 per batch — a length cap "
            "between observations, NOT a task-wide action cap; the task total is unlimited). Each "
            "step names one tool from click/click_element/type_text/key/scroll/set_value/"
            "focus_window/move/wait with its formal args (wait inside a batch: ms <= 2000 only, no "
            "window polling; no nested act; no dry_run). Every step independently runs the full "
            "gates and action budget; the FIRST error/refusal/interrupted step, a failed "
            "expect_after (postcondition=fail), or a set session stop_event stops the batch and "
            "marks the remaining steps skipped — results always has one entry per input step. "
            "After the batch one screenshot is taken (include_image defaults true: attached as an "
            "MCP image block plus the `screenshot` field, subject to repeat-frame dedup and the "
            "per-session image budget; path + coord_map are always returned)."
        ),
        "inputSchema": {
            "type": _OBJECT,
            "additionalProperties": False,
            "required": ["steps"],
            "properties": {
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": ACT_MAX_STEPS,
                    "description": "ordered batch steps; the 16-step cap is per batch, not a task total",
                    "items": {
                        "type": _OBJECT,
                        "additionalProperties": False,
                        "required": ["tool", "args"],
                        "properties": {
                            "tool": {"type": "string", "enum": list(ACT_SUB_TOOLS)},
                            "args": {
                                "type": _OBJECT,
                                "description": "validated against the named tool's formal inputSchema (additionalProperties:false; dry_run not allowed in a batch)",
                            },
                        },
                    },
                },
                "include_image": {"type": "boolean", "default": True},
                "max_width": {"type": "integer", "minimum": 320, "maximum": 3840, "default": 1280},
            },
        },
    },
]

# =========================================================================
# Tool contract sets (final 18-tool surface; TOOL_SPECS grows into it)
# =========================================================================

LIFECYCLE = {"start", "stop"}
READ_ONLY = {"screenshot", "control_status", "list_windows", "wait", "inspect"}
WORKSPACE_SET = {"workspace"}
MUTATING = {
    "click", "type_text", "key", "scroll", "drag", "focus_window",
    "move", "click_element", "set_value",
}
COMPOSITE = {"act"}

# The formal refused-code enumeration (§3.4).  Every `refused` a tool replies
# with must be one of these; tests pin the set to the table.
REFUSAL_CODES = frozenset({
    "session-not-started",
    "session-busy",
    "budget-exhausted",
    "focus-mismatch",
    "target-mismatch",
    "sensitive-target",
    "reserved-hotkey",
    "user-input-busy",
    "user-took-control",
    "secure-desktop",
    "needs-elevation",
    "controller-busy",
    "element-stale",
    "element-not-found",
    "element-disabled",
    "element-occluded",
    "element-offscreen",
    "confirmation-timeout",
    "confirmation-denied",
    "confirmation-stale",
    "confirmation-unavailable",
    "filter-unavailable",
    "filter-capture-leak",
    "coord-basis-missing",
    "workspace-not-active",
    "workspace-unavailable",
    "workspace-unverified",
    "workspace-switch-failed",
    "workspace-error",
    "child-session-unavailable",
    "child-session-starting",
    "child-session-disconnected",
})

# `window:` is accepted by the READ_ONLY / MUTATING tools and honoured in
# exactly ONE place (`_execute_local`), so adding it here keeps the hand-written
# schemas from drifting.  start/stop/workspace/act never carry `window`; `act`
# carries it inside its sub-step args.
for _spec in TOOL_SPECS:
    if _spec["name"] in (READ_ONLY | MUTATING):
        _spec["inputSchema"]["properties"]["window"] = {
            "type": "string",
            "minLength": 1,
            "maxLength": 200,
            "description": "substring of a window title; scopes this call to that window (screenshot crops to it, mutating tools focus it and restore the previous foreground window afterwards)",
        }

# `dry_run` is injected on MUTATING tools only: full preflight, no injection,
# no focus, no budget charge, no after-frame — it answers would_do.
for _spec in TOOL_SPECS:
    if _spec["name"] in MUTATING:
        _spec["inputSchema"]["properties"]["dry_run"] = {
            "type": "boolean",
            "default": False,
            "description": "true = run the full preflight and answer would_do without injecting, focusing, or charging the budget",
        }

# P2-B: structured postcondition, accepted by the 9 MUTATING tools only (the
# READ_ONLY tools never carry it; `act` sub-step args validate against the same
# schemas once P2-A lands).
EXPECT_AFTER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "description": (
        "structured postcondition evaluated AFTER the action: "
        "window_title_contains / foreground_title_contains / element_exists / element_value; "
        "the reply reports postcondition pass|fail|unknown plus per-check evidence"
    ),
    "properties": {
        "window_title_contains": {
            "type": "string", "minLength": 1, "maxLength": 200,
            "description": "a visible window title contains this substring after the action",
        },
        "foreground_title_contains": {
            "type": "string", "minLength": 1, "maxLength": 200,
            "description": "the foreground window title contains this substring after the action",
        },
        "element_exists": {
            "type": "object",
            "additionalProperties": False,
            "description": (
                "ref: verify that ref's RuntimeId is still alive; "
                "role/name: search the current root window's UIA tree (role = control-type name, "
                "name = exact element Name, both case-insensitive)"
            ),
            "properties": {
                "role": {"type": "string", "minLength": 1, "maxLength": 64},
                "name": {"type": "string", "minLength": 1, "maxLength": 200},
                "ref": {"type": "string", "minLength": 1, "maxLength": 32},
            },
        },
        "element_value": {
            "type": "object",
            "additionalProperties": False,
            "required": ["ref", "equals"],
            "description": "the element's UIA ValuePattern value equals this string (password fields are unknown, never read)",
            "properties": {
                "ref": {"type": "string", "minLength": 1, "maxLength": 32},
                "equals": {"type": "string", "maxLength": 4000},
            },
        },
    },
}
for _spec in TOOL_SPECS:
    if _spec["name"] in MUTATING:
        _spec["inputSchema"]["properties"]["expect_after"] = copy.deepcopy(EXPECT_AFTER_SCHEMA)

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
    "inspect": "locate the top-level window whose title contains this substring for the UIA root; reading never takes focus",
    "click_element": "assert the ref belongs to this window (target-mismatch otherwise); never takes focus itself",
    "set_value": "assert the ref belongs to this window (target-mismatch otherwise); never takes focus",
}
for _name, _description in _WINDOW_DESCRIPTION_OVERRIDES.items():
    next(_t for _t in TOOL_SPECS if _t["name"] == _name)["inputSchema"]["properties"]["window"]["description"] = _description

# `window:` is handled in exactly ONE place (`_execute_local`).  Every tool
# outside the reading/execution focus path receives it untouched and must never
# be focused/restored by the generic wrapper — derived from the contract sets.
NO_FOCUS = LIFECYCLE | READ_ONLY | WORKSPACE_SET | COMPOSITE | {"move"}

# Tools whose coordinates `coord_space` can reinterpret ('capture' | 'image').
COORD_TOOLS = frozenset({"click", "scroll", "drag", "move"})

# UIA element actions (P1-C): MUTATING, but they never take focus themselves.
UIA_ACTION_TOOLS = frozenset({"click_element", "set_value"})

# Fixed settle after ValuePattern.SetValue before the after-frame (no schema arg).
DEFAULT_SET_VALUE_SETTLE_MS = 100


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


def _annotate_nodes(image, nodes, origin_x: int = 0, origin_y: int = 0):
    """SoM-style annotated copy of an inspect image (best effort; never raises)."""
    try:
        from PIL import ImageDraw

        canvas = image.copy().convert("RGB")
        draw = ImageDraw.Draw(canvas)
        width, height = canvas.size
        for node in nodes or ():
            rect = node.get("rect")
            ref = node.get("ref")
            if not rect or len(rect) != 4:
                continue
            try:
                left = int(rect[0]) - int(origin_x)
                top = int(rect[1]) - int(origin_y)
                right = int(rect[2]) - int(origin_x)
                bottom = int(rect[3]) - int(origin_y)
            except Exception:
                continue
            if right <= 0 or bottom <= 0 or left >= width or top >= height or right <= left or bottom <= top:
                continue
            left = max(0, min(width - 1, left))
            top = max(0, min(height - 1, top))
            right = max(left + 1, min(width - 1, right))
            bottom = max(top + 1, min(height - 1, bottom))
            try:
                draw.rectangle([left, top, right, bottom], outline=(255, 0, 200), width=1)
                if ref:
                    draw.text((left + 2, top + 1), str(ref), fill=(255, 0, 200))
            except Exception:
                continue
        return canvas
    except Exception:
        return image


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
        shared: bool = False,
        filter_backend: session_mod.FilterBackend | None = None,
        input_monitor=None,
        fast: bool = False,
        workspace=None,
    ):
        self.budget = safety.ActionBudget(budget)
        # `--fast` rolling-baseline reuse (default off; see _fast_signature).
        self._fast = bool(fast)
        self._fast_baseline: dict | None = None
        # None = no mutating action yet in this session; bool after the last
        # _mutate (true = it reused the rolling baseline).  Reset on start/stop.
        self._fast_last_reused: bool | None = None
        # SetWinEventHook watcher for `wait` (started lazily on first use).
        self._win_events = None
        # mutex-name -> sha256[:12] digest, so control_status does not rehash
        # the SID-derived mutex name on every read.
        self._lease_digest_cache: dict[str, str] = {}
        # P5: CU_REPLAY_LOSSLESS=1 writes raw-size lossless PNG frames
        # (first/before/after) for 100%-deterministic replay; human/eval env,
        # read once at startup.
        self._replay_lossless = native_input._env_flag(
            os.environ.get("CU_REPLAY_LOSSLESS"), False
        )
        self._replay_stats = {"frames_written": 0, "failures": 0}
        # P0.5 virtual desktop workspace: the panic hotkey thread only QUEUES a
        # leave request (`request_leave`); the COM/hotkey leave runs on the
        # server thread, drained at the top of call_tool.
        self.workspace = (
            workspace if workspace is not None else workspace_mod.VirtualDesktopWorkspace()
        )
        # CU_WORKSPACE_IDLE_S: independent idle timer (suspended while the
        # session is ACTIVE; started lazily on the first successful enter).
        self._workspace_activity_mono: float | None = None
        self._workspace_idle_stop: threading.Event | None = None
        self._workspace_idle_thread: threading.Thread | None = None
        self.panic = safety.PanicHotkey(on_user_takeover=self.workspace.request_leave)
        # P1.5 shared-channel policy: env knobs are read ONCE at startup.
        self._human_policy = native_input.read_policy()
        self.input_monitor = (
            input_monitor if input_monitor is not None else native_input.PhysicalInputMonitor()
        )
        self._monitor_attempted = False
        self._yield_stats = {"waits": 0, "total_waited_ms": 0, "busy_refusals": 0}
        # P3-B risk/confirmation policy: env knobs are read ONCE at startup.
        self._risk_policy = risk_mod.read_policy()
        # P3-C: per-call approved confirmation snapshot (in-memory only; no hash
        # ever leaves the process).
        self._confirmed_binding: dict | None = None
        self.audit = audit_mod.AuditTrail(root=audit_root, ttl_days=ttl_days)
        if self._risk_policy.get("pattern_errors"):
            log(
                "WARNING CU_RISK_PATTERNS invalid — failing closed to consequential: "
                + "; ".join(self._risk_policy["pattern_errors"])
            )
        settings = session_mod.session_env_settings()
        mode_setting = session_mod.execution_mode_setting()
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
                # The session filter is owned by the SessionFilterBackend below;
                # the pulse indicator must not grow a second filter layer.
                filter_mode="off",
            )
        self.indicator = indicator
        if filter_backend is None and isinstance(indicator, indicator_mod.Indicator):
            # The real session filter layer (CU_SCREEN_FILTER, default auto). The
            # filter pump keeps itself BELOW the pulse indicator's banner/bloom.
            filter_backend = indicator_mod.SessionFilterBackend(
                session_active=lambda: (
                    self.session.state == session_mod.ACTIVE
                    and self.session.role != "observer"
                ),
                paused=lambda: self.panic.snapshot()["state"] == "user",
                below_hwnd=self._indicator_banner_hwnd,
            )
        self.session = session_mod.SessionController(
            idle_timeout_s=settings["idle_timeout_s"],
            max_lifetime_s=settings["max_lifetime_s"],
            filter_backend=filter_backend,
            shared=bool(shared) or settings["shared"],
            requested_exec_mode=mode_setting["requested"],
            exec_mode_warning=mode_setting["warning"],
        )
        self.session.executor = session_mod.LocalExecutor(self._execute_local)
        # Attached images are the only output that costs the CALLER's context again
        # on every later turn, so they carry their own per-session budget. Defaults
        # to the process singleton; a caller (or a test) may hand in a fresh one.
        self.images = image_ledger if image_ledger is not None else capture.image_ledger()
        self._log = log
        self._runtime_ready = False
        self._lifecycle_lock = threading.Lock()
        self._timer_thread: threading.Thread | None = None
        self._timer_stop: threading.Event | None = None
        # Session-scoped UIA ref map (ref "e12" -> RuntimeId + hwnd) shared across
        # inspect calls so `root_ref` can name a container from an earlier snapshot.
        self._uia_refs = uia_mod.RefMap()
        # Last successfully attached screenshot image per target ('full', 'hwnd:N',
        # 'display:N') for coord_space='image' mapping.
        self._coord_bases = capture.CoordBasisStore()
        # The resolved window of the call currently being dispatched (set around
        # _dispatch_tool in _execute_local): window capture evidence reads it.
        self._dispatch_target: dict | None = None
        # P2-A `act`: batch counter (separate from the action_id sequence) and
        # the current sub-step context merged into sub-step audit rows.
        self._batch_counter = 0
        self._batch_ctx: dict | None = None

    # -- runtime init ------------------------------------------------------
    def _ensure_runtime(self) -> None:
        if self._runtime_ready:
            return
        state = dpi.ensure_dpi_aware()
        self._log(f"start sid={self.audit.sid} dpi_aware={state['dpi_aware']} method={state['method']}")
        if not state["dpi_aware"]:
            self._log(f"WARNING dpi awareness not set: {state['error']}")
        hotkey = self.panic.start()
        if not hotkey["armed"]:
            self._log(f"WARNING panic hotkey not armed: {hotkey['error']}")
        # CU_HUMAN_YIELD=0: do not install system-wide LL hooks at all — unless
        # CU_CONFIRM_RISK=1 needs the same WH_KEYBOARD_LL hook for the physical
        # confirmation hotkeys (Ctrl+Alt+Shift+F9 approve / F8 deny).
        need_monitor = bool(self._human_policy.get("human_yield")) or bool(
            self._risk_policy.get("confirm_risk")
        )
        if need_monitor:
            self._monitor_attempted = True
            try:
                monitor_state = self.input_monitor.start()
            except Exception as exc:
                monitor_state = {
                    "armed": False,
                    "hook_armed": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            if not monitor_state.get("armed"):
                self._log(
                    f"WARNING human-yield hook not armed: {monitor_state.get('error')}"
                )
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
        self._runtime_ready = True

    def shutdown(self) -> None:
        # A live session's filter must come down BEFORE the indicator thread is
        # stopped, or the overlay outlives the server that owns it.
        try:
            self._teardown_session(trigger="shutdown", fast=True)
        except Exception:
            pass
        # Stop the workspace idle timer BEFORE closing the workspace driver: a
        # tick in flight would otherwise rebuild the driver after close().
        self._stop_workspace_idle_timer()
        try:
            self.workspace.close()
        except Exception:
            pass
        self._stop_lease_timer()
        # The indicator goes first: it draws over the very desktop the audit sweep
        # and the panic teardown are about to touch, and its thread reads panic state.
        watcher = self._win_events
        self._win_events = None
        if watcher is not None:
            try:
                watcher.stop()
            except Exception:
                pass
        if self.indicator is not None:
            try:
                self.indicator.stop()
            except Exception:
                pass
        close_filter = getattr(self.session.filter_backend, "close", None)
        if callable(close_filter):
            try:
                close_filter()
            except Exception:
                pass
        try:
            self._uia_refs.clear()
        except Exception:
            pass
        try:
            self._coord_bases.clear()
        except Exception:
            pass
        try:
            uia_mod.reset_default_worker()
        except Exception:
            pass
        try:
            capture_backend_mod.reset_print_worker()
        except Exception:
            pass
        try:
            self.input_monitor.stop()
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

    def _capture_guards(self) -> list:
        """Every overlay that can leak into a capture: the pulse indicator plus
        the session filter pump (when the filter fell back to hide mode)."""
        guards: list = []
        if self.indicator is not None:
            guards.append(self.indicator)
        guard_fn = getattr(self.session.filter_backend, "capture_guard", None)
        if callable(guard_fn):
            try:
                extra = guard_fn()
            except Exception:
                extra = None
            if extra is not None and extra not in guards:
                guards.append(extra)
        return guards

    @staticmethod
    def _guard_capture_mode(guard) -> str:
        try:
            return str(guard.snapshot().get("capture_mode") or "unknown")
        except Exception:
            return "unknown"

    @staticmethod
    def _wait_on(cancel_event, seconds: float) -> bool:
        """Cancel-aware sleep: True when `cancel_event` fired before `seconds`.

        Every server-side sleep routes through this so `stop()` (which sets
        `session.stop_event`) wakes the caller immediately instead of sitting
        out the rest of a settle/wait window.
        """
        seconds = max(0.0, float(seconds))
        if seconds <= 0:
            return bool(cancel_event is not None and cancel_event.is_set())
        if cancel_event is None:
            time.sleep(seconds)
            return False
        return bool(cancel_event.wait(seconds))

    # -- P5 lossless replay frames -------------------------------------------
    def _save_lossless_frames(
        self, action_id, first_img, before_img, after_img, *,
        noise_img=None, baseline_source="first_vs_before",
    ) -> tuple[dict | None, str | None]:
        """Audit payload for CU_REPLAY_LOSSLESS: relative paths + BGRA sha1.

        ALL THREE frames must be written (plus the noise frame when a `--fast`
        reuse measured its floor from it); a partial set is reported as
        `lossless_incomplete` instead of a half-verifiable `lossless` block —
        replay has its own bucket for that and never mistakes it for a
        mismatch.  Never raises: a failure returns (None, reason) and logs.

        Only frames that were ACTUALLY used are written (never invented): the
        normal path uses first/before/after; a `--fast` reuse has first == the
        reused previous after frame and measures its floor from after vs noise
        — that noise frame is saved too and `baseline_source` names the pair.
        """
        written = 0
        failed = False
        try:
            def _write(kind, img):
                nonlocal written
                rel = self.audit.save_lossless_frame(img, action_id, kind)
                if rel:
                    written += 1
                return rel

            entries: dict = {}
            for kind, img in (("first", first_img), ("before", before_img), ("after", after_img)):
                if img is None:
                    failed = True
                    return None, f"missing-{kind}-image"
                rel = _write(kind, img)
                if not rel:
                    failed = True
                    return None, f"{kind}-save-failed"
                entries[kind] = {
                    "path": rel,
                    "raw_bgra_sha1": capture.raw_bgra_sha1(img),
                    "size": [int(img.width), int(img.height)],
                }
            if noise_img is not None:
                rel = _write("noise", noise_img)
                if not rel:
                    failed = True
                    return None, "noise-save-failed"
                entries["noise"] = {
                    "path": rel,
                    "raw_bgra_sha1": capture.raw_bgra_sha1(noise_img),
                    "size": [int(noise_img.width), int(noise_img.height)],
                }
            entries["baseline_source"] = baseline_source
            return entries, None
        except Exception as exc:
            failed = True
            self._log(f"WARNING lossless frame save failed: {type(exc).__name__}: {exc}")
            return None, f"{type(exc).__name__}"
        finally:
            self._replay_stats["frames_written"] += written
            if failed:
                self._replay_stats["failures"] += 1

    # -- `--fast` rolling baseline (P4) --------------------------------------
    def _fast_signature(self, region, display=None) -> dict:
        """Every condition under which the last after frame is still a valid
        before baseline for THIS action.  Any difference -> capture fresh."""
        try:
            vs = capture.virtual_screen()
            vs_geom = [int(vs["x"]), int(vs["y"]), int(vs["w"]), int(vs["h"])]
        except Exception:
            vs_geom = None
        try:
            report = dpi.dpi_report()
            dpi_val = [report.get("dpi"), report.get("dpi_aware")]
        except Exception:
            dpi_val = None
        try:
            fstat = self.session.filter_status()
        except Exception:
            fstat = {}
        filter_version = "|".join(
            str(fstat.get(key))
            for key in ("backend", "enabled", "capture_mode", "style", "affinity")
        )
        try:
            probe = safety.secure_desktop_probe() or {}
            # NOTE: this is the SECURE/input desktop name only — it flips on the
            # UAC/lock desktop, but a plain virtual-desktop switch (Win+Ctrl+←)
            # keeps the same name, so it does NOT invalidate the baseline yet.
            # P0.5's GetCurrentDesktopId is the real identifier to plug in here.
            desktop_id = probe.get("input_desktop") or probe.get("thread_desktop")
        except Exception:
            desktop_id = None
        return {
            "capture_backend": "screen-crop",
            "rect": [int(v) for v in region] if region is not None else None,
            "display": None if display is None else int(display),
            "virtual_screen": vs_geom,
            "dpi": dpi_val,
            "filter_version": filter_version,
            "desktop_id": desktop_id,
            "indicator_capture_mode": self._indicator_capture_mode(),
            "session_seq": int(self.session.session_seq),
        }

    def _fast_baseline_check(self, region, display=None) -> dict | None:
        """The stored previous-after baseline when EVERY reuse condition holds."""
        if not self._fast:
            return None
        stored = self._fast_baseline
        if not isinstance(stored, dict):
            return None
        if not stored.get("clean"):
            return None
        frame = stored.get("frame")
        image = stored.get("image")
        if frame is None or image is None or not getattr(frame, "raw", None):
            return None
        try:
            age = time.monotonic() - float(stored.get("at_mono") or 0.0)
        except Exception:
            return None
        if age < 0 or age >= float(FAST_BASELINE_MAX_AGE_S):
            return None
        try:
            sig = self._fast_signature(region, display)
        except Exception:
            return None
        if sig != stored.get("sig"):
            return None
        return stored

    def _fast_store_baseline(self, region, display, frame, image, clean) -> None:
        if not self._fast:
            self._fast_baseline = None
            return
        if not clean or frame is None or image is None or not getattr(frame, "raw", None):
            self._fast_baseline = None
            return
        try:
            sig = self._fast_signature(region, display)
        except Exception:
            self._fast_baseline = None
            return
        try:
            self._fast_baseline = {
                "at_mono": time.monotonic(),
                # Raw lossless RGB kept in memory only (never persisted).
                "frame": frame,
                "image": image.copy() if hasattr(image, "copy") else image,
                "clean": True,
                "sig": sig,
            }
        except Exception:
            self._fast_baseline = None

    def _shot(self, region=None, display=None):
        """Grab a frame and say whether any overlay could have leaked into it.

        Returns ``(frame, image, clean, reason)``.  ``clean`` is False only in the
        hide fallback when every overlay could not be verified hidden after one
        retry; ``reason`` is one of ``timeout`` / ``not-running`` / ``error`` so the
        envelope can name the actual cause instead of guessing "timeout".
        """
        guards = self._capture_guards()
        clean = True
        reason = None
        hide_guards = [g for g in guards if self._guard_capture_mode(g) == "hide"]
        if hide_guards:
            clean = False
            for _ in range(2):  # first attempt + one retry
                ok = True
                for guard in hide_guards:
                    try:
                        if not guard.suspend_capture():
                            ok = False
                    except Exception:
                        ok = False
                        reason = "error"
                if ok:
                    clean = True
                    reason = None
                    break
            if not clean and reason is None:
                running = False
                for guard in hide_guards:
                    try:
                        running = running or bool(guard.snapshot().get("running"))
                    except Exception:
                        pass
                reason = "timeout" if running else "not-running"
        try:
            frame = capture.grab(region=region, display=display)
        finally:
            for guard in guards:
                try:
                    guard.resume_capture()
                except Exception:
                    pass
        return frame, frame.to_image(), clean, reason

    def _window_occlusion(self, target_window: dict | None) -> dict:
        """Is a higher-Z window covering the target?  (screen-crop evidence)

        The target rect prefers DWMWA_EXTENDED_FRAME_BOUNDS (the visible frame);
        the find_windows rect or GetWindowRect is only a fallback, because the
        latter carries the invisible DWM resize border.
        """
        if not target_window:
            return {
                "occlusion_free": None,
                "target_found": False,
                "target_visible": None,
                "occluded_by": [],
                "occluded_fraction": None,
                "error": "no-target",
            }
        hwnd = int(target_window.get("hwnd") or 0)
        rect = None
        if hwnd:
            try:
                rect = capture_backend_mod.visible_window_rect(hwnd)
            except Exception:
                rect = None
        if not rect:
            rect = target_window.get("rect")
        if not rect and hwnd:
            try:
                rect = input_mod.window_rect(hwnd)
            except Exception:
                rect = None
        return capture_backend_mod.window_occlusion(hwnd, rect, own_hwnds=self._own_overlay_hwnds())

    def _budget_block(self) -> dict:
        snapshot = self.budget.snapshot()
        return {k: snapshot[k] for k in ("used", "limit", "exhausted", "unlimited")}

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
        # The reply echoes the same redacted args the audit row keeps: a refusal
        # must not hand a typed password or window title back in clear text.
        safe_args = audit_mod.redact_args(action, redact_from if redact_from is not None else args_echo)
        envelope = {
            "ok": False,
            "refused": refused,
            "action": action,
            "action_id": None,
            "args_echo": safe_args,
            "budget": self._budget_block(),
            "hint": hint,
        }
        merged_extra = dict(extra or {})
        pending_risk = getattr(self, "_risk_refuse_ctx", None)
        if isinstance(pending_risk, dict):
            for key, value in pending_risk.items():
                merged_extra.setdefault(key, value)
        if merged_extra:
            envelope.update(merged_extra)
        self.audit.append(
            {
                "ts": datetime.now().isoformat(timespec="milliseconds"),
                "action_id": None,
                "action": action,
                "args_echo": safe_args,
                "before_sha1": None,
                "after_sha1": None,
                "changed_pixels_pct": None,
                "refused": refused,
                # A refusal answers the model with the live title (it needs it
                # to retry); the ROW keeps only the fingerprint, because that
                # title is the window's content as often as it is its name.
                "focus": audit_mod.redact_focus(merged_extra.get("focus")),
                "duration_ms": 0,
                "budget_used": self.budget.snapshot()["used"],
                **self._risk_extra_fields(merged_extra),
                **self._batch_audit_fields(),
            }
        )
        return envelope

    @staticmethod
    def _risk_extra_fields(extra: dict | None) -> dict:
        if not isinstance(extra, dict):
            return {}
        out = {}
        for key in (
            "risk", "risk_reason", "confirmation_required", "confirmation", "confirm_armed",
        ):
            if key in extra:
                out[key] = extra[key]
        return out

    def _risk_refuse_with(self, risk_fields: dict, fn, *args, **kwargs):
        """Run a refusal-producing call with the current risk fields attached."""
        prev = getattr(self, "_risk_refuse_ctx", None)
        self._risk_refuse_ctx = dict(risk_fields or {})
        try:
            return fn(*args, **kwargs)
        finally:
            self._risk_refuse_ctx = prev

    def _batch_audit_fields(self) -> dict:
        """batch_id/step_index for a sub-step audit row (empty outside `act`)."""
        ctx = getattr(self, "_batch_ctx", None)
        if not isinstance(ctx, dict):
            return {}
        fields = {}
        if ctx.get("batch_id") is not None:
            fields["batch_id"] = ctx["batch_id"]
        if ctx.get("step_index") is not None:
            fields["step_index"] = ctx["step_index"]
        return fields

    # -- human-yield / physical-input gate (P1.5) --------------------------
    def _physical_event_seq(self) -> int:
        mon = self.input_monitor
        if mon is None:
            return 0
        try:
            fn = getattr(mon, "event_seq", None)
            if callable(fn):
                return int(fn())
            return int((mon.snapshot() or {}).get("last_event_seq") or 0)
        except Exception:
            return 0

    def _human_yield_warnings(self) -> list[str]:
        if not self._human_policy.get("human_yield"):
            return []
        mon = self.input_monitor
        snap: dict = {}
        if mon is not None:
            try:
                snap = mon.snapshot() or {}
            except Exception:
                snap = {}
        if snap.get("armed"):
            return []
        # Only a monitor start that was actually attempted and failed is
        # reported: a harness/runtime that never started it is not a failure.
        if not self._monitor_attempted:
            return []
        return [HUMAN_YIELD_HOOK_WARNING]

    def _human_yield_block(self) -> dict:
        mon = self.input_monitor
        snap: dict = {}
        if mon is not None:
            try:
                snap = mon.snapshot() or {}
            except Exception as exc:
                snap = {"error": f"{type(exc).__name__}: {exc}"}
        policy = self._human_policy
        enabled = bool(policy.get("human_yield"))
        armed = bool(snap.get("armed", False)) if enabled else False
        block = {
            "armed": armed,
            "hook_armed": bool(snap.get("hook_armed", snap.get("armed", False))) if enabled else False,
            "last_physical_input_age_ms": snap.get("last_physical_input_age_ms") if enabled else None,
            "physical_buttons_down": int(snap.get("physical_buttons_down") or 0) if enabled else 0,
            "last_event_seq": int(snap.get("last_event_seq") or 0) if enabled else 0,
            "enabled": enabled,
            "yield_ms": int(policy.get("yield_ms") or 0),
            "max_wait_ms": int(policy.get("yield_max_wait_ms") or 0),
            "restore_cursor": bool(policy.get("restore_cursor")),
            "waits": int(self._yield_stats["waits"]),
            "total_waited_ms": int(self._yield_stats["total_waited_ms"]),
            "busy_refusals": int(self._yield_stats["busy_refusals"]),
            "system_idle_ms": native_input.system_idle_ms(),
            "note": (
                "GetLastInputInfo reference only; the yield gate uses the physical-input hook "
                "(injected input is ignored)"
            ),
        }
        if snap.get("error"):
            block["error"] = snap["error"]
        return block

    def _busy_from_snapshot(
        self, snap: dict, *, ignore_recent: bool = False
    ) -> tuple[bool, str | None]:
        if int(snap.get("physical_buttons_down") or 0) > 0:
            return True, "buttons-down"
        if ignore_recent:
            # The physical approve hotkey itself is recent input: the yield gate
            # must not read it as the human typing.  Held buttons still count.
            return False, None
        age = snap.get("last_physical_input_age_ms")
        threshold = int(self._human_policy.get("yield_ms") or 0)
        if age is not None and threshold > 0 and int(age) < threshold:
            return True, "recent-input"
        return False, None

    def _session_remaining_s(self) -> float | None:
        sess = self.session
        now = sess.clock()
        remaining = []
        if sess.idle_timeout_s > 0 and sess.last_activity_mono is not None:
            remaining.append(sess.idle_timeout_s - (now - sess.last_activity_mono))
        if sess.max_lifetime_s > 0 and sess.started_at_mono is not None:
            remaining.append(sess.max_lifetime_s - (now - sess.started_at_mono))
        if not remaining:
            return None
        return max(0.0, min(remaining))

    def _record_yield_wait(self, started: float) -> None:
        waited_ms = int(round((time.perf_counter() - started) * 1000))
        if waited_ms > 0:
            self._yield_stats["waits"] += 1
            self._yield_stats["total_waited_ms"] += waited_ms

    def _human_yield_wait(self, *, ignore_recent: bool = False) -> str:
        """P1.5 yield gate: 'ok' | 'busy' | 'cancelled'.

        Uses ONLY the physical-input monitor (never GetLastInputInfo).  Disabled
        or unarmed monitor -> 'ok' (gate degrades to the focus/target gates).
        """
        policy = self._human_policy
        if not policy.get("human_yield"):
            return "ok"
        mon = self.input_monitor
        if mon is None:
            return "ok"
        try:
            snap = mon.snapshot() or {}
        except Exception:
            return "ok"
        if not snap.get("armed"):
            return "ok"
        busy, _why = self._busy_from_snapshot(snap, ignore_recent=ignore_recent)
        if not busy:
            return "ok"
        max_wait_s = max(0.0, int(policy.get("yield_max_wait_ms") or 0) / 1000.0)
        remaining = self._session_remaining_s()
        if remaining is not None:
            max_wait_s = min(max_wait_s, max(0.0, remaining))
        started = time.perf_counter()
        waited_s = 0.0
        while waited_s < max_wait_s:
            step = min(YIELD_POLL_S, max_wait_s - waited_s)
            stop_event = getattr(self.session, "stop_event", None)
            if self._wait_on(stop_event, step):
                self._record_yield_wait(started)
                return "cancelled"
            if self.session.state != session_mod.ACTIVE:
                self._record_yield_wait(started)
                return "cancelled"
            waited_s = time.perf_counter() - started
            try:
                snap = mon.snapshot() or {}
            except Exception:
                break
            if not snap.get("armed"):
                break
            busy, _why = self._busy_from_snapshot(snap, ignore_recent=ignore_recent)
            if not busy:
                self._record_yield_wait(started)
                return "ok"
        self._record_yield_wait(started)
        self._yield_stats["busy_refusals"] += 1
        return "busy"

    def _user_input_busy_refusal(self, action: str, args_echo: dict, redact_from=None) -> dict:
        mon = self.input_monitor
        snap: dict = {}
        if mon is not None:
            try:
                snap = mon.snapshot() or {}
            except Exception:
                snap = {}
        _busy, why = self._busy_from_snapshot(snap)
        return self._refuse(
            action,
            "user-input-busy",
            args_echo,
            HINT_USER_INPUT_BUSY,
            {
                "human_yield": {
                    "reason": why or "human-input-active",
                    "physical_buttons_down": int(snap.get("physical_buttons_down") or 0),
                    "last_physical_input_age_ms": snap.get("last_physical_input_age_ms"),
                    "yield_ms": int(self._human_policy.get("yield_ms") or 0),
                    "max_wait_ms": int(self._human_policy.get("yield_max_wait_ms") or 0),
                    "waits": int(self._yield_stats["waits"]),
                    "total_waited_ms": int(self._yield_stats["total_waited_ms"]),
                }
            },
            redact_from=redact_from,
        )

    def _yield_precheck(
        self, action: str, args_echo: dict, pulse_xy=None, redact_from=None,
        ignore_recent: bool = False,
    ) -> dict | None:
        outcome = self._human_yield_wait(ignore_recent=ignore_recent)
        if outcome == "busy":
            return self._user_input_busy_refusal(action, args_echo, redact_from)
        if outcome == "cancelled":
            refusal = self._pre_inject_refusal(action, args_echo, pulse_xy, redact_from=redact_from)
            if refusal is not None:
                return refusal
            return self._refuse(
                action, "session-not-started", args_echo, HINT_NOT_STARTED,
                {"session": {"state": self.session.state, "active": False}},
                redact_from=redact_from,
            )
        return None

    def _interrupt_check(self):
        """(should_stop, active) for mid-action interruption.

        The checker fires for a physical human input event OR for the session
        `stop_event` (so stop() wakes a long type_text/key/drag sleep instead
        of waiting the interval out).  Returns exact bools: existing callers
        and tests compare with `is False` / `is True`.
        """
        stop_event = getattr(self.session, "stop_event", None)
        mon = self.input_monitor
        armed = False
        start = 0
        if mon is not None:
            try:
                snap = mon.snapshot() or {}
            except Exception:
                snap = {}
            if snap.get("armed"):
                armed = True
                start = self._physical_event_seq()
        if not armed and stop_event is None:
            return None, False

        def _should_stop() -> bool:
            if stop_event is not None and stop_event.is_set():
                return True
            if armed and self._physical_event_seq() > start:
                return True
            return False

        if stop_event is not None:
            # Lets input._cancel_sleep wait on the event directly (immediate stop wake).
            _should_stop.cancel_event = stop_event
        return _should_stop, True

    def _interrupt_reason(self) -> str:
        """Why the mid-action checker fired: 'stop' (stop()) vs 'user-input'."""
        stop_event = getattr(self.session, "stop_event", None)
        if stop_event is not None and stop_event.is_set():
            return "stop"
        return "user-input"

    def _reset_input_buttons(self) -> None:
        """Desktop-switch self-heal: clear a possibly-stale buttons-down count
        and a possibly-stuck physical modifier set."""
        mon = self.input_monitor
        if mon is None:
            return
        for name in ("reset_buttons", "reset_modifiers"):
            try:
                fn = getattr(mon, name, None)
                if callable(fn):
                    fn()
            except Exception:
                pass

    def _app_policy_active(self) -> bool:
        policy = self._human_policy
        return bool(policy.get("app_allowlist") or policy.get("app_denylist"))

    def _app_policy_targets(self, name: str, args: dict) -> list[str]:
        """Best-effort target process names for CU_APP_ALLOWLIST/DENYLIST (no focus)."""
        out: list[str] = []

        def add(proc):
            value = str(proc or "")
            if value and value not in out:
                out.append(value)

        if name in ("click_element", "set_value"):
            entry = self._uia_refs.get(str(args.get("ref") or ""))
            if entry:
                try:
                    info = input_mod.describe_window(int(entry.get("hwnd") or 0)) or {}
                except Exception:
                    info = {}
                add(info.get("process"))
            return out
        if name in ("type_text", "key"):
            try:
                add((input_mod.foreground_window() or {}).get("process"))
            except Exception:
                pass
            if args.get("window"):
                # `window:` makes `_execute_local` focus the resolved target and
                # type there — the resolved window's process is the real target
                # and must pass the same allow/deny policy as the foreground.
                try:
                    win = _resolve_window(
                        str(args["window"]), exclude_hwnds=self._own_overlay_hwnds()
                    )
                except Exception:
                    win = None
                if win:
                    add(win.get("process"))
            return out
        if name == "focus_window":
            title = str(args.get("title") or args.get("window") or "")
            fg = None
            try:
                fg = input_mod.foreground_window() or {}
            except Exception:
                fg = None
            if fg and title.casefold() in (fg.get("title") or "").casefold():
                add(fg.get("process"))
            else:
                rows = []
                if title:
                    try:
                        rows = input_mod.find_windows(title, limit=8)
                    except Exception:
                        rows = []
                if rows:
                    add(rows[0].get("process"))
                elif fg:
                    add(fg.get("process"))
            return out
        if name != "move" and args.get("window"):
            try:
                win = _resolve_window(
                    str(args["window"]), exclude_hwnds=self._own_overlay_hwnds()
                )
            except Exception:
                win = None
            if win:
                add(win.get("process"))
                return out
        points = []
        if name in ("click", "scroll", "move"):
            points = [(args.get("x"), args.get("y"))]
        elif name == "drag":
            points = [args.get("from"), args.get("to")]
        for point in points:
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                continue
            try:
                win = input_mod.window_at_skip_own(
                    int(point[0]), int(point[1]), self._own_overlay_hwnds()
                )
            except Exception:
                win = None
            if win:
                add(win.get("process"))
        if not out:
            try:
                add((input_mod.foreground_window() or {}).get("process"))
            except Exception:
                pass
        return out

    def _app_policy_refusal(self, name: str, args: dict) -> dict | None:
        policy = self._human_policy
        targets = self._app_policy_targets(name, args)
        if not targets and not policy.get("app_allowlist"):
            return None  # denylist-only + unknown target: nothing to deny
        for proc in (targets or [""]):
            allowed, rule = native_input.app_allowed(
                proc, policy.get("app_allowlist") or (), policy.get("app_denylist") or ()
            )
            if not allowed:
                return _content(self._refuse(
                    name,
                    "sensitive-target",
                    args,
                    HINT_APP_NOT_ALLOWED,
                    {
                        "detail": {
                            "reason": "app-not-allowed",
                            "process": native_input.normalise_process(proc) or "unknown",
                            "policy": rule,
                        },
                        **self._sensitive_fields("app-denylist"),
                    },
                    redact_from=args,
                ))
        return None

    def _app_policy_denied(self, name: str, args: dict) -> bool:
        """Read-only CU_APP_ALLOWLIST/DENYLIST verdict (used by risk + dry_run)."""
        if not self._app_policy_active():
            return False
        policy = self._human_policy
        targets = self._app_policy_targets(name, args)
        if not targets and not policy.get("app_allowlist"):
            return False
        for proc in (targets or [""]):
            allowed, _rule = native_input.app_allowed(
                proc, policy.get("app_allowlist") or (), policy.get("app_denylist") or ()
            )
            if not allowed:
                return True
        return False

    # -- P3-B server-side risk grading + confirmation matrix ----------------
    def _window_risk_info(self, win: dict | None) -> dict | None:
        if not isinstance(win, dict) or not win:
            return None
        hwnd = int(win.get("hwnd") or 0)
        info = dict(win)
        if hwnd and (not info.get("title") or not info.get("process")):
            # A read failure must stay VISIBLE to the failure-closed grader,
            # never silently degrade a password-manager/terminal target to
            # "reversible".
            extra = input_mod.describe_window(hwnd) or {}
            if isinstance(extra, dict):
                for key in ("title", "process", "pid"):
                    if not info.get(key) and extra.get(key):
                        info[key] = extra.get(key)
        cls = info.get("class")
        if hwnd and not cls:
            cls = safety.window_class_of(hwnd)
        title = str(info.get("title") or "")
        process = str(info.get("process") or "")
        if hwnd and not title and (not process or process.casefold() == "unknown"):
            # A dead HWND describes as title="" / process="unknown"; that must
            # stay a fail-closed classification error, never silently degrade
            # to "reversible" (which would skip the confirmation gate).
            raise RuntimeError("target window metadata unreadable")
        if not (hwnd or title or process):
            return None
        return {
            "hwnd": hwnd,
            "title": title,
            "process": process,
            "class": str(cls or ""),
        }

    def _point_risk_window(self, x: int, y: int) -> dict | None:
        win = input_mod.window_at_skip_own(int(x), int(y), self._own_overlay_hwnds())
        if not win:
            # "no window under the point" must not silently read as reversible:
            # raise so the caller takes the consequential fallback.
            raise RuntimeError("no window under point")
        return self._window_risk_info(win)

    def _risk_context(
        self,
        action: str,
        args: dict,
        *,
        target_window: dict | None = None,
        risk_window: dict | None = None,
        risk_element: dict | None = None,
        denied_app: bool | None = None,
    ) -> dict:
        args = args if isinstance(args, dict) else {}
        window = None
        if isinstance(risk_window, dict) and risk_window:
            window = self._window_risk_info(risk_window)
        elif isinstance(target_window, dict) and target_window.get("hwnd"):
            window = self._window_risk_info(target_window)
        elif action in ("type_text", "key"):
            window = self._window_risk_info(input_mod.foreground_window())
        elif action in ("click", "scroll", "move"):
            x, y = args.get("x"), args.get("y")
            if (
                isinstance(x, int) and not isinstance(x, bool)
                and isinstance(y, int) and not isinstance(y, bool)
            ):
                window = self._point_risk_window(x, y)
        elif action == "focus_window":
            title = str(args.get("title") or args.get("window") or "")
            if title:
                win = _resolve_window(title, exclude_hwnds=self._own_overlay_hwnds())
                if win:
                    window = self._window_risk_info(win)
            if window is None:
                window = self._window_risk_info(input_mod.foreground_window())
        drag_from = drag_to = None
        if action == "drag":
            frm = args.get("from")
            to = args.get("to")
            if isinstance(frm, (list, tuple)) and len(frm) >= 2:
                drag_from = self._point_risk_window(int(frm[0]), int(frm[1]))
            if isinstance(to, (list, tuple)) and len(to) >= 2:
                drag_to = self._point_risk_window(int(to[0]), int(to[1]))
            if window is None:
                window = drag_to or drag_from
        element_unreadable = False
        if action == "type_text" and not (isinstance(risk_element, dict) and risk_element):
            # P3-B: type_text's target element is the focused UIA control.  A
            # read-only GetFocusedElement probe feeds the sensitive-input-field
            # rule.  When it cannot answer (or would read ANOTHER window's
            # focused element, e.g. dry_run with window: not focused), keep the
            # window-level context and mark the element unreadable instead of
            # throwing the window verdict away.
            probe = None
            target_hwnd = int((window or {}).get("hwnd") or 0)
            try:
                fg_hwnd = int((input_mod.foreground_window() or {}).get("hwnd") or 0)
            except Exception:
                fg_hwnd = 0
            same_window = not (
                target_hwnd and fg_hwnd and target_hwnd != fg_hwnd
            )
            if same_window:
                probe = uia_mod.probe_focused_element(
                    cancel_event=getattr(self.session, "stop_event", None)
                )
            if (
                probe is None
                or not probe.get("uia_available", False)
                or not probe.get("found")
                or not isinstance(probe.get("element"), dict)
            ):
                element_unreadable = True
            else:
                risk_element = probe["element"]
        element = None
        if isinstance(risk_element, dict) and risk_element:
            el_hwnd = int(risk_element.get("hwnd") or 0)
            if el_hwnd and window is None:
                window = self._window_risk_info({"hwnd": el_hwnd})
            element = {
                "name": str(risk_element.get("name") or ""),
                "automation_id": str(risk_element.get("automation_id") or ""),
                "class": str(risk_element.get("class") or ""),
                "role": str(risk_element.get("role") or ""),
                "is_password": bool(risk_element.get("is_password", False)),
                "is_password_process": bool(risk_element.get("is_password_process", False)),
            }
        # P3-B elevation / secure-desktop context for point targets (read-only),
        # so `move`/click on an elevated window is sensitive too.
        elevated = False
        elevation_detail = None
        elevation_target = None
        elev_xy = None
        if action in ("click", "scroll", "move"):
            x, y = args.get("x"), args.get("y")
            if (
                isinstance(x, int) and not isinstance(x, bool)
                and isinstance(y, int) and not isinstance(y, bool)
            ):
                elev_xy = (x, y)
        elif action == "drag":
            frm = args.get("from")
            if isinstance(frm, (list, tuple)) and len(frm) >= 2:
                elev_xy = (int(frm[0]), int(frm[1]))
        if elev_xy is not None:
            own = self._own_overlay_hwnds()
            if own:
                elev = safety.target_elevation(
                    int(elev_xy[0]), int(elev_xy[1]), skip_hwnds=own
                )
            else:
                elev = safety.target_elevation(int(elev_xy[0]), int(elev_xy[1]))
            elevated = elev.get("verdict") == "elevated"
            if elevated:
                elevation_detail = elev.get("detail")
                elevation_target = elev.get("target")
        secure_active = bool((safety.secure_desktop_probe() or {}).get("active"))
        if denied_app is None and action in MUTATING and self._app_policy_active():
            denied_app = self._app_policy_denied(action, args)
        return {
            "window": window or {},
            "element": element,
            "drag_from": drag_from,
            "drag_to": drag_to,
            "denylisted_app": bool(denied_app),
            "terminal_typing_allowed": self._allow_terminal_typing(),
            "elevated": bool(elevated),
            "secure_desktop": secure_active,
            "element_unreadable": bool(element_unreadable),
            "elevation_detail": elevation_detail,
            "elevation_target": elevation_target,
        }

    def _assess_context(self, action: str, context: dict) -> dict:
        try:
            info = risk_mod.assess(action, context, self._risk_policy)
        except Exception as exc:
            self._log(f"WARNING risk classification failed: {type(exc).__name__}: {exc}")
            return risk_mod.fallback(
                risk_mod.FALLBACK_CLASSIFICATION_ERROR, self._risk_policy
            )
        if info.get("risk_reason") == risk_mod.FALLBACK_CLASSIFICATION_ERROR:
            self._log("WARNING risk classification failed — falling back to consequential")
        return info

    def _assess_action_risk(
        self,
        action: str,
        args: dict,
        *,
        target_window: dict | None = None,
        risk_window: dict | None = None,
        risk_element: dict | None = None,
        denied_app: bool | None = None,
    ) -> dict:
        try:
            context = self._risk_context(
                action, args, target_window=target_window, risk_window=risk_window,
                risk_element=risk_element, denied_app=denied_app,
            )
        except Exception as exc:
            self._log(f"WARNING risk context failed: {type(exc).__name__}: {exc}")
            return risk_mod.fallback(
                risk_mod.FALLBACK_CLASSIFICATION_ERROR, self._risk_policy
            )
        info = self._assess_context(action, context)
        if info.get("risk_reason") == "elevation" and isinstance(info, dict):
            info["_elevation_detail"] = context.get("elevation_detail")
            info["_elevation_target"] = context.get("elevation_target")
        return info

    @staticmethod
    def _risk_fields(info: dict) -> dict:
        out = {"risk": info.get("risk") or risk_mod.RISK_REVERSIBLE}
        if info.get("risk_reason"):
            out["risk_reason"] = info["risk_reason"]
        out["confirmation_required"] = bool(info.get("confirmation_required"))
        if info.get("confirmation") is not None:
            out["confirmation"] = info["confirmation"]
        return out

    @staticmethod
    def _sensitive_fields(reason: str) -> dict:
        return {
            "risk": risk_mod.RISK_SENSITIVE,
            "risk_reason": reason,
            "confirmation_required": False,
        }

    @staticmethod
    def _sensitive_risk_hint(reason: str | None, code: str) -> str:
        if reason == "terminal-input":
            return HINT_SENSITIVE_TARGET
        if reason == "password-field":
            return HINT_PASSWORD_TARGET
        if reason == "password-manager":
            return HINT_PASSWORD_MANAGER + SENSITIVE_HANDOFF_NOTE
        if reason == "captcha":
            return HINT_CAPTCHA_RISK + SENSITIVE_HANDOFF_NOTE
        if code == "secure-desktop":
            return HINT_SECURE + SENSITIVE_HANDOFF_NOTE
        if code == "needs-elevation":
            return HINT_ELEVATION + SENSITIVE_HANDOFF_NOTE
        if reason == "app-denylist":
            return HINT_APP_NOT_ALLOWED
        return HINT_SENSITIVE_RISK.format(reason=reason or "sensitive") + SENSITIVE_HANDOFF_NOTE

    def _sensitive_risk_refusal(
        self, action: str, args_echo: dict, info: dict, redact_from: dict | None = None
    ) -> dict:
        reason = info.get("risk_reason")
        code = risk_mod.refusal_code_for(reason)
        hint = self._sensitive_risk_hint(reason, code)
        extra = self._risk_fields(info)
        if reason == "elevation":
            # Keep the evidence the old elevation gate carried (detail/target).
            if info.get("_elevation_detail") is not None:
                extra["detail"] = info.get("_elevation_detail")
            if info.get("_elevation_target") is not None:
                extra["target"] = info.get("_elevation_target")
        return self._refuse(action, code, args_echo, hint, extra, redact_from=redact_from)

    # -- P3-C physical human confirmation -----------------------------------
    def _confirmation_armed(self) -> bool:
        """True when the keyboard hook is installed AND exposes confirm events."""
        mon = self.input_monitor
        if mon is None:
            return False
        try:
            snap = mon.snapshot() or {}
            armed = bool(snap.get("armed", False))
        except Exception:
            return False
        if not armed:
            return False
        return callable(getattr(mon, "confirm_event_seq", None)) and callable(
            getattr(mon, "confirm_action_since", None)
        )

    def _confirmation_seq(self) -> int:
        mon = self.input_monitor
        try:
            return int(mon.confirm_event_seq())
        except Exception:
            return 0

    def _confirmation_action_since(self, seq: int) -> str | None:
        mon = self.input_monitor
        try:
            action = mon.confirm_action_since(int(seq))
        except Exception:
            return None
        return action if action in ("approve", "deny") else None

    @staticmethod
    def _confirmation_selector(action: str, raw_args) -> str | None:
        """The window selector the caller named (`window:` or focus_window title)."""
        args = raw_args if isinstance(raw_args, dict) else {}
        win = args.get("window")
        if win and action != "move":
            # `move` acts on coordinates and ignores `window:`.
            return str(win)
        if action == "focus_window":
            title = args.get("title")
            if title:
                return str(title)
        return None

    def _confirmation_target_hwnd(
        self, action: str, raw_args, *, target_window=None, risk_element=None,
        window_selector=None,
    ) -> int:
        args = raw_args if isinstance(raw_args, dict) else {}
        selector = window_selector or self._confirmation_selector(action, args)
        if selector:
            try:
                win = _resolve_window(
                    str(selector), exclude_hwnds=self._own_overlay_hwnds()
                )
                if int(win.get("hwnd") or 0):
                    return int(win.get("hwnd"))
            except Exception:
                pass  # fall through to the caller's resolved target / point probe
        if isinstance(target_window, dict) and target_window.get("hwnd"):
            return int(target_window.get("hwnd") or 0)
        if isinstance(risk_element, dict) and risk_element.get("hwnd"):
            return int(risk_element.get("hwnd") or 0)
        try:
            if action in ("type_text", "key"):
                return int((input_mod.foreground_window() or {}).get("hwnd") or 0)
            if action in ("click", "scroll", "move"):
                x, y = args.get("x"), args.get("y")
                if isinstance(x, int) and isinstance(y, int):
                    win = input_mod.window_at_skip_own(
                        x, y, self._own_overlay_hwnds()
                    ) or {}
                    return int(win.get("hwnd") or 0)
            if action == "drag":
                to = args.get("to")
                if isinstance(to, (list, tuple)) and len(to) >= 2:
                    win = input_mod.window_at_skip_own(
                        int(to[0]), int(to[1]), self._own_overlay_hwnds()
                    ) or {}
                    return int(win.get("hwnd") or 0)
        except Exception:
            return 0
        return 0

    def _confirmation_snapshot(
        self, action: str, raw_args, *, target_window=None, risk_element=None,
        window_selector=None,
    ) -> dict:
        """Frozen in-memory confirmation snapshot (binding hash never leaves)."""
        args = raw_args if isinstance(raw_args, dict) else {}
        sess = self.session
        selector = window_selector or self._confirmation_selector(action, args)
        selector = str(selector) if selector else None
        hwnd = self._confirmation_target_hwnd(
            action, args, target_window=target_window, risk_element=risk_element,
            window_selector=selector,
        )
        expect_tree = args.get("expect_tree_sha1")
        ref = args.get("ref")
        return {
            "binding_sha256": confirmation_mod.binding_sha256(
                action, args, target_hwnd=hwnd,
                expect_tree_sha1=expect_tree, ref=ref,
                session_seq=int(sess.session_seq),
            ),
            "target_hwnd": int(hwnd),
            # Kept so a stale recheck re-resolves the ORIGINAL selector instead
            # of trusting a pre-wait window dict that a dead window cannot refute.
            "window": selector,
            "expect_tree_sha1": expect_tree,
            "ref": ref,
            "session_seq": int(sess.session_seq),
            "workspace_entered": bool(
                getattr(sess, "workspace_entered_by_session", False)
            ),
            "exec_mode": str(getattr(sess, "exec_mode_effective", "")),
        }

    def _confirmation_snapshot_matches(
        self, stored, action: str, raw_args, *, target_window=None, risk_element=None
    ) -> bool:
        if not isinstance(stored, dict) or not stored.get("binding_sha256"):
            return False
        try:
            current = self._confirmation_snapshot(
                action, raw_args, target_window=target_window, risk_element=risk_element,
                window_selector=stored.get("window"),
            )
        except Exception:
            return False
        return (
            stored.get("binding_sha256") == current.get("binding_sha256")
            and int(stored.get("session_seq", -1)) == int(current.get("session_seq", -2))
        )

    def _confirmation_banner_text(
        self, action: str, raw_args, *, target_window=None, risk_element=None
    ) -> str:
        target_title = None
        args = raw_args if isinstance(raw_args, dict) else {}
        try:
            if isinstance(target_window, dict):
                win = self._window_risk_info(target_window) or {}
                target_title = win.get("title") or target_window.get("title")
            elif isinstance(risk_element, dict) and risk_element.get("hwnd"):
                win = self._window_risk_info(
                    {"hwnd": int(risk_element.get("hwnd") or 0)}
                ) or {}
                target_title = win.get("title")
            elif action in ("type_text", "key"):
                win = self._window_risk_info(input_mod.foreground_window()) or {}
                target_title = win.get("title")
            elif action in ("click", "scroll", "move"):
                x, y = args.get("x"), args.get("y")
                if isinstance(x, int) and isinstance(y, int):
                    win = self._window_risk_info(
                        input_mod.window_at_skip_own(x, y, self._own_overlay_hwnds())
                        or {}
                    ) or {}
                    target_title = win.get("title")
            elif action == "drag":
                to = args.get("to")
                if isinstance(to, (list, tuple)) and len(to) >= 2:
                    win = self._window_risk_info(
                        input_mod.window_at_skip_own(
                            int(to[0]), int(to[1]), self._own_overlay_hwnds()
                        )
                        or {}
                    ) or {}
                    target_title = win.get("title")
            elif action == "focus_window":
                title = str(args.get("title") or args.get("window") or "")
                if title:
                    try:
                        resolved = _resolve_window(
                            title, exclude_hwnds=self._own_overlay_hwnds()
                        )
                        target_title = (resolved or {}).get("title") or title
                    except Exception:
                        target_title = title
        except Exception:
            target_title = None
        element_name = None
        if isinstance(risk_element, dict):
            element_name = str(risk_element.get("name") or "")
        return confirmation_mod.confirmation_banner_text(
            action, raw_args, target_title=target_title, element_name=element_name
        )

    def _confirmation_banner_show(self, text: str) -> bool:
        ind = self.indicator
        if ind is None:
            return False  # CU_INDICATOR off / bare server: hotkey-only, no banner
        show = getattr(ind, "show_banner_now", None)
        if callable(show):
            try:
                show(text)
                return True
            except Exception:
                pass
        fn = getattr(ind, "set_banner_text", None)
        if callable(fn):
            try:
                fn(text)
                return True
            except Exception:
                return False
        return False

    def _confirmation_banner_clear(self) -> None:
        ind = self.indicator
        if ind is None:
            return
        fn = getattr(ind, "set_banner_text", None)
        if callable(fn):
            try:
                fn(None)
                return
            except Exception:
                pass
        fn = getattr(ind, "clear_banner_text", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass

    def _confirmation_sound(self) -> None:
        ind = self.indicator
        if ind is None:
            return
        fn = getattr(ind, "play_confirm_tone", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass

    def _confirmation_window_alive(self, hwnd: int) -> bool:
        """True when `hwnd` still names a live window.

        `input.describe_window(dead)` is still a truthy dict (title "", process
        "unknown", pid 0, rect None), so truthiness proves nothing: a dead
        window has no title, no real process AND no class name.
        """
        try:
            info = input_mod.describe_window(int(hwnd)) or {}
        except Exception:
            return False
        if not isinstance(info, dict) or not info:
            return False
        title = str(info.get("title") or "").strip()
        process = str(info.get("process") or "").strip().lower()
        if title or process not in ("", "unknown"):
            return True
        try:
            cls = str(safety.window_class_of(int(hwnd)) or "").strip()
        except Exception:
            cls = ""
        return bool(cls)

    def _confirmation_stale_reason(
        self, snapshot, action: str, raw_args, *, target_window=None,
        risk_element=None, include_probes: bool = True,
    ) -> str | None:
        """Why the approved snapshot no longer holds (None = still valid).

        `include_probes=False` runs inside the inject lock: only cheap checks
        (in-memory state + Win32 window liveness/resolution) — the slow UIA
        `probe_runtime_alive` stays outside the lock.
        """
        if not isinstance(snapshot, dict):
            return "no-snapshot"
        if self.panic.state != "ai":
            return "user-took-control"
        sess = self.session
        stop_event = getattr(sess, "stop_event", None)
        if sess.state != session_mod.ACTIVE or (
            stop_event is not None and stop_event.is_set()
        ):
            return "session-stopped"
        if int(sess.session_seq) != int(snapshot.get("session_seq", -1)):
            return "session-seq-changed"
        if bool((safety.secure_desktop_probe() or {}).get("active")):
            return "desktop-changed"
        if bool(getattr(sess, "workspace_entered_by_session", False)) != bool(
            snapshot.get("workspace_entered", False)
        ):
            return "workspace-changed"
        if str(getattr(sess, "exec_mode_effective", "")) != str(
            snapshot.get("exec_mode", "")
        ):
            return "desktop-changed"
        target_hwnd = int(snapshot.get("target_hwnd") or 0)
        selector = snapshot.get("window")
        reeval_window = target_window
        if selector:
            # Re-resolve the ORIGINAL selector: the pre-wait window dict is
            # stale by definition and its hwnd would always "match" itself.
            try:
                reeval_window = _resolve_window(
                    str(selector), exclude_hwnds=self._own_overlay_hwnds()
                )
            except Exception:
                return "target-window-gone"
            fresh_hwnd = int((reeval_window or {}).get("hwnd") or 0)
            if not fresh_hwnd:
                return "target-window-gone"
            if not self._confirmation_window_alive(fresh_hwnd):
                return "target-window-gone"
            if target_hwnd and fresh_hwnd != target_hwnd:
                return "target-changed"
            target_hwnd = fresh_hwnd
        elif target_hwnd:
            if not self._confirmation_window_alive(target_hwnd):
                return "target-window-gone"
        try:
            current = self._confirmation_snapshot(
                action, raw_args, target_window=reeval_window,
                risk_element=risk_element, window_selector=selector,
            )
        except Exception:
            return "target-changed"
        if int(current.get("target_hwnd") or 0) != target_hwnd:
            return "target-changed"
        if current.get("binding_sha256") != snapshot.get("binding_sha256"):
            return "binding-mismatch"
        if include_probes:
            ref = snapshot.get("ref")
            if ref:
                entry = self._uia_refs.get(str(ref))
                if entry is None:
                    return "ref-gone"
                try:
                    alive = uia_mod.probe_runtime_alive(
                        {"hwnd": int(entry.get("hwnd") or 0)}, dict(entry)
                    )
                except Exception:
                    return "ref-unverified"
                if alive.get("found") is not True:
                    return "ref-gone" if alive.get("found") is False else "ref-unverified"
        return None

    def _confirmation_stale_refusal(
        self, snapshot, action: str, raw_args, *, target_window=None,
        risk_element=None, risk_fields=None, redact_from=None, args_echo=None,
        include_probes: bool = True,
    ) -> dict | None:
        reason = self._confirmation_stale_reason(
            snapshot, action, raw_args,
            target_window=target_window, risk_element=risk_element,
            include_probes=include_probes,
        )
        if reason is None:
            return None
        fields = dict(risk_fields or {})
        echo = (
            args_echo if isinstance(args_echo, dict)
            else (raw_args if isinstance(raw_args, dict) else {})
        )
        if reason == "user-took-control":
            return self._refuse(
                action, "user-took-control", echo, self._hint_user_control(),
                {**fields, "state": self.panic.snapshot(), "confirm_armed": True},
                redact_from=redact_from,
            )
        return self._refuse(
            action, "confirmation-stale", echo,
            HINT_CONFIRMATION_STALE.format(reason=reason),
            {**fields, "confirm_armed": True, "detail": reason},
            redact_from=redact_from,
        )

    def _run_confirmation(
        self, action: str, args_echo: dict, raw_args, *, target_window=None,
        risk_fields=None, risk_element=None, redact_from=None, window_selector=None,
    ) -> dict | None:
        """Block until physical Ctrl+Alt+Shift+F9/F8; returns refusal or None."""
        risk_fields = dict(risk_fields or {})
        if not self._confirmation_armed():
            return self._refuse(
                action, "confirmation-unavailable", args_echo,
                HINT_CONFIRMATION_UNAVAILABLE,
                {**risk_fields, "confirm_armed": False},
                redact_from=redact_from,
            )
        snapshot = self._confirmation_snapshot(
            action, raw_args, target_window=target_window, risk_element=risk_element,
            window_selector=window_selector,
        )
        start_seq = self._confirmation_seq()
        banner = self._confirmation_banner_text(
            action, raw_args, target_window=target_window, risk_element=risk_element
        )
        self._confirmation_banner_show(banner)
        self._confirmation_sound()
        outcome = None
        cancel_detail = "session-stopped"
        try:
            timeout_s = max(
                0.0, float(self._risk_policy.get("confirm_timeout_s") or 15)
            )
            deadline = time.monotonic() + timeout_s
            sess = self.session
            stop_event = getattr(sess, "stop_event", None)
            while True:
                if self.panic.state != "ai":
                    outcome = "panic"
                    break
                if sess.state != session_mod.ACTIVE or (
                    stop_event is not None and stop_event.is_set()
                ):
                    outcome = "cancelled"
                    if stop_event is not None and stop_event.is_set():
                        cancel_detail = "session-stopped"
                    else:
                        cancel_detail = "session-not-started"
                    break
                fired = self._confirmation_action_since(start_seq)
                if fired == "approve":
                    outcome = "approved"
                    break
                if fired == "deny":
                    outcome = "denied"
                    break
                now = time.monotonic()
                if now >= deadline:
                    outcome = "timeout"
                    break
                step = min(confirmation_mod.CONFIRM_POLL_S, max(0.0, deadline - now))
                self._wait_on(stop_event, step)
        finally:
            self._confirmation_banner_clear()
        if outcome == "approved":
            self._confirmed_binding = snapshot
            return None
        if outcome == "denied":
            return self._refuse(
                action, "confirmation-denied", args_echo, HINT_CONFIRMATION_DENIED,
                {**risk_fields, "confirm_armed": True}, redact_from=redact_from,
            )
        if outcome == "timeout":
            return self._refuse(
                action, "confirmation-timeout", args_echo,
                HINT_CONFIRMATION_TIMEOUT.format(seconds=int(round(timeout_s))),
                {**risk_fields, "confirm_armed": True}, redact_from=redact_from,
            )
        if outcome == "panic":
            return self._refuse(
                action, "user-took-control", args_echo, self._hint_user_control(),
                {**risk_fields, "state": self.panic.snapshot(), "confirm_armed": True},
                redact_from=redact_from,
            )
        # Stop / session ended mid-wait: the panic state is still "ai", so a
        # user-took-control refusal would contradict itself.
        return self._refuse(
            action, "confirmation-stale", args_echo,
            HINT_CONFIRMATION_STALE.format(reason=cancel_detail),
            {**risk_fields, "confirm_armed": True, "detail": cancel_detail},
            redact_from=redact_from,
        )

    def _postcondition_root_window(self, target_window: dict | None) -> dict:
        hwnd = int((target_window or {}).get("hwnd") or 0)
        if hwnd:
            try:
                info = input_mod.describe_window(hwnd) or {}
            except Exception:
                info = {}
            if isinstance(info, dict) and info:
                out = dict(info)
                out.setdefault("hwnd", hwnd)
                return out
            return {"hwnd": hwnd}
        try:
            win = input_mod.foreground_window() or {}
        except Exception:
            win = {}
        return win if isinstance(win, dict) else {}

    def _evaluate_expect_after(
        self, expect_after, target_window: dict | None
    ) -> tuple[str, list[dict]]:
        """P2-B: evaluate `expect_after` via postcondition probes (UIA may be unknown)."""
        if not isinstance(expect_after, dict):
            return postcondition_mod.evaluate(None, {})
        try:
            return self._evaluate_expect_after_probes(expect_after, target_window)
        except Exception as exc:
            # A probe/evaluator failure happens AFTER injection+budget; it may
            # never escape `_mutate` — report unknown with the error name.
            return "unknown", [
                {
                    "name": "expect_after",
                    "ok": None,
                    "evidence": {"error": type(exc).__name__},
                }
            ]

    def _evaluate_expect_after_probes(
        self, expect_after: dict, target_window: dict | None
    ) -> tuple[str, list[dict]]:
        root = self._postcondition_root_window(target_window)

        def find_windows_fn(needle):
            return input_mod.find_windows(needle, limit=8)

        def foreground_fn():
            return input_mod.foreground_window()

        def probe_runtime_alive_fn(ref):
            entry = self._uia_refs.get(str(ref))
            if entry is None:
                # A ref unknown to this session (cleared by start/stop) is NOT
                # evidence the element is gone -> unknown, same as element_value.
                return {"uia_available": True, "found": None, "reason": "unknown-ref"}
            hwnd = int(entry.get("hwnd") or 0)
            return uia_mod.probe_runtime_alive({"hwnd": hwnd}, dict(entry))

        def find_elements_fn(role, name):
            return uia_mod.find_elements(
                root, role=role, name=name, include_offscreen=True
            )

        def read_element_value_fn(ref):
            entry = self._uia_refs.get(str(ref))
            if entry is None:
                return {
                    "uia_available": True,
                    "available": False,
                    "is_password": None,
                    "value": None,
                    "reason": "unknown-ref",
                }
            hwnd = int(entry.get("hwnd") or 0)
            return uia_mod.read_element_value(
                {"hwnd": hwnd}, dict(entry), password_process=self._uia_password_process(hwnd)
            )

        probes = {
            "find_windows": find_windows_fn,
            "foreground_window": foreground_fn,
            "probe_runtime_alive": probe_runtime_alive_fn,
            "find_elements": find_elements_fn,
            "read_element_value": read_element_value_fn,
        }
        return postcondition_mod.evaluate(expect_after, probes)

    # -- the mutating pipeline --------------------------------------------
    def _pre_inject_refusal(self, action: str, args_echo: dict, pulse_xy, redact_from: dict | None = None) -> dict | None:
        """Last-moment recheck just before SendInput (caller holds `session._inject_lock`).

        Returns a refusal envelope, or None when the injection may proceed.
        """
        sess = self.session
        if self.panic.state != "ai":
            self._indicate(pulse_xy)
            return self._refuse(
                action, "user-took-control", args_echo, self._hint_user_control(),
                {"state": self.panic.snapshot()}, redact_from=redact_from,
            )
        stop_event = sess.stop_event
        if sess.state != session_mod.ACTIVE or (stop_event is not None and stop_event.is_set()):
            return self._refuse(
                action, "session-not-started", args_echo, HINT_NOT_STARTED,
                {"session": {"state": sess.state, "active": False}}, redact_from=redact_from,
            )
        probe = safety.secure_desktop_probe()
        if probe["active"]:
            return self._refuse(
                action, "secure-desktop", args_echo,
                HINT_SECURE + SENSITIVE_HANDOFF_NOTE,
                {"detail": probe["reason"], **self._sensitive_fields("secure-desktop")},
                redact_from=redact_from,
            )
        if sess.exec_mode_effective == "virtual-desktop":
            # TOCTOU recheck right before the injection: a Win+Ctrl+Left just
            # before SendInput must not deliver the click to the user's desktop.
            active = self.workspace.current_desktop_id()
            bound = self.workspace.bound_desktop_id
            if not active or not bound or active != bound:
                return self._refuse(
                    action, "workspace-not-active", args_echo, HINT_WORKSPACE_NOT_ACTIVE,
                    {"workspace": self._workspace_status()}, redact_from=redact_from,
                )
        return None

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
        target_window: dict | None = None,
        redact_from: dict | None = None,
        yield_gate: bool = True,
        inject_meta: dict | None = None,
        cursor_final_xy: tuple[int, int] | None = None,
        expect_after: dict | None = None,
        risk_window: dict | None = None,
        risk_element: dict | None = None,
    ) -> dict:
        started = time.perf_counter()
        track_cursor = action in ("click", "drag")
        cursor_before = None
        cursor_after = None
        cursor_restored = False

        # 1) human holds the panic toggle
        if self.panic.state != "ai":
            # The refusal also re-arms the indicator in its amber "you have taken
            # over" state, so the human sees WHY nothing is being injected.
            self._indicate(pulse_xy if pulse_xy is not None else elevation_xy)
            return self._refuse(action, "user-took-control", args_echo, self._hint_user_control(), {"state": self.panic.snapshot()})

        # 2) the input desktop is not ours (UAC / lock screen)
        probe = safety.secure_desktop_probe()
        if probe["active"]:
            return self._refuse(
                action, "secure-desktop", args_echo,
                HINT_SECURE + SENSITIVE_HANDOFF_NOTE,
                {"detail": probe["reason"], **self._sensitive_fields("secure-desktop")},
                redact_from=redact_from,
            )

        raw_args = redact_from if isinstance(redact_from, dict) else args_echo
        # 2c) P3-B server-side risk grading + P3-C physical confirmation.
        risk_info = self._assess_action_risk(
            action,
            raw_args,
            target_window=target_window,
            risk_window=risk_window,
            risk_element=risk_element,
        )
        risk_fields = self._risk_fields(risk_info)
        if risk_info["risk"] == risk_mod.RISK_SENSITIVE:
            return self._sensitive_risk_refusal(
                action, args_echo, risk_info, redact_from=redact_from
            )
        approved_snapshot = None
        if risk_info.get("confirmation_required"):
            confirm_window = (
                target_window
                if isinstance(target_window, dict) and target_window
                else risk_window
            )
            stored = getattr(self, "_confirmed_binding", None)
            if not self._confirmation_snapshot_matches(
                stored, action, raw_args, target_window=confirm_window,
                risk_element=risk_element,
            ):
                refusal = self._run_confirmation(
                    action, args_echo, raw_args,
                    target_window=confirm_window, risk_fields=risk_fields,
                    risk_element=risk_element, redact_from=redact_from,
                )
                if refusal is not None:
                    return refusal
                stored = getattr(self, "_confirmed_binding", None)
            stale = self._confirmation_stale_refusal(
                stored, action, raw_args,
                target_window=confirm_window, risk_element=risk_element,
                risk_fields=risk_fields, redact_from=redact_from, args_echo=args_echo,
            )
            if stale is not None:
                return stale
            approved_snapshot = stored
            risk_fields = {**risk_fields, "confirmation": "approved"}

        # 2b) P1.5 human-yield gate (physical-input monitor only; never
        # GetLastInputInfo). Patterns/UIA set_value pass yield_gate=False.
        degraded_warnings = self._human_yield_warnings()
        if yield_gate:
            refusal = self._risk_refuse_with(
                risk_fields, self._yield_precheck,
                action, args_echo,
                pulse_xy if pulse_xy is not None else elevation_xy,
                redact_from=redact_from,
                ignore_recent=approved_snapshot is not None,
            )
            if refusal is not None:
                return refusal

        # 3) first frame — as early as the pre-checks allow.  `--fast` may reuse
        # the previous action's in-memory after frame as this action's baseline.
        timeouts_before = self._indicator_timeouts()
        fast_hit = self._fast_baseline_check(region, display)
        self._fast_last_reused = bool(fast_hit is not None)
        if fast_hit is not None:
            first_frame = fast_hit["frame"]
            first_img = fast_hit["image"]
            first_clean = True
            first_reason = None
        else:
            first_frame, first_img, first_clean, first_reason = self._shot(region, display)
        # ONE Z-order snapshot per action (not per frame): occlusion is an
        # action-time property of the target and three EnumWindows passes per
        # click were measurable overhead on a real desktop.
        occ_state = self._window_occlusion(target_window) if target_window is not None else None
        if diff.is_black(first_img):
            # A second, frame-based secure-desktop signal. Checked BEFORE the
            # budget is charged so a locked session never burns the user's
            # finite action budget.
            black_probe = safety.secure_desktop_probe(frame_image=first_img)
            if black_probe["active"]:
                return self._risk_refuse_with(
                    risk_fields, self._refuse,
                    action, "secure-desktop", args_echo,
                    HINT_SECURE + SENSITIVE_HANDOFF_NOTE,
                    {"detail": black_probe["reason"],
                     **self._sensitive_fields("secure-desktop")},
                    redact_from=redact_from,
                )

        # 4) elevated target window (skip our own overlay under the point)
        if elevation_xy is not None:
            own = self._own_overlay_hwnds()
            if own:
                elevation = safety.target_elevation(
                    int(elevation_xy[0]), int(elevation_xy[1]), skip_hwnds=own
                )
            else:
                elevation = safety.target_elevation(*elevation_xy)
            if elevation["verdict"] == "elevated":
                return self._risk_refuse_with(
                    risk_fields, self._refuse,
                    action,
                    "needs-elevation",
                    args_echo,
                    HINT_ELEVATION + SENSITIVE_HANDOFF_NOTE,
                    {
                        "detail": elevation["detail"],
                        "target": elevation["target"],
                        **self._sensitive_fields("elevation"),
                    },
                    redact_from=redact_from,
                )

        # 5) focus gate — the cheapest way to stop "typed into the wrong window"
        focus = input_mod.foreground_window()
        if expect_title is not None:
            title = (focus or {}).get("title") or ""
            if expect_title.casefold() not in title.casefold():
                return self._risk_refuse_with(
                    risk_fields, self._refuse,
                    action,
                    "focus-mismatch",
                    args_echo,
                    HINT_FOCUS,
                    {"focus": {"title": title, "process": (focus or {}).get("process")},
                     "expect_title": expect_title},
                    redact_from=redact_from,
                )

        # 6) the frame the change is measured FROM, plus this desktop's idle
        #    noise floor: two consecutive captures with nothing injected between
        #    them. Sampled per action because a live desktop is never static.
        #    `--fast` reuses the previous after frame as `before` (no grab); its
        #    noise floor is measured live right after the after-frame instead.
        if fast_hit is not None:
            before_frame, before_img, before_clean, before_reason = (
                first_frame, first_img, first_clean, first_reason
            )
            baseline = {"changed_pixels_pct": None}
            floor = None
        else:
            before_frame, before_img, before_clean, before_reason = self._shot(region, display)
            if first_clean and before_clean:
                baseline = diff.compare(first_img, before_img)
                floor = diff.noise_floor(baseline["changed_pixels_pct"])
            else:
                baseline = {"changed_pixels_pct": None}
                floor = None

        # 7+8) budget + inject in ONE critical section under the session's inject
        # lock, with a last-moment recheck (panic / stop_event+state / secure
        # desktop) right before SendInput — closing the stop() TOCTOU window.
        with self.session._inject_lock:
            refusal = self._risk_refuse_with(
                risk_fields, self._pre_inject_refusal,
                action, args_echo,
                pulse_xy if pulse_xy is not None else elevation_xy,
                redact_from=redact_from,
            )
            if refusal is not None:
                return refusal
            if yield_gate:
                # Final re-read inside the inject lock (a human key press may have
                # landed between the wait and the lock; ms-level races remain and
                # are covered by mid-action interruption).
                refusal = self._risk_refuse_with(
                    risk_fields, self._yield_precheck,
                    action, args_echo,
                    pulse_xy if pulse_xy is not None else elevation_xy,
                    redact_from=redact_from,
                    ignore_recent=approved_snapshot is not None,
                )
                if refusal is not None:
                    return refusal
            if approved_snapshot is not None:
                # Re-run the stale check right before budget/inject: the
                # approved target/session snapshot must still hold.  The slow
                # UIA RuntimeId probe stays outside the inject lock.
                stale = self._confirmation_stale_refusal(
                    approved_snapshot, action, raw_args,
                    target_window=confirm_window, risk_element=risk_element,
                    risk_fields=risk_fields, redact_from=redact_from,
                    args_echo=args_echo, include_probes=False,
                )
                if stale is not None:
                    return stale
            # budget — consumed before the injection, never after
            if not self.budget.try_consume():
                snapshot = self.budget.snapshot()
                return self._risk_refuse_with(
                    risk_fields, self._refuse,
                    action, "budget-exhausted", args_echo,
                    HINT_BUDGET.format(**snapshot), {"budget": snapshot},
                    redact_from=redact_from,
                )
            # inject — with the indicator showing WHERE, on the monitor the action
            # actually targets (the elevation point when the tool has one, else
            # the live cursor).
            action_id = self.audit.next_action_id()
            self._indicate(pulse_xy if pulse_xy is not None else elevation_xy)
            if track_cursor:
                try:
                    cursor_before = input_mod.cursor_pos()
                except Exception:
                    cursor_before = None
            injection_error = None
            injection_timeout = False
            try:
                inject()
            except uia_mod.UiaActionRefused as exc:
                # The UIA action refused itself before any effect landed (element
                # vanished / became a password field / pattern gone): refund the
                # budget charge and answer with the formal refusal envelope.
                self.budget.refund()
                return self._uia_refusal_envelope(
                    action,
                    exc.code,
                    redact_from if redact_from is not None else args_echo,
                    detail=exc.detail,
                    extra=dict(risk_fields),
                )
            except uia_mod.UiaTimeout as exc:
                injection_error = f"{type(exc).__name__}: {exc}"
                injection_timeout = True
            except Exception as exc:
                injection_error = f"{type(exc).__name__}: {exc}"

        # 9) settle, then the after-frame (stop() wakes the settle early)
        settle_interrupted = False
        if settle_ms:
            settle_interrupted = self._wait_on(
                getattr(self.session, "stop_event", None), settle_ms / 1000.0
            )
        if track_cursor:
            try:
                cursor_after = input_mod.cursor_pos()
            except Exception:
                cursor_after = None
        after_frame, after_img, after_clean, after_reason = self._shot(region, display)
        noise_clean = True
        noise_reason = None
        noise_img = None
        if fast_hit is not None:
            # Live noise floor: one consecutive grab after the after-frame (no
            # injection between) — never the stale reused frame pair.
            _noise_frame, noise_img, noise_clean, noise_reason = self._shot(region, display)
            if after_clean and noise_clean:
                baseline = diff.compare(after_img, noise_img)
                floor = diff.noise_floor(baseline["changed_pixels_pct"])
            else:
                baseline = {"changed_pixels_pct": None}
                floor = None
        self._fast_store_baseline(region, display, after_frame, after_img, after_clean)

        # P1.5 cursor courtesy: never snap the pointer back by default; only
        # CU_RESTORE_CURSOR=1 AND the cursor is still where our injection left
        # it (a human move during the action wins).
        if (
            track_cursor
            and self._human_policy.get("restore_cursor")
            and cursor_before is not None
            and cursor_after is not None
            and cursor_final_xy is not None
        ):
            try:
                bx, by = int(cursor_before.get("x")), int(cursor_before.get("y"))
                ax, ay = int(cursor_after.get("x")), int(cursor_after.get("y"))
                fx, fy = int(cursor_final_xy[0]), int(cursor_final_xy[1])
                if (ax, ay) == (fx, fy) and (bx, by) != (fx, fy):
                    input_mod.move_to(bx, by)
                    cursor_restored = True
            except Exception:
                cursor_restored = False
        meta = dict(inject_meta or {})

        # The noise frame participates in `clean`: an unclean noise grab in fast
        # mode would otherwise leave floor=None and let a bare 0.01% threshold
        # issue a verdict from frames that could not be verified.
        clean = first_clean and before_clean and after_clean and noise_clean
        reason = first_reason or before_reason or after_reason or noise_reason
        if clean:
            reason = None
        # Window-target evidence: a screen crop only testifies for the target
        # window when the target was visible and unoccluded (one measurement at
        # action start).  A covered/hidden window's crop is not its own pixels.
        occlusion_free = None
        target_visible = None
        if occ_state is not None:
            occlusion_free = occ_state.get("occlusion_free")
            target_visible = occ_state.get("target_visible")
        occluded = target_window is not None and occlusion_free is False
        target_not_visible = target_window is not None and target_visible is False
        occlusion_unknown = (
            target_window is not None and occlusion_free is None and not target_not_visible
        )
        occluded_by = list((occ_state or {}).get("occluded_by") or [])
        if occluded:
            reason = "occluded-target-window"
        elif target_not_visible:
            reason = "target-not-visible"
        elif occlusion_unknown:
            reason = "occlusion-unknown"
        pixel_evidence_valid = bool(
            clean and not occluded and not target_not_visible and not occlusion_unknown
            and not settle_interrupted
        )
        if pixel_evidence_valid:
            comparison = diff.compare(before_img, after_img)
            verdict = diff.verdict(comparison["changed_pixels_pct"], floor)
            try:
                changed_regions = diff.changed_regions(before_img, after_img)
            except Exception:
                changed_regions = None
        else:
            # A frame that may contain our own border (or another window over the
            # target, a hidden target, or an unmeasured occlusion state) cannot
            # testify about what changed; a numeric verdict here would be a guess.
            comparison = {"changed_pixels_pct": None}
            verdict = "capture-contaminated"
            changed_regions = None
        postcondition, checks = self._evaluate_expect_after(expect_after, target_window)

        # The envelope reports THIS action's timeout delta, not the process-wide
        # cumulative count (a previous action's timeout is not this frame's cause).
        capture_timeouts = max(0, self._indicator_timeouts() - timeouts_before) if not clean else 0

        frames: dict = {}
        lossless = None
        lossless_error = None
        if self._replay_lossless:
            # CU_REPLAY_LOSSLESS=1: no lossy 960px JPEG evidence frames — the
            # raw-size lossless PNGs ARE the evidence (replay recomputes every
            # number from them).  Disk/privacy cost: 3 full-res PNGs per action.
            lossless, lossless_error = self._save_lossless_frames(
                action_id, first_img, before_img, after_img,
                noise_img=noise_img,
                baseline_source=(
                    "after_vs_noise" if fast_hit is not None else "first_vs_before"
                ),
            )
        else:
            frames = {
                "before": self.audit.save_frame(before_img, action_id, "before"),
                "after": self.audit.save_frame(after_img, action_id, "after"),
            }

        duration_ms = int(round((time.perf_counter() - started) * 1000))
        audit_row = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "action_id": action_id,
            "action": action,
            "args_echo": audit_mod.redact_args(action, redact_from if redact_from is not None else args_echo),
            "before_sha1": before_frame.sha1,
            "after_sha1": after_frame.sha1,
            "changed_pixels_pct": comparison["changed_pixels_pct"],
            "changed_regions": changed_regions,
            "baseline_pct": baseline["changed_pixels_pct"],
            "noise_floor_pct": floor,
            "fast_reused": bool(fast_hit is not None),
            "verdict": verdict,
            "postcondition": postcondition,
            "checks": checks,
            "capture_contaminated": not pixel_evidence_valid,
            "pixel_evidence_valid": pixel_evidence_valid,
            "clean": bool(clean),
            "capture_timeouts": capture_timeouts,
            "capture_reason": reason,
            "focus": audit_mod.redact_focus(focus),
            "active_desktop_id": (
                self.workspace.active_desktop_id
                if self.session.exec_mode_effective == "virtual-desktop"
                else None
            ),
            "duration_ms": duration_ms,
            "budget_used": self.budget.snapshot()["used"],
            "frames": frames,
            "injection_error": injection_error,
            **risk_fields,
            **self._batch_audit_fields(),
        }
        if lossless is not None:
            audit_row["lossless"] = lossless
        elif lossless_error:
            audit_row["lossless_incomplete"] = True
            audit_row["lossless_error"] = lossless_error
        if settle_interrupted:
            audit_row["settle_interrupted"] = True
        if target_window is not None:
            audit_row["capture_backend"] = "screen-crop"
            audit_row["occlusion_free"] = occlusion_free
            audit_row["target_visible"] = target_visible
        if track_cursor:
            audit_row["cursor_before"] = cursor_before
            audit_row["cursor_after"] = cursor_after
            audit_row["cursor_restored"] = cursor_restored
        for _meta_key in ("chars_sent", "keys_sent", "steps_sent", "interrupted"):
            if _meta_key in meta:
                audit_row[_meta_key] = meta[_meta_key]
        audit_info = self.audit.append(audit_row)

        envelope = {
            "ok": injection_error is None,
            "action_id": action_id,
            "action": action,
            "args_echo": args_echo,
            "before_sha1": before_frame.sha1,
            "after_sha1": after_frame.sha1,
            "changed_pixels_pct": comparison["changed_pixels_pct"],
            "changed_regions": changed_regions,
            # The verdict's own evidence: what this desktop does when nothing
            # happens, and the bar the change had to clear.
            "baseline_pct": baseline["changed_pixels_pct"],
            "noise_floor_pct": floor,
            "fast_reused": bool(fast_hit is not None),
            "verdict": verdict,
            "postcondition": postcondition,
            "checks": checks,
            "capture_contaminated": not pixel_evidence_valid,
            "pixel_evidence_valid": pixel_evidence_valid,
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
            **risk_fields,
            "budget": self._budget_block(),
            "settle_ms": settle_ms,
            "duration_ms": duration_ms,
            "audit": audit_info,
            "hint": None,
        }
        if settle_interrupted:
            envelope["settle_interrupted"] = True
        if target_window is not None:
            envelope["occlusion_free"] = occlusion_free
            envelope["target_visible"] = target_visible
            envelope["capture_backend"] = "screen-crop"
            if occ_state is not None and occ_state.get("occluded_fraction") is not None:
                envelope["occluded_fraction"] = occ_state["occluded_fraction"]
            if occluded_by:
                envelope["occluded_by"] = occluded_by
        if track_cursor:
            envelope["cursor_before"] = cursor_before
            envelope["cursor_after"] = cursor_after
            envelope["cursor_restored"] = cursor_restored
        if degraded_warnings:
            envelope["warnings"] = list(degraded_warnings)
        if injection_error:
            envelope["ok"] = False
            envelope["injection_error"] = injection_error
            if injection_timeout:
                envelope["hint"] = (
                    "UIA 动作超时，结果未知：先 inspect / screenshot 复核目标状态，"
                    "不要假定动作没有发生或已经生效。"
                )
            else:
                envelope["hint"] = "注入失败，什么都没有发生：" + injection_error
        elif meta.get("interrupted"):
            interrupted_reason = str(meta.get("interrupted"))
            envelope["ok"] = False
            envelope["interrupted"] = interrupted_reason
            for _key in (
                "chars_sent_before_interrupt",
                "keys_sent_before_interrupt",
                "steps_sent_before_interrupt",
            ):
                if _key in meta:
                    envelope[_key] = meta[_key]
            envelope["hint"] = (
                HINT_STOP_INTERRUPTED
                if interrupted_reason == "stop"
                else HINT_USER_INTERRUPTED
            )
        elif occluded:
            envelope["hint"] = HINT_OCCLUDED_TARGET
        elif target_not_visible:
            envelope["hint"] = HINT_TARGET_NOT_VISIBLE
        elif occlusion_unknown:
            envelope["hint"] = HINT_OCCLUSION_UNKNOWN
        elif settle_interrupted:
            envelope["hint"] = HINT_SETTLE_INTERRUPTED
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

    def _window_frame(self, region, display, window_target, backend_pref: str) -> dict:
        """Capture a frame for `screenshot`, honouring the native window backend.

        A plain screenshot (no window target) always uses screen-crop.  A window
        target consults the EnumWindows Z-order: `auto` keeps the fast
        screen-crop when the target is unoccluded and probes PrintWindow when it
        is not; `print-window` always probes PrintWindow; either falls back to
        screen-crop (with print_window_failed) when PrintWindow fails, times out
        or returns a blank bitmap.
        """
        if window_target is None:
            frame, image, clean, reason = self._shot(region, display)
            return {
                "frame": frame,
                "image": image,
                "clean": clean,
                "reason": reason,
                "backend": "screen-crop",
                "occlusion_free": None,
                "target_visible": None,
                "occluded_fraction": None,
                "pixel_evidence_valid": bool(clean and reason is None),
                "print_window_failed": None,
                "occluded_by": [],
            }
        hwnd = int(window_target.get("hwnd") or 0)
        occ = self._window_occlusion(window_target)
        occlusion_free = occ.get("occlusion_free")
        target_visible = occ.get("target_visible")
        occluded_by = list(occ.get("occluded_by") or [])
        occluded_fraction = occ.get("occluded_fraction")
        print_window_failed = None
        # `auto` probes PrintWindow whenever screen-crop is NOT proven clean:
        # occluded, hidden/minimized target, or an unmeasured state (unknown is
        # never treated as free).
        if backend_pref == "print-window" or (
            backend_pref == "auto" and occlusion_free is not True
        ):
            attempt = capture_backend_mod.print_window_attempt(hwnd)
            print_window_failed = attempt.get("failed")
            image = attempt.get("image")
            if image is not None:
                frame = capture_backend_mod.frame_from_image(
                    image, int(attempt.get("left") or 0), int(attempt.get("top") or 0)
                )
                return {
                    "frame": frame,
                    "image": image,
                    "clean": True,
                    "reason": None,
                    "backend": "print-window",
                    "occlusion_free": occlusion_free,
                    "target_visible": target_visible,
                    "occluded_fraction": occluded_fraction,
                    "pixel_evidence_valid": True,
                    "print_window_failed": None,
                    "occluded_by": occluded_by,
                }
        frame, image, clean, reason = self._shot(region, display)
        if target_visible is False:
            pixel_valid = False  # target hidden/minimized: the crop is not its content
        elif occlusion_free is None:
            pixel_valid = None  # occlusion unknown: never claimed as valid
        else:
            pixel_valid = bool(clean and reason is None and occlusion_free is True)
        return {
            "frame": frame,
            "image": image,
            "clean": clean,
            "reason": reason,
            "backend": "screen-crop",
            "occlusion_free": occlusion_free,
            "target_visible": target_visible,
            "occluded_fraction": occluded_fraction,
            "pixel_evidence_valid": pixel_valid,
            "print_window_failed": print_window_failed,
            "occluded_by": occluded_by,
        }

    @staticmethod
    def _display_is_virtual_screen(display: int) -> bool:
        """True when display N's rect IS the whole virtual screen."""
        try:
            monitors = capture.monitors()
            idx = int(display)
            if idx < 0 or idx >= len(monitors):
                return False
            mon = monitors[idx]
            vs = capture.virtual_screen()
            return (int(mon["x"]), int(mon["y"]), int(mon["w"]), int(mon["h"])) == (
                int(vs["x"]),
                int(vs["y"]),
                int(vs["w"]),
                int(vs["h"]),
            )
        except Exception:
            return False

    def _screenshot(self, args: dict) -> dict:
        region = args.get("region")
        display = args.get("display")
        include_image = bool(args.get("include_image", False))
        max_width = int(args.get("max_width", 1280))
        backend_pref = str(args.get("capture_backend") or "auto")
        window_target = self._dispatch_target
        if backend_pref == "print-window" and window_target is None:
            raise ToolFailure(
                "screenshot: capture_backend 'print-window' needs window: (a title substring)"
            )

        timeouts_before = self._indicator_timeouts()
        shot = self._window_frame(region, display, window_target, backend_pref)
        frame, image, clean, reason = shot["frame"], shot["image"], shot["clean"], shot["reason"]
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
        if window_target is not None:
            text["capture_backend"] = shot["backend"]
            text["occlusion_free"] = shot["occlusion_free"]
            text["target_visible"] = shot["target_visible"]
            text["pixel_evidence_valid"] = shot["pixel_evidence_valid"]
            if shot["occluded_fraction"] is not None:
                text["occluded_fraction"] = shot["occluded_fraction"]
            if shot["print_window_failed"]:
                text["print_window_failed"] = shot["print_window_failed"]
            if shot["occluded_by"]:
                text["occluded_by"] = shot["occluded_by"]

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
        if window_target is not None and shot["backend"] == "screen-crop":
            if shot["occlusion_free"] is False:
                text["capture_contaminated"] = True
                text["capture_reason"] = "occluded-target-window"
                text["capture_note"] = HINT_OCCLUDED_TARGET
            elif shot["target_visible"] is False:
                text["capture_contaminated"] = True
                text["capture_reason"] = "target-not-visible"
                text["capture_note"] = HINT_TARGET_NOT_VISIBLE

        # Read-only is not unaudited: the tool that can put a whole screen on
        # disk writes a row like every mutating tool.  The row names its files
        # RELATIVE to the audit dir (an absolute path would name the user's
        # folders for no reviewer benefit), never carries the decoded image, and
        # fingerprints the window title like every other row.
        audit_row = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "action_id": action_id,
            "action": "screenshot",
            "args_echo": audit_mod.redact_args(
                "screenshot",
                {
                    "region": region,
                    "display": display,
                    "include_image": include_image,
                    "max_width": max_width,
                    "capture_backend": backend_pref,
                },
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
            "capture_contaminated": bool(
                (not clean)
                or (window_target is not None and shot["occlusion_free"] is False)
                or (window_target is not None and shot["target_visible"] is False)
            ),
            "capture_reason": text.get("capture_reason", reason),
            "active_window": audit_mod.redact_focus(active),
            "budget_used": self.budget.snapshot()["used"],
            **self._batch_audit_fields(),
        }
        if window_target is not None:
            audit_row["capture_backend"] = shot["backend"]
            audit_row["occlusion_free"] = shot["occlusion_free"]
            audit_row["target_visible"] = shot["target_visible"]
            audit_row["pixel_evidence_valid"] = shot["pixel_evidence_valid"]
            if shot["occluded_fraction"] is not None:
                audit_row["occluded_fraction"] = shot["occluded_fraction"]
        audit_info = self.audit.append(audit_row)
        text["audit"] = audit_info

        content = [{"type": "text", "text": ""}]
        attached_size = None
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
                    attached_size = [int(detail["width"]), int(detail["height"])]
                    content.append({"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/jpeg"})
        if attached_size is not None:
            basis_keys: list[str] = []
            if window_target is not None:
                basis_keys.append(f"hwnd:{int(window_target.get('hwnd') or 0)}")
            elif display is not None:
                basis_keys.append(f"display:{int(display)}")
                if self._display_is_virtual_screen(int(display)):
                    basis_keys.append("full")
            elif region is None:
                basis_keys.append("full")
            for basis_key in basis_keys:
                self._coord_bases.record(
                    basis_key,
                    origin=[int(frame.left), int(frame.top)],
                    capture_size=[int(frame.width), int(frame.height)],
                    image_size=attached_size,
                    sha1=frame.sha1,
                )
        text["coord_map"] = uia_mod.build_coord_map(
            [int(frame.left), int(frame.top)],
            [int(frame.width), int(frame.height)],
            attached_size,
        )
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
        elif not budget["unlimited"] and budget["exhausted"]:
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
            "human_yield": self._human_yield_block(),
            "confirmation": {
                "confirm_risk": bool(self._risk_policy.get("confirm_risk")),
                "confirm_timeout_s": int(self._risk_policy.get("confirm_timeout_s") or 15),
                "confirm_armed": self._confirmation_armed(),
                "risk_patterns_error_count": len(
                    self._risk_policy.get("pattern_errors") or []
                ),
                "note": (
                    "physical confirmation armed: Ctrl+Alt+Shift+F9 approve / "
                    "Ctrl+Alt+Shift+F8 deny; CU_CONFIRM_RISK=1 blocks consequential actions "
                    "up to confirm_timeout_s"
                    if self._confirmation_armed()
                    else "physical confirmation hook not armed: CU_CONFIRM_RISK=1 hard-refuses "
                    "consequential actions with confirmation-unavailable"
                ),
            },
            # 附图治理的权威读数：发过几张 / 多少字节 / 上限 / 被去重几次 / 被预算挡下几次。
            "image_attachments": self.images.snapshot(),
            "indicator": self.indicator.snapshot() if self.indicator is not None else None,
            "filter": self._filter_control_block(),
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
            "session": self._session_summary(),
            "workspace": self._workspace_status(),
            "lease": self._lease_block(),
            "fast": {
                "enabled": bool(self._fast),
                "last_reused": self._fast_last_reused,
                "max_age_s": float(FAST_BASELINE_MAX_AGE_S),
            },
            "replay": {
                "lossless": bool(self._replay_lossless),
                "frames_written": int(self._replay_stats["frames_written"]),
                "failures": int(self._replay_stats["failures"]),
            },
            "wait_events": (
                self._win_events.snapshot()
                if self._win_events is not None
                else winevent_mod.empty_snapshot()
            ),
            "audit_sid": self.audit.sid,
            "version": __version__,
        }
        if probe_errors:
            text["probe_errors"] = probe_errors
        return {"content": [{"type": "text", "text": _one_line(text)}], "isError": False}

    # -- inspect (READ-ONLY UIA tree) --------------------------------------
    def _inspect(self, args: dict) -> dict:
        started = time.perf_counter()
        max_depth = int(args.get("max_depth", uia_mod.DEFAULT_MAX_DEPTH))
        max_nodes = int(args.get("max_nodes", uia_mod.DEFAULT_MAX_NODES))
        control_types = args.get("control_types")
        include_offscreen = bool(args.get("include_offscreen", False))
        root_ref = args.get("root_ref")
        annotate = bool(args.get("annotate", False))
        include_image = bool(args.get("include_image", False))
        max_width = int(args.get("max_width", 1280))

        if root_ref:
            # root_ref names the window via its own ref entry; ignore `window:`
            # and the foreground window completely.
            entry = self._uia_refs.get(str(root_ref))
            if entry is None:
                raise ToolFailure(
                    f"root_ref not found: {root_ref}. Call inspect again to refresh refs."
                )
            ref_hwnd = int(entry.get("hwnd") or 0)
            win = None
            if ref_hwnd:
                try:
                    win = input_mod.describe_window(ref_hwnd)
                except Exception:
                    win = None
            if not win:
                win = {"hwnd": ref_hwnd, "title": "", "process": "", "pid": 0, "rect": None}
        elif args.get("window"):
            win = _resolve_window(str(args["window"]), exclude_hwnds=self._own_overlay_hwnds())
        else:
            win = input_mod.foreground_window()
            own = self._own_overlay_hwnds()
            if win and int(win.get("hwnd") or 0) in own:
                # The foreground window is one of OUR overlays (e.g. the session
                # filter): fall back to the first visible non-own window.
                try:
                    rows = input_mod.visible_windows(limit=16)
                except Exception:
                    rows = []
                non_own = [w for w in rows if int(w.get("hwnd") or 0) not in own]
                win = non_own[0] if non_own else None
        if not win or not int(win.get("hwnd") or 0):
            raise ToolFailure(
                "inspect: no target window — pass window: (a title substring) or focus a window"
            )
        hwnd = int(win["hwnd"])
        title = str(win.get("title") or "")
        rect = win.get("rect")
        window_region = None
        if rect and len(rect) == 4 and int(rect[2]) > int(rect[0]) and int(rect[3]) > int(rect[1]):
            window_region = [int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])]
        vs = capture.virtual_screen()
        capture_origin = [int(vs["x"]), int(vs["y"])]
        capture_size = [int(vs["w"]), int(vs["h"])]

        cancel_event = getattr(self.session, "stop_event", None)
        try:
            payload = uia_mod.inspect_window(
                {"hwnd": hwnd, "process": win.get("process")},
                max_depth=max_depth,
                max_nodes=max_nodes,
                control_types=control_types,
                include_offscreen=include_offscreen,
                root_ref=root_ref,
                ref_map=self._uia_refs,
                cancel_event=cancel_event,
            )
        except uia_mod.UiaRefNotFound as exc:
            raise ToolFailure(
                f"root_ref not found: {exc}. Call inspect again to refresh refs."
            ) from exc

        nodes = payload.get("nodes") or []
        action_id = self.audit.next_action_id()
        attached_size = None
        image_detail = None
        image_part = None
        image_omitted = None
        image_omitted_reason = None
        png_path = None
        capture_clean = True
        capture_reason = None
        shot_sha1 = None
        occ_fields: dict = {}
        inspect_contaminated = False
        if include_image or annotate:
            inspect_target = (
                {"hwnd": hwnd, "rect": window_region} if window_region else None
            )
            shot = self._window_frame(window_region, None, inspect_target, "screen-crop")
            frame, image, clean, reason = shot["frame"], shot["image"], shot["clean"], shot["reason"]
            capture_clean = bool(clean)
            capture_reason = reason
            shot_sha1 = frame.sha1
            capture_origin = [int(frame.left), int(frame.top)]
            capture_size = [int(frame.width), int(frame.height)]
            if inspect_target is not None:
                occ_fields = {
                    "capture_backend": shot["backend"],
                    "occlusion_free": shot["occlusion_free"],
                    "target_visible": shot["target_visible"],
                }
                if shot["occluded_fraction"] is not None:
                    occ_fields["occluded_fraction"] = shot["occluded_fraction"]
                if shot["occluded_by"]:
                    occ_fields["occluded_by"] = shot["occluded_by"]
                if shot["occlusion_free"] is False:
                    inspect_contaminated = True
                    capture_reason = "occluded-target-window"
                elif shot["target_visible"] is False:
                    inspect_contaminated = True
                    capture_reason = "target-not-visible"
            target_image = _annotate_nodes(image, nodes, frame.left, frame.top) if annotate else image
            png_path = self.audit.save_shot(target_image, action_id)
            # attach ONLY when the caller asked for include_image; annotate alone
            # still saves the annotated PNG (path) but rides no JPEG.
            if include_image:
                data, detail = encode_jpeg(target_image, max_width)
                if data is None:
                    image_omitted = f"超过 {IMAGE_MAX_BYTES} 字节，用 read 打开 path"
                    image_omitted_reason = "too-large"
                else:
                    attached_sha = hashlib.sha1(data).hexdigest()
                    key = self._attach_key(frame, None, max_width) + ("|annotate" if annotate else "")
                    if self.images.is_repeat(key, attached_sha):
                        self.images.note_deduped()
                        image_omitted = note_repeat_frame(attached_sha)
                        image_omitted_reason = "repeat-frame"
                    elif not self.images.affordable(len(data)):
                        self.images.note_budget_skip()
                        image_omitted = note_image_budget(self.images, len(data))
                        image_omitted_reason = "budget"
                    else:
                        self.images.note_attached(key, attached_sha, len(data))
                        attached_size = [int(detail["width"]), int(detail["height"])]
                        image_detail = detail
                        image_part = {
                            "type": "image",
                            "data": base64.b64encode(data).decode("ascii"),
                            "mimeType": "image/jpeg",
                        }

        if attached_size is not None:
            self._coord_bases.record(
                f"hwnd:{hwnd}",
                origin=capture_origin,
                capture_size=capture_size,
                image_size=attached_size,
                sha1=shot_sha1 or "",
            )
        coord_map = uia_mod.build_coord_map(capture_origin, capture_size, attached_size)
        payload["coord_map"] = coord_map
        duration_ms = int(round((time.perf_counter() - started) * 1000))
        title_fp = audit_mod.fingerprint(title)
        audit_row = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "action_id": action_id,
            "action": "inspect",
            "args_echo": audit_mod.redact_args("inspect", args),
            "hwnd": hwnd,
            "window_title_len": title_fp["len"],
            "window_title_sha1_8": title_fp["sha1_8"],
            "node_count": int(payload.get("nodes_returned") or len(nodes)),
            "ref_count": int(payload.get("ref_count") or 0),
            "truncated": bool(payload.get("truncated")),
            "tree_sha1": payload.get("tree_sha1"),
            "uia_available": bool(payload.get("uia_available")),
            "duration_ms": duration_ms,
            "budget_used": self.budget.snapshot()["used"],
        }
        if occ_fields:
            for key in ("capture_backend", "occlusion_free", "target_visible"):
                if key in occ_fields:
                    audit_row[key] = occ_fields[key]
        audit_info = self.audit.append(audit_row)
        text = {
            "ok": True,
            "action_id": action_id,
            "action": "inspect",
            "source": payload.get("source", "uia"),
            "uia_available": bool(payload.get("uia_available")),
            "root_hwnd": hwnd,
            "window": _focus_row(win),
            "tree_sha1": payload.get("tree_sha1"),
            "ref_count": payload.get("ref_count"),
            "nodes_returned": payload.get("nodes_returned"),
            "truncated": bool(payload.get("truncated")),
            "nodes": nodes,
            "coord_map": coord_map,
            "path": png_path,
            "image": image_detail,
            "args_echo": audit_mod.redact_args("inspect", args),
            "budget": self._budget_block(),
            "duration_ms": duration_ms,
            "audit": audit_info,
            "hint": payload.get("hint"),
        }
        if shot_sha1:
            text["sha1"] = shot_sha1
        if occ_fields:
            text.update(occ_fields)
        if payload.get("truncated_root_refs") is not None:
            text["truncated_root_refs"] = payload.get("truncated_root_refs")
        if payload.get("reason"):
            text["reason"] = payload["reason"]
        if payload.get("error"):
            text["error"] = payload["error"]
        if image_omitted is not None:
            text["image_omitted"] = image_omitted
            text["image_omitted_reason"] = image_omitted_reason
        if annotate:
            text["annotated"] = True
        if inspect_contaminated or not capture_clean:
            text["capture_contaminated"] = True
            text["capture_reason"] = capture_reason
        content = [{"type": "text", "text": _one_line(text)}]
        if image_part is not None:
            content.append(image_part)
        return {"content": content, "isError": False}

    # -- UIA element actions (P1-C) ----------------------------------------
    def _uia_refusal_envelope(self, action: str, code: str, args, *, detail: str | None = None,
                              hint: str | None = None, extra: dict | None = None,
                              redact_from: dict | None = None) -> dict:
        hints = {
            "element-stale": HINT_ELEMENT_STALE,
            "element-not-found": HINT_ELEMENT_NOT_FOUND,
            "element-disabled": HINT_ELEMENT_DISABLED,
            "element-occluded": HINT_ELEMENT_OCCLUDED,
            "element-offscreen": HINT_ELEMENT_OFFSCREEN,
            "sensitive-target": HINT_PASSWORD_TARGET,
            "needs-elevation": HINT_ELEVATION,
            "target-mismatch": HINT_UIA_WINDOW_MISMATCH,
        }
        payload_extra = dict(extra or {})
        if detail and "detail" not in payload_extra:
            payload_extra["detail"] = detail
        return self._refuse(
            action, code, args, hint or hints.get(code, HINT_ELEMENT_NOT_FOUND),
            payload_extra or None,
            redact_from=redact_from if redact_from is not None else args,
        )

    def _uia_refuse(self, action: str, code: str, args: dict, *, detail: str | None = None,
                    hint: str | None = None, extra: dict | None = None) -> dict:
        return _content(self._uia_refusal_envelope(
            action, code, args, detail=detail, hint=hint, extra=extra
        ))

    @staticmethod
    def _process_of_hwnd(hwnd: int) -> str:
        try:
            info = input_mod.describe_window(int(hwnd)) or {}
        except Exception:
            info = {}
        return str(info.get("process") or "")

    def _uia_password_process(self, hwnd: int) -> bool:
        return uia_mod.is_password_process(self._process_of_hwnd(hwnd))

    def _window_target_for_hwnd(self, hwnd: int) -> dict:
        hwnd = int(hwnd or 0)
        rect = None
        if hwnd:
            try:
                rect = capture_backend_mod.visible_window_rect(hwnd)
            except Exception:
                rect = None
        if not rect and hwnd:
            try:
                rect = input_mod.window_rect(hwnd)
            except Exception:
                rect = None
        return {"hwnd": hwnd, "rect": rect}

    def _uia_elevation(self, hwnd: int) -> dict:
        """Integrity check on the UIA target window (needs-elevation gate)."""
        try:
            info = input_mod.describe_window(int(hwnd)) or {}
        except Exception:
            info = {}
        pid = int(info.get("pid") or 0)
        own = safety.own_integrity_rid()
        target_rid = safety.integrity_rid_of_pid(pid) if pid else None
        verdict = "unknown"
        detail = None
        if own is not None and target_rid is not None:
            verdict = "elevated" if target_rid > own else "ok"
            if verdict == "elevated":
                detail = "target process runs at a higher integrity level than this server"
        return {
            "verdict": verdict,
            "detail": detail,
            "target": info or None,
            "own": own,
            "target_il": target_rid,
        }

    def _uia_ref_lookup(self, name: str, args: dict) -> tuple[dict | None, dict | None]:
        ref = str(args.get("ref") or "")
        entry = self._uia_refs.get(ref)
        if entry is None:
            return None, self._uia_refuse(
                name, "element-not-found", args, detail=f"unknown ref: {ref}"
            )
        return entry, None

    def _uia_window_mismatch(self, name: str, args: dict, entry: dict) -> dict | None:
        target = self._dispatch_target
        if not target or not target.get("hwnd"):
            return None
        ref_hwnd = int(entry.get("hwnd") or 0)
        window_hwnd = int(target.get("hwnd") or 0)
        if ref_hwnd and window_hwnd and ref_hwnd != window_hwnd:
            return self._uia_refuse(
                name, "target-mismatch", args,
                detail=f"ref hwnd {ref_hwnd} != window hwnd {window_hwnd}",
                extra={"target": {"ref_hwnd": ref_hwnd, "window_hwnd": window_hwnd}},
            )
        return None

    def _point_target_matches(self, hwnd: int, x: int, y: int) -> dict:
        """WindowFromPoint check for a `point` click_element (refuses element-occluded)."""
        own = self._own_overlay_hwnds()
        try:
            under = input_mod.window_at_skip_own(int(x), int(y), own)
        except Exception:
            under = None
        target_root = input_mod.root_window(int(hwnd)) if hwnd else 0
        if not under or not int(under.get("hwnd") or 0):
            return {"ok": False, "under": None, "target_root": target_root}
        under_hwnd = int(under.get("hwnd") or 0)
        under_root = input_mod.root_window(under_hwnd)
        return {
            "ok": bool(under_root and target_root and under_root == target_root),
            "under": {"hwnd": under_hwnd, "process": under.get("process")},
            "under_root": under_root,
            "target_root": target_root,
        }

    @staticmethod
    def _element_summary(state: dict) -> dict:
        return {
            "role": uia_mod.control_type_name(state.get("control_type")),
            "automation_id": state.get("automation_id", ""),
            "enabled": bool(state.get("enabled", True)),
            "focused": bool(state.get("focused", False)),
            "offscreen": bool(state.get("offscreen", False)),
            "rect": state.get("rect"),
        }

    def _click_element(self, args: dict) -> dict:
        name = "click_element"
        ref = str(args.get("ref") or "")
        expect_sha = args.get("expect_tree_sha1")
        method = str(args.get("method") or "auto")
        button = args.get("button", "left")
        clicks = int(args.get("clicks", 1))
        settle_ms = int(args.get("settle_ms", 250))

        entry, refusal = self._uia_ref_lookup(name, args)
        if refusal is not None:
            return refusal
        mismatch = self._uia_window_mismatch(name, args, entry)
        if mismatch is not None:
            return mismatch
        hwnd = int(entry.get("hwnd") or 0)
        pw_proc = self._uia_password_process(hwnd)
        cancel_event = getattr(self.session, "stop_event", None)
        try:
            plan = uia_mod.prepare_click_element(
                {"hwnd": hwnd},
                dict(entry),
                expect_tree_sha1=expect_sha,
                method=method,
                password_process=pw_proc,
                cancel_event=cancel_event,
            )  # planning only: never ScrollIntoView here
        except uia_mod.UiaActionRefused as exc:
            extra = (
                self._sensitive_fields("password-field")
                if exc.code == "sensitive-target" else None
            )
            return self._uia_refuse(name, exc.code, args, detail=exc.detail, extra=extra)
        except uia_mod.UiaActionError as exc:
            raise ToolFailure(str(exc)) from exc
        except uia_mod.UiaTimeout as exc:
            raise ToolFailure(f"click_element: uia-timeout — no action was performed ({exc})") from exc
        except uia_mod.UiaUnavailable as exc:
            raise ToolFailure(f"click_element: uia-unavailable — no action was performed ({exc})") from exc

        state = plan["state"]
        if not state.get("enabled", True):
            return self._uia_refuse(name, "element-disabled", args)
        risk_element = {
            "hwnd": hwnd,
            "role": uia_mod.control_type_name(state.get("control_type")),
            "name": state.get("name", ""),
            "automation_id": state.get("automation_id", ""),
            "class": state.get("class", ""),
            "is_password": bool(state.get("is_password", True)),
            "is_password_process": bool(pw_proc),
        }
        elevation = self._uia_elevation(hwnd)
        if elevation["verdict"] == "elevated":
            return self._uia_refuse(
                name, "needs-elevation", args,
                hint=HINT_ELEVATION + SENSITIVE_HANDOFF_NOTE,
                extra={"detail": elevation["detail"], "target": elevation["target"],
                       **self._sensitive_fields("elevation")},
            )

        mode = plan.get("mode")
        target_window = self._window_target_for_hwnd(hwnd)
        echo = {
            "ref": ref,
            "method": method,
            "button": button,
            "clicks": clicks,
            "settle_ms": settle_ms,
        }
        if expect_sha:
            echo["expect_tree_sha1"] = expect_sha
        execution: dict = {}
        if mode == "pattern":
            pattern_plan = dict(plan.get("pattern") or {})

            def inject():
                execution.update(
                    uia_mod.execute_pattern_click(
                        {"hwnd": hwnd},
                        dict(entry),
                        pattern_plan,
                        password_process=pw_proc,
                        cancel_event=cancel_event,
                    )
                )

            center = uia_mod.rect_center(plan.get("rect"))
            envelope = self._mutate(
                action=name,
                args_echo=echo,
                inject=inject,
                settle_ms=settle_ms,
                pulse_xy=tuple(center) if center else None,
                target_window=target_window,
                redact_from=args,
                yield_gate=False,  # background UIA pattern never needs the yield gate
                expect_after=args.get("expect_after"),
                risk_element=risk_element,
            )
            delivery = execution.get("delivery")
            element_after = execution.get("element_after")
        else:
            center = plan.get("center")
            offscreen = bool(plan.get("offscreen"))
            if offscreen:
                if not plan.get("would_scroll"):
                    return self._uia_refuse(name, "element-offscreen", args)

                def inject_point_scroll():
                    # ScrollIntoView is a mutation: only now (gates passed, budget
                    # charged) may it run; a refusal raised here becomes a
                    # structured refusal with the budget refunded by _mutate.
                    scrolled = uia_mod.scroll_element_into_view(
                        {"hwnd": hwnd}, dict(entry), cancel_event=cancel_event
                    )
                    px, py = int(scrolled["center"][0]), int(scrolled["center"][1])
                    check = self._point_target_matches(hwnd, px, py)
                    if not check["ok"]:
                        raise uia_mod.UiaActionRefused(
                            "element-occluded",
                            "WindowFromPoint is not the target window",
                        )
                    input_mod.click(px, py, button, clicks, [])

                envelope = self._mutate(
                    action=name,
                    args_echo=echo,
                    inject=inject_point_scroll,
                    settle_ms=settle_ms,
                    target_window=target_window,
                    redact_from=args,
                    expect_after=args.get("expect_after"),
                    risk_element=risk_element,
                )
            else:
                if not center:
                    return self._uia_refuse(name, "element-offscreen", args)
                cx, cy = int(center[0]), int(center[1])
                check = self._point_target_matches(hwnd, cx, cy)
                if not check["ok"]:
                    return self._uia_refuse(
                        name,
                        "element-occluded",
                        args,
                        detail="WindowFromPoint is not the target window",
                        extra={"point": [cx, cy], "under": check.get("under")},
                    )
                envelope = self._mutate(
                    action=name,
                    args_echo=echo,
                    inject=lambda: input_mod.click(cx, cy, button, clicks, []),
                    settle_ms=settle_ms,
                    elevation_xy=(cx, cy),
                    target_window=target_window,
                    redact_from=args,
                    expect_after=args.get("expect_after"),
                    risk_element=risk_element,
                )
            delivery = {"method": "mouse", "pattern_used": None}
            element_after = None
            if not envelope.get("refused") and envelope.get("ok"):
                try:
                    element_after = uia_mod.read_element_after(
                        {"hwnd": hwnd},
                        dict(entry),
                        password_process=pw_proc,
                        cancel_event=cancel_event,
                    )
                except Exception:
                    element_after = None

        if envelope.get("refused"):
            return _content(envelope)
        if delivery:
            envelope["delivery"] = delivery
        if plan.get("tree_changed") is not None:
            envelope["tree_changed"] = bool(plan["tree_changed"])
        if plan.get("target_identity_preserved") is not None:
            envelope["target_identity_preserved"] = bool(plan["target_identity_preserved"])
        if element_after is not None:
            envelope["element_after"] = element_after
        if (
            mode == "pattern"
            and not envelope.get("injection_error")
            and not envelope.get("pixel_evidence_valid", True)
        ):
            envelope["hint"] = (
                "UIA 动作已在后台执行，但像素帧不能作为目标窗口证据（pixel_evidence_valid=false）："
                "看 element_after/postcondition 判断结果，不要用桌面 diff 断言。"
            )
        if (
            mode == "pattern"
            and envelope.get("postcondition") == "fail"
            and (delivery or {}).get("pattern_used") == "invoke"
            and not envelope.get("injection_error")
        ):
            envelope["hint"] = (
                "expect_after 当前未满足（postcondition=fail）：Invoke 可能只是启动了后台异步任务，"
                "settle 250ms 内未必已生效；先用 wait 后再带 expect_after 复核，或下一次 inspect 再看，"
                "不要仅凭这一次 fail 断定动作无效。"
            )
        return _content(envelope)

    def _set_value(self, args: dict) -> dict:
        name = "set_value"
        ref = str(args.get("ref") or "")
        raw_text = args.get("text")
        text = "" if raw_text is None else str(raw_text)
        expect_sha = args.get("expect_tree_sha1")

        entry, refusal = self._uia_ref_lookup(name, args)
        if refusal is not None:
            return refusal
        mismatch = self._uia_window_mismatch(name, args, entry)
        if mismatch is not None:
            return mismatch
        hwnd = int(entry.get("hwnd") or 0)
        pw_proc = self._uia_password_process(hwnd)
        cancel_event = getattr(self.session, "stop_event", None)
        try:
            prep = uia_mod.prepare_set_value(
                {"hwnd": hwnd},
                dict(entry),
                expect_tree_sha1=expect_sha,
                password_process=pw_proc,
                cancel_event=cancel_event,
            )
        except uia_mod.UiaActionRefused as exc:
            extra = (
                self._sensitive_fields("password-field")
                if exc.code == "sensitive-target" else None
            )
            return self._uia_refuse(name, exc.code, args, detail=exc.detail, extra=extra)
        except uia_mod.UiaActionError as exc:
            raise ToolFailure(str(exc)) from exc
        except uia_mod.UiaTimeout as exc:
            raise ToolFailure(f"set_value: uia-timeout — no action was performed ({exc})") from exc
        except uia_mod.UiaUnavailable as exc:
            raise ToolFailure(f"set_value: uia-unavailable — no action was performed ({exc})") from exc

        state = prep["state"]
        if not state.get("enabled", True):
            return self._uia_refuse(name, "element-disabled", args)
        risk_element = {
            "hwnd": hwnd,
            "role": uia_mod.control_type_name(state.get("control_type")),
            "name": state.get("name", ""),
            "automation_id": state.get("automation_id", ""),
            "class": state.get("class", ""),
            "is_password": bool(state.get("is_password", True)),
            "is_password_process": bool(pw_proc),
        }
        if state.get("is_password", True) or pw_proc:
            return self._uia_refuse(
                name, "sensitive-target", args, hint=HINT_PASSWORD_TARGET,
                extra=self._sensitive_fields("password-field"),
            )
        if not prep.get("has_value_pattern"):
            raise ToolFailure("element has no ValuePattern for set_value")
        readonly = prep.get("readonly")
        if readonly is None:
            raise ToolFailure(
                "element-readonly: ValuePattern.CurrentIsReadOnly unreadable — set_value refused, "
                "no input was injected"
            )
        if readonly:
            raise ToolFailure(
                "element-readonly: ValuePattern.CurrentIsReadOnly is true — set_value refused, "
                "no input was injected"
            )
        elevation = self._uia_elevation(hwnd)
        if elevation["verdict"] == "elevated":
            return self._uia_refuse(
                name, "needs-elevation", args,
                hint=HINT_ELEVATION + SENSITIVE_HANDOFF_NOTE,
                extra={"detail": elevation["detail"], "target": elevation["target"],
                       **self._sensitive_fields("elevation")},
            )

        execution: dict = {}

        def inject():
            execution.update(
                uia_mod.execute_set_value(
                    {"hwnd": hwnd},
                    dict(entry),
                    text,
                    password_process=pw_proc,
                    cancel_event=cancel_event,
                )
            )

        target_window = self._window_target_for_hwnd(hwnd)
        echo = audit_mod.redact_args(name, args)
        center = uia_mod.rect_center(state.get("rect"))
        envelope = self._mutate(
            action=name,
            args_echo=echo,
            inject=inject,
            settle_ms=DEFAULT_SET_VALUE_SETTLE_MS,
            pulse_xy=tuple(center) if center else None,
            target_window=target_window,
            redact_from=args,
            yield_gate=False,  # ValuePattern.SetValue is a background UIA call
            expect_after=args.get("expect_after"),
            risk_element=risk_element,
        )
        if envelope.get("refused"):
            return _content(envelope)
        if prep.get("tree_changed") is not None:
            envelope["tree_changed"] = bool(prep["tree_changed"])
        if prep.get("target_identity_preserved") is not None:
            envelope["target_identity_preserved"] = bool(prep["target_identity_preserved"])
        if execution:
            envelope["delivery"] = {"method": "uia-value", "pattern_used": "value"}
            envelope.update(execution)
            if not envelope.get("pixel_evidence_valid", True):
                envelope["hint"] = (
                    "UIA 值写入已执行，但像素帧不能作为目标窗口证据（pixel_evidence_valid=false）："
                    "以 value_matches/value_len 判断结果，不要用桌面 diff 断言。"
                )
            elif envelope.get("verdict") == "no-observable-change":
                envelope["hint"] = (
                    "像素前后帧没有可观测变化（no-observable-change），但 UIA 值写入可能已在后台生效："
                    "以 value_matches/value_len 判断结果，不要用桌面 diff 断言；坐标/按键提示不适用于本调用。"
                )
        return _content(envelope)

    def _uia_dry_run(self, name: str, args: dict) -> dict:
        """Preflight + ref resolution for click_element/set_value dry_run (no pattern/inject)."""
        ref = str(args.get("ref") or "")
        expect_sha = args.get("expect_tree_sha1")
        entry, refusal = self._uia_ref_lookup(name, args)
        if refusal is not None:
            return {"__refusal__": refusal}
        if args.get("window"):
            target = _resolve_window(str(args["window"]), exclude_hwnds=self._own_overlay_hwnds())
            ref_hwnd = int(entry.get("hwnd") or 0)
            window_hwnd = int(target.get("hwnd") or 0)
            if ref_hwnd and window_hwnd and ref_hwnd != window_hwnd:
                return {
                    "__refusal__": self._uia_refuse(
                        name,
                        "target-mismatch",
                        args,
                        detail=f"ref hwnd {ref_hwnd} != window hwnd {window_hwnd}",
                        extra={"target": {"ref_hwnd": ref_hwnd, "window_hwnd": window_hwnd}},
                    )
                }
        hwnd = int(entry.get("hwnd") or 0)
        pw_proc = self._uia_password_process(hwnd)
        cancel_event = getattr(self.session, "stop_event", None)
        try:
            if name == "click_element":
                plan = uia_mod.prepare_click_element(
                    {"hwnd": hwnd},
                    dict(entry),
                    expect_tree_sha1=expect_sha,
                    method=str(args.get("method") or "auto"),
                    password_process=pw_proc,
                    cancel_event=cancel_event,
                )
            else:
                plan = uia_mod.prepare_set_value(
                    {"hwnd": hwnd},
                    dict(entry),
                    expect_tree_sha1=expect_sha,
                    password_process=pw_proc,
                    cancel_event=cancel_event,
                )
        except uia_mod.UiaActionRefused as exc:
            extra = (
                self._sensitive_fields("password-field")
                if exc.code == "sensitive-target" else None
            )
            return {"__refusal__": self._uia_refuse(
                name, exc.code, args, detail=exc.detail, extra=extra
            )}
        except uia_mod.UiaActionError as exc:
            raise ToolFailure(str(exc)) from exc
        except uia_mod.UiaTimeout as exc:
            raise ToolFailure(
                f"{name}: uia-timeout — dry run could not resolve the ref ({exc})"
            ) from exc
        except uia_mod.UiaUnavailable as exc:
            raise ToolFailure(
                f"{name}: uia-unavailable — dry run could not resolve the ref ({exc})"
            ) from exc

        state = plan["state"]
        elevation = self._uia_elevation(hwnd)
        summary = {"ref": ref, **self._element_summary(state)}
        risk_element = {
            "hwnd": hwnd,
            "role": uia_mod.control_type_name(state.get("control_type")),
            "name": state.get("name", ""),
            "automation_id": state.get("automation_id", ""),
            "class": state.get("class", ""),
            "is_password": bool(state.get("is_password", True)),
            "is_password_process": bool(pw_proc),
        }
        would_refuse = None
        would_tool_failure = None
        if not state.get("enabled", True):
            would_refuse = "element-disabled"
        elif name == "set_value" and (state.get("is_password", True) or pw_proc):
            would_refuse = "sensitive-target"
        elif name == "set_value" and not plan.get("has_value_pattern"):
            would_tool_failure = "element has no ValuePattern for set_value"
        elif name == "set_value" and (plan.get("readonly") is None or plan.get("readonly")):
            would_tool_failure = "element-readonly: ValuePattern.CurrentIsReadOnly is true"
        elif elevation["verdict"] == "elevated":
            would_refuse = "needs-elevation"
        if name == "click_element" and would_refuse is None and plan.get("mode") == "point":
            center = plan.get("center")
            if state.get("offscreen"):
                if not plan.get("would_scroll"):
                    would_refuse = "element-offscreen"
            elif not center:
                would_refuse = "element-offscreen"
            else:
                # Read-only occlusion preview: the real point click checks
                # WindowFromPoint at the same centre before injecting.
                check = self._point_target_matches(hwnd, int(center[0]), int(center[1]))
                if not check["ok"]:
                    would_refuse = "element-occluded"
        uia_block = {
            "ref": ref,
            "tree_changed": plan.get("tree_changed"),
            "target_identity_preserved": plan.get("target_identity_preserved"),
            "element": summary,
            "would_refuse": would_refuse,
        }
        if name == "click_element":
            uia_block.update(
                method=str(args.get("method") or "auto"),
                mode=plan.get("mode"),
                delivery_plan=plan.get("pattern"),
                center=plan.get("center"),
                offscreen=bool(state.get("offscreen")),
                would_scroll=bool(plan.get("would_scroll")),
            )
        else:
            uia_block.update(
                has_value_pattern=bool(plan.get("has_value_pattern")),
                readonly=plan.get("readonly"),
                would_tool_failure=would_tool_failure,
            )
        return {
            "__refusal__": None,
            "would": {"uia": uia_block},
            "preflight": {
                "element": summary,
                "needs_elevation": elevation["verdict"],
                "would_refuse": would_refuse,
            },
            "risk_element": risk_element,
        }

    def _indicator_banner_hwnd(self) -> int:
        """The pulse indicator's banner (or first overlay) HWND, for filter Z-order."""
        ind = self.indicator
        if ind is None:
            return 0
        fn = getattr(ind, "overlay_banner_hwnd", None)
        if callable(fn):
            try:
                return int(fn() or 0)
            except Exception:
                pass
        try:
            handles = ind.window_handles
            return int(handles[0]) if handles else 0
        except Exception:
            return 0

    def _filter_control_block(self) -> dict:
        """The authoritative session-filter reading, including the probe result."""
        backend = self.session.filter_backend
        try:
            status = backend.status()
        except Exception as exc:
            status = {"error": f"{type(exc).__name__}: {exc}"}
        if not isinstance(status, dict):
            status = {}
        out = {
            "enabled": bool(status.get("enabled")),
            "backend": status.get("backend"),
            "capture_mode": status.get("capture_mode"),
            "style": status.get("style"),
            "affinity": status.get("affinity"),
            "active": bool(getattr(self.session, "filter_active", False)),
            "probe": status.get("probe"),
        }
        if status.get("error"):
            out["error"] = status["error"]
        return out

    # -- the extended tool surface -----------------------------------------
    def _own_overlay_hwnds(self) -> set[int]:
        """Every HWND of our own overlay: indicator windows + session filter windows."""
        own: set[int] = set()
        indicator = self.indicator
        if indicator is not None:
            handles = None
            try:
                value = getattr(indicator, "window_handles", None)
                handles = value() if callable(value) else value
            except Exception:
                handles = None
            if handles:
                try:
                    own |= {int(hwnd) for hwnd in handles if hwnd}
                except Exception:
                    pass
            else:
                try:
                    hwnd = int(getattr(indicator, "window_handle", 0) or 0)
                    if hwnd:
                        own.add(hwnd)
                except Exception:
                    pass
        handles_fn = getattr(self.session.filter_backend, "window_handles", None)
        if callable(handles_fn):
            try:
                own |= {int(hwnd) for hwnd in (handles_fn() or []) if hwnd}
            except Exception:
                pass
        return own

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
        own = self._own_overlay_hwnds()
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
        own = self._own_overlay_hwnds()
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
            expect_after=args.get("expect_after"),
            risk_window=target,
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
        if args.get("coord_space") == "image":
            args_echo["coord_space"] = "image"
            if args.get("coord_mapping"):
                args_echo["coord_mapping"] = args["coord_mapping"]
        if self.panic.state != "ai":
            self._indicate((x, y))
            return _content(
                self._refuse("move", "user-took-control", args_echo, self._hint_user_control(), {"state": self.panic.snapshot()})
            )
        probe = safety.secure_desktop_probe()
        if probe["active"]:
            return _content(
                self._refuse(
                    "move", "secure-desktop", args_echo,
                    HINT_SECURE + SENSITIVE_HANDOFF_NOTE,
                    {"detail": probe["reason"], **self._sensitive_fields("secure-desktop")},
                    redact_from=args,
                )
            )
        risk_info = self._assess_action_risk("move", args)
        risk_fields = self._risk_fields(risk_info)
        if risk_info["risk"] == risk_mod.RISK_SENSITIVE:
            return _content(
                self._sensitive_risk_refusal("move", args_echo, risk_info, redact_from=args)
            )
        approved_snapshot = None
        if risk_info.get("confirmation_required"):
            stored = getattr(self, "_confirmed_binding", None)
            if not self._confirmation_snapshot_matches(stored, "move", args):
                refusal = self._run_confirmation(
                    "move", args_echo, args, risk_fields=risk_fields, redact_from=args
                )
                if refusal is not None:
                    return _content(refusal)
                stored = getattr(self, "_confirmed_binding", None)
            stale = self._confirmation_stale_refusal(
                stored, "move", args,
                risk_fields=risk_fields, redact_from=args, args_echo=args_echo,
            )
            if stale is not None:
                return _content(stale)
            approved_snapshot = stored
            risk_fields = {**risk_fields, "confirmation": "approved"}
        degraded_warnings = self._human_yield_warnings()
        refusal = self._risk_refuse_with(
            risk_fields, self._yield_precheck, "move", args_echo, (x, y),
            ignore_recent=approved_snapshot is not None,
        )
        if refusal is not None:
            return _content(refusal)
        with self.session._inject_lock:
            refusal = self._risk_refuse_with(
                risk_fields, self._pre_inject_refusal, "move", args_echo, (x, y)
            )
            if refusal is not None:
                return _content(refusal)
            refusal = self._risk_refuse_with(
                risk_fields, self._yield_precheck, "move", args_echo, (x, y),
                ignore_recent=approved_snapshot is not None,
            )
            if refusal is not None:
                return _content(refusal)
            if approved_snapshot is not None:
                stale = self._confirmation_stale_refusal(
                    approved_snapshot, "move", args,
                    risk_fields=risk_fields, redact_from=args, args_echo=args_echo,
                    include_probes=False,
                )
                if stale is not None:
                    return _content(stale)
            if not self.budget.try_consume():
                snapshot = self.budget.snapshot()
                return _content(self._risk_refuse_with(
                    risk_fields, self._refuse,
                    "move", "budget-exhausted", args_echo,
                    HINT_BUDGET.format(**snapshot), {"budget": snapshot},
                    redact_from=args,
                ))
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
        postcondition, checks = self._evaluate_expect_after(args.get("expect_after"), None)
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
                "args_echo": audit_mod.redact_args("move", args),
                "cursor_before": cursor_before,
                "cursor_after": cursor_after,
                "moved": moved,
                "active_desktop_id": (
                    self.workspace.active_desktop_id
                    if self.session.exec_mode_effective == "virtual-desktop"
                    else None
                ),
                "postcondition": postcondition,
                "checks": checks,
                "duration_ms": duration_ms,
                "budget_used": self.budget.snapshot()["used"],
                "injection_error": injection_error,
                **risk_fields,
                **self._batch_audit_fields(),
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
            "postcondition": postcondition,
            "checks": checks,
            **risk_fields,
            "budget": self._budget_block(),
            "duration_ms": duration_ms,
            "audit": audit_info,
            "hint": None,
        }
        if degraded_warnings:
            envelope["warnings"] = list(degraded_warnings)
        if injection_error:
            envelope["ok"] = False
            envelope["injection_error"] = injection_error
            envelope["hint"] = "注入失败，光标没有移动：" + injection_error
        elif not moved:
            envelope["hint"] = "光标已在目标位置，或系统没有移动它。光标移动没有像素 verdict；这不是失败。"
        return _content(envelope)

    def _wait_watcher(self):
        """The SetWinEventHook watcher for `wait` (lazy, started once).

        A hook failure is a reported fallback, never an error: the watcher
        stays cached with `armed=False` and `wait` keeps its 150 ms polling.
        """
        watcher = self._win_events
        if watcher is not None:
            return watcher
        try:
            watcher = winevent_mod.WinEventWatcher()
            state = watcher.start()
            if not state.get("armed"):
                self._log(
                    f"WARNING wait WinEvent hook not armed: {state.get('error')} "
                    "(falling back to 150ms polling)"
                )
        except Exception as exc:
            self._log(
                f"WARNING wait WinEvent watcher failed: {type(exc).__name__}: {exc} "
                "(falling back to 150ms polling)"
            )
            watcher = winevent_mod.WinEventWatcher()  # never started -> armed False
        self._win_events = watcher
        return watcher

    def _wait(self, args: dict) -> dict:
        has_ms = args.get("ms") is not None
        window = args.get("window")
        if has_ms and window:
            raise ToolFailure("args: pass either ms or window (with timeout_ms), not both")
        stop_event = getattr(self.session, "stop_event", None)
        if has_ms:
            ms = int(args["ms"])
            started = time.perf_counter()
            interrupted = False
            if ms:
                # Cancel-aware: stop() wakes this sleep immediately.
                interrupted = self._wait_on(stop_event, ms / 1000.0)
            waited = int(round((time.perf_counter() - started) * 1000))
            text = {"ok": True, "mode": "sleep", "requested_ms": ms, "waited_ms": waited}
            if interrupted:
                text["interrupted"] = True
                text["hint"] = "会话在等待中被停止（stop_event）：sleep 提前结束，剩余时间没有等待。"
            return {"content": [{"type": "text", "text": _one_line(text)}], "isError": False}
        if not window:
            raise ToolFailure("args: pass ms (0..10000), or window (substring) with optional timeout_ms")

        pattern = str(window)
        timeout_ms = int(args.get("timeout_ms", 10000))
        require_foreground = bool(args.get("foreground", False))
        own = self._own_overlay_hwnds()
        started = time.monotonic()
        deadline = started + timeout_ms / 1000.0
        watcher = self._wait_watcher()
        wake_mode = "event" if watcher.armed else "poll"
        seq = watcher.seq()
        polls = 0
        events = 0
        cancelled = False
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
            scan_done = time.monotonic()
            if hit is not None or scan_done >= deadline:
                break
            remaining = deadline - scan_done
            if wake_mode == "event":
                # Event-driven wake (WinEvent hook); stop_event still cancels,
                # and a 150 ms tick keeps the old polling cadence as a backstop.
                outcome = watcher.wait(remaining, stop_event=stop_event, since=seq)
                seq = watcher.seq()
                if outcome == "cancelled":
                    cancelled = True
                    break
                if outcome == "event":
                    events += 1
                    # Anti-spin under an event flood: never re-scan faster than 20ms.
                    gap = 0.02 - (time.monotonic() - scan_done)
                    if gap > 0 and self._wait_on(stop_event, gap):
                        cancelled = True
                        break
                elif outcome == "timeout":
                    break
            else:
                # Fallback: the original 150 ms polling cadence, stop-aware.
                step = min(winevent_mod.DEFAULT_POLL_S, max(0.0, remaining))
                if self._wait_on(stop_event, step):
                    cancelled = True
                    break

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
            "wake": wake_mode,
            "events": events,
            "window": _list_row(hit, int((foreground_now or {}).get("hwnd") or 0)) if hit else None,
        }
        if cancelled:
            text["interrupted"] = True
            text["hint"] = "会话在等待中被停止（stop_event）：wait 提前结束，目标窗口未被等到。"
        elif hit is None:
            text["hint"] = "这段时间里没有等到匹配窗口；可以调大 timeout_ms，这不是错误。"
        return {"content": [{"type": "text", "text": _one_line(text)}], "isError": False}

    # -- call entry: existence, lifecycle split, preflight, routing -------
    def call_tool(self, name: str, args: dict) -> dict:
        """The single entry point for one MCP tool call.

        1. existence check (`unknown tool: ...`);
        2. LIFECYCLE tools (start / stop) validate their own schema and execute —
           they never enter the session / budget / workspace / panic gates;
        3. every other tool goes through `_preflight_and_dispatch` (pure memory /
           read-only gates, zero focus) and only then reaches the executor.
        """
        spec = next((t for t in TOOL_SPECS if t["name"] == name), None)
        if spec is None:
            raise ToolFailure(f"unknown tool: {name}")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise ToolFailure("args: expected object")
        self._confirmed_binding = None
        # Any call (refused or not) is activity for the workspace idle timer.
        self._workspace_activity_mono = self.session.clock()
        # A leave queued by the panic hotkey thread runs here, on the server
        # thread, before any gate can refuse the call.
        self._drain_workspace_leave_request()
        if self.session.state == session_mod.ACTIVE:
            # Any MCP call — refused or not — is activity for the idle lease.
            self.session.refresh_lease()
        if name in LIFECYCLE:
            errors = validate(spec["inputSchema"], args)
            if errors:
                raise ToolFailure("; ".join(errors))
            if name == "start":
                return self._tool_start(args)
            return self._tool_stop(args)
        return self._preflight_and_dispatch(name, args, spec)

    def _preflight_and_dispatch(self, name: str, args: dict, spec: dict) -> dict:
        """Gates a-f in order, all pure memory / read-only: zero focus, zero injection."""
        sess = self.session
        # a. session gate
        if sess.state != session_mod.ACTIVE:
            return _content(self._refuse(
                name, "session-not-started", args, HINT_NOT_STARTED,
                {"session": {"state": sess.state, "active": False}}, redact_from=args,
            ))
        # b. schema validation (+ the key tool's whole-combo preflight)
        validation_args = args
        if name == "focus_window" and args.get("window") and not args.get("title"):
            # `window:` is accepted as the title when `title` is omitted; fold it
            # in before the schema check so the required title is satisfied.
            validation_args = dict(args, title=str(args["window"]))
        errors = validate(spec["inputSchema"], validation_args)
        if errors:
            raise ToolFailure("; ".join(errors))
        if name == "act":
            # Static batch preflight: any invalid step rejects the WHOLE batch
            # with zero actions (ToolFailure names the step).
            self._validate_act_args(args)
        if name == "key":
            refusal = self._preflight_key(args)
            if refusal is not None:
                return refusal
        elif name == "click":
            if safety.is_reserved_hotkey(args.get("modifiers") or []):
                return _content(self._refuse(
                    name, "reserved-hotkey", args, HINT_RESERVED_HOTKEY, redact_from=args,
                ))
        dry_run = bool(args.get("dry_run", False)) and name in MUTATING
        if name in ("type_text", "key") and not self._allow_terminal_typing():
            terminal_detail = self._foreground_terminal_detail()
            if terminal_detail is not None and not dry_run:
                return _content(self._refuse(
                    name, "sensitive-target", args, HINT_SENSITIVE_TARGET,
                    {"target": terminal_detail, **self._sensitive_fields("terminal-input")},
                    redact_from=args,
                ))
        workspace_status_only = self._is_workspace_status(name, args)
        # c. human hand-off
        if sess.session_mode == "human-handoff" and not (name in READ_ONLY or dry_run or workspace_status_only):
            return _content(self._refuse(
                name, "user-took-control", args, HINT_HANDOFF,
                {"session": {"handoff": True}}, redact_from=args,
            ))
        # d. controller lease
        if sess.role == "observer" and not (name in READ_ONLY or dry_run or workspace_status_only):
            return _content(self._refuse(
                name, "controller-busy", args, HINT_OBSERVER,
                {"session": {"role": "observer", "session_seq": sess.session_seq}}, redact_from=args,
            ))
        # e. workspace gate — only virtual-desktop sessions bind a workspace;
        #    the active desktop id must equal the session's bound desktop id.
        #    The `workspace` tool itself is exempt: `status` is a pure read,
        #    `enter` switches back to the bound desktop (the only way back),
        #    `leave` returns the user's desktop.  `stop` never reaches this gate.
        if sess.exec_mode_effective == "virtual-desktop" and name != "workspace":
            active = self.workspace.current_desktop_id()
            bound = self.workspace.bound_desktop_id
            if not active or not bound or active != bound:
                return _content(self._refuse(
                    name, "workspace-not-active", args, HINT_WORKSPACE_NOT_ACTIVE,
                    {"workspace": self._workspace_status()}, redact_from=args,
                ))
        # f. panic gate
        if self.panic.state != "ai" and name not in READ_ONLY and not dry_run and not workspace_status_only:
            self._indicate_for_args(name, args)
            return _content(self._refuse(
                name, "user-took-control", args, self._hint_user_control(),
                {"state": self.panic.snapshot()}, redact_from=args,
            ))
        if dry_run:
            return self._dry_run_result(name, args)
        # g. local-channel environment gates (coexist)
        if name in MUTATING:
            probe = safety.secure_desktop_probe()
            if probe["active"]:
                return _content(self._refuse(
                    name, "secure-desktop", args, HINT_SECURE + SENSITIVE_HANDOFF_NOTE,
                    {"detail": probe["reason"], **self._sensitive_fields("secure-desktop")},
                    redact_from=args,
                ))
            if not self.budget.unlimited and self.budget.exhausted:
                snapshot = self.budget.snapshot()
                return _content(self._refuse(
                    name, "budget-exhausted", args, HINT_BUDGET.format(**snapshot),
                    {"budget": snapshot}, redact_from=args,
                ))
            # g2. human app allowlist/denylist (P1.5, human env only; model cannot
            # change it).  Runs AFTER session/handoff/observer/panic gates and
            # dry_run, so it only blocks calls that would actually inject.
            if self._app_policy_active():
                blocked = self._app_policy_refusal(name, args)
                if blocked is not None:
                    return blocked
        return sess.executor.execute(name, args)

    @staticmethod
    def _is_workspace_status(name: str, args: dict) -> bool:
        """`workspace(action='status')` is the workspace's pure read: allowed where READ_ONLY is."""
        return name == "workspace" and str(args.get("action") or "") == "status"

    def _preflight_key(self, args: dict) -> dict | None:
        """Whole-combo key validation: every segment must resolve, reserved combos refuse."""
        keys = str(args.get("keys") or "")
        segments = [seg.strip() for seg in keys.split("+")]
        if any(not seg for seg in segments):
            raise ToolFailure(f"invalid keys: empty segment in {keys!r}")
        vks: list[int] = []
        for seg in segments:
            try:
                vks.append(input_mod.vk_for(seg))
            except ValueError as exc:
                raise ToolFailure(f"invalid keys: {exc}") from exc
        if safety.is_reserved_hotkey(vks):
            return _content(self._refuse("key", "reserved-hotkey", args, HINT_RESERVED_HOTKEY, redact_from=args))
        return None

    def _allow_terminal_typing(self) -> bool:
        return str(os.environ.get("CU_ALLOW_TERMINAL_TYPING", "")).strip() == "1"

    def _foreground_terminal_detail(self) -> dict | None:
        """The foreground window's {process, class} when it is a terminal, else None."""
        try:
            fg = input_mod.foreground_window() or {}
        except Exception:
            return None
        process = fg.get("process")
        hwnd = int(fg.get("hwnd") or 0)
        cls = safety.window_class_of(hwnd) if hwnd else ""
        if safety.is_terminal_target(process=process, window_class=cls):
            return {"process": process, "class": cls or None}
        return None

    def _indicate_for_args(self, name: str, args: dict) -> None:
        """Pulse where the refused action WOULD have landed (panic-refusal feedback)."""
        if name in ("click", "scroll", "move"):
            try:
                self._indicate((int(args["x"]), int(args["y"])))
                return
            except Exception:
                pass
        elif name == "drag":
            frm = args.get("from")
            if isinstance(frm, list) and len(frm) >= 2:
                try:
                    self._indicate((int(frm[0]), int(frm[1])))
                    return
                except Exception:
                    pass
        elif name in ("type_text", "key"):
            self._indicate(self._focus_pulse_point())
            return
        self._indicate(None)

    def _dry_run_result(self, name: str, args: dict) -> dict:
        """would_do + preflight conclusion; no inject, no focus, no used, no frames."""
        sess = self.session
        coord_mapping = None
        if name in COORD_TOOLS and str(args.get("coord_space") or "capture") == "image":
            target_key = "full"
            if args.get("window"):
                try:
                    target = _resolve_window(
                        str(args["window"]), exclude_hwnds=self._own_overlay_hwnds()
                    )
                except Exception:
                    return self._coord_missing_response(name, args)
                target_key = f"hwnd:{int(target['hwnd'])}"
            mapped, coord_mapping = self._coord_args(name, args, "image", target_key)
            if mapped is None:
                return self._coord_missing_response(name, args)
            args = mapped
        uia_extra: dict = {}
        if name in UIA_ACTION_TOOLS:
            outcome = self._uia_dry_run(name, args)
            if outcome.get("__refusal__") is not None:
                return outcome["__refusal__"]
            uia_extra = outcome
        redacted = audit_mod.redact_args(name, {k: v for k, v in args.items() if k != "dry_run"})
        requires_focus = (name == "focus_window") or (
            name not in NO_FOCUS and name not in UIA_ACTION_TOOLS and bool(args.get("window"))
        )
        would_do = {
            "action": name,
            "params": redacted,
            "inject": name in MUTATING,
            "requires_focus": requires_focus,
        }
        expect_spec = args.get("expect_after")
        if isinstance(expect_spec, dict):
            would_do["expect_after"] = {
                "present": True,
                "keys": sorted(str(key) for key in expect_spec.keys()),
                "evaluated": False,
                "note": (
                    "dry_run 不评估 expect_after（零注入、无后置状态）；"
                    "真实调用后才返回 postcondition/checks"
                ),
            }
        if uia_extra:
            would_do.update(uia_extra.get("would") or {})

        # P3-D: resolved target + capture_xy + delivery path + server-side risk.
        window_target = None
        if args.get("window"):
            try:
                window_target = _resolve_window(
                    str(args["window"]), exclude_hwnds=self._own_overlay_hwnds()
                )
            except Exception:
                window_target = None
        risk_element = uia_extra.get("risk_element") if uia_extra else None
        try:
            context = self._risk_context(
                name, args, target_window=window_target, risk_window=window_target,
                risk_element=risk_element,
            )
            risk_info = self._assess_context(name, context)
        except Exception as exc:
            self._log(f"WARNING risk context failed: {type(exc).__name__}: {exc}")
            context = {}
            risk_info = risk_mod.fallback(
                risk_mod.FALLBACK_CLASSIFICATION_ERROR, self._risk_policy
            )
        risk_fields = self._risk_fields(risk_info)
        would_do.update(risk_fields)

        target_ctx = context.get("window") if isinstance(context, dict) else None
        target_info = None
        if isinstance(target_ctx, dict) and (
            target_ctx.get("hwnd") or target_ctx.get("title") or target_ctx.get("process")
        ):
            target_info = {
                "hwnd": int(target_ctx.get("hwnd") or 0),
                "title": target_ctx.get("title") or "",
                "process": target_ctx.get("process") or "",
            }
        elif isinstance(window_target, dict) and window_target:
            try:
                win_info = self._window_risk_info(window_target) or {}
            except Exception:
                win_info = {}
            target_info = {
                "hwnd": int(window_target.get("hwnd") or 0),
                "title": win_info.get("title") or window_target.get("title") or "",
                "process": win_info.get("process") or window_target.get("process") or "",
            }
        would_do["target"] = target_info

        capture_xy = None
        if name in ("click", "scroll", "move"):
            x, y = args.get("x"), args.get("y")
            if (
                isinstance(x, int) and not isinstance(x, bool)
                and isinstance(y, int) and not isinstance(y, bool)
            ):
                capture_xy = [x, y]
        elif name == "drag":
            frm, to = args.get("from"), args.get("to")
            if (
                isinstance(frm, list) and len(frm) >= 2
                and isinstance(to, list) and len(to) >= 2
            ):
                capture_xy = {
                    "from": [int(frm[0]), int(frm[1])],
                    "to": [int(to[0]), int(to[1])],
                }
        elif name == "click_element":
            uia_plan = (uia_extra.get("would") or {}).get("uia") or {}
            if uia_plan.get("mode") == "point" and uia_plan.get("center"):
                capture_xy = list(uia_plan["center"])
        would_do["capture_xy"] = capture_xy

        if name == "click_element":
            uia_plan = (uia_extra.get("would") or {}).get("uia") or {}
            mode = uia_plan.get("mode")
            if mode == "pattern":
                plan = uia_plan.get("delivery_plan") or {}
                delivery = {
                    "method": plan.get("delivery_method") or "uia-pattern",
                    "pattern_used": plan.get("pattern_used"),
                    "pattern_action": plan.get("action"),
                    "path": "pattern",
                }
            elif mode == "point":
                delivery = {"method": "mouse", "pattern_used": None, "path": "mouse"}
            else:
                delivery = {"method": str(mode or "unknown"), "path": str(mode or "unknown")}
        elif name == "set_value":
            delivery = {"method": "uia-value", "pattern_used": "value", "path": "pattern"}
        elif name in ("click", "scroll", "drag", "move"):
            delivery = {"method": "mouse", "path": "mouse"}
        elif name == "type_text":
            delivery = {
                "method": "focused-control",
                "note": "WM_CHAR for a text control, else SendInput unicode; resolved at execution",
            }
        elif name == "key":
            delivery = {"method": "keyboard", "path": "keyboard"}
        elif name == "focus_window":
            delivery = {"method": "focus", "path": "focus"}
        else:
            delivery = None
        would_do["delivery"] = delivery

        probe = safety.secure_desktop_probe()
        sensitive_target = bool(
            name in ("type_text", "key")
            and not self._allow_terminal_typing()
            and self._foreground_terminal_detail() is not None
        )
        would_refuse = None
        if sensitive_target:
            would_refuse = "sensitive-target"
        if would_refuse is None:
            if sess.session_mode == "human-handoff":
                would_refuse = "user-took-control"
            elif sess.role == "observer":
                would_refuse = "controller-busy"
            elif self.panic.state != "ai":
                would_refuse = "user-took-control"
        if would_refuse is None and probe.get("active"):
            would_refuse = "secure-desktop"
        if would_refuse is None and not self.budget.unlimited and self.budget.exhausted:
            would_refuse = "budget-exhausted"
        if would_refuse is None and self._app_policy_active():
            if self._app_policy_denied(name, args):
                would_refuse = "sensitive-target"
        if would_refuse is None and uia_extra:
            would_refuse = (uia_extra.get("preflight") or {}).get("would_refuse")
        if would_refuse is None and risk_info.get("risk") == risk_mod.RISK_SENSITIVE:
            would_refuse = risk_mod.refusal_code_for(risk_info.get("risk_reason"))
        if would_refuse is None and risk_info.get("confirmation_required"):
            if not self._confirmation_armed():
                would_refuse = "confirmation-unavailable"
        if would_refuse is None and name in ("type_text", "key"):
            expect = str(args.get("expect_title") or "")
            if expect:
                if isinstance(window_target, dict) and window_target.get("title"):
                    focus_title = str(window_target.get("title") or "")
                else:
                    try:
                        focus_title = str((input_mod.foreground_window() or {}).get("title") or "")
                    except Exception:
                        focus_title = ""
                if expect.casefold() not in focus_title.casefold():
                    would_refuse = "focus-mismatch"
        if would_refuse is None and name in ("click", "scroll", "drag", "move"):
            xy = None
            if isinstance(capture_xy, list):
                xy = capture_xy
            elif isinstance(capture_xy, dict) and isinstance(capture_xy.get("from"), list):
                xy = capture_xy["from"]
            if xy:
                own = self._own_overlay_hwnds()
                try:
                    if own:
                        elev = safety.target_elevation(
                            int(xy[0]), int(xy[1]), skip_hwnds=own
                        )
                    else:
                        elev = safety.target_elevation(int(xy[0]), int(xy[1]))
                except Exception:
                    elev = {"verdict": "unknown"}
                if elev.get("verdict") == "elevated":
                    would_refuse = "needs-elevation"
        would_do["would_refuse"] = would_refuse
        if (
            would_refuse is None
            and risk_info.get("confirmation_required")
            and self._confirmation_armed()
        ):
            # Armed physical confirmation: the call would BLOCK waiting for
            # Ctrl+Alt+Shift+F9/F8 — not a static refusal, but the caller must
            # know it will wait.
            would_do["would_wait_confirmation"] = True

        preflight_block = {
            "session": {
                "state": sess.state,
                "session_seq": sess.session_seq,
                "role": sess.role,
                "mode": sess.session_mode,
            },
            "panic": self.panic.state,
            "secure_desktop": bool(probe["active"]),
            "sensitive_target": sensitive_target,
            "execution_mode": sess.exec_mode_effective,
            "budget": self.budget.snapshot(),
            "risk": risk_info.get("risk"),
            "would_refuse": would_refuse,
        }
        if uia_extra:
            preflight_block.update(uia_extra.get("preflight") or {})
            preflight_block["would_refuse"] = would_refuse
        audit_info = self.audit.append(
            {
                "ts": datetime.now().isoformat(timespec="milliseconds"),
                "action_id": None,
                "action": name,
                "dry_run": True,
                "args_echo": redacted,
                "would_do": dict(would_do),
                "before_sha1": None,
                "after_sha1": None,
                "changed_pixels_pct": None,
                "refused": None,
                "focus": None,
                "duration_ms": 0,
                "budget_used": self.budget.snapshot()["used"],
                **risk_fields,
            }
        )
        envelope = {
            "ok": True,
            "dry_run": True,
            "action": name,
            "action_id": None,
            "args_echo": redacted,
            "would_do": would_do,
            "preflight": preflight_block,
            "budget": self._budget_block(),
            "audit": audit_info,
            "hint": None,
        }
        if coord_mapping is not None:
            envelope["coord_mapping"] = coord_mapping
        return _content(envelope)

    def _coord_args(self, name: str, args: dict, coord_space: str, target_key: str):
        """(args_for_dispatch, coord_mapping); (None, None) when the basis is missing.

        `coord_space='image'` means the caller's numbers were read off the last
        attached image of THIS target: map them with that image's basis, never
        guess a scale.  A missing basis is a refusal (`coord-basis-missing`).
        """
        if coord_space != "image" or name not in COORD_TOOLS:
            return args, None
        basis = self._coord_bases.get(target_key)
        if basis is None and target_key == "full":
            # A coordinate tool has no display selector: only the ambiguous-free
            # fallback is allowed — the single display entry.  Never prefer
            # display:0 over other displays when several bases exist.
            basis = self._coord_bases.unique_display()
        if basis is None:
            return None, None
        origin = basis["origin"]
        capture_size = basis["capture_size"]
        image_size = basis["image_size"]

        def _map(x, y):
            return uia_mod.map_image_coords(origin, capture_size, image_size, x, y)

        out = dict(args)
        mapping = {
            "used_from_sha1": basis.get("sha1"),
            "image_size": list(image_size),
            "capture_origin": list(origin),
            "capture_size": list(capture_size),
        }
        if name in ("click", "scroll", "move"):
            mapped = _map(int(args["x"]), int(args["y"]))
            out["x"], out["y"] = mapped[0], mapped[1]
            mapping["mapped_xy"] = mapped
        elif name == "drag":
            frm = _map(int(args["from"][0]), int(args["from"][1]))
            to = _map(int(args["to"][0]), int(args["to"][1]))
            out["from"], out["to"] = frm, to
            mapping["mapped_xy"] = frm
            mapping["mapped_from"] = frm
            mapping["mapped_to"] = to
            path = args.get("path")
            if path:
                mapped_path = [_map(int(p[0]), int(p[1])) for p in path]
                out["path"] = mapped_path
                mapping["mapped_path"] = mapped_path
        # Carried into the dispatch args so the audit args_echo records the
        # image->capture mapping alongside the mapped coordinates.
        out["coord_mapping"] = mapping
        return out, mapping

    def _coord_missing_response(self, name: str, args: dict) -> dict:
        return _content(
            self._refuse(
                name, "coord-basis-missing", args, HINT_COORD_BASIS_MISSING, redact_from=args
            )
        )

    @staticmethod
    def _attach_coord_mapping(response: dict, mapping: dict | None) -> dict:
        if not mapping:
            return response
        try:
            content = response.get("content")
            if isinstance(content, list) and content and isinstance(content[0], dict):
                payload = json.loads(content[0].get("text") or "{}")
                if isinstance(payload, dict):
                    payload["coord_mapping"] = mapping
                    content[0]["text"] = _one_line(payload)
        except Exception:
            pass
        return response

    # -- P2-A `act`: controlled short batch --------------------------------
    def _validate_act_args(self, args: dict) -> None:
        """Static batch preflight: any invalid step rejects the WHOLE batch (zero actions)."""
        steps = args.get("steps")
        if not isinstance(steps, list) or not steps:
            raise ToolFailure("act: steps must be a non-empty array")
        for index, step in enumerate(steps):
            tool = step.get("tool") if isinstance(step, dict) else None
            if tool not in ACT_SUB_TOOLS:
                raise ToolFailure(
                    f"act step {index}: tool {tool!r} is not allowed inside act "
                    f"(allowed: {', '.join(ACT_SUB_TOOLS)})"
                )
            sub_args = step.get("args")
            if not isinstance(sub_args, dict):
                raise ToolFailure(f"act step {index} ({tool}): args must be an object")
            if "dry_run" in sub_args:
                raise ToolFailure(
                    f"act step {index} ({tool}): dry_run is not allowed inside act — "
                    "preview a single call outside act with dry_run:true"
                )
            spec = next((t for t in TOOL_SPECS if t["name"] == tool), None)
            if spec is None:
                raise ToolFailure(f"act step {index}: unknown tool {tool!r}")
            validation_args = sub_args
            if tool == "focus_window" and sub_args.get("window") and not sub_args.get("title"):
                validation_args = dict(sub_args, title=str(sub_args["window"]))
            errors = validate(spec["inputSchema"], validation_args)
            if errors:
                raise ToolFailure(f"act step {index} ({tool}): " + "; ".join(errors))
            if tool == "wait":
                if any(key in sub_args for key in ("timeout_ms", "window", "foreground")):
                    raise ToolFailure(
                        f"act step {index} (wait): window polling (window/timeout_ms/foreground) "
                        "is not allowed inside act; only ms (0..2000) — call wait outside act to poll"
                    )
                if sub_args.get("ms") is None:
                    raise ToolFailure(
                        f"act step {index} (wait): args.ms is required inside act (0..2000)"
                    )
                if int(sub_args["ms"]) > ACT_WAIT_MAX_MS:
                    raise ToolFailure(
                        f"act step {index} (wait): ms must be <= {ACT_WAIT_MAX_MS} inside act "
                        "(long waits belong outside act)"
                    )
            if tool == "key":
                # Static combo validation WITHOUT the side-effectful `_preflight_key`
                # refusal path (reserved hotkeys must reject the whole batch with
                # zero actions and zero audit rows, not emit a runtime refusal row).
                keys = str(sub_args.get("keys") or "")
                segments = [seg.strip() for seg in keys.split("+")]
                if any(not seg for seg in segments):
                    raise ToolFailure(
                        f"act step {index} (key): invalid keys: empty segment in {keys!r}"
                    )
                vks: list[int] = []
                try:
                    for seg in segments:
                        vks.append(input_mod.vk_for(seg))
                except ValueError as exc:
                    raise ToolFailure(f"act step {index} (key): invalid keys: {exc}") from exc
                if safety.is_reserved_hotkey(vks):
                    raise ToolFailure(f"act step {index} (key): reserved hotkey")

    def _execute_action(self, name: str, args: dict, cancel_event=None) -> dict:
        """One `act` sub-step through the normal entry (every gate re-runs per step)."""
        if cancel_event is not None and cancel_event.is_set():
            return _content({
                "ok": False,
                "stopped": True,
                "hint": "session stop_event is set — step not executed",
            })
        return self.call_tool(name, args)

    def _classify_batch_step(
        self, index: int, tool: str, sub_args: dict, mcp_result: dict, stop_event
    ) -> tuple[dict, str | None]:
        is_error = bool(mcp_result.get("isError"))
        payload = None
        raw_text = None
        try:
            content = mcp_result.get("content")
            if isinstance(content, list) and content and isinstance(content[0], dict):
                raw_text = content[0].get("text")
                payload = json.loads(raw_text or "")
                if not isinstance(payload, dict):
                    payload = None
        except Exception:
            payload = None
        if payload is None:
            payload = {
                "ok": False,
                "isError": bool(is_error),
                "error": str(raw_text or "tool returned no parseable payload"),
            }
        refused = payload.get("refused")
        if refused:
            status = "refused"
        elif is_error or payload.get("ok") is False or payload.get("stopped") is True:
            status = "error"
        else:
            status = "ok"
        reason = None
        if is_error or payload.get("injection_error"):
            reason = "error"
        elif refused:
            reason = f"refused:{refused}"
        elif payload.get("interrupted") in ("user-input", "stop"):
            reason = f"interrupted:{payload['interrupted']}"
        elif (
            isinstance(sub_args.get("expect_after"), dict)
            and payload.get("postcondition") == "fail"
        ):
            reason = "postcondition-fail"
        elif payload.get("stopped") is True:
            reason = "session-stopped"
        elif stop_event is not None and stop_event.is_set():
            reason = "session-stopped"
        if reason is None and status == "error":
            reason = "error"
        entry = {"index": index, "tool": tool, "status": status, "result": payload}
        return entry, reason

    def _act(self, args: dict) -> dict:
        """Run the short batch in order; first stop condition marks the rest skipped."""
        started = time.perf_counter()
        steps = args.get("steps")
        if not isinstance(steps, list) or not steps:
            raise ToolFailure("act: steps must be a non-empty array")
        include_image = bool(args.get("include_image", True))
        max_width = int(args.get("max_width", 1280))
        self._batch_counter = int(getattr(self, "_batch_counter", 0)) + 1
        batch_id = f"b{self._batch_counter:06d}"
        stop_event = getattr(self.session, "stop_event", None)
        results: list[dict] = []
        executed = 0
        stop_reason: str | None = None
        stopped_at: int | None = None
        for index, step in enumerate(steps):
            tool = str(step.get("tool") or "")
            sub_args = dict(step.get("args") or {})
            if stop_reason is None and stop_event is not None and stop_event.is_set():
                stop_reason = "session-stopped"
                stopped_at = index
            if (
                stop_reason is None
                and (time.perf_counter() - started) >= ACT_BATCH_WALL_BUDGET_S
            ):
                stop_reason = "batch-time-budget"
                stopped_at = index
            if stop_reason is not None:
                results.append({
                    "index": index,
                    "tool": tool,
                    "status": "skipped",
                    "skipped_reason": f"not-executed: earlier step stopped ({stop_reason})",
                })
                continue
            self._batch_ctx = {"batch_id": batch_id, "step_index": index}
            try:
                try:
                    mcp_result = self._execute_action(tool, sub_args, cancel_event=stop_event)
                except ToolFailure as exc:
                    mcp_result = {
                        "content": [{"type": "text", "text": f"error: {exc}"}],
                        "isError": True,
                    }
                except Exception as exc:
                    mcp_result = {
                        "content": [{
                            "type": "text",
                            "text": f"error: {type(exc).__name__}: {exc}",
                        }],
                        "isError": True,
                    }
                entry, reason = self._classify_batch_step(
                    index, tool, sub_args, mcp_result, stop_event
                )
            finally:
                self._batch_ctx = None
            results.append(entry)
            executed += 1
            if reason is not None:
                stop_reason = reason
                stopped_at = index
        completed = stop_reason is None
        skipped = len(steps) - executed
        duration_ms = int(round((time.perf_counter() - started) * 1000))
        audit_info = self.audit.append({
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "action_id": None,
            "action": "act",
            "batch_id": batch_id,
            "total_steps": len(steps),
            "executed_steps": executed,
            "skipped_steps": skipped,
            "stop_reason": stop_reason,
            "completed": completed,
            "duration_ms": duration_ms,
            "steps": [str(step.get("tool") or "") for step in steps],
            "budget_used": self.budget.snapshot()["used"],
        })
        envelope = {
            "ok": completed,
            "batch_id": batch_id,
            "total_steps": len(steps),
            "completed": completed,
            "stopped_at": stopped_at,
            "stop_reason": stop_reason,
            "executed_steps": executed,
            "skipped_steps": skipped,
            "results": results,
            "duration_ms": duration_ms,
            "budget": self._budget_block(),
            "audit": audit_info,
            "screenshot": None,
            "hint": None,
        }
        content: list[dict] = [{"type": "text", "text": ""}]
        if stop_reason == "session-stopped":
            # The session was stopped mid-batch: take no frame, write no shot,
            # write no screenshot audit row.
            envelope["screenshot"] = {"ok": False, "skipped": "session-stopped"}
        else:
            # The trailing screenshot audit row still belongs to this batch:
            # keep batch_id (no step_index) on the context for its row.
            self._batch_ctx = {"batch_id": batch_id}
            try:
                try:
                    shot_result = self._screenshot({
                        "include_image": include_image, "max_width": max_width,
                    })
                except ToolFailure as exc:
                    envelope["screenshot"] = {"ok": False, "error": str(exc)}
                except Exception as exc:
                    envelope["screenshot"] = {
                        "ok": False, "error": f"{type(exc).__name__}: {exc}",
                    }
                else:
                    shot_payload = None
                    for block in shot_result.get("content") or []:
                        if not isinstance(block, dict):
                            continue
                        if block.get("type") == "image":
                            content.append(block)
                        elif block.get("type") == "text" and shot_payload is None:
                            try:
                                parsed = json.loads(block.get("text") or "{}")
                            except Exception:
                                parsed = None
                            shot_payload = (
                                parsed if isinstance(parsed, dict)
                                else {"ok": False, "error": "screenshot payload unparseable"}
                            )
                    envelope["screenshot"] = (
                        shot_payload if shot_payload is not None
                        else {"ok": False, "error": "screenshot returned no payload"}
                    )
            finally:
                self._batch_ctx = None
        if not completed and stop_reason is not None:
            envelope["hint"] = (
                f"批次在步骤 {stopped_at} 停止（{stop_reason}）；后续步骤未执行（见 skipped_reason）。"
            )
        content[0]["text"] = _one_line(envelope)
        return {"content": content, "isError": False}

    def _execute_local(self, name: str, args: dict) -> dict:
        """Post-preflight local routing: `window:` resolution, focus, dispatch, restore."""
        coord_space = str(args.get("coord_space") or "capture")
        if not args.get("window"):
            mapped, mapping = self._coord_args(name, args, coord_space, "full")
            if mapped is None:
                return self._coord_missing_response(name, args)
            return self._attach_coord_mapping(self._dispatch_tool(name, mapped), mapping)
        window = str(args["window"])
        rest = {k: v for k, v in args.items() if k != "window"}
        if name == "screenshot":
            target = _resolve_window(window, exclude_hwnds=self._own_overlay_hwnds())
            rest["region"] = target["rect"]
            rest.pop("display", None)
            self._dispatch_target = {"hwnd": int(target["hwnd"]), "rect": target.get("rect")}
            try:
                return self._dispatch_tool(name, rest)
            finally:
                self._dispatch_target = None
        if name == "focus_window":
            rest.setdefault("title", window)
            return self._dispatch_tool(name, rest)
        if name in UIA_ACTION_TOOLS:
            # UIA element actions validate window: against the ref's window and
            # never focus/restore (pattern and set_value must not steal focus).
            target = _resolve_window(window, exclude_hwnds=self._own_overlay_hwnds())
            self._dispatch_target = {"hwnd": int(target["hwnd"]), "rect": target.get("rect")}
            try:
                return self._dispatch_tool(name, rest)
            finally:
                self._dispatch_target = None
        if name in NO_FOCUS:
            # move ignores window: for focusing — but a coord_space='image' call may
            # still borrow that window's image basis (its pixels are virtual-screen
            # coordinates too), so it must resolve the window for the basis key.
            # A failed resolution is coord-basis-missing, NOT a silent fallback to
            # the full-screen basis.
            target_key = "full"
            if coord_space == "image" and name in COORD_TOOLS:
                try:
                    target = _resolve_window(window, exclude_hwnds=self._own_overlay_hwnds())
                except Exception:
                    return self._coord_missing_response(name, args)
                target_key = f"hwnd:{int(target['hwnd'])}"
            mapped, mapping = self._coord_args(name, args, coord_space, target_key)
            if mapped is None:
                return self._coord_missing_response(name, args)
            return self._attach_coord_mapping(self._dispatch_tool(name, mapped), mapping)
        target = _resolve_window(window, exclude_hwnds=self._own_overlay_hwnds())
        mapped, mapping = self._coord_args(name, rest, coord_space, f"hwnd:{int(target['hwnd'])}")
        if mapped is None:
            # Refuse BEFORE focusing: a missing basis must not steal the foreground.
            return self._coord_missing_response(name, args)
        # P3-C: risk grading + physical confirmation BEFORE focus_window, so a
        # denied / timed-out / stale confirmation can never move the human's
        # foreground window.
        risk_info = self._assess_action_risk(name, mapped, target_window=target)
        risk_fields = self._risk_fields(risk_info)
        if risk_info["risk"] == risk_mod.RISK_SENSITIVE:
            return _content(
                self._sensitive_risk_refusal(name, args, risk_info, redact_from=args)
            )
        if risk_info.get("confirmation_required"):
            refusal = self._run_confirmation(
                name, args, mapped, target_window=target,
                risk_fields=risk_fields, redact_from=args, window_selector=window,
            )
            if refusal is not None:
                return _content(refusal)
            stale = self._confirmation_stale_refusal(
                self._confirmed_binding, name, mapped, target_window=target,
                risk_fields={**risk_fields, "confirmation": "approved"},
                redact_from=args, args_echo=args,
            )
            if stale is not None:
                return _content(stale)
        # P1.5: yield BEFORE stealing focus.  While the human is typing, their
        # window must stay in the foreground — focusing our target first would
        # route their keystrokes into it for the whole yield wait.  `_mutate`'s
        # precheck + in-lock recheck stay as the TOCTOU backstop.
        refusal = self._yield_precheck(
            name, args, pulse_xy=None, redact_from=args,
            ignore_recent=bool(
                risk_info.get("confirmation_required")
                and self._confirmed_binding is not None
            ),
        )
        if refusal is not None:
            return _content(refusal)
        previous = input_mod.foreground_window()
        input_mod.focus_window(int(target["hwnd"]))
        self._dispatch_target = {"hwnd": int(target["hwnd"]), "rect": target.get("rect")}
        try:
            return self._attach_coord_mapping(self._dispatch_tool(name, mapped), mapping)
        finally:
            self._dispatch_target = None
            # P1.5 courtesy: restore only while the focus is still where we put it.
            # If the human switched windows during the action (current is neither
            # the temporary target nor the previous window), keep their choice.
            current = input_mod.foreground_window()
            if (
                previous
                and previous.get("hwnd")
                and int((current or {}).get("hwnd") or 0) == int(target["hwnd"])
            ):
                input_mod.focus_window(int(previous["hwnd"]))

    # -- session lifecycle (start / stop) ---------------------------------
    def _lease_block(self) -> dict:
        """Read-only view of the controller lease (mutex name digest only)."""
        sess = self.session
        name = ""
        try:
            name = session_mod.controller_mutex_name()
        except Exception:
            name = ""
        digest = None
        if name:
            cache = self._lease_digest_cache
            digest = cache.get(name)
            if digest is None:
                digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
                cache[name] = digest
        block = {
            "held": bool(sess.owns_controller_mutex),
            "observer": sess.role == "observer",
            "shared": bool(sess.shared),
            "recovered_from_crash": bool(sess.recovered_from_crash),
            "mutex": {
                "prefix": session_mod.CONTROLLER_MUTEX_PREFIX,
                "name_sha256_12": digest,
            },
            "note": (
                SHARED_MODE_WARNING
                if sess.shared
                else "per-user Windows named mutex; a crashed holder is taken over "
                "with WAIT_ABANDONED (recovered_from_crash)"
            ),
        }
        return block

    def _session_summary(self) -> dict:
        sess = self.session
        now = sess.clock()
        started_age = None if sess.started_at_mono is None else round(max(0.0, now - sess.started_at_mono), 3)
        idle_for = None if sess.last_activity_mono is None else round(max(0.0, now - sess.last_activity_mono), 3)
        return {
            "state": sess.state,
            "active": sess.state == session_mod.ACTIVE,
            "session_seq": sess.session_seq,
            "role": sess.role,
            "started_at_age_s": started_age,
            "idle_for_s": idle_for,
            "idle_limit_s": sess.idle_timeout_s,
            "filter": sess.filter_status(),
            "execution_mode": sess.exec_mode_effective,
            "execution_mode_requested": sess.requested_exec_mode,
            "execution_mode_warning": sess.exec_mode_warning,
        }

    def _workspace_status(self) -> dict:
        sess = self.session
        info = self.workspace.status_info()
        idle_s = float(info.get("idle_s") or 0.0)
        return {
            "entered": bool(sess.workspace_entered_by_session or info.get("entered")),
            "mode": sess.exec_mode_effective,
            "exec_mode": sess.exec_mode_effective,
            "name": info.get("name"),
            "active_desktop_id": info.get("active_desktop_id"),
            "bound_desktop_id": info.get("bound_desktop_id"),
            "user_desktop_id": info.get("user_desktop_id"),
            "method": info.get("method", "hotkey"),
            "allow_move": bool(info.get("allow_move")),
            "idle_s": idle_s,
            # CU_WORKSPACE_IDLE_S is suspended while the session is ACTIVE:
            # CU_SESSION_IDLE_S owns the lease and stop() owns the leave then.
            "idle_effective_s": 0.0 if sess.state == session_mod.ACTIVE else idle_s,
        }

    def _already_active_envelope(self) -> dict:
        sess = self.session
        warnings: list[str] = []
        warnings.extend(self._human_yield_warnings())
        if sess.exec_mode_warning:
            warnings.append(sess.exec_mode_warning)
        return {
            "ok": True,
            "already_active": True,
            "state": sess.state,
            "session_seq": sess.session_seq,
            "role": sess.role,
            "filter": sess.filter_status(),
            "workspace": self._workspace_status(),
            "execution_mode": sess.exec_mode_effective,
            "execution_mode_requested": sess.requested_exec_mode,
            "fallback_applied": sess.fallback_applied,
            "session": {
                "session_seq": sess.session_seq,
                "mode": sess.session_mode,
                "idle_limit_s": sess.idle_timeout_s,
                "max_lifetime_s": sess.max_lifetime_s,
            },
            "budget": self._budget_block(),
            "warnings": warnings,
            "hint": None,
        }

    def _filter_fail_closed(self) -> bool:
        raw = os.environ.get("CU_SCREEN_FILTER_FAIL_CLOSED")
        if raw is None or not str(raw).strip():
            return True
        return str(raw).strip().lower() not in ("0", "false", "off", "no")

    def _tool_start(self, args: dict) -> dict:
        sess = self.session
        self._reset_input_buttons()
        with sess.cv:
            if sess.state == session_mod.ACTIVE:
                sess.refresh_lease()
                return _content(self._already_active_envelope())
            if sess.state in (session_mod.STARTING, session_mod.STOPPING):
                settled = sess.cv.wait_for(
                    lambda: sess.state in (session_mod.IDLE, session_mod.ACTIVE),
                    timeout=session_mod.START_WAIT_S,
                )
                if not settled:
                    return _content(self._refuse(
                        "start", "session-busy", args,
                        "Session state transition is still in progress; retry start() or stop().",
                        redact_from=args,
                    ))
                if sess.state == session_mod.ACTIVE:
                    sess.refresh_lease()
                    return _content(self._already_active_envelope())
            attempt_stop = threading.Event()
            sess.session_seq += 1
            sess.attempt_stop_event = attempt_stop
            sess.label = args.get("label")
            sess.workspace_entered_by_session = False
            sess.state = session_mod.STARTING
        lease = None
        filter_started = False
        try:
            if self.panic.state != "ai":
                return self._rollback_start(
                    args, "user-took-control", self._hint_user_control(),
                    {"state": self.panic.snapshot()},
                )
            if attempt_stop.is_set():
                return self._rollback_start(args, "session-busy", "start aborted by stop()")
            probe = safety.secure_desktop_probe()
            if probe["active"]:
                return self._rollback_start(
                    args, "secure-desktop", HINT_SECURE, {"detail": probe["reason"]},
                )
            if attempt_stop.is_set():
                return self._rollback_start(args, "session-busy", "start aborted by stop()")
            lease = session_mod.ControllerLease().acquire(shared=sess.shared)
            start_warnings: list[str] = []
            if sess.shared:
                # Audit/alert the documented "what --shared does not protect".
                start_warnings.append(SHARED_MODE_WARNING)
            # Only the documented "no mutex on this platform" case may fall back
            # to controller; any other lease error fails closed to observer.
            if sess.shared or lease.owned or lease.error == "not-windows":
                role = "controller"
            else:
                role = "observer"
            if lease.error:
                if role == "controller":
                    start_warnings.append(
                        f"controller lease unavailable ({lease.error}); "
                        "continuing without a cross-process lease"
                    )
                else:
                    start_warnings.append(
                        f"controller lease unavailable ({lease.error}); running as observer"
                    )
            start_warnings.extend(self._human_yield_warnings())
            with sess.cv:
                sess.role = role
                sess.owns_controller_mutex = bool(lease.owned) and not sess.shared
                sess.lease = lease if (lease.owned and not sess.shared) else None
                sess.recovered_from_crash = bool(lease.recovered_from_crash)
            if role == "observer":
                lease.release()
            self.audit.rotate_session(sess.session_seq)
            self.images.reset_for_new_session(sess.session_seq)
            # A new session's baseline can never be a previous session's frame.
            self._fast_baseline = None
            self._fast_last_reused = None
            try:
                self._uia_refs.clear()
            except Exception:
                pass
            try:
                self._coord_bases.clear()
            except Exception:
                pass
            sess.exec_mode_effective = "coexist"
            sess.execution_backend = "local"
            sess.fallback_applied = None
            if sess.requested_exec_mode == "virtual-desktop" and role == "controller":
                sess.exec_mode_effective = "virtual-desktop"
            elif sess.requested_exec_mode != "coexist":
                sess.fallback_applied = f"{sess.requested_exec_mode}->coexist"
            if sess.exec_mode_warning:
                start_warnings.append(sess.exec_mode_warning)
            if sess.requested_exec_mode == "virtual-desktop" and role != "controller":
                start_warnings.append(
                    "observer session does not enter a virtual desktop workspace; running 'coexist'"
                )
            if sess.exec_mode_effective == "virtual-desktop":
                if attempt_stop.is_set():
                    return self._rollback_start(
                        args, "session-busy", "start aborted by stop()",
                        lease=lease, filter_started=filter_started,
                    )
                try:
                    self.workspace.enter(None)
                except Exception as exc:
                    code, detail = self._workspace_error_code(exc)
                    return self._rollback_start(
                        args, code, self._workspace_hint(code),
                        {"workspace": self._workspace_status(), "detail": detail},
                        lease=lease, filter_started=filter_started,
                    )
                with sess.cv:
                    sess.workspace_entered_by_session = True
                self._workspace_activity_mono = sess.clock()
                self._ensure_workspace_idle_timer()
            if role == "controller":
                try:
                    fres = sess.filter_backend.start_session_filter()
                except Exception as exc:
                    fres = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                if not isinstance(fres, dict):
                    fres = {"ok": False, "error": "filter backend returned a non-object"}
                if fres.get("ok", False):
                    if fres.get("enabled"):
                        sess.filter_active = True
                        filter_started = True
                else:
                    if self._filter_fail_closed():
                        refused = "filter-capture-leak" if fres.get("leak") else "filter-unavailable"
                        return self._rollback_start(
                            args, refused, HINT_FILTER,
                            {"filter": fres, "detail": fres.get("error")},
                            lease=lease, filter_started=filter_started,
                        )
                    sess.filter_active = False
            if attempt_stop.is_set():
                return self._rollback_start(
                    args, "session-busy", "start aborted by stop()",
                    lease=lease, filter_started=filter_started,
                )
            aborted = False
            with sess.cv:
                if attempt_stop.is_set():
                    aborted = True
                else:
                    sess.state = session_mod.ACTIVE
                    sess.started_at_mono = sess.clock()
                    sess.last_activity_mono = sess.started_at_mono
                    sess.session_mode = "running"
                    sess.stop_event = threading.Event()
                    sess.attempt_stop_event = None
                    sess.session_start_used = self.budget.used
                    # Created under cv BEFORE notify_all so a waiting stop/start
                    # cannot interleave between ACTIVE and the timer existing.
                    self._start_lease_timer()
                    sess.cv.notify_all()
            if aborted:
                return self._rollback_start(
                    args, "session-busy", "start aborted by stop()",
                    lease=lease, filter_started=filter_started,
                )
            audit_info = self.audit.append(
                {
                    "ts": datetime.now().isoformat(timespec="milliseconds"),
                    "action_id": None,
                    "action": "session-start",
                    "session_seq": sess.session_seq,
                    "role": sess.role,
                    "args_echo": audit_mod.redact_args("start", args),
                    "shared": sess.shared,
                    "recovered_from_crash": sess.recovered_from_crash,
                    "filter": sess.filter_status(),
                    "execution_mode": sess.exec_mode_effective,
                    "execution_mode_requested": sess.requested_exec_mode,
                    "workspace": self._workspace_status(),
                    "budget_used": self.budget.snapshot()["used"],
                    "warnings": list(start_warnings),
                }
            )
            envelope = {
                "ok": True,
                "already_active": False,
                "state": sess.state,
                "session_seq": sess.session_seq,
                "role": sess.role,
                "filter": sess.filter_status(),
                "execution_mode": sess.exec_mode_effective,
                "execution_mode_requested": sess.requested_exec_mode,
                "execution_backend": sess.execution_backend,
                "fallback_applied": sess.fallback_applied,
                "workspace": self._workspace_status(),
                "session": {
                    "session_seq": sess.session_seq,
                    "mode": sess.session_mode,
                    "idle_limit_s": sess.idle_timeout_s,
                    "max_lifetime_s": sess.max_lifetime_s,
                    "shared": sess.shared,
                    "recovered_from_crash": sess.recovered_from_crash,
                    "lease_error": lease.error,
                },
                "budget": self._budget_block(),
                "audit": audit_info,
                "warnings": list(start_warnings),
                "hint": None,
            }
            return _content(envelope)
        except Exception as exc:
            # A throwing step must never leave the state stuck in STARTING.
            return self._rollback_start(
                args, "session-busy", f"start failed: {type(exc).__name__}: {exc}",
                lease=lease or sess.lease, filter_started=filter_started,
            )

    def _rollback_start(
        self,
        args: dict,
        refused: str,
        hint: str,
        extra: dict | None = None,
        lease=None,
        filter_started: bool = False,
    ) -> dict:
        sess = self.session
        with sess.cv:
            current_state = sess.state
        if current_state == session_mod.ACTIVE:
            # start() had already committed ACTIVE when the exception fired:
            # tear the live session down and report the rollback honestly.
            result = self._teardown_session(trigger="start-rollback", reason=refused)
            envelope = self._refuse("start", refused, args, hint, extra, redact_from=args)
            envelope["rolled_back_from"] = "ACTIVE"
            warnings = list(result.get("warnings") or [])
            if warnings:
                envelope["warnings"] = warnings
            return _content(envelope)
        warnings: list[str] = []
        if filter_started or sess.filter_active:
            try:
                sess.filter_backend.hide_session_filter()
            except Exception as exc:
                warnings.append(f"filter hide failed: {type(exc).__name__}: {exc}")
            sess.filter_active = False
        if sess.workspace_entered_by_session:
            # Rollback is reverse order: filter off -> leave the workspace the
            # start entered -> release the controller lease.
            try:
                self.workspace.leave()
            except Exception as exc:
                warnings.append(f"workspace leave failed: {type(exc).__name__}: {exc}")
            sess.workspace_entered_by_session = False
        if lease is not None:
            try:
                lease.release()
            except Exception as exc:
                warnings.append(f"lease release failed: {type(exc).__name__}: {exc}")
        sess.lease = None
        sess.owns_controller_mutex = False
        sess.recovered_from_crash = False
        try:
            self.audit.append(
                {
                    "ts": datetime.now().isoformat(timespec="milliseconds"),
                    "action_id": None,
                    "action": "session-start-failed",
                    "session_seq": sess.session_seq,
                    "refused": refused,
                    "args_echo": audit_mod.redact_args("start", args),
                    "duration_ms": 0,
                    "budget_used": self.budget.snapshot()["used"],
                }
            )
        except Exception:
            pass
        try:
            self.audit.rotate_session(0)
        except Exception:
            pass
        self._stop_lease_timer()
        with sess.cv:
            if sess.state in (session_mod.STARTING, session_mod.STOPPING):
                sess.state = session_mod.IDLE
            sess.attempt_stop_event = None
            sess.role = None
            sess.session_mode = "running"
            sess.cv.notify_all()
        envelope = self._refuse("start", refused, args, hint, extra, redact_from=args)
        if warnings:
            envelope["warnings"] = warnings
        return _content(envelope)

    def _tool_stop(self, args: dict) -> dict:
        reason = args.get("reason") or "done"
        result = self._teardown_session(trigger="stop", reason=reason)
        return _content(
            {
                "ok": True,
                "stopped": bool(result.get("stopped", True)),
                "was_active": bool(result.get("was_active")),
                "reason": reason,
                "result": result["result"],
                "warnings": list(result.get("warnings") or []),
            }
        )

    # -- teardown (stop / idle lease / shutdown all land here) ------------
    def _release_held_inputs(self, warnings: list[str]) -> None:
        """Stop cleanup step a: release keys/buttons still held (no move/click)."""
        fn = getattr(input_mod, "release_held_inputs", None)
        if not callable(fn):
            return
        try:
            result = fn()
        except Exception as exc:
            warnings.append(f"held input release failed: {type(exc).__name__}: {exc}")
            return
        if isinstance(result, dict) and result.get("error"):
            warnings.append(f"held input release failed: {result['error']}")

    def _hide_session_filter(self, warnings: list[str]) -> bool:
        sess = self.session
        if not sess.filter_active:
            return True
        ok = False
        try:
            res = sess.filter_backend.hide_session_filter()
            ok = bool(res.get("ok", True)) if isinstance(res, dict) else bool(res)
        except Exception as exc:
            warnings.append(f"filter hide failed: {type(exc).__name__}: {exc}")
        sess.filter_active = False
        if not ok:
            warnings.append("session filter did not confirm hidden; retrying once in the background")
            threading.Thread(
                target=self._retry_hide_filter,
                args=(sess.filter_backend, sess.session_seq),
                name="computeruse-filter-retry",
                daemon=True,
            ).start()
        return ok

    def _retry_hide_filter(self, backend, session_seq: int) -> None:
        self._wait_on(None, 0.5)
        sess = self.session
        with sess.cv:
            # A newer session may have started (and turned a filter back on):
            # the retry is token-scoped to the session that failed to hide.
            if sess.session_seq != session_seq or sess.state != session_mod.IDLE:
                return
        try:
            backend.hide_session_filter()
        except Exception:
            pass

    def _teardown_session(self, trigger: str = "stop", reason: str | None = None, fast: bool = False) -> dict:
        sess = self.session
        with self._lifecycle_lock:
            with sess.cv:
                if sess.state == session_mod.STARTING:
                    if sess.attempt_stop_event is not None:
                        sess.attempt_stop_event.set()
                    wait_s = 0.2 if fast else session_mod.STOP_WAIT_S
                    settled = sess.cv.wait_for(
                        lambda: sess.state != session_mod.STARTING,
                        timeout=wait_s,
                    )
                    if not settled:
                        # The start is still unwinding: leave its state alone so
                        # its own rollback owns STARTING -> IDLE, and only take
                        # the filter down directly.
                        warnings = [f"start still unwinding after {wait_s:g}s"]
                        if sess.filter_active:
                            self._hide_session_filter(warnings)
                        return {
                            "ok": True,
                            "stopped": True,
                            "was_active": False,
                            "trigger": trigger,
                            "reason": reason,
                            "result": {
                                "filter_off": not sess.filter_active,
                                "workspace_left": "n/a",
                                "lease_released": False,
                            },
                            "warnings": warnings,
                        }
                if sess.state == session_mod.IDLE:
                    warnings: list[str] = []
                    self._release_held_inputs(warnings)
                    if sess.filter_active:
                        self._hide_session_filter(warnings)
                    lease_released = sess.release_lease() if sess.lease is not None else False
                    sess.session_mode = "running"
                    sess.role = None
                    self._stop_lease_timer()
                    return {
                        "ok": True,
                        "stopped": True,
                        "was_active": False,
                        "trigger": trigger,
                        "reason": reason,
                        "result": {
                            "filter_off": not sess.filter_active,
                            "workspace_left": "n/a",
                            "lease_released": lease_released,
                        },
                        "warnings": warnings,
                    }
                was_active = sess.state == session_mod.ACTIVE
                sess.state = session_mod.STOPPING
                sess.role = None
                if sess.stop_event is not None:
                    sess.stop_event.set()
            # Wait out any in-flight injection critical section; an injector that
            # has not entered it yet will see the stop_event/state and abort.
            with sess._inject_lock:
                pass
            warnings = []
            sess.session_mode = "running"
            # Cleanup step a: release held keys/buttons, then take the filter down.
            self._release_held_inputs(warnings)
            filter_off = self._hide_session_filter(warnings)
            workspace_left: bool | str = "n/a"
            if sess.workspace_entered_by_session:
                # Leave bypasses the workspace-not-active gate: stop always tries
                # to hand the user's desktop back.  A failed leave still takes the
                # filter down (done above) and reports workspace_left:false; a
                # no-op leave (left False) is reported as NOT left, never as True.
                try:
                    leave_result = self.workspace.leave()
                    workspace_left = bool(leave_result.get("left"))
                except Exception as exc:
                    workspace_left = False
                    warnings.append(f"workspace leave failed: {type(exc).__name__}: {exc}")
                sess.workspace_entered_by_session = False
            held = sess.owns_controller_mutex
            lease_released = sess.release_lease()
            if held and not lease_released:
                warnings.append("controller mutex was not released")
            duration_ms = 0
            if sess.started_at_mono is not None:
                duration_ms = int(round(max(0.0, sess.clock() - sess.started_at_mono) * 1000))
            used_delta = max(0, int(self.budget.used) - int(sess.session_start_used))
            try:
                self.audit.append(
                    {
                        "ts": datetime.now().isoformat(timespec="milliseconds"),
                        "action_id": None,
                        "action": "session-stop",
                        "session_seq": sess.session_seq,
                        "reason": reason or trigger,
                        "trigger": trigger,
                        "duration_ms": duration_ms,
                        "used_delta": used_delta,
                        "budget_used": self.budget.snapshot()["used"],
                        "filter_off": bool(filter_off),
                        "workspace_left": workspace_left,
                        "warnings": list(warnings),
                    }
                )
            except Exception as exc:
                warnings.append(f"session-stop audit failed: {type(exc).__name__}: {exc}")
            try:
                self.audit.rotate_session(0)
            except Exception as exc:
                warnings.append(f"audit maintenance failed: {type(exc).__name__}: {exc}")
            # Stop the timer BEFORE IDLE/notify_all: a woken start() creates the
            # next session's timer, and this older teardown must not stop it.
            self._stop_lease_timer()
            self._fast_baseline = None
            with sess.cv:
                sess.state = session_mod.IDLE
                sess.stop_event = None
                sess.attempt_stop_event = None
                sess.role = None
                sess.cv.notify_all()
            if not fast:
                try:
                    self.audit.sweep()
                except Exception as exc:
                    warnings.append(f"audit maintenance failed: {type(exc).__name__}: {exc}")
            return {
                "ok": True,
                "stopped": True,
                "was_active": was_active,
                "trigger": trigger,
                "reason": reason,
                "result": {
                    "filter_off": bool(filter_off),
                    "workspace_left": workspace_left,
                    "lease_released": bool(lease_released),
                },
                "warnings": warnings,
            }

    # -- idle / max-lifetime lease timer -----------------------------------
    def _start_lease_timer(self) -> None:
        self._stop_lease_timer()
        stop = threading.Event()
        self._timer_stop = stop
        thread = threading.Thread(
            target=self._lease_timer_loop, args=(stop,), name="computeruse-session-lease", daemon=True
        )
        self._timer_thread = thread
        thread.start()

    def _stop_lease_timer(self) -> None:
        stop = self._timer_stop
        if stop is not None:
            stop.set()
        self._timer_stop = None
        self._timer_thread = None

    def _lease_timer_loop(self, stop: threading.Event) -> None:
        sess = self.session
        while not stop.is_set():
            wait_s = sess.idle_poll_s
            with sess.cv:
                if sess.state != session_mod.ACTIVE:
                    return
                now = sess.clock()
                deadlines: list[float] = []
                if sess.idle_timeout_s > 0 and sess.last_activity_mono is not None:
                    deadlines.append(sess.last_activity_mono + sess.idle_timeout_s - now)
                if sess.max_lifetime_s > 0 and sess.started_at_mono is not None:
                    deadlines.append(sess.started_at_mono + sess.max_lifetime_s - now)
                if deadlines:
                    wait_s = min(wait_s, max(0.0, min(deadlines)) + 0.01)
            if stop.wait(max(0.0, wait_s)):
                return
            with sess.cv:
                if sess.state != session_mod.ACTIVE:
                    return
                trigger = sess.lease_expired()
            if trigger:
                self._teardown_session(trigger=trigger, reason=trigger)
                return

    def _dispatch_tool(self, name: str, args: dict) -> dict:
        """Run one tool body after preflight and routing.  No gates live here."""
        assert (
            name in MUTATING or name in READ_ONLY or name in COMPOSITE or name in WORKSPACE_SET
        ), f"{name} is missing from the tool contract sets"
        self._ensure_runtime()
        target = getattr(self, "_dispatch_target", None)
        target_window = dict(target) if target else None
        if name == "act":
            return self._act(args)
        if name == "screenshot":
            return self._screenshot(args)
        if name == "control_status":
            return self._control_status(args)
        if name == "workspace":
            return self._workspace_tool(args)
        if name == "list_windows":
            return self._list_windows(args)
        if name == "wait":
            return self._wait(args)
        if name == "inspect":
            return self._inspect(args)
        if name == "move":
            return self._move(args)
        if name == "focus_window":
            return self._focus_window(args)
        if name == "click_element":
            return self._click_element(args)
        if name == "set_value":
            return self._set_value(args)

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
            echo = {"x": x, "y": y, "button": button, "clicks": clicks, "modifiers": modifiers}
            if args.get("coord_space") == "image":
                echo["coord_space"] = "image"
                if args.get("coord_mapping"):
                    echo["coord_mapping"] = args["coord_mapping"]
            envelope = self._mutate(
                action="click",
                args_echo=echo,
                inject=lambda: input_mod.click(x, y, button, clicks, modifiers),
                settle_ms=settle_ms,
                elevation_xy=(x, y),
                target_window=target_window,
                redact_from=args,
                cursor_final_xy=(x, y),
                expect_after=args.get("expect_after"),
            )
        elif name == "type_text":
            text_value = args["text"]
            expect = args["expect_title"]
            interval = int(args.get("interval_ms", 0))
            delivery: dict = {}
            inject_meta: dict = {}

            def inject_type():
                check, armed = self._interrupt_check()
                if armed:
                    result = input_mod.type_text_focused(
                        text_value, interval, should_stop=check
                    )
                else:
                    result = input_mod.type_text_focused(text_value, interval)
                if isinstance(result, dict):
                    delivery.update(result)
                chars_sent = int(delivery.get("chars", len(text_value)) or 0)
                inject_meta["chars_sent"] = chars_sent
                if delivery.get("interrupted"):
                    inject_meta["interrupted"] = self._interrupt_reason()
                    inject_meta["chars_sent_before_interrupt"] = chars_sent

            envelope = self._mutate(
                action="type_text",
                # The text itself is never echoed: it is a password as often as
                # it is prose, and 4000 chars of it would also be a token bomb.
                args_echo={"text_len": len(text_value), "expect_title": expect, "interval_ms": interval},
                inject=inject_type,
                settle_ms=settle_ms,
                expect_title=expect,
                pulse_xy=self._focus_pulse_point(),
                target_window=target_window,
                redact_from=args,
                inject_meta=inject_meta,
                expect_after=args.get("expect_after"),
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
            key_meta: dict = {}

            def inject_key():
                check, armed = self._interrupt_check()
                if armed:
                    result = input_mod.press(keys, repeat, should_stop=check)
                    if isinstance(result, dict):
                        sent = int(result.get("keys_sent", 0) or 0)
                        key_meta["keys_sent"] = sent
                        if result.get("interrupted"):
                            key_meta["interrupted"] = self._interrupt_reason()
                            key_meta["keys_sent_before_interrupt"] = sent
                    else:
                        key_meta["keys_sent"] = repeat
                else:
                    input_mod.press(keys, repeat)
                    key_meta["keys_sent"] = repeat

            envelope = self._mutate(
                action="key",
                args_echo={"keys": keys, "expect_title": expect, "repeat": repeat},
                inject=inject_key,
                settle_ms=settle_ms,
                expect_title=expect,
                pulse_xy=self._focus_pulse_point(),
                target_window=target_window,
                redact_from=args,
                inject_meta=key_meta,
                expect_after=args.get("expect_after"),
            )
        elif name == "scroll":
            x, y = int(args["x"]), int(args["y"])
            delta = int(args["delta"])
            horizontal = bool(args.get("horizontal", False))
            echo = {"x": x, "y": y, "delta": delta, "horizontal": horizontal}
            if args.get("coord_space") == "image":
                echo["coord_space"] = "image"
                if args.get("coord_mapping"):
                    echo["coord_mapping"] = args["coord_mapping"]
            envelope = self._mutate(
                action="scroll",
                args_echo=echo,
                inject=lambda: input_mod.scroll(x, y, delta, horizontal),
                settle_ms=settle_ms,
                elevation_xy=(x, y),
                target_window=target_window,
                redact_from=args,
                expect_after=args.get("expect_after"),
            )
        elif name == "drag":
            frm = [int(v) for v in args["from"]]
            to = [int(v) for v in args["to"]]
            duration = int(args.get("duration_ms", 300))
            button = args.get("button", "left")
            path = args.get("path") or []
            if len(path) > input_mod.MAX_DRAG_PATH_POINTS:
                raise ToolFailure(
                    f"drag: path supports at most {input_mod.MAX_DRAG_PATH_POINTS} waypoints"
                )
            path_pts = [(int(p[0]), int(p[1])) for p in path]
            echo = {"from": frm, "to": to, "duration_ms": duration, "button": button}
            if path_pts:
                echo["path"] = [[p[0], p[1]] for p in path_pts]
            if args.get("coord_space") == "image":
                echo["coord_space"] = "image"
                if args.get("coord_mapping"):
                    echo["coord_mapping"] = args["coord_mapping"]
            drag_meta: dict = {}

            def inject_drag():
                check, armed = self._interrupt_check()
                kwargs = {"should_stop": check} if armed else {}
                if path_pts:
                    result = input_mod.drag(
                        (frm[0], frm[1]), (to[0], to[1]), duration, button, path=path_pts, **kwargs
                    )
                else:
                    result = input_mod.drag(
                        (frm[0], frm[1]), (to[0], to[1]), duration, button, **kwargs
                    )
                if isinstance(result, dict):
                    sent = int(result.get("steps_sent", 0) or 0)
                    drag_meta["steps_sent"] = sent
                    if result.get("interrupted"):
                        drag_meta["interrupted"] = self._interrupt_reason()
                        drag_meta["steps_sent_before_interrupt"] = sent

            envelope = self._mutate(
                action="drag",
                args_echo=echo,
                inject=inject_drag,
                settle_ms=settle_ms,
                elevation_xy=(frm[0], frm[1]),
                target_window=target_window,
                redact_from=args,
                inject_meta=drag_meta,
                cursor_final_xy=(to[0], to[1]),
                expect_after=args.get("expect_after"),
            )
        else:  # pragma: no cover - the shared _mutate block and TOOL_SPECS are kept in sync
            raise ToolFailure(f"unhandled tool: {name}")

        return {"content": [{"type": "text", "text": _one_line(envelope)}], "isError": False}

    # -- workspace tool (P0.5) ---------------------------------------------
    @staticmethod
    def _workspace_hint(code: str) -> str:
        return {
            "workspace-not-active": HINT_WORKSPACE_NOT_ACTIVE,
            "workspace-unavailable": HINT_WORKSPACE_UNAVAILABLE,
            "workspace-unverified": HINT_WORKSPACE_UNVERIFIED,
            "workspace-switch-failed": HINT_WORKSPACE_SWITCH_FAILED,
        }.get(code, HINT_WORKSPACE_ERROR)

    @staticmethod
    def _workspace_error_code(exc: Exception) -> tuple[str, str]:
        if isinstance(exc, workspace_mod.WorkspaceError):
            code = getattr(exc, "code", "workspace-error")
            if code not in REFUSAL_CODES:
                code = "workspace-error"
            return code, str(exc)
        return "workspace-error", f"{type(exc).__name__}: {exc}"

    def _refuse_workspace(self, args: dict, exc: Exception) -> dict:
        code, detail = self._workspace_error_code(exc)
        return self._refuse(
            "workspace", code, args, self._workspace_hint(code),
            {"workspace": self._workspace_status(), "detail": detail},
            redact_from=args,
        )

    def _workspace_tool(self, args: dict) -> dict:
        """workspace(action=enter|leave|status[, name]): enter charges 1 budget; leave/status free."""
        action = str(args.get("action") or "")
        raw_name = args.get("name")
        name = str(raw_name).strip() if isinstance(raw_name, str) and str(raw_name).strip() else None
        started = time.perf_counter()
        if action == "enter":
            # Only a virtual-desktop session may enter a workspace: that mode
            # runs the workspace-not-active gate.  A coexist session has no
            # desktop gate protecting the user's desktop, so enter is refused
            # before any budget charge or driver call.
            if self.session.exec_mode_effective != "virtual-desktop":
                return _content(self._refuse(
                    "workspace", "workspace-unavailable", args,
                    HINT_WORKSPACE_UNAVAILABLE,
                    {
                        "workspace": self._workspace_status(),
                        "detail": (
                            "workspace(enter) is only available in a CU_EXECUTION_MODE=virtual-desktop "
                            f"session; this session runs '{self.session.exec_mode_effective}' and has "
                            "no workspace-not-active gate protecting the user's desktop"
                        ),
                    },
                    redact_from=args,
                ))
            if not self.budget.try_consume():
                snapshot = self.budget.snapshot()
                return _content(self._refuse(
                    "workspace", "budget-exhausted", args,
                    HINT_BUDGET.format(**snapshot), {"budget": snapshot}, redact_from=args,
                ))
            try:
                result = self.workspace.enter(name)
            except Exception as exc:
                self.budget.refund()
                return _content(self._refuse_workspace(args, exc))
            self.session.workspace_entered_by_session = True
            self._workspace_activity_mono = self.session.clock()
            self._ensure_workspace_idle_timer()
        elif action == "leave":
            try:
                result = self.workspace.leave()
            except Exception as exc:
                return _content(self._refuse_workspace(args, exc))
            if result.get("left"):
                self.session.workspace_entered_by_session = False
        elif action == "status":
            try:
                result = self.workspace.status()
            except Exception as exc:
                return _content(self._refuse_workspace(args, exc))
        else:  # pragma: no cover - the enum schema already rejects anything else
            raise ToolFailure(f"workspace: unknown action {action!r}")
        action_id = self.audit.next_action_id() if action in ("enter", "leave") else None
        audit_info = self.audit.append(
            {
                "ts": datetime.now().isoformat(timespec="milliseconds"),
                "action_id": action_id,
                "action": "workspace",
                "workspace_action": action,
                "args_echo": audit_mod.redact_args("workspace", args),
                "entered": bool(self.workspace.entered),
                "name": self.workspace.name,
                "active_desktop_id": self.workspace.active_desktop_id,
                "bound_desktop_id": self.workspace.bound_desktop_id,
                "steps": result.get("steps"),
                "reused": result.get("reused"),
                "duration_ms": int(round((time.perf_counter() - started) * 1000)),
                "budget_used": self.budget.snapshot()["used"],
            }
        )
        envelope = {
            "ok": True,
            "action": "workspace",
            "workspace_action": action,
            **result,
            "workspace": self._workspace_status(),
            "budget": self._budget_block(),
            "audit": audit_info,
            "hint": None,
        }
        return _content(envelope)

    def _drain_workspace_leave_request(self) -> None:
        """Run a leave queued by the panic hotkey thread on THIS (server) thread.

        The hotkey thread must never touch COM; it only sets a flag.  The leave
        is executed on the next call on the server thread.
        """
        if not self.workspace.take_leave_request():
            return
        if not getattr(self.workspace, "entered", False):
            # Nothing entered: leave() would be a no-op anyway, and must not
            # initialise COM on a session that never used a workspace.
            return
        try:
            result = self.workspace.leave()
        except Exception as exc:
            self._log(f"queued workspace leave failed: {type(exc).__name__}: {exc}")
            return
        if result.get("left"):
            self.session.workspace_entered_by_session = False

    # -- CU_WORKSPACE_IDLE_S: independent idle timer -----------------------
    def _workspace_idle_s(self) -> float:
        try:
            return float(getattr(self.workspace, "idle_s", 0.0) or 0.0)
        except Exception:
            return 0.0

    def _ensure_workspace_idle_timer(self) -> None:
        """Start the idle timer lazily (only when CU_WORKSPACE_IDLE_S > 0)."""
        if self._workspace_idle_s() <= 0:
            return
        thread = self._workspace_idle_thread
        stop = self._workspace_idle_stop
        if thread is not None and thread.is_alive() and (stop is None or not stop.is_set()):
            return
        stop = threading.Event()
        self._workspace_idle_stop = stop
        thread = threading.Thread(
            target=self._workspace_idle_loop, args=(stop,),
            name="computeruse-workspace-idle", daemon=True,
        )
        self._workspace_idle_thread = thread
        thread.start()

    def _stop_workspace_idle_timer(self, join_s: float = 0.2) -> None:
        stop = self._workspace_idle_stop
        thread = self._workspace_idle_thread
        if stop is not None:
            stop.set()
        if thread is not None and thread.is_alive() and join_s > 0:
            try:
                thread.join(join_s)
            except Exception:
                pass
        self._workspace_idle_stop = None
        self._workspace_idle_thread = None

    def _workspace_idle_tick(self, now: float | None = None) -> bool:
        """One CU_WORKSPACE_IDLE_S check; True when an idle leave was performed.

        Only an IDLE session may be auto-left: STARTING/ACTIVE/STOPPING are all
        suspended (ACTIVE defers to CU_SESSION_IDLE_S; STARTING/STOPPING may be
        mid-enter/teardown and must not race a leave).  Safe on the timer
        thread: ComDesktopDriver creates its own COM manager/CoInitialize per
        call.
        """
        sess = self.session
        idle_s = self._workspace_idle_s()
        if idle_s <= 0 or not self.workspace.entered:
            return False
        if sess.state != session_mod.IDLE:
            return False
        last = self._workspace_activity_mono
        if last is None:
            return False
        now = sess.clock() if now is None else now
        if (now - last) < idle_s:
            return False
        started = time.perf_counter()
        try:
            result = self.workspace.leave()
        except Exception as exc:
            self._log(f"workspace idle leave failed: {type(exc).__name__}: {exc}")
            return False
        if not result.get("left"):
            return False
        sess.workspace_entered_by_session = False
        try:
            self.audit.append(
                {
                    "ts": datetime.now().isoformat(timespec="milliseconds"),
                    "action_id": None,
                    "action": "workspace",
                    "workspace_action": "leave",
                    "trigger": "idle",
                    "args_echo": {},
                    "entered": bool(self.workspace.entered),
                    "name": self.workspace.name,
                    "active_desktop_id": self.workspace.active_desktop_id,
                    "bound_desktop_id": self.workspace.bound_desktop_id,
                    "steps": result.get("steps"),
                    "reused": None,
                    "duration_ms": int(round((time.perf_counter() - started) * 1000)),
                    "budget_used": self.budget.snapshot()["used"],
                }
            )
        except Exception as exc:
            self._log(f"workspace idle audit failed: {type(exc).__name__}: {exc}")
        return True

    def _workspace_idle_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            if not self.workspace.entered or self._workspace_idle_s() <= 0:
                return
            try:
                if self._workspace_idle_tick():
                    return
            except Exception as exc:
                self._log(f"workspace idle timer error: {type(exc).__name__}: {exc}")
            if stop.wait(WORKSPACE_IDLE_POLL_S):
                return

    def _instructions(self) -> str:
        """The initialize instructions, generated from the live tool table and budget."""
        if self.budget.unlimited:
            budget_line = (
                "There is no mutating-action count limit (unlimited); control_status() reports the live budget."
            )
        else:
            budget_line = (
                f"The human configured a finite limit of {self.budget.limit} mutating actions for this "
                "process; control_status() reports the live budget."
            )
        start_name, stop_name = sorted(LIFECYCLE)
        return (
            f"{len(TOOL_SPECS)} tools, all under tools['computeruse']. "
            f"ALWAYS call {start_name}() before any other tool, and call {stop_name}() when the task finishes or needs "
            f"the human. {stop_name}(reason='need_human') hands control back for 2FA, CAPTCHA, passwords or logins. "
            "Coordinates are in capture pixels (or pass coord_space='image' for coordinates read off the "
            "attached JPEG). " + budget_line + " "
            "type_text and key REQUIRE expect_title (a substring of the foreground window title) — a "
            "mismatch refuses and types nothing; click, scroll and drag should pass window or expect_title "
            "to name the target window. Every mutating call answers verdict 'changed', "
            "'no-observable-change', or 'capture-contaminated'; the second means the screen did not move "
            "(not a failure), and the third means the indicator could not be verified hidden so no pixel "
            "verdict is given (read capture_reason/capture_timeouts and retry). include_image:true attaches "
            "a JPEG that is re-sent on every later turn — use it only when you must SEE the layout; a frame "
            "identical to the one just attached is not attached twice, and attachments share a per-process "
            "byte budget (CU_IMAGE_BUDGET_BYTES). When the reply carries no image it names which rule "
            "stopped it — read path + sha1 instead of assuming a blank screen. control_status() reports the "
            "session, the budget, the attached-image counters, the panic state and the audit path."
        )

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
                        "instructions": self._instructions(),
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
