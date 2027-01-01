"""P5 evaluation task set (roadmap §5 P5 item 2) — executable task definitions.

Every task is a self-contained script for the deterministic fake world used by
`eval/run_eval.py --dry-run`: a Notepad-like window (hwnd 222, title
"notes.txt - Notepad") with an Edit control and Save / Delete buttons.

Task schema
-----------
``id`` / ``description``
    stable identity + human text.
``modes``
    the modes this task is defined for: ``baseline`` (pure coordinate/keyboard
    path) and/or ``uia_act`` (UIA-first + ``act`` short batches).  ``parallel``
    needs a Windows VM child session and is never defined here — ``run_eval``
    answers ``not_available`` for it.
``steps``
    ``{mode: [{tool, args}, ...]}`` — each step has the same shape as an
    ``act`` step and is executed with ``srv.call_tool(tool, args)``.
``ground_truth``
    ``{"expect_after": <expect_after object>, "files": [{"path", "contains"}]}``

    ``expect_after`` uses the SAME structure/schema as the tools' postcondition
    argument (window_title_contains / foreground_title_contains / element_exists
    / element_value) but is evaluated by the runner against the WORLD ORACLE
    (UIA value probe / element search / files on disk), never by trusting the
    tool's own verdict.  ``files`` paths are relative to the task's workdir.

Fake-world stable layout (the oracle resolves the same names):
    UIA refs after ``inspect``: e1 = root Window, e2 = Edit "Body",
    e3 = Button "Save", e4 = Button "Delete".
    Coordinate rects: edit [20,40,620,200], Save [20,220,100,260],
    Delete [120,220,200,260].

``--live`` (a real desktop / Windows VM) is a manual acceptance path described
in ``eval/README.md``: the same task ids/descriptions carry over, the ground
truth must be graded by a human — this module never fakes live results.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from computeruse import input as input_mod  # noqa: E402
from computeruse import safety as safety_mod  # noqa: E402
from computeruse.server import ACT_MAX_STEPS, ACT_SUB_TOOLS, ACT_WAIT_MAX_MS  # noqa: E402
from computeruse.server import TOOL_SPECS, validate  # noqa: E402

EVAL_MODES = ("baseline", "uia_act", "parallel")
IMPLEMENTED_MODES = ("baseline", "uia_act")
_MODES = {spec["name"]: spec for spec in TOOL_SPECS}

_EXPECT_AFTER_SCHEMA = None
for _spec in TOOL_SPECS:
    _schema = (_spec.get("inputSchema") or {}).get("properties", {}).get("expect_after")
    if isinstance(_schema, dict):
        _EXPECT_AFTER_SCHEMA = _schema
        break


TASKS: list[dict] = [
    {
        "id": "notepad-type-and-save",
        "description": "在 Notepad 编辑框输入 'hello world' 并点击 Save 写入 saved.txt",
        "modes": ["baseline", "uia_act"],
        "steps": {
            "baseline": [
                {"tool": "click", "args": {"x": 60, "y": 80, "settle_ms": 0}},
                {
                    "tool": "type_text",
                    "args": {"text": "hello world", "expect_title": "notes.txt"},
                },
                {
                    "tool": "click",
                    "args": {
                        "x": 40, "y": 230, "settle_ms": 0,
                        "expect_after": {"window_title_contains": "notes.txt"},
                    },
                },
            ],
            "uia_act": [
                {"tool": "inspect", "args": {"window": "notes.txt"}},
                {
                    "tool": "act",
                    "args": {
                        "include_image": False,
                        "steps": [
                            {"tool": "click_element", "args": {"ref": "e2", "settle_ms": 0}},
                            {
                                "tool": "type_text",
                                "args": {"text": "hello world", "expect_title": "notes.txt"},
                            },
                            {
                                "tool": "click_element",
                                "args": {
                                    "ref": "e3", "settle_ms": 0,
                                    "expect_after": {
                                        "element_value": {"ref": "e2", "equals": "hello world"}
                                    },
                                },
                            },
                        ],
                    },
                },
            ],
        },
        "ground_truth": {
            "expect_after": {"element_value": {"ref": "e2", "equals": "hello world"}},
            "files": [{"path": "saved.txt", "contains": "hello world"}],
        },
    },
    {
        "id": "replace-and-save",
        "description": "把编辑框内容整体替换为 'replaced text' 并点击 Save 保存",
        "modes": ["baseline", "uia_act"],
        "steps": {
            "baseline": [
                {"tool": "click", "args": {"x": 60, "y": 80, "settle_ms": 0}},
                {
                    "tool": "type_text",
                    "args": {"text": "draft", "expect_title": "notes.txt"},
                },
                {
                    "tool": "key",
                    "args": {"keys": "ctrl+a", "expect_title": "notes.txt"},
                },
                {
                    "tool": "type_text",
                    "args": {"text": "replaced text", "expect_title": "notes.txt"},
                },
                {
                    "tool": "click",
                    "args": {
                        "x": 40, "y": 230, "settle_ms": 0,
                        "expect_after": {"window_title_contains": "notes.txt"},
                    },
                },
            ],
            "uia_act": [
                {"tool": "inspect", "args": {"window": "notes.txt"}},
                {
                    "tool": "act",
                    "args": {
                        "include_image": False,
                        "steps": [
                            {"tool": "set_value", "args": {"ref": "e2", "text": "replaced text"}},
                            {
                                "tool": "click_element",
                                "args": {
                                    "ref": "e3", "settle_ms": 0,
                                    "expect_after": {
                                        "element_value": {"ref": "e2", "equals": "replaced text"}
                                    },
                                },
                            },
                        ],
                    },
                },
            ],
        },
        "ground_truth": {
            "expect_after": {"element_value": {"ref": "e2", "equals": "replaced text"}},
            "files": [{"path": "saved.txt", "contains": "replaced text"}],
        },
    },
    {
        "id": "clear-with-delete-button",
        "description": "输入 'scratch' 后点击 Delete 清空编辑框（不保存）",
        "modes": ["baseline", "uia_act"],
        "steps": {
            "baseline": [
                {"tool": "click", "args": {"x": 60, "y": 80, "settle_ms": 0}},
                {
                    "tool": "type_text",
                    "args": {"text": "scratch", "expect_title": "notes.txt"},
                },
                {
                    "tool": "click",
                    "args": {
                        "x": 160, "y": 230, "settle_ms": 0,
                        "expect_after": {
                            "element_exists": {"role": "Button", "name": "Delete"}
                        },
                    },
                },
            ],
            "uia_act": [
                {"tool": "inspect", "args": {"window": "notes.txt"}},
                {
                    "tool": "act",
                    "args": {
                        "include_image": False,
                        "steps": [
                            {"tool": "click_element", "args": {"ref": "e2", "settle_ms": 0}},
                            {
                                "tool": "type_text",
                                "args": {"text": "scratch", "expect_title": "notes.txt"},
                            },
                            {
                                "tool": "click_element",
                                "args": {
                                    "ref": "e4", "settle_ms": 0,
                                    "expect_after": {
                                        "element_value": {"ref": "e2", "equals": ""}
                                    },
                                },
                            },
                        ],
                    },
                },
            ],
        },
        "ground_truth": {
            "expect_after": {"element_value": {"ref": "e2", "equals": ""}},
            "files": [],
        },
    },
]


def task_by_id(task_id: str) -> dict:
    for task in TASKS:
        if task["id"] == task_id:
            return task
    raise KeyError(f"unknown eval task: {task_id}")


def task_steps(task: dict, mode: str) -> list[dict]:
    steps = (task.get("steps") or {}).get(mode)
    if not isinstance(steps, list):
        raise KeyError(f"task {task.get('id')!r} has no steps for mode {mode!r}")
    return steps


def _validate_step(prefix: str, step, *, inside_act: bool = False) -> list[str]:
    errors: list[str] = []
    if not isinstance(step, dict):
        return [f"{prefix}: expected object"]
    allowed_keys = {"tool", "args"} if inside_act else {"tool", "args"}
    for key in step:
        if key not in allowed_keys:
            errors.append(f"{prefix}.{key}: unknown field")
    tool = step.get("tool")
    if not isinstance(tool, str) or tool not in _MODES:
        return errors + [f"{prefix}.tool: unknown tool {tool!r}"]
    if inside_act and tool not in ACT_SUB_TOOLS:
        return errors + [
            f"{prefix}.tool: {tool!r} is not allowed inside act (allowed: {', '.join(ACT_SUB_TOOLS)})"
        ]
    args = step.get("args")
    if not isinstance(args, dict):
        return errors + [f"{prefix}.args: expected object"]
    if "dry_run" in args:
        errors.append(f"{prefix}.args.dry_run: dry_run is not allowed in an eval task step")
    schema = _MODES[tool]["inputSchema"]
    errors.extend(validate(schema, args, f"{prefix}.args"))
    if tool == "key":
        keys = str(args.get("keys") or "")
        try:
            vks = [input_mod.vk_for(seg.strip()) for seg in keys.split("+")]
        except ValueError as exc:
            errors.append(f"{prefix}.args.keys: {exc}")
        else:
            if safety_mod.is_reserved_hotkey(vks):
                errors.append(f"{prefix}.args.keys: reserved hotkey may never appear in a task")
    if tool == "act":
        steps = args.get("steps")
        if isinstance(steps, list):
            if len(steps) > ACT_MAX_STEPS:
                errors.append(f"{prefix}.args.steps: needs <= {ACT_MAX_STEPS} items")
            for index, sub in enumerate(steps):
                sub_prefix = f"{prefix}.args.steps[{index}]"
                errors.extend(_validate_step(sub_prefix, sub, inside_act=True))
                if isinstance(sub, dict) and sub.get("tool") == "wait":
                    sub_args = sub.get("args") if isinstance(sub.get("args"), dict) else {}
                    if any(k in sub_args for k in ("timeout_ms", "window", "foreground")):
                        errors.append(f"{sub_prefix}: wait inside act only accepts ms")
                    ms = sub_args.get("ms")
                    if not isinstance(ms, int) or isinstance(ms, bool) or ms < 0 or ms > ACT_WAIT_MAX_MS:
                        errors.append(f"{sub_prefix}.args.ms: needs 0..{ACT_WAIT_MAX_MS}")
    return errors


def validate_task(task) -> list[str]:
    """Pure schema validation of one task (empty list = valid)."""
    if not isinstance(task, dict):
        return ["task: expected object"]
    errors: list[str] = []
    if not isinstance(task.get("id"), str) or not str(task.get("id")).strip():
        errors.append("id: required non-empty string")
    if not isinstance(task.get("description"), str) or not str(task.get("description")).strip():
        errors.append("description: required non-empty string")
    modes = task.get("modes")
    if (
        not isinstance(modes, list)
        or not modes
        or any(mode not in EVAL_MODES for mode in modes)
        or len(set(modes)) != len(modes)
    ):
        errors.append(f"modes: non-empty subset of {list(EVAL_MODES)}")
        modes = []
    steps = task.get("steps")
    if not isinstance(steps, dict) or not steps:
        errors.append("steps: required object {mode: [...]}")
    else:
        if modes and set(steps) != set(modes):
            errors.append("steps: mode keys must match `modes` exactly")
        for mode, seq in steps.items():
            if mode not in EVAL_MODES:
                errors.append(f"steps.{mode}: unknown mode")
                continue
            if not isinstance(seq, list) or not seq:
                errors.append(f"steps.{mode}: needs a non-empty list")
                continue
            for index, step in enumerate(seq):
                errors.extend(_validate_step(f"steps.{mode}[{index}]", step))
    gt = task.get("ground_truth")
    if not isinstance(gt, dict):
        errors.append("ground_truth: required object")
    else:
        expect_after = gt.get("expect_after")
        if not isinstance(expect_after, dict):
            errors.append("ground_truth.expect_after: required object")
        elif _EXPECT_AFTER_SCHEMA is not None:
            errors.extend(
                validate(_EXPECT_AFTER_SCHEMA, expect_after, "ground_truth.expect_after")
            )
        files = gt.get("files", [])
        if not isinstance(files, list):
            errors.append("ground_truth.files: expected array")
        else:
            for index, spec in enumerate(files):
                if not isinstance(spec, dict):
                    errors.append(f"ground_truth.files[{index}]: expected object")
                    continue
                if not isinstance(spec.get("path"), str) or not spec["path"].strip():
                    errors.append(f"ground_truth.files[{index}].path: required string")
                if "contains" in spec and not isinstance(spec.get("contains"), str):
                    errors.append(f"ground_truth.files[{index}].contains: expected string")
    return errors
