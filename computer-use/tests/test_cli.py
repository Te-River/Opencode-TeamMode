"""The installer integration contract, exercised against the real CLI.

These are subprocess tests on purpose: the contract is about argv and about
what leaves stdout, neither of which an in-process call can prove.

  command: [<absolute exe>, "--budget", "200"]
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run_cli(argv, stdin=None, timeout=120, env=None):
    child_env = dict(os.environ)
    child_env["PYTHONPATH"] = str(ROOT / "src")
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


def test_help_accepts_and_documents_budget():
    proc = run_cli(["--help"])
    out = proc.stdout.decode("utf-8", "replace")
    assert proc.returncode == 0
    assert "--budget" in out
    assert "200" in out
    assert "11 tools" in out


def test_unknown_argument_fails_loudly_and_does_not_pollute_stdout():
    proc = run_cli(["--definitely-not-a-flag"])
    assert proc.returncode == 2
    assert proc.stdout == b""  # nothing on the protocol channel
    assert "unrecognized arguments" in proc.stderr.decode("utf-8", "replace")


def test_budget_flag_reaches_the_running_server(tmp_path):
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "control_status", "arguments": {}}},
    ]
    stdin = "".join(json.dumps(r) + "\n" for r in reqs)
    proc = run_cli(["--budget", "7", "--audit-dir", str(tmp_path)], stdin=stdin)
    assert proc.returncode == 0

    lines = [line for line in proc.stdout.decode("utf-8").splitlines() if line.strip()]
    # stdout is protocol only: every line must parse, the notification produced none.
    replies = [json.loads(line) for line in lines]
    assert len(replies) == 2
    status = json.loads(replies[1]["result"]["content"][0]["text"])
    assert status["budget"]["limit"] == 7
    assert status["budget"]["used"] == 0


def test_default_budget_is_200(tmp_path):
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "control_status", "arguments": {}}},
    ]
    stdin = "".join(json.dumps(r) + "\n" for r in reqs)
    proc = run_cli(["--audit-dir", str(tmp_path)], stdin=stdin)
    replies = [json.loads(line) for line in proc.stdout.decode("utf-8").splitlines() if line.strip()]
    status = json.loads(replies[0]["result"]["content"][0]["text"])
    assert status["budget"]["limit"] == 200


def test_eleven_tools_on_the_first_tools_list(tmp_path):
    """The host calls tools/list immediately; it must be right on call one."""
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    stdin = "".join(json.dumps(r) + "\n" for r in reqs)
    proc = run_cli(["--audit-dir", str(tmp_path)], stdin=stdin)
    replies = [json.loads(line) for line in proc.stdout.decode("utf-8").splitlines() if line.strip()]
    names = [t["name"] for t in replies[1]["result"]["tools"]]
    assert names == [
        "screenshot", "click", "type_text", "key", "scroll", "drag",
        "list_windows", "focus_window", "move", "wait", "control_status",
    ]


def test_stderr_carries_the_logs_not_stdout(tmp_path):
    reqs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}]
    proc = run_cli(["--audit-dir", str(tmp_path)], stdin="".join(json.dumps(r) + "\n" for r in reqs))
    err = proc.stderr.decode("utf-8", "replace")
    out = proc.stdout.decode("utf-8", "replace")
    assert "[computeruse] start" in err          # the log went to stderr
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 1                        # exactly one protocol reply
    assert "[computeruse]" not in out             # no log line on the protocol channel
    assert json.loads(lines[0])["id"] == 1        # and it is a clean JSON object


def test_indicator_flags_are_documented_in_help():
    proc = run_cli(["--help"])
    out = proc.stdout.decode("utf-8", "replace")
    assert proc.returncode == 0
    assert "--indicator" in out
    assert "--indicator-sound" in out
    assert "--indicator-probe" in out
    assert "--indicator-preview" in out


def test_indicator_preview_exports_user_ai_and_ambient_pngs(tmp_path):
    proc = run_cli(["--indicator-preview"], env={"TEMP": str(tmp_path), "TMP": str(tmp_path)})
    assert proc.returncode == 0
    out = proc.stdout.decode("utf-8", "replace")
    assert "indicator_preview_user:" in out
    assert "indicator_preview_user_late:" in out
    assert "overlaps_taskbar=true" in out
    assert ("taskbar_band_touched=ambient-full" in out and "taskbar_lit=true" in out) or (
        "taskbar_band_touched=none" in out and "taskbar_lit=false" in out
    )
    assert "indicator_preview_ai:" in out
    assert "ai_view_blue_pixels=0" in out
    assert "indicator_ambient:" in out
    assert "indicator_flow:" in out
    names = {
        "cu-indicator-preview-user.png",
        "cu-indicator-preview-user-12.png",
        "cu-indicator-preview-ai.png",
        "cu-indicator-ambient-00.png",
        "cu-indicator-ambient-12.png",
        "cu-indicator-flow-00.png",
        "cu-indicator-flow-12.png",
        "cu-indicator-flow-24.png",
    }
    assert names <= set(os.listdir(tmp_path))


def test_indicator_off_reaches_control_status_and_beats_env(tmp_path):
    """The flag overrides CU_INDICATOR, and `off` means no window thread at all."""
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "control_status", "arguments": {}}},
    ]
    stdin = "".join(json.dumps(r) + "\n" for r in reqs)
    env = {"CU_INDICATOR": "on"}
    proc = run_cli(["--audit-dir", str(tmp_path), "--indicator", "off"], stdin=stdin, env=env)
    assert proc.returncode == 0
    replies = [json.loads(line) for line in proc.stdout.decode("utf-8").splitlines() if line.strip()]
    status = json.loads(replies[0]["result"]["content"][0]["text"])
    indicator = status["indicator"]
    assert indicator["mode"] == "off"
    assert indicator["enabled"] is False
    assert indicator["running"] is False
    assert indicator["capture_mode"] == "off"


def test_indicator_probe_requires_selftest():
    """Alone it used to fall into the stdio server and block with no explanation."""
    proc = run_cli(["--indicator-probe"])
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert "requires --selftest" in proc.stderr.decode("utf-8", "replace")


def test_indicator_probe_disabled_is_na_with_exit_2():
    proc = run_cli(["--selftest", "--indicator-probe", "--indicator", "off"])
    out = proc.stdout.decode("utf-8", "replace")
    assert proc.returncode == 2
    assert "indicator_capture_excluded: n/a" in out
    assert "indicator_probe_reason: indicator disabled" in out
