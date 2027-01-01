#!/usr/bin/env python
"""P5 evaluation runner (roadmap §5 P5 item 2) — task set + metric collection.

Usage:
  python eval/run_eval.py --mode baseline|uia_act|parallel [--dry-run|--live]
                          [--json] [--task <id>] [--audit-root <dir>]

Modes (the three-way comparison of P5):
  baseline   pure coordinate / keyboard path (the pre-P1 0.0.9 style)
  uia_act    UIA-first + `act` short batches
  parallel   fully parallel child session — NOT available in this build
             (needs Windows VM credentials); reported as not_available, never
             faked.

Execution paths:
  --dry-run  (default) in-process DETERMINISTIC fake world drives the real
             ComputerUseServer: one Notepad-like window with an Edit control
             and Save/Delete buttons; input/UIA/capture/probe modules are
             patched for the duration of each task and restored afterwards.
             Nothing touches the real desktop; real-time settle waits are
             stubbed out (the world is synchronous).
  --live     a real Windows desktop / VM with a human-graded ground truth —
             a MANUAL acceptance item (see eval/README.md).  This runner
             reports `manual_required` honestly instead of pretending.

Exit code: 0 = every selected task passed; 1 = a task failed / mode or path
not available; 2 = usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _path in (str(_ROOT), str(_ROOT / "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from PIL import Image  # noqa: E402

from eval import metrics as metrics_mod  # noqa: E402
from eval import tasks as tasks_mod  # noqa: E402
from computeruse import capture as capture_mod  # noqa: E402
from computeruse import capture_backend as capture_backend_mod  # noqa: E402
from computeruse import dpi as dpi_mod  # noqa: E402
from computeruse import indicator as indicator_mod  # noqa: E402
from computeruse import input as input_mod  # noqa: E402
from computeruse import postcondition as postcondition_mod  # noqa: E402
from computeruse import safety as safety_mod  # noqa: E402
from computeruse import session as session_mod  # noqa: E402
from computeruse import uia as uia_mod  # noqa: E402
from computeruse.capture import Frame, ImageLedger  # noqa: E402
from computeruse.server import ComputerUseServer  # noqa: E402

_MUTEX_NAME = f"Local\\computeruse-eval-{os.getpid()}-{uuid.uuid4().hex}"
_WINDOW = {
    "hwnd": 222,
    "title": "notes.txt - Notepad",
    "process": "notepad.exe",
    "pid": 42,
    "rect": [0, 0, 640, 480],
}
_ROOT_RAW = {
    "runtime_id": [1, 1],
    "control_type": 50032,
    "name": "notes.txt - Notepad",
    "automation_id": "win",
    "class": "Notepad",
    "rect": [0, 0, 640, 480],
    "patterns": [],
    "sibling_index": 0,
    "is_password": False,
}
CONTROLS = (
    {
        "id": "edit", "ref": "e2", "runtime_id": [1, 2], "role": "Edit", "name": "Body",
        "automation_id": "edit", "class": "Edit", "control_type": 50004,
        "rect": [20, 40, 620, 200],
    },
    {
        "id": "save", "ref": "e3", "runtime_id": [1, 3], "role": "Button", "name": "Save",
        "automation_id": "save", "class": "Button", "control_type": 50000,
        "rect": [20, 220, 100, 260],
    },
    {
        "id": "delete", "ref": "e4", "runtime_id": [1, 4], "role": "Button", "name": "Delete",
        "automation_id": "delete", "class": "Button", "control_type": 50000,
        "rect": [120, 220, 200, 260],
    },
)
_TARGET_Z = {
    "hwnd": _WINDOW["hwnd"], "rect": list(_WINDOW["rect"]), "visible": True,
    "minimized": False, "class": "Notepad", "process": "notepad.exe",
}


class FakeWorld:
    """Deterministic Notepad-like desktop used by --dry-run."""

    def __init__(self, workdir):
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.edit_text = ""
        self.focused = None
        self.select_all = False
        self.saved: dict[str, str] = {}
        self.buttons_pressed: list[str] = []
        self.cursor = (0, 0)
        self._by_ref = {control["ref"]: control for control in CONTROLS}

    # -- state / deterministic frame --------------------------------------
    def signature(self) -> dict:
        return {
            "edit_text": self.edit_text,
            "focused": self.focused,
            "select_all": self.select_all,
            "saved": sorted(self.saved.items()),
            "buttons": list(self.buttons_pressed),
        }

    def frame(self, region=None, display=None):
        # 8x8 blocks of 4x4 px: each block's constant gray value encodes one
        # hex nibble of the state digest (nibble*17, so ANY differing nibble
        # differs by >= 17 gray levels > the diff threshold of 8).  Different
        # world state => guaranteed visible change after the 1/4 BOX downscale;
        # identical state => identical frame.
        digest_hex = hashlib.sha1(
            json.dumps(self.signature(), sort_keys=True).encode("utf-8")
        ).hexdigest()
        img = Image.new("RGB", (32, 32), (100, 120, 140))
        pixels = img.load()
        values = [int(char, 16) * 17 for char in digest_hex]
        for index in range(64):
            value = values[index] if index < len(values) else 0
            bx, by = index % 8, index // 8
            for dy in range(4):
                for dx in range(4):
                    pixels[bx * 4 + dx, by * 4 + dy] = (value, value, value)
        raw = img.tobytes()
        frame = Frame(
            raw=raw, width=32, height=32, left=0, top=0,
            sha1=hashlib.sha1(raw).hexdigest(),
        )
        return frame, img.copy(), True, None

    # -- world actions -----------------------------------------------------
    def _save(self) -> None:
        self.saved["saved.txt"] = self.edit_text
        (self.workdir / "saved.txt").write_text(self.edit_text, encoding="utf-8")

    def _press_control(self, control: dict) -> None:
        control_id = control["id"]
        if control_id == "edit":
            self.focused = "edit"
            return
        self.buttons_pressed.append(control_id)
        if control_id == "save":
            self._save()
        elif control_id == "delete":
            self.edit_text = ""

    def _control_at(self, x, y):
        for control in CONTROLS:
            left, top, right, bottom = control["rect"]
            if left <= int(x) < right and top <= int(y) < bottom:
                return control
        return None

    # -- input module stubs ------------------------------------------------
    def foreground_window(self):
        return dict(_WINDOW)

    def find_windows(self, pattern, limit=8):
        needle = str(pattern or "").strip().lower()
        if not needle:
            return []
        return [dict(_WINDOW)] if needle in _WINDOW["title"].lower() else []

    def describe_window(self, hwnd):
        if not hwnd or int(hwnd) == _WINDOW["hwnd"]:
            return dict(_WINDOW, hwnd=int(hwnd or _WINDOW["hwnd"]))
        return {"hwnd": int(hwnd), "title": "", "process": "unknown", "pid": 0, "rect": None}

    def window_at_skip_own(self, x, y, own=None):
        return dict(_WINDOW)

    def cursor_pos(self):
        return {"x": self.cursor[0], "y": self.cursor[1]}

    def move_to(self, x, y):
        self.cursor = (int(x), int(y))

    def focus_window(self, hwnd):
        return True

    def window_rect(self, hwnd):
        return list(_WINDOW["rect"])

    def click(self, x, y, button="left", clicks=1, modifiers=None):
        control = self._control_at(x, y)
        if control is not None:
            self._press_control(control)
        self.cursor = (int(x), int(y))

    def scroll(self, *args, **kwargs):
        return None

    def drag(self, *args, **kwargs):
        return {"steps_sent": 1, "total_steps": 1, "interrupted": False}

    def press(self, combo, repeat=1, should_stop=None):
        text = str(combo or "").strip().lower()
        if text == "ctrl+a":
            self.select_all = True
        elif text == "ctrl+s":
            self._save()
        return {"keys_sent": int(repeat), "total": int(repeat), "interrupted": False}

    def type_text_focused(self, text, interval_ms=0, should_stop=None):
        text = str(text)
        if self.focused == "edit":
            if self.select_all:
                self.edit_text = text
                self.select_all = False
            else:
                self.edit_text += text
        return {
            "method": "send-input", "control": int(_WINDOW["hwnd"]),
            "control_class": "Edit", "chars": len(text),
            "failed_at": None, "error": None, "interrupted": False,
        }

    def release_held_inputs(self):
        return {"released": []}

    # -- UIA module stubs --------------------------------------------------
    def _raw_nodes(self):
        nodes = [dict(_ROOT_RAW)]
        for index, control in enumerate(CONTROLS):
            node = {
                "runtime_id": list(control["runtime_id"]),
                "control_type": control["control_type"],
                "name": control["name"],
                "automation_id": control["automation_id"],
                "class": control["class"],
                "rect": list(control["rect"]),
                "patterns": ["value"] if control["id"] == "edit" else ["invoke"],
                "sibling_index": index,
                "is_password": False,
            }
            if control["id"] == "edit":
                node["value"] = self.edit_text
            nodes.append(node)
        return nodes

    def _control_from_entry(self, entry):
        if not isinstance(entry, dict):
            return None
        ref = entry.get("ref")
        if ref is not None and str(ref) in self._by_ref:
            return self._by_ref[str(ref)]
        runtime_id = entry.get("runtime_id")
        if runtime_id is not None:
            key = tuple(runtime_id) if isinstance(runtime_id, (list, tuple)) else (runtime_id,)
            for control in CONTROLS:
                if tuple(control["runtime_id"]) == key:
                    return control
        automation_id = str(entry.get("automation_id") or "")
        for control in CONTROLS:
            if automation_id and control["automation_id"] == automation_id:
                return control
        return None

    def _state(self, control):
        return {
            "enabled": True,
            "control_type": control["control_type"],
            "automation_id": control["automation_id"],
            "name": control["name"],
            "class": control["class"],
            "focused": self.focused == control["id"],
            "offscreen": False,
            "is_password": False,
            "rect": list(control["rect"]),
        }

    def inspect_window(self, window_info, *, max_depth=6, max_nodes=80, control_types=None,
                       include_offscreen=False, root_ref=None, ref_map=None,
                       password_process=None, timeout_ms=None, scan_budget_ms=8000,
                       cancel_event=None, worker=None):
        payload = uia_mod.inspect_from_raw(
            self._raw_nodes(),
            root_hwnd=int(_WINDOW["hwnd"]),
            ref_map=ref_map,
            control_types=control_types,
            max_nodes=max_nodes,
        )
        payload["coord_map"] = None
        return payload

    def prepare_click_element(self, window_info, ref_entry, *, expect_tree_sha1=None,
                              method="auto", password_process=False, timeout_ms=None,
                              cancel_event=None, worker=None):
        control = self._control_from_entry(ref_entry)
        if control is None:
            raise uia_mod.UiaActionRefused("element-not-found", "fake world: unknown ref")
        return {
            "state": self._state(control),
            "mode": "pattern",
            "pattern": {
                "pattern_used": "invoke", "delivery_method": "uia-invoke", "action": "invoke",
            },
            "center": None,
            "rect": list(control["rect"]),
            "offscreen": False,
            "tree_changed": None,
            "target_identity_preserved": None,
        }

    def execute_pattern_click(self, window_info, ref_entry, pattern_plan, **kwargs):
        control = self._control_from_entry(ref_entry)
        if control is None:
            raise uia_mod.UiaActionRefused("element-stale", "fake world: unknown ref")
        self._press_control(control)
        return {
            "delivery": {
                "method": "uia-invoke", "pattern_used": "invoke", "pattern_action": "invoke",
            },
            "element_after": {"enabled": True, "focused": self.focused == control["id"]},
        }

    def prepare_set_value(self, window_info, ref_entry, **kwargs):
        control = self._control_from_entry(ref_entry)
        if control is None or control["id"] != "edit":
            raise uia_mod.UiaActionRefused("element-not-found", "fake world: no ValuePattern")
        return {
            "state": self._state(control),
            "has_value_pattern": True,
            "readonly": False,
            "tree_changed": None,
            "target_identity_preserved": None,
        }

    def execute_set_value(self, window_info, ref_entry, text, **kwargs):
        control = self._control_from_entry(ref_entry)
        if control is None or control["id"] != "edit":
            raise uia_mod.UiaActionRefused("element-stale", "fake world: no ValuePattern")
        self.edit_text = str(text)
        return {"element_after": {"enabled": True, "focused": self.focused == "edit"}}

    def read_element_after(self, window_info, ref_entry, **kwargs):
        control = self._control_from_entry(ref_entry)
        if control is None:
            return None
        return {"enabled": True, "focused": self.focused == control["id"]}

    def probe_runtime_alive(self, window_info, ref_entry, **kwargs):
        control = self._control_from_entry(ref_entry)
        return {"uia_available": True, "found": bool(control), "reason": None}

    def find_elements(self, window_info, *, role=None, name=None, **kwargs):
        role_cf = str(role or "").strip().casefold()
        name_cf = str(name or "").strip().casefold()
        hits = [
            control for control in CONTROLS
            if (not role_cf or control["role"].casefold() == role_cf)
            and (not name_cf or control["name"].casefold() == name_cf)
        ]
        return {
            "uia_available": True, "found": bool(hits), "count": len(hits), "truncated": False,
        }

    def read_element_value(self, window_info, ref_entry, *, password_process=False, **kwargs):
        control = self._control_from_entry(ref_entry)
        if control is None:
            return {
                "uia_available": True, "available": False, "is_password": None,
                "value": None, "reason": "unknown-ref",
            }
        if control["id"] != "edit":
            return {
                "uia_available": True, "available": False, "is_password": False,
                "value": None, "reason": "no-value-pattern",
            }
        return {
            "uia_available": True, "available": True, "is_password": False,
            "value": self.edit_text,
        }

    def probe_focused_element(self, **kwargs):
        return {
            "uia_available": True, "found": True, "reason": None,
            "element": {
                "name": "Body", "automation_id": "edit", "class": "Edit",
                "role": "Edit", "is_password": False,
            },
        }

    # -- ground-truth oracle -----------------------------------------------
    def oracle_probes(self) -> dict:
        return {
            "find_windows": lambda needle: self.find_windows(needle, limit=8),
            "foreground_window": lambda: dict(_WINDOW),
            "probe_runtime_alive": lambda ref: self.probe_runtime_alive(
                None, {"ref": str(ref)}
            ),
            "find_elements": lambda role, name: self.find_elements(
                None, role=role, name=name
            ),
            "read_element_value": lambda ref: self.read_element_value(
                None, {"ref": str(ref)}
            ),
        }


class _Patcher:
    """Minimal setattr patcher with save/restore (no pytest dependency)."""

    def __init__(self) -> None:
        self._undo: list = []

    def set(self, obj, attr, value) -> None:
        self._undo.append((obj, attr, getattr(obj, attr)))
        setattr(obj, attr, value)

    def restore(self) -> None:
        for obj, attr, old in reversed(self._undo):
            setattr(obj, attr, old)
        self._undo = []


def _patch_world(patcher: _Patcher, world: FakeWorld) -> None:
    patcher.set(input_mod, "foreground_window", world.foreground_window)
    patcher.set(input_mod, "find_windows", world.find_windows)
    patcher.set(input_mod, "describe_window", world.describe_window)
    patcher.set(input_mod, "window_at_skip_own", world.window_at_skip_own)
    patcher.set(input_mod, "cursor_pos", world.cursor_pos)
    patcher.set(input_mod, "move_to", world.move_to)
    patcher.set(input_mod, "focus_window", world.focus_window)
    patcher.set(input_mod, "window_rect", world.window_rect)
    patcher.set(input_mod, "click", world.click)
    patcher.set(input_mod, "scroll", world.scroll)
    patcher.set(input_mod, "drag", world.drag)
    patcher.set(input_mod, "press", world.press)
    patcher.set(input_mod, "type_text_focused", world.type_text_focused)
    patcher.set(input_mod, "release_held_inputs", world.release_held_inputs)
    patcher.set(input_mod, "root_window", lambda hwnd: int(hwnd or 0))
    patcher.set(input_mod, "visible_windows", lambda limit=20: [dict(_WINDOW)])
    patcher.set(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {
            "active": False, "reason": None,
            "input_desktop": "Default", "thread_desktop": "Default",
        },
    )
    patcher.set(
        safety_mod, "target_elevation",
        lambda x, y, **kw: {"verdict": "ok", "detail": None, "target": None},
    )
    patcher.set(safety_mod, "window_class_of", lambda hwnd: "")
    patcher.set(safety_mod, "own_integrity_rid", lambda: 0x2000)
    patcher.set(safety_mod, "integrity_rid_of_pid", lambda pid: 0x2000)
    patcher.set(
        capture_mod, "virtual_screen", lambda: {"x": 0, "y": 0, "w": 640, "h": 480}
    )
    patcher.set(
        dpi_mod, "dpi_report",
        lambda: {"scale": 1.0, "dpi": 96, "dpi_aware": True, "method": "fake"},
    )
    patcher.set(
        capture_backend_mod, "visible_window_rect", lambda hwnd: list(_WINDOW["rect"])
    )
    patcher.set(capture_backend_mod, "enumerate_z_windows", lambda: [dict(_TARGET_Z)])
    patcher.set(uia_mod, "inspect_window", world.inspect_window)
    patcher.set(uia_mod, "prepare_click_element", world.prepare_click_element)
    patcher.set(uia_mod, "execute_pattern_click", world.execute_pattern_click)
    patcher.set(uia_mod, "prepare_set_value", world.prepare_set_value)
    patcher.set(uia_mod, "execute_set_value", world.execute_set_value)
    patcher.set(uia_mod, "read_element_after", world.read_element_after)
    patcher.set(uia_mod, "probe_runtime_alive", world.probe_runtime_alive)
    patcher.set(uia_mod, "find_elements", world.find_elements)
    patcher.set(uia_mod, "read_element_value", world.read_element_value)
    patcher.set(uia_mod, "probe_focused_element", world.probe_focused_element)
    patcher.set(uia_mod, "is_password_process", lambda process=None: False)
    patcher.set(session_mod, "controller_mutex_name", lambda sid=None: _MUTEX_NAME)


def _body(result) -> dict:
    return json.loads(result["content"][0]["text"])


def _evaluate_ground_truth(world: FakeWorld, task: dict) -> dict:
    gt = task.get("ground_truth") or {}
    checks = []
    post, pc_checks = postcondition_mod.evaluate(gt.get("expect_after"), world.oracle_probes())
    checks.append({
        "name": "expect_after", "ok": post == "pass",
        "postcondition": post, "checks": pc_checks,
    })
    for spec in gt.get("files") or []:
        path = Path(world.workdir) / str(spec["path"])
        contains = str(spec.get("contains", ""))
        ok = path.exists() and contains in path.read_text(encoding="utf-8")
        checks.append({"name": f"file:{spec['path']}", "ok": bool(ok)})
    return {"ok": bool(checks) and all(check["ok"] for check in checks), "checks": checks}


def _run_task(task: dict, mode: str, audit_root: Path, work_root: Path) -> dict:
    world = FakeWorld(work_root / task["id"])
    patcher = _Patcher()
    srv = None
    step_results: list[dict] = []
    ground_truth = None
    error = None
    yield_block = None
    try:
        _patch_world(patcher, world)
        srv = ComputerUseServer(
            budget=0, ttl_days=1, audit_root=str(audit_root),
            log=lambda _m: None, indicator=None, image_ledger=ImageLedger(),
        )
        srv._runtime_ready = True
        srv._shot = world.frame
        # Dry-run: the world is synchronous, skip the real-time settle waits.
        srv._wait_on = lambda cancel_event, seconds: False
        started = _body(srv.call_tool("start", {"label": f"eval:{task['id']}:{mode}"}))
        if started.get("role") != "controller":
            error = f"start did not grant controller role: {started.get('role')!r}"
        for step in tasks_mod.task_steps(task, mode):
            tool = step["tool"]
            args = dict(step["args"])
            try:
                body = _body(srv.call_tool(tool, args))
            except Exception as exc:  # ToolFailure or unexpected error
                body = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            if tool == "act":
                step_ok = bool(body.get("completed")) and not body.get("refused")
            else:
                step_ok = bool(body.get("ok")) and not body.get("refused")
            entry = {
                "tool": tool,
                "ok": step_ok,
                "action": body.get("action"),
                "verdict": body.get("verdict"),
                "postcondition": body.get("postcondition"),
                "refused": body.get("refused"),
            }
            if tool == "act":
                entry["completed"] = body.get("completed")
                entry["stop_reason"] = body.get("stop_reason")
                entry["sub_steps"] = [
                    {
                        "tool": result.get("tool"),
                        "status": result.get("status"),
                        "verdict": (result.get("result") or {}).get("verdict"),
                        "postcondition": (result.get("result") or {}).get("postcondition"),
                        "refused": (result.get("result") or {}).get("refused"),
                    }
                    for result in (body.get("results") or [])
                    if isinstance(result, dict)
                ]
            step_results.append(entry)
        ground_truth = _evaluate_ground_truth(world, task)
        ys = getattr(srv, "_yield_stats", None)
        if isinstance(ys, dict):
            yield_block = {
                "waits": int(ys.get("waits") or 0),
                "total_waited_ms": int(ys.get("total_waited_ms") or 0),
                "busy_refusals": int(ys.get("busy_refusals") or 0),
            }
    finally:
        if srv is not None:
            try:
                srv.call_tool("stop", {})
            except Exception:
                pass
        patcher.restore()
    steps_ok = bool(step_results) and all(item["ok"] for item in step_results) and error is None
    return {
        "id": task["id"],
        "description": task["description"],
        "mode": mode,
        "ok": bool(steps_ok and ground_truth and ground_truth["ok"]),
        "error": error,
        "steps": step_results,
        "ground_truth": ground_truth,
        "yield_stats": yield_block,
    }


def _collect_audit_rows(audit_root: Path) -> list[dict]:
    rows: list[dict] = []
    for path in sorted(audit_root.rglob("actions.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    rows.sort(key=lambda row: row.get("global_seq") or 0)
    return rows


def _dir_bytes(root: Path) -> int:
    total = 0
    for base, _dirs, files in os.walk(root):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
    return total


def run_dry(mode: str, *, task_filter: str | None = None, audit_root: str | None = None) -> dict:
    selected = [
        task
        for task in tasks_mod.TASKS
        if mode in task["modes"] and (task_filter is None or task["id"] == task_filter)
    ]
    if not selected:
        return {
            "eval": "p5-taskset", "mode": mode, "dry_run": True, "status": "no_tasks",
            "reason": "no eval task matches this mode/filter",
            "tasks": [], "tasks_total": 0, "tasks_passed": 0,
            "metrics": metrics_mod.compute_metrics([], parallel_samples=None),
            "notes": ["dry-run: deterministic fake world; parallel metrics are not_measured"],
        }
    scratch = None
    if audit_root:
        root = Path(audit_root)
        root.mkdir(parents=True, exist_ok=True)
    else:
        scratch = Path(tempfile.mkdtemp(prefix="computeruse-eval-"))
        root = scratch / "audit"
    work_root = (scratch / "work") if scratch is not None else root / "work"
    results = []
    try:
        for task in selected:
            results.append(_run_task(task, mode, root, work_root))
        rows = _collect_audit_rows(root)
        run_bytes = _dir_bytes(root)
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
    waits = sum((item.get("yield_stats") or {}).get("waits", 0) for item in results
                if isinstance(item.get("yield_stats"), dict))
    total_waited = sum((item.get("yield_stats") or {}).get("total_waited_ms", 0) for item in results
                       if isinstance(item.get("yield_stats"), dict))
    busy = sum((item.get("yield_stats") or {}).get("busy_refusals", 0) for item in results
               if isinstance(item.get("yield_stats"), dict))
    control_status = {
        "human_yield": {
            "waits": waits, "total_waited_ms": total_waited, "busy_refusals": busy,
        }
    }
    metrics = metrics_mod.compute_metrics(
        rows,
        control_status=control_status,
        tasks=len(results),
        filter_samples=None,
        filter_leak_px=None,
        parallel_samples=None,
        human_collisions=None,
        run_bytes=run_bytes,
    )
    passed = sum(1 for item in results if item["ok"])
    status = "ok" if passed == len(results) else "tasks_failed"
    return {
        "eval": "p5-taskset",
        "mode": mode,
        "dry_run": True,
        "status": status,
        "audit_root": str(root) if audit_root else None,
        "tasks": results,
        "tasks_total": len(results),
        "tasks_passed": passed,
        "metrics": metrics,
        "notes": [
            "dry-run: deterministic fake world drives the real server; nothing touches the real desktop",
            "human_yield counters come from the server's in-process yield stats (no desktop probes)",
            "filter metrics are null in dry-run (no screen filter backend)",
            "parallel/human-entry metrics are not_measured here (Windows VM manual items)",
        ],
    }


def run_parallel() -> dict:
    return {
        "eval": "p5-taskset",
        "mode": "parallel",
        "dry_run": True,
        "status": "not_available",
        "reason": (
            "parallel child session (ConnectToChildSession) needs Windows VM credentials; "
            "this build runs coexist only — parallel metrics stay not_measured"
        ),
        "tasks": [],
        "tasks_total": 0,
        "tasks_passed": 0,
        "metrics": metrics_mod.compute_metrics([], parallel_samples=None),
        "notes": ["nothing was faked: every parallel field is null with status not_measured"],
    }


def _safe_interactive_desktop():
    try:
        return bool(indicator_mod.interactive_desktop())
    except Exception:
        return None


def run_live(mode: str) -> dict:
    return {
        "eval": "p5-taskset",
        "mode": mode,
        "dry_run": False,
        "status": "manual_required",
        "reason": (
            "live evaluation needs a real Windows desktop/VM and a human-graded ground truth "
            "(see eval/README.md); use --dry-run for the automatable harness"
        ),
        "prerequisites": {
            "platform": sys.platform,
            "windows": os.name == "nt",
            "interactive_desktop": _safe_interactive_desktop(),
        },
        "tasks": [],
        "tasks_total": 0,
        "tasks_passed": 0,
        "metrics": metrics_mod.compute_metrics([], parallel_samples=None),
        "notes": ["live = manual acceptance checklist (eval/README.md); no results were fabricated"],
    }


def _print_text(report: dict) -> None:
    print(f"mode: {report['mode']}  dry_run: {report['dry_run']}  status: {report['status']}")
    if report.get("reason"):
        print(f"reason: {report['reason']}")
    tasks = report.get("tasks") or []
    if tasks:
        print(f"tasks: {report['tasks_passed']}/{report['tasks_total']} passed")
        for item in tasks:
            gt = item.get("ground_truth") or {}
            print(
                f"  [{'ok' if item['ok'] else 'FAIL'}] {item['id']} ({item['mode']}) "
                f"steps={len(item.get('steps') or [])} ground_truth={bool(gt.get('ok'))}"
            )
            if item.get("error"):
                print(f"        error: {item['error']}")
            for step in item.get("steps") or []:
                if not step.get("ok"):
                    print(
                        f"        step failed: {step.get('tool')} verdict={step.get('verdict')} "
                        f"postcondition={step.get('postcondition')} refused={step.get('refused')}"
                    )
    metrics = report.get("metrics") or {}
    existing = metrics.get("existing") or {}
    latency = existing.get("action_latency_ms") or {}
    print(
        f"actions: {existing.get('actions')}  latency_ms median={latency.get('median_ms')} "
        f"mean={latency.get('mean_ms')}  verdicts={existing.get('verdicts')}"
    )
    print(
        f"postcondition_coverage={existing.get('postcondition_coverage')} "
        f"unknown_rate={existing.get('unknown_rate')} "
        f"false_changed={existing.get('false_changed')} "
        f"false_no_change={existing.get('false_no_change')}"
    )
    imperceptibility = metrics.get("imperceptibility") or {}
    print(
        f"background_action_ratio={imperceptibility.get('background_action_ratio')} "
        f"focus_steals_per_task={imperceptibility.get('focus_steals_per_task')} "
        f"yields={imperceptibility.get('user_input_yields')} "
        f"busy_refusals={imperceptibility.get('busy_refusals')} "
        f"avg_yield_wait_ms={imperceptibility.get('avg_yield_wait_ms')}"
    )
    print(
        f"filter={metrics.get('filter')}  "
        f"parallel.status={(metrics.get('parallel') or {}).get('status')}  "
        f"audit_disk={metrics.get('audit_disk')}"
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="run_eval.py",
        description="P5 evaluation task set runner (deterministic fake world by default)",
    )
    parser.add_argument(
        "--mode", choices=["baseline", "uia_act", "parallel"], default="baseline",
        help="evaluation mode: baseline (coordinate) | uia_act (UIA + act) | parallel (not available here)",
    )
    parser.add_argument("--dry-run", action="store_true", help="in-process fake world (default)")
    parser.add_argument("--live", action="store_true",
                        help="real desktop path (manual VM acceptance, reported as manual_required)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--task", default=None, help="run only this task id")
    parser.add_argument("--audit-root", default=None, help="keep the dry-run audit under this dir")
    args = parser.parse_args(argv)
    if args.live and args.dry_run:
        parser.error("--live and --dry-run are mutually exclusive")

    if args.live:
        report = run_live(args.mode)
    elif args.mode == "parallel":
        report = run_parallel()
    else:
        report = run_dry(args.mode, task_filter=args.task, audit_root=args.audit_root)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_text(report)
    return 0 if report.get("status") == "ok" else 1


if __name__ == "__main__":
    try:  # a GBK console must never crash the report on its em-dashes
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
