"""P5: CU_REPLAY_LOSSLESS lossless frames + scripts/replay.py deterministic replay."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from PIL import Image

from computeruse import capture as capture_mod
from computeruse import dpi as dpi_mod
from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse import session as session_mod
from computeruse.capture import Frame, ImageLedger
from computeruse.server import ComputerUseServer

ROOT = Path(__file__).resolve().parents[1]
WINDOW = {
    "hwnd": 4242,
    "title": "Target - Notepad",
    "process": "notepad.exe",
    "pid": 77,
    "rect": [0, 0, 800, 600],
}
CLEAN_ENV = (
    "CU_CONFIRM_RISK",
    "CU_CONFIRM_TIMEOUT_S",
    "CU_RISK_PATTERNS",
    "CU_APP_ALLOWLIST",
    "CU_APP_DENYLIST",
    "CU_ALLOW_TERMINAL_TYPING",
    "CU_HUMAN_YIELD",
    "CU_SHARED",
    "CU_SESSION_IDLE_S",
    "CU_SESSION_MAX_S",
    "CU_REPLAY_LOSSLESS",
)


class _FakeFilter:
    def start_session_filter(self):
        return {"ok": True, "enabled": False, "backend": "fake", "capture_mode": "off",
                "style": "aurora-tint", "affinity": None}

    def hide_session_filter(self):
        return {"ok": True, "hidden": True}

    def status(self):
        return {"enabled": False, "backend": "fake", "capture_mode": "off",
                "style": "aurora-tint", "affinity": None}


def _variant(n, size=64):
    """Deterministic distinct frames (a growing bright block) so every diff is real."""
    img = Image.new("RGB", (size, size), (100, 120, 140))
    px = img.load()
    w = 8 + (int(n) % 4) * 8
    for y in range(w):
        for x in range(w):
            px[x, y] = (250, 250, 250)
    return img


class _ShotScript:
    def __init__(self):
        self.calls = 0

    def __call__(self, region=None, display=None):
        self.calls += 1
        img = _variant(self.calls)
        raw = img.tobytes()
        frame = Frame(
            raw=raw, width=img.width, height=img.height, left=0, top=0,
            sha1=hashlib.sha1(raw).hexdigest(),
        )
        return frame, img.copy(), True, None


@pytest.fixture
def isolated_lease(monkeypatch):
    name = f"Local\\computeruse-p5replay-{uuid.uuid4().hex}"
    monkeypatch.setattr(session_mod, "controller_mutex_name", lambda sid=None: name)
    return name


def _make_server(tmp_path, monkeypatch, *, env=None, fast=False, shot=None):
    for key in CLEAN_ENV:
        monkeypatch.delenv(key, raising=False)
    for key, value in (env or {}).items():
        monkeypatch.setenv(key, str(value))
    srv = ComputerUseServer(
        budget=0,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
        log=lambda _m: None,
        indicator=None,
        filter_backend=_FakeFilter(),
        image_ledger=ImageLedger(),
        fast=fast,
    )
    srv._runtime_ready = True
    monkeypatch.setattr(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None,
                                  "input_desktop": "Default", "thread_desktop": "Default"},
    )
    monkeypatch.setattr(
        safety_mod, "target_elevation",
        lambda x, y, **kw: {"verdict": "ok", "detail": None, "target": None},
    )
    monkeypatch.setattr(safety_mod, "window_class_of", lambda hwnd: "")
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WINDOW))
    monkeypatch.setattr(input_mod, "cursor_pos", lambda: {"x": 1, "y": 1})
    monkeypatch.setattr(input_mod, "window_at_skip_own", lambda x, y, own=None: dict(WINDOW))
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: None)
    monkeypatch.setattr(capture_mod, "virtual_screen", lambda: {"x": 0, "y": 0, "w": 800, "h": 600})
    monkeypatch.setattr(
        dpi_mod, "dpi_report",
        lambda: {"scale": 1.0, "dpi": 96, "dpi_aware": True, "method": "test"},
    )
    srv._shot = shot if shot is not None else _ShotScript()
    srv.call_tool("start", {})
    return srv


def _body(result):
    return json.loads(result["content"][0]["text"])


def _run_action(srv, **kwargs):
    base = dict(action="click", args_echo={"x": 1, "y": 2}, inject=lambda: None, settle_ms=0)
    base.update(kwargs)
    return srv._mutate(**base)


def _audit_rows(srv):
    return [
        json.loads(line)
        for path in Path(srv.audit.root).rglob("actions.jsonl")
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _run_replay(target, *extra):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "replay.py"), str(target), *extra],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        env=env,
        timeout=120,
    )


def _replay_json(target):
    proc = _run_replay(target, "--json")
    summary = json.loads(proc.stdout)
    return proc.returncode, summary


# =========================================================================
# CU_REPLAY_LOSSLESS=1: three lossless PNGs + audit sha1
# =========================================================================


def test_lossless_mode_writes_three_pngs_and_audit_sha1(
    tmp_path, monkeypatch, isolated_lease
):
    srv = _make_server(
        tmp_path, monkeypatch, env={"CU_REPLAY_LOSSLESS": "1"},
    )
    try:
        assert srv._replay_lossless is True
        env = _run_action(srv)
        assert env["fast_reused"] is False
        row = _audit_rows(srv)[-1]
        lossless = row["lossless"]
        assert lossless["baseline_source"] == "first_vs_before"
        assert set(k for k, v in lossless.items() if isinstance(v, dict)) == {
            "first", "before", "after",
        }
        run_dir = srv.audit.action_dir
        for idx, kind in enumerate(("first", "before", "after"), start=1):
            entry = lossless[kind]
            assert re.fullmatch(rf"frames/\d{{6}}-{kind}\.png", entry["path"]), entry["path"]
            path = run_dir / entry["path"]
            assert path.exists(), f"{kind} lossless PNG was not written"
            with Image.open(path) as img:
                assert img.size == (64, 64), "raw size, never resized"
                reloaded = img.convert("RGB").copy()
            assert reloaded.tobytes() == _variant(idx).tobytes(), "PNG is lossless"
            assert entry["raw_bgra_sha1"] == capture_mod.raw_bgra_sha1(_variant(idx))
            assert entry["raw_bgra_sha1"] == capture_mod.raw_bgra_sha1(reloaded)
            assert entry["size"] == [64, 64]
        assert row["clean"] is True
        # lossless mode does NOT also write the lossy JPEG evidence frames
        assert row["frames"] == {}
        assert list((run_dir / "frames").glob("*.jpg")) == []
        # control_status reports the replay counters
        status = _body(srv.call_tool("control_status", {}))
        assert status["replay"] == {
            "lossless": True, "frames_written": 3, "failures": 0,
        }
    finally:
        srv.call_tool("stop", {})


def test_lossless_off_is_unchanged_default(tmp_path, monkeypatch, isolated_lease):
    srv = _make_server(tmp_path, monkeypatch)  # CU_REPLAY_LOSSLESS unset -> 0
    try:
        assert srv._replay_lossless is False
        _run_action(srv)
        row = _audit_rows(srv)[-1]
        assert "lossless" not in row
        run_dir = srv.audit.action_dir
        pngs = list((run_dir / "frames").glob("*.png")) if (run_dir / "frames").exists() else []
        assert pngs == [], "lossless PNGs are opt-in only"
        assert row["frames"]["before"].endswith("-before.jpg")
    finally:
        srv.call_tool("stop", {})


# =========================================================================
# scripts/replay.py
# =========================================================================


def test_replay_script_verifies_lossless_rows_100_percent(
    tmp_path, monkeypatch, isolated_lease
):
    srv = _make_server(tmp_path, monkeypatch, env={"CU_REPLAY_LOSSLESS": "1"})
    try:
        _run_action(srv)
        _run_action(srv)
        run_dir = srv.audit.action_dir
    finally:
        srv.call_tool("stop", {})
    rc, summary = _replay_json(run_dir)
    assert rc == 0, summary
    assert summary["ok"] is True
    assert summary["mismatches"] == []
    assert summary["lossless_rows"] == 2
    assert summary["lossless_ok"] == 2

    # replaying the same run twice is itself deterministic
    rc2, summary2 = _replay_json(run_dir)
    assert rc2 == 0
    assert summary == summary2

    # also accepts the actions.jsonl path directly
    rc3, summary3 = _replay_json(run_dir / "actions.jsonl")
    assert rc3 == 0 and summary3["lossless_ok"] == 2


def test_replay_detects_tampered_verdict_row_and_tampered_png(
    tmp_path, monkeypatch, isolated_lease
):
    srv = _make_server(tmp_path, monkeypatch, env={"CU_REPLAY_LOSSLESS": "1"})
    try:
        _run_action(srv)
        run_dir = srv.audit.action_dir
    finally:
        srv.call_tool("stop", {})
    rows_file = run_dir / "actions.jsonl"
    original = rows_file.read_text(encoding="utf-8")

    # tamper the recorded verdict of the action row
    rows = [json.loads(line) for line in original.splitlines() if line.strip()]
    for row in rows:
        if row.get("lossless"):
            row["verdict"] = (
                "no-observable-change" if row["verdict"] == "changed" else "changed"
            )
    rows_file.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )
    rc, summary = _replay_json(run_dir)
    assert rc == 1 and summary["ok"] is False
    fields = {m["field"] for m in summary["mismatches"]}
    assert "verdict" in fields, summary["mismatches"]

    # restore the row, then corrupt one PNG's pixels -> sha1 mismatch
    rows_file.write_text(original, encoding="utf-8")
    lossless = next(
        json.loads(line)["lossless"]
        for line in original.splitlines()
        if line.strip() and json.loads(line).get("lossless")
    )
    before_png = run_dir / lossless["before"]["path"]
    _variant(9).save(before_png, "PNG")
    rc2, summary2 = _replay_json(run_dir)
    assert rc2 == 1 and summary2["ok"] is False
    fields2 = {m["field"] for m in summary2["mismatches"]}
    assert "before.raw_bgra_sha1" in fields2, summary2["mismatches"]

    # a missing frame is a mismatch too
    before_png.unlink()
    rc3, summary3 = _replay_json(run_dir)
    assert rc3 == 1
    assert any(m["field"] == "before.path" for m in summary3["mismatches"])


def test_replay_daily_jpeg_mode_is_deterministic_and_reports_agreement(
    tmp_path, monkeypatch, isolated_lease
):
    srv = _make_server(tmp_path, monkeypatch)  # lossless off -> JPEG 960 q60 frames
    try:
        _run_action(srv)
        _run_action(srv)
        run_dir = srv.audit.action_dir
    finally:
        srv.call_tool("stop", {})
    rc, summary = _replay_json(run_dir)
    assert rc == 0, summary
    assert summary["lossless_rows"] == 0
    assert summary["jpeg_rows"] == 2
    assert summary["jpeg_deterministic"] == summary["jpeg_rows"]
    assert summary["jpeg_nondeterministic"] == 0
    assert summary["jpeg_verdict_checked"] >= 1
    assert summary["jpeg_verdict_agreement"] is not None
    assert 0.0 <= summary["jpeg_verdict_agreement"] <= 1.0
    assert summary["mismatches"] == []
    assert summary["ok"] is True
    assert summary["stats_closed"] is True
    assert summary["lossless_incomplete"] == 0 and summary["jpeg_missing"] == 0


def test_lossless_with_fast_reuse_saves_noise_frame_and_replays(
    tmp_path, monkeypatch, isolated_lease
):
    srv = _make_server(
        tmp_path, monkeypatch, env={"CU_REPLAY_LOSSLESS": "1"}, fast=True,
    )
    try:
        e1 = _run_action(srv)
        e2 = _run_action(srv)
        assert e1["fast_reused"] is False and e2["fast_reused"] is True
        row2 = _audit_rows(srv)[-1]
        lossless = row2["lossless"]
        assert lossless["baseline_source"] == "after_vs_noise"
        assert "noise" in lossless and isinstance(lossless["noise"], dict)
        assert re.fullmatch(r"frames/\d{6}-noise\.png", lossless["noise"]["path"])
        assert (srv.audit.action_dir / lossless["noise"]["path"]).exists()
        # fast reuse: first == the reused previous after frame (same pixels, real frame)
        assert lossless["first"]["raw_bgra_sha1"] == lossless["before"]["raw_bgra_sha1"]
        run_dir = srv.audit.action_dir
    finally:
        srv.call_tool("stop", {})
    rc, summary = _replay_json(run_dir)
    assert rc == 0, summary
    assert summary["lossless_rows"] == 2 and summary["lossless_ok"] == 2
    assert summary["mismatches"] == []


def test_replay_cli_usage_and_missing_dir_exit_codes(tmp_path):
    assert _run_replay("x", "y").returncode == 2
    proc = _run_replay(tmp_path / "does-not-exist")
    assert proc.returncode == 1
    assert "actions.jsonl not found" in (proc.stderr or "")


# =========================================================================
# Fix round: bad PNGs, unsafe paths, incomplete lossless, closed statistics
# =========================================================================


def test_replay_reports_a_corrupt_png_per_frame_without_aborting(
    tmp_path, monkeypatch, isolated_lease
):
    srv = _make_server(tmp_path, monkeypatch, env={"CU_REPLAY_LOSSLESS": "1"})
    try:
        _run_action(srv)
        _run_action(srv)
        run_dir = srv.audit.action_dir
    finally:
        srv.call_tool("stop", {})
    lossless_rows = [
        json.loads(line)
        for line in (run_dir / "actions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip() and json.loads(line).get("lossless")
    ]
    bad = run_dir / lossless_rows[0]["lossless"]["after"]["path"]
    bad.write_bytes(b"not a png at all")

    rc, summary = _replay_json(run_dir)
    assert rc == 1 and summary["ok"] is False
    bad_mismatches = [
        m for m in summary["mismatches"] if m["field"] == "after.path"
    ]
    assert bad_mismatches, summary["mismatches"]
    assert str(bad_mismatches[0]["got"]).startswith("unreadable:")
    # the second row was still verified — a bad frame never aborts the run
    assert summary["lossless_rows"] == 2
    assert summary["lossless_ok"] == 1


def test_replay_rejects_unsafe_frame_paths(tmp_path, monkeypatch, isolated_lease):
    srv = _make_server(tmp_path, monkeypatch, env={"CU_REPLAY_LOSSLESS": "1"})
    try:
        _run_action(srv)
        run_dir = srv.audit.action_dir
    finally:
        srv.call_tool("stop", {})
    rows_file = run_dir / "actions.jsonl"
    rows = [json.loads(l) for l in rows_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    for row in rows:
        if row.get("lossless"):
            row["lossless"]["before"]["path"] = "../outside.png"
    rows_file.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )
    rc, summary = _replay_json(run_dir)
    assert rc == 1
    assert any(
        m["field"] == "before.path" and m["got"] == "unsafe-path"
        for m in summary["mismatches"]
    ), summary["mismatches"]

    for row in rows:
        if row.get("lossless"):
            abs_path = str((run_dir / "frames" / "000001-first.png").resolve())
            row["lossless"]["before"]["path"] = abs_path
    rows_file.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )
    rc2, summary2 = _replay_json(run_dir)
    assert rc2 == 1
    assert any(
        m["field"] == "before.path" and m["got"] == "unsafe-path"
        for m in summary2["mismatches"]
    ), summary2["mismatches"]


def test_lossless_partial_write_is_reported_incomplete_not_as_a_mismatch(
    tmp_path, monkeypatch, isolated_lease
):
    srv = _make_server(tmp_path, monkeypatch, env={"CU_REPLAY_LOSSLESS": "1"})
    real_save = srv.audit.save_lossless_frame

    def flaky_save(image, action_id, kind):
        if kind == "before":
            return None            # simulate one frame failing to write
        return real_save(image, action_id, kind)

    monkeypatch.setattr(srv.audit, "save_lossless_frame", flaky_save)
    try:
        _run_action(srv)
        row = _audit_rows(srv)[-1]
        assert "lossless" not in row
        assert row["lossless_incomplete"] is True
        assert row["lossless_error"] == "before-save-failed"
        assert row["frames"] == {}
        assert srv._replay_stats["failures"] == 1
        assert srv._replay_stats["frames_written"] == 1  # first.png only
        run_dir = srv.audit.action_dir
    finally:
        srv.call_tool("stop", {})
    rc, summary = _replay_json(run_dir)
    assert rc == 0, "an incomplete lossless write is NOT a replay mismatch"
    assert summary["ok"] is True
    assert summary["lossless_rows"] == 0
    assert summary["lossless_incomplete"] == 1
    assert summary["lossless_incomplete_ids"] == [row["action_id"]]
    assert summary["mismatches"] == []
    assert summary["stats_closed"] is True


def test_lossless_save_exception_never_escapes_mutate(
    tmp_path, monkeypatch, isolated_lease
):
    srv = _make_server(tmp_path, monkeypatch, env={"CU_REPLAY_LOSSLESS": "1"})
    logs = []
    srv._log = logs.append
    monkeypatch.setattr(
        capture_mod, "raw_bgra_sha1",
        lambda image: (_ for _ in ()).throw(RuntimeError("hash exploded")),
    )
    try:
        env = _run_action(srv)
        assert env["ok"] is True, "lossless bookkeeping must never fail the action"
        row = _audit_rows(srv)[-1]
        assert row["lossless_incomplete"] is True
        assert row["lossless_error"] == "RuntimeError"
        assert any("lossless frame save failed" in line for line in logs), logs
        assert srv._replay_stats["failures"] == 1
    finally:
        srv.call_tool("stop", {})


def test_replay_daily_missing_frames_are_counted_and_stats_close(
    tmp_path, monkeypatch, isolated_lease
):
    srv = _make_server(tmp_path, monkeypatch)  # lossless off -> JPEG frames
    try:
        _run_action(srv)
        _run_action(srv)
        run_dir = srv.audit.action_dir
    finally:
        srv.call_tool("stop", {})
    rows_file = run_dir / "actions.jsonl"
    rows = [json.loads(l) for l in rows_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    for row in rows:
        if isinstance(row.get("frames"), dict) and row["frames"].get("after"):
            row["frames"] = {"before": row["frames"]["before"], "after": None}
            break
    rows_file.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )
    rc, summary = _replay_json(run_dir)
    assert rc == 0 and summary["ok"] is True
    assert summary["jpeg_rows"] == 1
    assert summary["jpeg_missing"] == 1
    assert summary["stats_closed"] is True
    assert summary["rows"] == (
        summary["lossless_rows"] + summary["lossless_incomplete"]
        + summary["jpeg_rows"] + summary["jpeg_missing"]
        + summary["rows_without_frames"]
    )
