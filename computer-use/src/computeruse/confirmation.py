"""P3-C physical human confirmation helpers (pure; no Win32 call).

The confirmation hotkey detection itself lives in `native_input` (the existing
`WH_KEYBOARD_LL` hook thread) — this module holds the deterministic pieces the
server and tests share:

* `binding_sha256` — in-memory-only digest of the frozen action snapshot
  (action + full args incl. raw text + target hwnd + expect_tree_sha1 / ref +
  session_seq).  It is never written to disk or returned in a reply.
* `confirmation_banner_text` — the human-visible banner summary.  It includes
  the FULL hotkey names (`Ctrl+Alt+Shift+F9` approve / `Ctrl+Alt+Shift+F8`
  deny) and NEVER the typed text body (`type_text` shows only the char count).
"""

from __future__ import annotations

import hashlib
import json

APPROVE_HOTKEY_TEXT = "Ctrl+Alt+Shift+F9"
DENY_HOTKEY_TEXT = "Ctrl+Alt+Shift+F8"
CONFIRM_POLL_S = 0.05


def canonical_json(value) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )


def binding_sha256(
    action: str,
    args: dict | None,
    *,
    target_hwnd: int = 0,
    expect_tree_sha1: str | None = None,
    ref: str | None = None,
    session_seq: int = 0,
) -> str:
    """In-memory binding digest for one pending confirmation snapshot."""
    payload = {
        "action": str(action or ""),
        "args": args if isinstance(args, dict) else {},
        "target_hwnd": int(target_hwnd or 0),
        "expect_tree_sha1": expect_tree_sha1,
        "ref": ref,
        "session_seq": int(session_seq or 0),
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def confirmation_banner_text(
    action: str,
    args: dict | None = None,
    *,
    target_title: str | None = None,
    element_name: str | None = None,
) -> str:
    """Human-facing summary for the indicator banner (full hotkey names)."""
    action = str(action or "")
    args = args if isinstance(args, dict) else {}
    parts: list[str] = [action]
    if action == "type_text":
        parts.append(f"输入 {len(str(args.get('text') or ''))} 字符文本")
    elif action == "set_value":
        parts.append(f"写入 {len(str(args.get('text') or ''))} 字符文本")
    elif action == "click_element":
        if element_name:
            parts.append(str(element_name))
    elif action in ("click", "scroll", "drag", "focus_window", "move"):
        pass
    if target_title:
        parts.append(f"（{target_title}）")
    summary = " · ".join(parts)
    return (
        f"确认？ {summary} · {APPROVE_HOTKEY_TEXT} 批准 / {DENY_HOTKEY_TEXT} 拒绝"
    )
