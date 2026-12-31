"""P4 lease stress + fault injection + --shared audit (real subprocesses).

The controller lease is a per-user Windows named mutex.  These tests drive it
across REAL processes (isolated by a unique mutex name per test):

* parent controller + child observer, then child takes over after stop;
* a holder killed with `taskkill /F` -> the next `start` gets WAIT_ABANDONED
  and reports `recovered_from_crash: true`;
* two children racing `start`/`stop` never hold controller at the same time;
* `--shared`: two instances are both controller with no mutex held, and both
  the start envelope and control_status carry the shared-mode warning.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import subprocess
import sys
import threading
import uuid
from ctypes import wintypes
from pathlib import Path

import pytest

from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse import session as session_mod
from computeruse.cli import build_parser
from computeruse.server import ComputerUseServer

ROOT = Path(__file__).resolve().parents[1]

WINDOW = {
    "hwnd": 4242,
    "title": "Target - Notepad",
    "process": "notepad.exe",
    "pid": 77,
    "rect": [0, 0, 800, 600],
}


# The child harness runs with this interpreter and monkeypatches the mutex name
# BEFORE any server exists, so it never touches the real per-user mutex.
HARNESS = r'''
import json, os, sys, time
from computeruse import session as session_mod
from computeruse.server import ComputerUseServer

name = sys.argv[1]
mode = sys.argv[2]
arg = sys.argv[3] if len(sys.argv) > 3 else "0"
session_mod.controller_mutex_name = lambda sid=None: name


def make_server(shared=False):
    srv = ComputerUseServer(
        budget=0,
        ttl_days=1,
        audit_root=os.path.join(os.environ.get("CU_AUDIT_ROOT", "."), "child-" + str(os.getpid())),
        log=lambda _m: None,
        indicator=None,
        shared=shared,
    )
    srv._runtime_ready = True
    return srv


def body(result):
    return json.loads(result["content"][0]["text"])


def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


if mode == "once":
    srv = make_server()
    res = body(srv.call_tool("start", {}))
    emit({
        "role": res.get("role"),
        "owns": bool(srv.session.owns_controller_mutex),
        "lease_is_none": srv.session.lease is None,
        "shared": bool(res.get("session", {}).get("shared")),
        "recovered": bool(res.get("session", {}).get("recovered_from_crash")),
        "warnings": res.get("warnings"),
    })
    stop = body(srv.call_tool("stop", {}))
    emit({"stopped": bool(stop.get("ok")), "lease_released": stop["result"]["lease_released"]})

elif mode == "hold":
    srv = make_server()
    res = body(srv.call_tool("start", {}))
    emit({"role": res.get("role"), "ready": True, "owns": bool(srv.session.owns_controller_mutex)})
    time.sleep(120)

elif mode == "shared_hold":
    srv = make_server(shared=True)
    res = body(srv.call_tool("start", {}))
    emit({
        "role": res.get("role"),
        "owns": bool(srv.session.owns_controller_mutex),
        "lease_is_none": srv.session.lease is None,
        "shared": bool(res.get("session", {}).get("shared")),
        "warnings": res.get("warnings"),
    })
    time.sleep(120)

elif mode == "loop":
    hold_s = int(arg) / 1000.0
    srv = make_server()
    controls = 0
    observers = 0
    intervals = []
    errors = []
    deadline = time.time() + 18.0
    while time.time() < deadline:
        res = body(srv.call_tool("start", {}))
        role = res.get("role")
        owns = bool(srv.session.owns_controller_mutex)
        if role == "controller":
            if not owns:
                errors.append("controller without mutex ownership")
            t0 = time.time_ns()
            time.sleep(hold_s)
            t1 = time.time_ns()   # still controller right up to the stop call
            stop = body(srv.call_tool("stop", {}))
            if not stop["result"]["lease_released"]:
                errors.append("controller stop did not release the lease")
            intervals.append([t0, t1])
            controls += 1
            time.sleep(0.03)   # yield window: the other child can take the mutex
        else:
            if role != "observer" or owns or srv.session.lease is not None:
                errors.append("bad observer state role=%s owns=%s" % (role, owns))
            srv.call_tool("stop", {})
            observers += 1
            time.sleep(0.005)
        if controls >= 3 and observers >= 1:
            break
    emit({"controls": controls, "observers": observers, "intervals": intervals,
          "errors": errors, "pid": os.getpid()})
'''


@pytest.fixture
def unique_mutex(monkeypatch):
    name = f"Local\\computeruse-p4test-{os.getpid()}-{uuid.uuid4().hex}"
    monkeypatch.setattr(session_mod, "controller_mutex_name", lambda sid=None: name)
    return name


def make_server(tmp_path, monkeypatch, *, sub="audit", shared=False):
    srv = ComputerUseServer(
        budget=0,
        ttl_days=1,
        audit_root=str(tmp_path / sub),
        log=lambda _m: None,
        indicator=None,
        shared=shared,
    )
    srv._runtime_ready = True
    monkeypatch.setattr(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None,
                                  "input_desktop": "Default", "thread_desktop": "Default"},
    )
    monkeypatch.setattr(
        safety_mod, "target_elevation",
        lambda x, y: {"verdict": "ok", "detail": None, "target": None},
    )
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WINDOW))
    return srv


def body_of(result):
    return json.loads(result["content"][0]["text"])


def _harness(tmp_path):
    path = tmp_path / "lease_child.py"
    if not path.exists():
        path.write_text(HARNESS, encoding="utf-8")
    return path


def spawn_child(tmp_path, mutex_name, mode, arg=None):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["CU_SCREEN_FILTER"] = "off"
    env["CU_AUDIT_ROOT"] = str(tmp_path / "child-audit")
    argv = [sys.executable, str(_harness(tmp_path)), mutex_name, mode]
    if arg is not None:
        argv.append(str(arg))
    return subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(ROOT),
        env=env,
    )


def read_json_line(proc, timeout=30.0):
    box = {}
    thread = threading.Thread(
        target=lambda: box.setdefault("line", proc.stdout.readline()), daemon=True
    )
    thread.start()
    thread.join(timeout)
    if "line" not in box:
        proc.kill()
        raise AssertionError(f"child produced no line within {timeout}s")
    line = box["line"]
    assert line.strip(), f"child produced no stdout (stderr={proc.stderr.read()!r})"
    return json.loads(line)


def run_child_once(tmp_path, mutex_name, mode="once"):
    proc = spawn_child(tmp_path, mutex_name, mode)
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 0, f"child failed rc={proc.returncode} stderr={err}"
    lines = [json.loads(line) for line in out.splitlines() if line.strip()]
    assert lines, f"child produced no output (stderr={err})"
    return lines


def run_cli(argv, stdin=None, timeout=120, env=None):
    child_env = dict(os.environ)
    child_env["PYTHONPATH"] = str(ROOT / "src")
    child_env.setdefault("CU_SCREEN_FILTER", "off")
    if env:
        child_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "computeruse.cli", *argv],
        input=(stdin.encode("utf-8") if stdin else b""),
        capture_output=True,
        cwd=str(ROOT),
        env=child_env,
        timeout=timeout,
    )


# =========================================================================
# Cross-process lease behaviour
# =========================================================================


def test_parent_controller_and_child_observer_then_child_takes_over(
    tmp_path, monkeypatch, unique_mutex
):
    parent = make_server(tmp_path, monkeypatch, sub="parent")
    try:
        started = body_of(parent.call_tool("start", {}))
        assert started["role"] == "controller"
        assert parent.session.owns_controller_mutex is True
        assert started["session"]["shared"] is False
        assert started["session"]["recovered_from_crash"] is False

        # control_status.lease tells the truth: held + mutex digest, not the raw name
        status = body_of(parent.call_tool("control_status", {}))
        lease = status["lease"]
        assert lease["held"] is True
        assert lease["observer"] is False
        assert lease["shared"] is False
        assert lease["recovered_from_crash"] is False
        assert lease["mutex"]["name_sha256_12"] == hashlib.sha256(
            unique_mutex.encode("utf-8")
        ).hexdigest()[:12]
        assert unique_mutex not in json.dumps(lease), "the raw mutex name is not echoed"

        # A second PROCESS cannot take the controller lease -> observer
        child_lines = run_child_once(tmp_path, unique_mutex)
        child_start, child_stop = child_lines[0], child_lines[1]
        assert child_start["role"] == "observer"
        assert child_start["owns"] is False and child_start["lease_is_none"] is True
        assert child_stop["lease_released"] is False, (
            "observer stop must never release the parent's mutex"
        )

        # Parent releases -> the child can now become controller
        stopped = body_of(parent.call_tool("stop", {}))
        assert stopped["result"]["lease_released"] is True
        again = run_child_once(tmp_path, unique_mutex)
        assert again[0]["role"] == "controller"
        assert again[0]["owns"] is True
        assert again[0]["recovered"] is False
        assert again[1]["lease_released"] is True
    finally:
        try:
            parent.call_tool("stop", {})
        except Exception:
            pass


def test_killed_holder_is_taken_over_with_wait_abandoned(
    tmp_path, monkeypatch, unique_mutex
):
    """A second instance waiting on the mutex takes over ABANDONED after kill.

    Windows destroys a named kernel object with its LAST handle: the observer
    keeps the mutex object alive while the holder dies, so the next start sees
    WAIT_ABANDONED and reports `recovered_from_crash: true`.
    """
    proc = spawn_child(tmp_path, unique_mutex, "hold")
    try:
        ready = read_json_line(proc, timeout=30.0)
        assert ready["role"] == "controller" and ready["owns"] is True

        srv = make_server(tmp_path, monkeypatch, sub="takeover")
        observer = body_of(srv.call_tool("start", {}))
        assert observer["role"] == "observer", "second instance loses while holder lives"
        assert srv.session.owns_controller_mutex is False

        # Hard kill: TerminateProcess (same effect as `taskkill /F`), no cleanup.
        subprocess.run(
            ["taskkill", "/F", "/PID", str(proc.pid)],
            capture_output=True, timeout=15,
        )
        proc.wait(timeout=10)
        assert proc.poll() is not None, "holder process is still alive after taskkill /F"

        srv.call_tool("stop", {})  # observer stop releases nothing
        started = body_of(srv.call_tool("start", {}))
        assert started["ok"] is True
        assert started["role"] == "controller"
        assert started["session"]["recovered_from_crash"] is True
        assert srv.session.recovered_from_crash is True
        assert srv.session.owns_controller_mutex is True
        stop = body_of(srv.call_tool("stop", {}))
        assert stop["result"]["lease_released"] is True

        # The abandoned state is consumed: the next clean handoff is NOT flagged
        next_child = run_child_once(tmp_path, unique_mutex)
        assert next_child[0]["role"] == "controller"
        assert next_child[0]["recovered"] is False
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


def test_killed_holder_without_another_open_handle_is_still_taken_over(
    tmp_path, monkeypatch, unique_mutex
):
    """No observer open -> the object died with the holder; takeover is immediate.

    Windows destroys the mutex object when its last handle closes (the killed
    holder was the only one), so the next CreateMutexW makes a fresh object:
    the start is still immediate and controller (`owned: true`), but there is
    no ABANDONED state left to report (`recovered_from_crash` stays false —
    the honest answer, not an invented crash flag).
    """
    proc = spawn_child(tmp_path, unique_mutex, "hold")
    try:
        ready = read_json_line(proc, timeout=30.0)
        assert ready["owns"] is True
        subprocess.run(
            ["taskkill", "/F", "/PID", str(proc.pid)],
            capture_output=True, timeout=15,
        )
        proc.wait(timeout=10)
        srv = make_server(tmp_path, monkeypatch, sub="takeover-solo")
        started = body_of(srv.call_tool("start", {}))
        assert started["role"] == "controller"
        assert srv.session.owns_controller_mutex is True
        assert started["session"]["recovered_from_crash"] is False
        srv.call_tool("stop", {})
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


def test_killed_holder_audit_row_records_recovered_from_crash(
    tmp_path, monkeypatch, unique_mutex
):
    """The session-start audit row carries the crash-recovery flag (audit trail)."""
    proc = spawn_child(tmp_path, unique_mutex, "hold")
    try:
        ready = read_json_line(proc, timeout=30.0)
        assert ready["ready"] is True
        srv = make_server(tmp_path, monkeypatch, sub="takeover-audit")
        assert body_of(srv.call_tool("start", {}))["role"] == "observer"
        subprocess.run(
            ["taskkill", "/F", "/PID", str(proc.pid)],
            capture_output=True, timeout=15,
        )
        proc.wait(timeout=10)
        srv.call_tool("stop", {})
        started = body_of(srv.call_tool("start", {}))
        assert started["session"]["recovered_from_crash"] is True
        srv.call_tool("stop", {})
        rows = [
            json.loads(line)
            for path in Path(srv.audit.root).rglob("actions.jsonl")
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        start_rows = [r for r in rows if r.get("action") == "session-start"]
        assert start_rows and start_rows[-1]["recovered_from_crash"] is True
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


def test_two_children_race_start_stop_without_overlapping_controllers(
    tmp_path, unique_mutex
):
    children = [
        spawn_child(tmp_path, unique_mutex, "loop", arg=120),
        spawn_child(tmp_path, unique_mutex, "loop", arg=120),
    ]
    summaries = []
    for proc in children:
        out, err = proc.communicate(timeout=60)
        assert proc.returncode == 0, f"race child failed rc={proc.returncode} stderr={err}"
        lines = [json.loads(line) for line in out.splitlines() if line.strip()]
        assert lines, f"race child produced no summary (stderr={err})"
        summaries.append(lines[-1])

    for summary in summaries:
        assert summary["errors"] == [], summary["errors"]
        assert summary["controls"] >= 1, "every child must win the controller at least once"
        assert summary["observers"] >= 1, "contention must have produced an observer"
    assert len({s["pid"] for s in summaries}) == 2

    intervals = sorted(
        (int(t0), int(t1), s["pid"])
        for s in summaries
        for t0, t1 in s["intervals"]
    )
    assert len(intervals) >= 4
    for (prev0, prev1, prev_pid), (next0, next1, next_pid) in zip(intervals, intervals[1:]):
        assert next0 >= prev1, (
            f"controller intervals overlap: pid={prev_pid} held [{prev0},{prev1}] then "
            f"pid={next_pid} started at {next0}"
        )


# =========================================================================
# --shared: audit + warning, no mutex taken
# =========================================================================


# =========================================================================
# Retained mutex handles: no leak on repeated failed acquires
# =========================================================================


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k.CreateMutexW.restype = wintypes.HANDLE
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.ReleaseMutex.argtypes = [wintypes.HANDLE]
    k.ReleaseMutex.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.GetProcessHandleCount.restype = wintypes.BOOL
    return k


def test_retain_mutex_handle_returns_false_for_a_duplicate(tmp_path, unique_mutex):
    k = _kernel32()
    h1 = k.CreateMutexW(None, False, unique_mutex)
    h2 = k.CreateMutexW(None, False, unique_mutex)
    assert h1 and h2
    try:
        assert session_mod._retain_mutex_handle(unique_mutex, h1) is True
        assert session_mod._retain_mutex_handle(unique_mutex, h2) is False, (
            "a duplicate must report False so the CALLER closes its own handle"
        )
        # the caller closes the duplicate: that handle is dead afterwards
        k.CloseHandle(h2)
        assert int(k.WaitForSingleObject(h2, 0)) == 0xFFFFFFFF
        # the retained handle is still live and ownable
        assert int(k.WaitForSingleObject(h1, 0)) == 0
        k.ReleaseMutex(h1)
    finally:
        with session_mod._RETAINED_MUTEX_LOCK:
            session_mod._RETAINED_MUTEX_HANDLES.pop(unique_mutex, None)
        for h in (h1, h2):
            try:
                k.CloseHandle(h)
            except Exception:
                pass


def test_failed_acquires_do_not_leak_mutex_handles(tmp_path, unique_mutex):
    k = _kernel32()

    def handle_count():
        c = wintypes.DWORD(0)
        k.GetProcessHandleCount(k.GetCurrentProcess(), ctypes.byref(c))
        return int(c.value)

    holder = session_mod.ControllerLease().acquire(shared=False)
    assert holder.owned is True
    try:
        before = handle_count()
        for _ in range(30):
            lease = session_mod.ControllerLease().acquire(shared=False)
            assert lease.owned is False
        after = handle_count()
        assert after - before <= 10, (
            f"30 failed acquires leaked {after - before} handles (expected ~1 retained)"
        )
        with session_mod._RETAINED_MUTEX_LOCK:
            assert unique_mutex in session_mod._RETAINED_MUTEX_HANDLES
    finally:
        holder.release()


def test_shared_instances_are_both_controller_and_hold_no_mutex(
    tmp_path, monkeypatch, unique_mutex
):
    a = make_server(tmp_path, monkeypatch, sub="shared-a", shared=True)
    b = make_server(tmp_path, monkeypatch, sub="shared-b", shared=True)
    try:
        first = body_of(a.call_tool("start", {}))
        second = body_of(b.call_tool("start", {}))
        for srv, res in ((a, first), (b, second)):
            assert res["ok"] is True
            assert res["role"] == "controller"
            assert res["session"]["shared"] is True
            assert srv.session.owns_controller_mutex is False
            assert srv.session.lease is None
            assert any(
                "shared mode" in warning and "pollute pixel verdict evidence" in warning
                for warning in res["warnings"]
            ), res["warnings"]

        # Nothing holds the kernel mutex: a non-shared acquire succeeds immediately.
        probe = session_mod.ControllerLease().acquire(shared=False)
        try:
            assert probe.owned is True
            assert probe.error in (None, "")
        finally:
            assert probe.release() is True

        status = body_of(a.call_tool("control_status", {}))
        lease = status["lease"]
        assert lease["shared"] is True
        assert lease["held"] is False
        assert lease["observer"] is False
        assert "mutex is bypassed" in lease["note"]
        assert "pollute pixel verdict evidence" in lease["note"]
    finally:
        for srv in (a, b):
            try:
                srv.call_tool("stop", {})
            except Exception:
                pass


def test_cu_shared_env_still_grants_shared_mode(tmp_path, monkeypatch, unique_mutex):
    monkeypatch.setenv("CU_SHARED", "1")
    srv = make_server(tmp_path, monkeypatch, sub="env-shared")
    try:
        res = body_of(srv.call_tool("start", {}))
        assert res["role"] == "controller"
        assert res["session"]["shared"] is True
        assert srv.session.owns_controller_mutex is False
        assert any("shared mode" in warning for warning in res["warnings"])
    finally:
        srv.call_tool("stop", {})


def test_shared_child_process_and_parent_are_both_controller(tmp_path, unique_mutex):
    parent = ComputerUseServer(
        budget=0, ttl_days=1, audit_root=str(tmp_path / "parent-shared-audit"),
        log=lambda _m: None, indicator=None, shared=True,
    )
    parent._runtime_ready = True
    proc = spawn_child(tmp_path, unique_mutex, "shared_hold")
    try:
        first = body_of(parent.call_tool("start", {}))
        ready = read_json_line(proc, timeout=30.0)
        assert first["role"] == "controller" and first["session"]["shared"] is True
        assert ready["role"] == "controller"
        assert ready["shared"] is True
        assert ready["owns"] is False and ready["lease_is_none"] is True
        assert any("shared mode" in warning for warning in (ready["warnings"] or []))
        probe = session_mod.ControllerLease().acquire(shared=False)
        assert probe.owned is True
        probe.release()
    finally:
        parent.call_tool("stop", {})
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


def test_cli_shared_flag_reaches_the_server_with_warning(tmp_path):
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-11-25"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "start", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "control_status", "arguments": {}}},
    ]
    stdin = "".join(json.dumps(r) + "\n" for r in reqs)
    proc = run_cli(["--shared", "--audit-dir", str(tmp_path)], stdin=stdin)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    replies = [
        json.loads(line)
        for line in proc.stdout.decode("utf-8").splitlines()
        if line.strip()
    ]
    start = json.loads(replies[1]["result"]["content"][0]["text"])
    status = json.loads(replies[2]["result"]["content"][0]["text"])
    assert start["role"] == "controller"
    assert start["session"]["shared"] is True
    assert any("shared mode" in warning for warning in start["warnings"])
    lease = status["lease"]
    assert lease["shared"] is True
    assert lease["held"] is False
    assert "pollute pixel verdict evidence" in lease["note"]


def test_cli_fast_flag_is_documented_and_reaches_the_server(tmp_path):
    parser = build_parser()
    assert parser.parse_args([]).fast is False
    assert parser.parse_args(["--fast"]).fast is True
    help_proc = run_cli(["--help"])
    assert help_proc.returncode == 0
    help_out = help_proc.stdout.decode("utf-8", "replace")
    assert "--fast" in help_out
    assert "baseline_pct" in help_out, "the reused-action baseline_pct caveat is documented"

    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "start", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "control_status", "arguments": {}}},
    ]
    stdin = "".join(json.dumps(r) + "\n" for r in reqs)
    proc = run_cli(["--fast", "--audit-dir", str(tmp_path)], stdin=stdin)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    replies = [
        json.loads(line)
        for line in proc.stdout.decode("utf-8").splitlines()
        if line.strip()
    ]
    status = json.loads(replies[1]["result"]["content"][0]["text"])
    assert status["fast"]["enabled"] is True
    assert status["fast"]["last_reused"] is None
    assert status["fast"]["max_age_s"] == 2.0
