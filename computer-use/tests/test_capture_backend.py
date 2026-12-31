"""P1-B: coordinate contract, `coord_space`, drag paths, native window capture.

No real desktop interaction: the Z-order list, PrintWindow probe and `_shot` are
all faked; the real paths are exercised only through their pure functions and
their server wiring.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from computeruse import capture as capture_mod
from computeruse import capture_backend as cb
from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse import uia as uia_mod
from computeruse.capture import Frame, ImageLedger
from computeruse.server import TOOL_SPECS, ComputerUseServer, ToolFailure, validate

WIN = {
    "hwnd": 222,
    "title": "Target - Notepad",
    "process": "notepad.exe",
    "pid": 42,
    "rect": [10, 20, 810, 620],
}
TARGET_Z = {
    "hwnd": 222,
    "rect": [10, 20, 810, 620],
    "visible": True,
    "minimized": False,
    "process": None,
}
OCCLUDER_Z = {
    "hwnd": 111,
    "rect": [0, 0, 900, 700],
    "visible": True,
    "minimized": False,
    "process": "explorer.exe",
}


class _FakeFilter:
    def start_session_filter(self):
        return {"ok": True, "enabled": False, "backend": "fake", "capture_mode": "off",
                "style": "aurora-tint", "affinity": None}

    def hide_session_filter(self):
        return {"ok": True, "hidden": True}

    def status(self):
        return {"enabled": False, "backend": "fake", "capture_mode": "off", "style": "aurora-tint",
                "affinity": None, "probe": None}


def _make_server(tmp_path, monkeypatch, *, indicator=None, image_ledger=None):
    srv = ComputerUseServer(
        budget=0,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
        log=lambda _m: None,
        indicator=indicator,
        filter_backend=_FakeFilter(),
        shared=True,
        image_ledger=image_ledger if image_ledger is not None else ImageLedger(),
    )
    srv._runtime_ready = True
    monkeypatch.setattr(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None},
    )
    monkeypatch.setattr(
        safety_mod, "target_elevation",
        lambda x, y, **kw: {"verdict": "ok", "detail": None, "target": None},
    )
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WIN))
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [dict(WIN)])
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: True)
    monkeypatch.setattr(input_mod, "cursor_pos", lambda: {"x": 1, "y": 2})
    monkeypatch.setattr(input_mod, "window_rect", lambda hwnd: None)
    monkeypatch.setattr(cb, "visible_window_rect", lambda hwnd: None)
    monkeypatch.setattr(
        "computeruse.dpi.dpi_report",
        lambda: {"scale": 1.0, "dpi": 96, "dpi_aware": True, "method": "test"},
    )
    monkeypatch.setattr(
        capture_mod, "virtual_screen", lambda: {"x": 0, "y": 0, "w": 800, "h": 600}
    )
    image = Image.new("RGB", (800, 600), (10, 20, 30))
    frame = Frame(
        raw=image.tobytes(), width=800, height=600, left=10, top=20,
        sha1=hashlib.sha1(image.tobytes()).hexdigest(), image=image,
    )
    srv._shot = lambda region=None, display=None: (frame, image.copy(), True, None)
    return srv


def _body(result):
    return json.loads(result["content"][0]["text"])


def _rows(srv):
    rows = []
    for path in Path(srv.audit.root).rglob("actions.jsonl"):
        rows.extend(
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    return rows


# =========================================================================
# Occlusion geometry + Z-order (pure)
# =========================================================================


def test_rects_intersect_needs_shared_interior():
    assert cb.rects_intersect([0, 0, 10, 10], [5, 5, 15, 15])
    assert not cb.rects_intersect([0, 0, 10, 10], [10, 0, 20, 10]), "touching edges do not overlap"
    assert not cb.rects_intersect([0, 0, 10, 10], [20, 20, 30, 30])
    assert not cb.rects_intersect([10, 10, 10, 20], [0, 0, 50, 50]), "degenerate rect never covers"


def test_find_occluders_only_counts_higher_visible_non_own_windows():
    target_rect = [0, 0, 200, 200]
    z = [
        {"hwnd": 1, "rect": [50, 50, 100, 100], "visible": True},           # above, intersects
        {"hwnd": 2, "rect": [300, 300, 400, 400], "visible": True},         # above, no overlap
        {"hwnd": 3, "rect": [0, 0, 200, 200], "visible": True, "minimized": True},
        {"hwnd": 4, "rect": [0, 0, 200, 200], "visible": False},
        {"hwnd": 5, "rect": [0, 0, 200, 200], "visible": True},             # our own overlay
        {"hwnd": 7, "rect": [0, 0, 200, 200], "visible": True, "cloaked": True},
        {"hwnd": 100, "rect": target_rect, "visible": True},                # target
        {"hwnd": 6, "rect": [0, 0, 200, 200], "visible": True},             # BELOW the target
    ]
    res = cb.find_occluders(100, target_rect, z, own_hwnds={5})
    assert res["target_found"] is True and res["target_visible"] is True
    assert [o["hwnd"] for o in res["occluders"]] == [1]
    expected_fraction = round(50 * 50 / 40000, 4)
    assert res["occluders"][0]["occluded_fraction"] == expected_fraction
    assert res["occluded_fraction"] == expected_fraction

    # target topmost -> occlusion free
    free = cb.find_occluders(
        100, target_rect, [{"hwnd": 100, "rect": target_rect, "visible": True},
                           {"hwnd": 1, "rect": [0, 0, 200, 200], "visible": True}],
    )
    assert free["target_found"] is True and free["target_visible"] is True
    assert free["occluders"] == [] and free["occluded_fraction"] == 0.0

    # target absent from the Z-order is NOT "free" (nothing was proven)
    missing = cb.find_occluders(999, target_rect, z)
    assert missing["target_found"] is False

    # a hidden/minimized target cannot be proven on-screen either
    hidden = cb.find_occluders(
        100, target_rect, [{"hwnd": 100, "rect": target_rect, "visible": False}]
    )
    assert hidden["target_found"] is True and hidden["target_visible"] is False


def test_maximised_window_real_desktop_geometry_is_not_a_false_occlusion():
    # Real Windows 11 geometry: maximised window visible frame [0,0,1920,1020],
    # two 1x1 explorer helper windows, a cloaked full-screen TextInputHost, and
    # the taskbar touching the bottom edge.
    visible_target = [0, 0, 1920, 1020]
    z = [
        {"hwnd": 1, "rect": [0, 0, 1, 1], "visible": True, "class": "ApplicationFrameWindow"},
        {"hwnd": 2, "rect": [0, 0, 1, 1], "visible": True, "class": "ApplicationFrameWindow"},
        {"hwnd": 3, "rect": [0, 0, 1920, 1080], "visible": True,
         "class": "ApplicationFrameWindow", "cloaked": True},
        {"hwnd": 4, "rect": [0, 1020, 1920, 1080], "visible": True, "class": "Shell_TrayWnd"},
        {"hwnd": 100, "rect": visible_target, "visible": True, "class": "Chrome_WidgetWin_1"},
    ]
    res = cb.find_occluders(100, visible_target, z)
    assert res["target_found"] is True and res["target_visible"] is True
    assert res["occluders"] == [], "helpers / cloaked host / taskbar are not occluders"
    assert res["occluded_fraction"] == 0.0

    # old GetWindowRect geometry (invisible DWM border) overhangs a non-shell
    # window by 9px -> fraction ~0.0086 stays below OCCLUSION_MIN_FRACTION
    old_rect = [-9, -9, 1929, 1029]
    overhang = [
        {"hwnd": 5, "rect": [0, 1020, 1920, 1080], "visible": True, "class": "SomeFloatingApp"},
        {"hwnd": 100, "rect": old_rect, "visible": True},
    ]
    res2 = cb.find_occluders(100, old_rect, overhang)
    assert res2["occluders"] == []
    assert 0 < res2["occluded_fraction"] < cb.OCCLUSION_MIN_FRACTION


def test_occlusion_thresholds_edges_cloaked_and_shell_classes():
    # 1000x1000 target (area 1,000,000); 40x500 overlap = exactly 2.00%
    target = [0, 0, 1000, 1000]
    at_cut = cb.find_occluders(
        100, target,
        [{"hwnd": 1, "rect": [0, 0, 40, 500], "visible": True},
         {"hwnd": 100, "rect": target, "visible": True}],
    )
    assert [o["hwnd"] for o in at_cut["occluders"]] == [1]
    assert at_cut["occluders"][0]["occluded_fraction"] == 0.02

    # 40x400 overlap = 1.60% < cut -> recorded in fraction, not an occluder
    below = cb.find_occluders(
        100, target,
        [{"hwnd": 1, "rect": [0, 0, 40, 400], "visible": True},
         {"hwnd": 100, "rect": target, "visible": True}],
    )
    assert below["occluders"] == [] and below["occluded_fraction"] == 0.016

    # a tiny (<32px edge) window is ignored even at 20% coverage
    small = [0, 0, 100, 100]
    tiny = cb.find_occluders(
        100, small,
        [{"hwnd": 1, "rect": [0, 0, 20, 100], "visible": True},
         {"hwnd": 100, "rect": small, "visible": True}],
    )
    assert tiny["occluders"] == [] and tiny["occluded_fraction"] == 0.2

    # shell classes are never occluders, even at 100% coverage
    for cls in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"):
        res = cb.find_occluders(
            100, target,
            [{"hwnd": 1, "rect": target, "visible": True, "class": cls},
             {"hwnd": 100, "rect": target, "visible": True}],
        )
        assert res["occluders"] == [], cls
    cover = cb.find_occluders(
        100, target,
        [{"hwnd": 1, "rect": target, "visible": True, "class": "Notepad"},
         {"hwnd": 100, "rect": target, "visible": True}],
    )
    assert cover["occluders"][0]["hwnd"] == 1
    assert cover["occluders"][0]["class"] == "Notepad"
    assert cover["occluders"][0]["occluded_fraction"] == 1.0


def test_window_occlusion_reports_free_occluded_and_unknown(monkeypatch):
    rect = [0, 0, 200, 200]
    monkeypatch.setattr(
        cb, "enumerate_z_windows",
        lambda: [
            {"hwnd": 1, "rect": [50, 50, 150, 150], "visible": True, "process": "x.exe",
             "class": "App"},
            {"hwnd": 100, "rect": rect, "visible": True, "process": None, "class": "App"},
        ],
    )
    occluded = cb.window_occlusion(100, rect)
    assert occluded["occlusion_free"] is False and occluded["target_found"] is True
    assert occluded["target_visible"] is True
    assert occluded["occluded_by"][0]["hwnd"] == 1
    assert 0 < occluded["occluded_fraction"] <= 1.0

    monkeypatch.setattr(
        cb, "enumerate_z_windows",
        lambda: [{"hwnd": 100, "rect": rect, "visible": True, "process": None}],
    )
    free = cb.window_occlusion(100, rect)
    assert free["occlusion_free"] is True and free["occluded_by"] == []
    assert free["occluded_fraction"] == 0.0

    def boom():
        raise RuntimeError("enum broke")

    monkeypatch.setattr(cb, "enumerate_z_windows", boom)
    unknown = cb.window_occlusion(100, rect)
    assert unknown["occlusion_free"] is None, "an enumeration failure is unknown, never free"
    assert "enum broke" in unknown["error"]
    assert unknown["target_visible"] is None


def test_window_occlusion_target_missing_or_hidden_is_none_not_false(monkeypatch):
    rect = [0, 0, 200, 200]
    monkeypatch.setattr(
        cb, "enumerate_z_windows",
        lambda: [{"hwnd": 1, "rect": [0, 0, 200, 200], "visible": True, "class": "App"}],
    )
    missing = cb.window_occlusion(999, rect)
    assert missing["target_found"] is False
    assert missing["target_visible"] is False
    assert missing["occlusion_free"] is None, "absent from Z-order is unknown, not occluded"
    assert missing["error"] == "target-not-in-z-order"

    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [])
    empty = cb.window_occlusion(999, rect)
    assert empty["occlusion_free"] is None
    assert empty["error"] == "target-not-in-z-order"

    monkeypatch.setattr(
        cb, "enumerate_z_windows",
        lambda: [{"hwnd": 100, "rect": rect, "visible": False}],
    )
    hidden = cb.window_occlusion(100, rect)
    assert hidden["target_found"] is True
    assert hidden["target_visible"] is False
    assert hidden["occlusion_free"] is None
    assert hidden["error"] == "target-not-visible"


# =========================================================================
# PrintWindow: flags ladder, blank rejection, worker timeout/quarantine
# =========================================================================


def test_print_window_attempt_tries_flags_0_then_renderfullcontent(monkeypatch):
    calls = []
    good = Image.new("RGB", (40, 30), (10, 20, 30))

    def fake(hwnd, flags):
        calls.append((int(hwnd), flags))
        if flags == 0:
            return None, "printwindow-returned-0", None
        return good, None, (7, 8)

    monkeypatch.setattr(cb, "_print_window_pixels", fake)
    worker = cb.PrintWindowWorker(timeout_ms=500)
    try:
        out = cb.print_window_attempt(222, worker=worker)
    finally:
        worker.close()
    assert calls == [(222, 0), (222, 2)]
    assert out["image"] is good and out["flags"] == 2
    assert out["left"] == 7 and out["top"] == 8
    assert out["failed"] is None


def test_print_window_attempt_never_returns_blank_bitmaps(monkeypatch):
    white = Image.new("RGB", (20, 20), (255, 255, 255))
    black = Image.new("RGB", (20, 20), (0, 0, 0))
    seq = {0: (white, None, (0, 0)), 2: (black, None, (0, 0))}
    monkeypatch.setattr(cb, "_print_window_pixels", lambda hwnd, flags: seq[flags])
    assert cb.blank_reason(white) == "all-white"
    assert cb.blank_reason(black) == "all-black"
    assert cb.blank_reason(Image.new("RGB", (20, 20), (90, 120, 40))) is None

    worker = cb.PrintWindowWorker(timeout_ms=500)
    try:
        out = cb.print_window_attempt(222, worker=worker)
    finally:
        worker.close()
    assert out["image"] is None, "an all-white/all-black bitmap is never window content"
    assert out["failed"] == "flags0:all-white;flags2:all-black"


def test_print_window_worker_timeout_quarantines_the_thread():
    worker = cb.PrintWindowWorker(timeout_ms=30)
    started = threading.Event()
    ids = []

    def slow():
        ids.append(threading.get_ident())
        started.set()
        time.sleep(0.2)
        return "late"

    try:
        with pytest.raises(cb.PrintWindowTimeout):
            worker.submit(slow, timeout_s=0.03)
        assert worker.quarantined == 1
        assert started.wait(1.0), "the slow job did run on the worker thread"
        fresh_id = worker.submit(lambda: threading.get_ident(), timeout_s=0.5)
        assert fresh_id != ids[0], "a timed-out worker thread is never reused"
        assert worker.submit(lambda: "ok", timeout_s=0.5) == "ok"
    finally:
        worker.close()


def test_print_window_timeout_stops_the_second_flag_and_reports(monkeypatch):
    calls = []

    def fake(hwnd, flags):
        calls.append(flags)
        time.sleep(0.2)
        return None, "late", None

    monkeypatch.setattr(cb, "_print_window_pixels", fake)
    worker = cb.PrintWindowWorker(timeout_ms=40)
    try:
        out = cb.print_window_attempt(222, worker=worker)
    finally:
        worker.close()
    assert calls == [0], "a wedged GDI call is not retried on another flag"
    assert out["image"] is None
    assert out["failed"] == "flags0:timeout"


# =========================================================================
# screenshot: coord_map + window capture backend fields
# =========================================================================


def test_screenshot_coord_map_null_attachment_without_an_image(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    plain = _body(srv.call_tool("screenshot", {}))
    cmap = plain["coord_map"]
    assert cmap["space"] == "capture-pixels"
    assert cmap["origin"] == [10, 20] and cmap["capture_size"] == [800, 600]
    assert cmap["attached_image_size"] is None
    assert cmap["attached_to_capture_scale"] is None
    assert "screen_x = origin_x" in cmap["formula"]
    assert "occlusion_free" not in plain and "capture_backend" not in plain

    attached = _body(srv.call_tool("screenshot", {"include_image": True, "max_width": 400}))
    cmap2 = attached["coord_map"]
    assert attached["image"]["width"] == 400 and attached["image"]["height"] == 300
    assert cmap2["attached_image_size"] == [400, 300]
    assert cmap2["attached_to_capture_scale"] == [2.0, 2.0]
    srv.call_tool("stop", {})

    # attachment refused by the budget -> still null, never a fabricated scale
    srv2 = _make_server(tmp_path, monkeypatch, image_ledger=ImageLedger(budget_bytes=1))
    srv2.call_tool("start", {})
    skipped = _body(srv2.call_tool("screenshot", {"include_image": True}))
    assert skipped["image_omitted_reason"] == "budget"
    assert skipped["coord_map"]["attached_image_size"] is None
    assert skipped["coord_map"]["attached_to_capture_scale"] is None
    srv2.call_tool("stop", {})


def test_screenshot_window_auto_uses_screen_crop_when_unoccluded(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [dict(TARGET_Z)])
    monkeypatch.setattr(
        cb, "print_window_attempt",
        lambda *a, **k: pytest.fail("an unoccluded auto screenshot must not probe PrintWindow"),
    )
    body = _body(srv.call_tool("screenshot", {"window": "Target", "include_image": True, "max_width": 400}))
    assert body["capture_backend"] == "screen-crop"
    assert body["occlusion_free"] is True
    assert body["pixel_evidence_valid"] is True
    assert "capture_contaminated" not in body
    assert "print_window_failed" not in body
    assert body["coord_map"]["origin"] == [10, 20]
    assert body["coord_map"]["capture_size"] == [800, 600]
    assert body["coord_map"]["attached_image_size"] == [400, 300]
    srv.call_tool("stop", {})


def test_screenshot_window_auto_uses_print_window_when_occluded(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [dict(OCCLUDER_Z), dict(TARGET_Z)])
    printed = Image.new("RGB", (800, 600), (180, 90, 40))
    seen = {}

    def fake_print(hwnd, **kwargs):
        seen["hwnd"] = hwnd
        return {"image": printed, "flags": 2, "left": 10, "top": 20, "failed": None, "duration_ms": 4}

    monkeypatch.setattr(cb, "print_window_attempt", fake_print)
    body = _body(srv.call_tool("screenshot", {"window": "Target", "include_image": True, "max_width": 400}))
    assert seen["hwnd"] == 222
    assert body["capture_backend"] == "print-window"
    assert body["occlusion_free"] is False
    assert body["pixel_evidence_valid"] is True, "window-level capture is valid even when occluded"
    assert "capture_contaminated" not in body
    assert body["occluded_by"][0]["hwnd"] == 111
    assert body["rect"] == [10, 20, 810, 620]
    assert len(body["sha1"]) == 40
    assert body["image"]["width"] == 400
    assert body["coord_map"]["origin"] == [10, 20]
    assert body["coord_map"]["capture_size"] == [800, 600]
    srv.call_tool("stop", {})


def test_screenshot_print_window_failure_falls_back_with_fields(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [dict(OCCLUDER_Z), dict(TARGET_Z)])
    monkeypatch.setattr(
        cb, "print_window_attempt",
        lambda hwnd, **k: {"image": None, "flags": None, "left": 0, "top": 0,
                           "failed": "flags0:all-white;flags2:all-white", "duration_ms": 3},
    )
    body = _body(srv.call_tool("screenshot", {"window": "Target"}))
    assert body["capture_backend"] == "screen-crop"
    assert body["occlusion_free"] is False
    assert body["pixel_evidence_valid"] is False
    assert body["print_window_failed"] == "flags0:all-white;flags2:all-white"
    assert body["capture_contaminated"] is True
    assert body["capture_reason"] == "occluded-target-window"
    assert "print-window" in body["capture_note"]

    # print-window without a window target is an argument error, not a screen grab
    with pytest.raises(ToolFailure) as err:
        srv.call_tool("screenshot", {"capture_backend": "print-window"})
    assert "window" in str(err.value)
    srv.call_tool("stop", {})


# =========================================================================
# _mutate: verdict consistency with occlusion
# =========================================================================


def test_occluded_window_target_makes_the_mutation_verdict_contaminated(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [dict(OCCLUDER_Z), dict(TARGET_Z)])
    clicked = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicked.append(a))
    body = _body(srv.call_tool("click", {"x": 50, "y": 60, "window": "Target", "settle_ms": 0}))
    assert clicked and clicked[0][:2] == (50, 60), "the click itself was still injected"
    assert body["verdict"] == "capture-contaminated"
    assert body["capture_reason"] == "occluded-target-window"
    assert body["pixel_evidence_valid"] is False
    assert body["occlusion_free"] is False
    assert body["capture_backend"] == "screen-crop"
    assert body["changed_pixels_pct"] is None
    assert body["occluded_by"][0]["hwnd"] == 111
    assert "print-window" in body["hint"]
    assert body["budget"]["used"] == 1
    srv.call_tool("stop", {})


def test_unknown_occlusion_never_claims_pixel_evidence(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})

    def boom():
        raise RuntimeError("enum broke")

    monkeypatch.setattr(cb, "enumerate_z_windows", boom)
    monkeypatch.setattr(
        cb, "print_window_attempt",
        lambda hwnd, **k: {"image": None, "flags": None, "left": 0, "top": 0,
                           "failed": "flags0:timeout", "duration_ms": 1},
    )
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: None)
    body = _body(srv.call_tool("click", {"x": 5, "y": 5, "window": "Target", "settle_ms": 0}))
    assert body["occlusion_free"] is None
    assert body["pixel_evidence_valid"] is False
    assert body["verdict"] == "capture-contaminated"
    assert body["capture_reason"] == "occlusion-unknown"
    shot = _body(srv.call_tool("screenshot", {"window": "Target"}))
    assert shot["occlusion_free"] is None
    assert shot["pixel_evidence_valid"] is None, "unknown occlusion is neither valid nor invalid"
    srv.call_tool("stop", {})


def test_own_overlay_above_the_target_is_not_an_occluder(tmp_path, monkeypatch):
    class Overlay:
        window_handles = [4242]

    srv = _make_server(tmp_path, monkeypatch, indicator=Overlay())
    srv.call_tool("start", {})
    overlay_z = {
        "hwnd": 4242, "rect": [0, 0, 500, 400], "visible": True,
        "minimized": False, "process": "python.exe",
    }
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [overlay_z, dict(TARGET_Z)])
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: None)
    body = _body(srv.call_tool("click", {"x": 50, "y": 60, "window": "Target", "settle_ms": 0}))
    assert body["occlusion_free"] is True
    assert body["pixel_evidence_valid"] is True
    assert body["verdict"] == "no-observable-change"
    assert body["capture_contaminated"] is False
    srv.call_tool("stop", {})


# =========================================================================
# coord_space: 'image' mapping + 'coord-basis-missing'
# =========================================================================


def test_coord_space_image_maps_from_the_last_attached_full_screenshot(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    shot = _body(srv.call_tool("screenshot", {"include_image": True, "max_width": 400}))
    assert shot["coord_map"]["attached_image_size"] == [400, 300]
    clicked = []
    monkeypatch.setattr(input_mod, "click", lambda x, y, *a, **k: clicked.append((x, y)))
    body = _body(srv.call_tool("click", {"x": 10, "y": 5, "coord_space": "image", "settle_ms": 0}))
    # origin [10,20], scale 2 -> 10 + 10*2 = 30, 20 + 5*2 = 30
    assert clicked == [(30, 30)]
    assert body["coord_mapping"]["used_from_sha1"] == shot["sha1"]
    assert body["coord_mapping"]["image_size"] == [400, 300]
    assert body["coord_mapping"]["mapped_xy"] == [30, 30]
    assert body["args_echo"]["x"] == 30 and body["args_echo"]["coord_space"] == "image"
    srv.call_tool("stop", {})


def test_coord_space_image_window_basis_maps_drag_from_to_and_path(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [dict(TARGET_Z)])
    shot = _body(srv.call_tool("screenshot", {"window": "Target", "include_image": True, "max_width": 400}))
    assert shot["coord_map"]["origin"] == [10, 20]
    assert shot["coord_map"]["attached_image_size"] == [400, 300]
    calls = []

    def fake_drag(frm, to, duration_ms=300, button="left", path=None, should_stop=None):
        calls.append((frm, to, duration_ms, button, path))

    monkeypatch.setattr(input_mod, "drag", fake_drag)
    body = _body(
        srv.call_tool(
            "drag",
            {
                "window": "Target",
                "from": [5, 5],
                "to": [10, 10],
                "path": [[7, 7]],
                "coord_space": "image",
                "settle_ms": 0,
            },
        )
    )
    assert calls == [((20, 30), (30, 40), 300, "left", [(24, 34)])]
    mapping = body["coord_mapping"]
    assert mapping["used_from_sha1"] == shot["sha1"]
    assert mapping["image_size"] == [400, 300]
    assert mapping["mapped_xy"] == [20, 30]
    assert mapping["mapped_from"] == [20, 30]
    assert mapping["mapped_to"] == [30, 40]
    assert mapping["mapped_path"] == [[24, 34]]
    assert body["args_echo"]["from"] == [20, 30] and body["args_echo"]["to"] == [30, 40]
    srv.call_tool("stop", {})


def test_coord_space_image_applies_to_scroll_and_move(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    _body(srv.call_tool("screenshot", {"include_image": True, "max_width": 400}))
    scrolls = []
    moves = []
    monkeypatch.setattr(
        input_mod, "scroll",
        lambda x, y, delta, horizontal=False: scrolls.append((x, y, delta, horizontal)),
    )
    monkeypatch.setattr(input_mod, "move_to", lambda x, y: moves.append((x, y)))
    monkeypatch.setattr(input_mod, "cursor_pos", lambda: {"x": 1, "y": 2})
    moved = _body(srv.call_tool("move", {"x": 5, "y": 6, "coord_space": "image"}))
    assert moves == [(20, 32)]
    assert moved["coord_mapping"]["mapped_xy"] == [20, 32]
    scrolled = _body(
        srv.call_tool(
            "scroll", {"x": 5, "y": 6, "delta": 120, "coord_space": "image", "settle_ms": 0}
        )
    )
    assert scrolls == [(20, 32, 120, False)]
    assert scrolled["coord_mapping"]["mapped_xy"] == [20, 32]
    srv.call_tool("stop", {})


def test_coord_space_image_without_a_basis_refuses_before_focus_or_injection(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    focused = []
    clicked = []
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: focused.append(int(hwnd)) or True)
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicked.append(a))
    body = _body(
        srv.call_tool("click", {"x": 10, "y": 10, "window": "Target", "coord_space": "image"})
    )
    assert body["ok"] is False and body["refused"] == "coord-basis-missing"
    assert "verdict" not in body
    assert "screenshot" in body["hint"]
    assert focused == [] and clicked == [], "a missing basis must not focus or inject"
    assert srv.budget.used == 0
    rows = _rows(srv)
    assert rows[-1]["action"] == "click" and rows[-1]["refused"] == "coord-basis-missing"
    srv.call_tool("stop", {})


def test_inspect_attached_image_records_the_window_coord_basis(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    raw_nodes = [
        {"runtime_id": [1, 2], "control_type": 50032, "name": "Target", "automation_id": "win",
         "class": "Notepad", "rect": [10, 20, 410, 320], "patterns": [], "sibling_index": 0,
         "is_password": False},
    ]
    payload = uia_mod.inspect_from_raw(raw_nodes, root_hwnd=222, ref_map=srv._uia_refs)
    monkeypatch.setattr(uia_mod, "inspect_window", lambda window_info, **kwargs: dict(payload))
    inspected = _body(srv.call_tool("inspect", {"include_image": True, "max_width": 400}))
    assert inspected["coord_map"]["attached_image_size"] == [400, 300]
    assert inspected["sha1"]
    clicked = []
    monkeypatch.setattr(input_mod, "click", lambda x, y, *a, **k: clicked.append((x, y)))
    body = _body(
        srv.call_tool(
            "click", {"x": 5, "y": 5, "window": "Target", "coord_space": "image", "settle_ms": 0}
        )
    )
    assert clicked == [(20, 30)]
    assert body["coord_mapping"]["used_from_sha1"] == inspected["sha1"]
    assert body["coord_mapping"]["mapped_xy"] == [20, 30]
    srv.call_tool("stop", {})


def test_coord_bases_are_session_scoped_and_region_shots_do_not_claim_full(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    region_shot = _body(
        srv.call_tool("screenshot", {"region": [0, 0, 100, 100], "include_image": True})
    )
    assert region_shot["image"] is not None
    assert srv._coord_bases.get("full") is None, "a region crop is not the full-screen basis"
    assert len(srv._coord_bases) == 0

    _body(srv.call_tool("screenshot", {"include_image": True, "max_width": 400}))
    assert srv._coord_bases.get("full") is not None
    srv.call_tool("stop", {})
    srv.call_tool("start", {})
    assert len(srv._coord_bases) == 0, "a new session starts with no image basis"
    srv._coord_bases.record("full", origin=[0, 0], capture_size=[10, 10], image_size=[5, 5], sha1="x")
    srv.shutdown()
    assert len(srv._coord_bases) == 0


# =========================================================================
# drag path
# =========================================================================


def test_drag_path_schema_limit_and_polyline_spacing():
    schema = next(t for t in TOOL_SPECS if t["name"] == "drag")["inputSchema"]
    assert schema["properties"]["path"]["maxItems"] == 64
    assert schema["properties"]["coord_space"]["enum"] == ["capture", "image"]
    assert validate(schema, {"from": [0, 0], "to": [10, 10], "path": [[1, 1]] * 65})
    assert validate(schema, {"from": [0, 0], "to": [10, 10], "path": [[1, 1]] * 64}) == []

    # an OFF-LINE waypoint: ignoring `path` would produce a straight y==0 line
    points = input_mod.drag_points((0, 0), (100, 0), path=[(50, 40)], duration_ms=300)
    assert len(points) == 20, "duration 300 keeps the 20-step ladder"
    assert points[-1] == (100, 0)
    assert max(y for _, y in points) == 40, "the route actually passes the waypoint"
    assert points[9] == (50, 40), "step 10 (half the polyline) lands on the waypoint"
    assert all(points[i][0] <= points[i + 1][0] for i in range(len(points) - 1))

    straight = input_mod.drag_points((0, 0), (10, 10), duration_ms=50)
    assert len(straight) == 4 and straight[-1] == (10, 10)
    with pytest.raises(ValueError):
        input_mod.drag_points((0, 0), (10, 10), path=[[1, 1]] * 65)


def test_drag_dispatch_forwards_path_only_when_it_is_given(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    calls = []

    def fake_drag(frm, to, duration_ms=300, button="left", path=None, should_stop=None):
        calls.append((frm, to, duration_ms, button, path))

    monkeypatch.setattr(input_mod, "drag", fake_drag)
    plain = _body(srv.call_tool("drag", {"from": [1, 2], "to": [3, 4], "duration_ms": 50, "button": "right"}))
    assert calls[-1] == ((1, 2), (3, 4), 50, "right", None)
    with_path = _body(
        srv.call_tool(
            "drag",
            {"from": [1, 2], "to": [3, 4], "path": [[2, 3]], "duration_ms": 50, "settle_ms": 0},
        )
    )
    assert calls[-1] == ((1, 2), (3, 4), 50, "left", [(2, 3)])
    assert with_path["args_echo"]["path"] == [[2, 3]]
    assert "path" not in plain["args_echo"]
    srv.call_tool("stop", {})


# =========================================================================
# P1-B fix pack: occlusion truth, dry_run coord mapping, basis fallbacks
# =========================================================================


def test_screenshot_hidden_target_auto_tries_print_window_then_reports_not_visible(
    tmp_path, monkeypatch
):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    hidden_z = {
        "hwnd": 222, "rect": [10, 20, 810, 620], "visible": False,
        "minimized": False, "class": "Notepad", "process": None,
    }
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [hidden_z])
    printed = Image.new("RGB", (800, 600), (90, 120, 150))
    called = []
    monkeypatch.setattr(
        cb, "print_window_attempt",
        lambda hwnd, **k: called.append(hwnd) or {
            "image": printed, "flags": 0, "left": 10, "top": 20, "failed": None, "duration_ms": 2
        },
    )
    body = _body(srv.call_tool("screenshot", {"window": "Target"}))
    assert called == [222], "auto still tries PrintWindow when the target is hidden/minimized"
    assert body["capture_backend"] == "print-window"
    assert body["occlusion_free"] is None
    assert body["target_visible"] is False
    assert body["pixel_evidence_valid"] is True
    assert "capture_contaminated" not in body

    monkeypatch.setattr(
        cb, "print_window_attempt",
        lambda hwnd, **k: {"image": None, "flags": None, "left": 0, "top": 0,
                           "failed": "flags0:all-black;flags2:all-black", "duration_ms": 2},
    )
    fallback = _body(srv.call_tool("screenshot", {"window": "Target"}))
    assert fallback["capture_backend"] == "screen-crop"
    assert fallback["occlusion_free"] is None
    assert fallback["target_visible"] is False
    assert fallback["pixel_evidence_valid"] is False
    assert fallback["capture_contaminated"] is True
    assert fallback["capture_reason"] == "target-not-visible"
    assert ("不可见" in fallback["capture_note"]) or ("最小化" in fallback["capture_note"])
    srv.call_tool("stop", {})


def test_mutate_hidden_target_reports_target_not_visible_and_enumerates_once(
    tmp_path, monkeypatch
):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    hidden_z = {
        "hwnd": 222, "rect": [10, 20, 810, 620], "visible": False,
        "minimized": False, "class": "Notepad", "process": None,
    }
    calls = []
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: calls.append(1) or [hidden_z])
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: None)
    body = _body(srv.call_tool("click", {"x": 5, "y": 5, "window": "Target", "settle_ms": 0}))
    assert body["verdict"] == "capture-contaminated"
    assert body["capture_reason"] == "target-not-visible"
    assert body["occlusion_free"] is None
    assert body["target_visible"] is False
    assert body["pixel_evidence_valid"] is False
    assert ("不可见" in body["hint"]) or ("最小化" in body["hint"])
    assert len(calls) == 1, "one Z-order snapshot per action, not one per frame"
    srv.call_tool("stop", {})


def test_maximised_window_screenshot_and_mutate_are_not_occluded(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    visible_target = [0, 0, 1920, 1020]
    monkeypatch.setattr(cb, "visible_window_rect", lambda hwnd: list(visible_target))
    z = [
        {"hwnd": 1, "rect": [0, 0, 1, 1], "visible": True, "class": "ApplicationFrameWindow"},
        {"hwnd": 3, "rect": [0, 0, 1920, 1080], "visible": True,
         "class": "ApplicationFrameWindow", "cloaked": True},
        {"hwnd": 4, "rect": [0, 1020, 1920, 1080], "visible": True, "class": "Shell_TrayWnd"},
        {"hwnd": 222, "rect": visible_target, "visible": True, "class": "Chrome_WidgetWin_1",
         "process": None},
    ]
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: z)
    monkeypatch.setattr(
        cb, "print_window_attempt",
        lambda *a, **k: pytest.fail("an unoccluded maximised target must not probe PrintWindow"),
    )
    shot = _body(srv.call_tool("screenshot", {"window": "Target"}))
    assert shot["capture_backend"] == "screen-crop"
    assert shot["occlusion_free"] is True
    assert shot["pixel_evidence_valid"] is True
    assert shot["occluded_fraction"] == 0.0
    assert "capture_contaminated" not in shot
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: None)
    body = _body(srv.call_tool("click", {"x": 5, "y": 5, "window": "Target", "settle_ms": 0}))
    assert body["occlusion_free"] is True
    assert body["pixel_evidence_valid"] is True
    assert body["verdict"] == "no-observable-change"
    srv.call_tool("stop", {})


def test_dry_run_coord_space_image_maps_with_basis_and_refuses_without(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    refused = _body(
        srv.call_tool("click", {"x": 1, "y": 2, "coord_space": "image", "dry_run": True})
    )
    assert refused["ok"] is False and refused["refused"] == "coord-basis-missing"
    assert "verdict" not in refused
    assert srv.budget.used == 0

    shot = _body(srv.call_tool("screenshot", {"include_image": True, "max_width": 400}))
    mapped = _body(
        srv.call_tool("click", {"x": 10, "y": 5, "coord_space": "image", "dry_run": True})
    )
    assert mapped["dry_run"] is True
    assert mapped["args_echo"]["x"] == 30 and mapped["args_echo"]["y"] == 30
    assert mapped["would_do"]["params"]["x"] == 30
    assert mapped["coord_mapping"]["mapped_xy"] == [30, 30]
    assert mapped["coord_mapping"]["used_from_sha1"] == shot["sha1"]
    assert srv.budget.used == 0, "dry run never charges"

    srv._coord_bases.record(
        "hwnd:222", origin=[10, 20], capture_size=[800, 600], image_size=[400, 300], sha1="win-sha"
    )
    win_body = _body(
        srv.call_tool(
            "click",
            {"x": 5, "y": 5, "window": "Target", "coord_space": "image", "dry_run": True},
        )
    )
    assert win_body["coord_mapping"]["used_from_sha1"] == "win-sha"
    assert win_body["args_echo"]["x"] == 20 and win_body["args_echo"]["y"] == 30

    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [])
    ghost = _body(
        srv.call_tool(
            "move", {"x": 5, "y": 5, "window": "Ghost", "coord_space": "image", "dry_run": True}
        )
    )
    assert ghost["ok"] is False and ghost["refused"] == "coord-basis-missing"
    srv.call_tool("stop", {})


def test_move_coord_space_image_window_lookup_failure_does_not_fall_back_to_full(
    tmp_path, monkeypatch
):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    _body(srv.call_tool("screenshot", {"include_image": True, "max_width": 400}))
    assert srv._coord_bases.get("full") is not None
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [])
    moves = []
    monkeypatch.setattr(input_mod, "move_to", lambda x, y: moves.append((x, y)))
    body = _body(
        srv.call_tool("move", {"x": 5, "y": 6, "window": "Ghost", "coord_space": "image"})
    )
    assert body["ok"] is False and body["refused"] == "coord-basis-missing"
    assert moves == [], "a failed window lookup must not silently use the full-screen basis"
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_display_basis_records_full_when_virtual_and_full_lookup_falls_back(
    tmp_path, monkeypatch
):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(capture_mod, "monitors", lambda: [{"x": 0, "y": 0, "w": 800, "h": 600}])
    shot = _body(
        srv.call_tool("screenshot", {"display": 0, "include_image": True, "max_width": 400})
    )
    assert shot["coord_map"]["attached_image_size"] == [400, 300]
    assert srv._coord_bases.get("display:0") is not None
    assert srv._coord_bases.get("full") is not None, "display N == virtual screen also writes full"
    srv.call_tool("stop", {})

    srv2 = _make_server(tmp_path, monkeypatch)
    srv2.call_tool("start", {})
    srv2._coord_bases.record(
        "display:0", origin=[10, 20], capture_size=[800, 600], image_size=[400, 300], sha1="d0"
    )
    clicked = []
    monkeypatch.setattr(input_mod, "click", lambda x, y, *a, **k: clicked.append((x, y)))
    body = _body(srv2.call_tool("click", {"x": 5, "y": 5, "coord_space": "image", "settle_ms": 0}))
    assert clicked == [(20, 30)]
    assert body["coord_mapping"]["used_from_sha1"] == "d0"

    srv3 = _make_server(tmp_path, monkeypatch)
    srv3.call_tool("start", {})
    srv3._coord_bases.record(
        "display:1", origin=[0, 0], capture_size=[400, 300], image_size=[200, 150], sha1="d1"
    )
    clicked3 = []
    monkeypatch.setattr(input_mod, "click", lambda x, y, *a, **k: clicked3.append((x, y)))
    body3 = _body(srv3.call_tool("click", {"x": 10, "y": 10, "coord_space": "image", "settle_ms": 0}))
    assert clicked3 == [(20, 20)]
    assert body3["coord_mapping"]["used_from_sha1"] == "d1"

    srv3._coord_bases.record(
        "display:2", origin=[0, 0], capture_size=[100, 100], image_size=[100, 100], sha1="x2"
    )
    ambiguous = _body(
        srv3.call_tool("click", {"x": 1, "y": 1, "coord_space": "image", "settle_ms": 0})
    )
    assert ambiguous["refused"] == "coord-basis-missing"
    srv2.call_tool("stop", {})
    srv3.call_tool("stop", {})

    # display:0 + another display (no full) must NOT silently prefer display:0
    srv4 = _make_server(tmp_path, monkeypatch)
    srv4.call_tool("start", {})
    srv4._coord_bases.record(
        "display:0", origin=[0, 0], capture_size=[800, 600], image_size=[400, 300], sha1="d0"
    )
    srv4._coord_bases.record(
        "display:1", origin=[800, 0], capture_size=[800, 600], image_size=[400, 300], sha1="d1"
    )
    clicked4 = []
    monkeypatch.setattr(input_mod, "click", lambda x, y, *a, **k: clicked4.append((x, y)))
    refused = _body(
        srv4.call_tool("click", {"x": 5, "y": 5, "coord_space": "image", "settle_ms": 0})
    )
    assert refused["ok"] is False and refused["refused"] == "coord-basis-missing"
    assert clicked4 == [], "display:0 must not win over display:1 when several bases exist"
    srv4.call_tool("stop", {})


def test_mutate_audit_rows_carry_occlusion_backend_and_coord_mapping(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [dict(TARGET_Z)])
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: None)
    _body(srv.call_tool("click", {"x": 5, "y": 5, "window": "Target", "settle_ms": 0}))
    row = _rows(srv)[-1]
    assert row["capture_backend"] == "screen-crop"
    assert row["occlusion_free"] is True
    assert row["target_visible"] is True
    assert row["pixel_evidence_valid"] is True

    shot = _body(srv.call_tool("screenshot", {"include_image": True, "max_width": 400}))
    _body(srv.call_tool("click", {"x": 10, "y": 5, "coord_space": "image", "settle_ms": 0}))
    mapped = _rows(srv)[-1]
    assert mapped["args_echo"]["x"] == 30 and mapped["args_echo"]["y"] == 30
    assert mapped["args_echo"]["coord_mapping"]["mapped_xy"] == [30, 30]
    assert mapped["args_echo"]["coord_mapping"]["used_from_sha1"] == shot["sha1"]
    srv.call_tool("stop", {})


def test_inspect_image_reports_window_occlusion_fields(tmp_path, monkeypatch):
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    raw_nodes = [
        {"runtime_id": [1, 2], "control_type": 50032, "name": "Target", "automation_id": "win",
         "class": "Notepad", "rect": [10, 20, 810, 620], "patterns": [], "sibling_index": 0,
         "is_password": False},
    ]
    payload = uia_mod.inspect_from_raw(raw_nodes, root_hwnd=222, ref_map=srv._uia_refs)
    monkeypatch.setattr(uia_mod, "inspect_window", lambda window_info, **kwargs: dict(payload))
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [dict(TARGET_Z)])
    free = _body(srv.call_tool("inspect", {"include_image": True, "max_width": 400}))
    assert free["capture_backend"] == "screen-crop"
    assert free["occlusion_free"] is True
    assert free["target_visible"] is True
    assert free["occluded_fraction"] == 0.0
    assert "capture_contaminated" not in free

    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [dict(OCCLUDER_Z), dict(TARGET_Z)])
    occ = _body(srv.call_tool("inspect", {"include_image": True, "max_width": 400}))
    assert occ["occlusion_free"] is False
    assert occ["capture_contaminated"] is True
    assert occ["capture_reason"] == "occluded-target-window"
    assert occ["occluded_by"][0]["hwnd"] == 111
    inspect_rows = [r for r in _rows(srv) if r.get("action") == "inspect"]
    row = inspect_rows[-1]
    assert row["capture_backend"] == "screen-crop"
    assert row["occlusion_free"] is False
    assert row["target_visible"] is True
    srv.call_tool("stop", {})


def test_frame_with_pil_image_stays_hashable():
    img = Image.new("RGB", (4, 4), (1, 2, 3))
    frame = cb.frame_from_image(img, 5, 6)
    assert isinstance(hash(frame), int)
    assert frame.to_image().size == (4, 4)
    same = Frame(raw=frame.raw, width=4, height=4, left=5, top=6, sha1=frame.sha1)
    assert same == frame, "the unhashable PIL image is excluded from equality"


def test_print_window_worker_concurrent_timeouts_quarantine_one_generation():
    worker = cb.PrintWindowWorker(timeout_ms=50)
    errors = []

    def slow():
        time.sleep(0.4)
        return "late"

    def first():
        try:
            worker.submit(slow, timeout_s=0.15)
        except cb.PrintWindowTimeout as exc:
            errors.append(exc)

    def second():
        try:
            worker.submit(slow, timeout_s=0.35)
        except cb.PrintWindowTimeout as exc:
            errors.append(exc)

    try:
        t1 = threading.Thread(target=first)
        t2 = threading.Thread(target=second)
        t1.start()
        deadline = time.time() + 2.0
        while worker.requests < 1 and time.time() < deadline:
            time.sleep(0.001)
        t2.start()
        deadline = time.time() + 2.0
        while worker.requests < 2 and time.time() < deadline:
            time.sleep(0.001)
        t1.join(timeout=3.0)
        t2.join(timeout=3.0)
        assert len(errors) == 2
        assert worker.quarantined == 1, "the lagging timeout must not kill the fresh worker"
        assert worker.submit(lambda: "ok", timeout_s=0.5) == "ok"
    finally:
        worker.close()
