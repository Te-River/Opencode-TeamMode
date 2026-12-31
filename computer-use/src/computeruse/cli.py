"""`computeruse` entry point: run the MCP server, or run a self-test.

**Integration contract with the installer** (pinned by `tests/test_cli.py`):

* the config's `command` array is `[<absolute exe>]` (optionally with an
  explicit `--budget N`), so `--budget <int>` must be accepted, defaults to 0
  (unlimited), and is described in `--help`. `--shared` (or `CU_SHARED=1`)
  bypasses the cross-process controller lease;
* an unknown argument is a LOUD failure — argparse prints
  `unrecognized arguments: …` on **stderr** and exits 2. It is never ignored,
  because a typo'd flag that silently changes nothing is the failure mode this
  contract exists to prevent;
* in server mode **stdout carries JSON-RPC and nothing else**. `main()` grabs
  the real stdout buffer and rebinds `sys.stdout` to stderr *before*
  `server._ensure_runtime()`, so even a print from a dependency during start-up
  cannot corrupt the stream. Everything the server says goes to stderr or to
  the audit directory.

`--selftest` is what the installer calls after `uv tool install`: it prints the
version, the DPI state and the virtual-screen geometry in a form a shell script
can grep (`dpi_aware: true`), and it touches nothing — no mouse, no keyboard, no
capture unless `--capture-probe` is passed.  A pack that cannot even start on
this machine must fail here, before a config file is written.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time

from . import SERVER_NAME, __version__


def _versions() -> dict:
    import mss
    from PIL import __version__ as pillow_version

    return {"python": platform.python_version(), "mss": getattr(mss, "__version__", "unknown"), "pillow": pillow_version}


def _probe_na(reason: str, started: dict, **extra) -> dict:
    """A probe that cannot decide says so; it never guesses `true`."""
    result = {
        "verdict": "n/a",
        "decision": "n/a",
        "reason": reason,
        "excluded_from_capture": None,
        "positive_control": False,
        "enabled": bool(started.get("enabled")),
        "running": bool(started.get("running")),
        "mode": started.get("mode"),
        "capture_mode": started.get("capture_mode"),
        "capture_excluded": started.get("capture_excluded"),
        "affinity": started.get("affinity"),
        "monitor": started.get("monitor"),
        "work_area": started.get("work_area"),
        "overlaps_taskbar": started.get("overlaps_taskbar"),
        "taskbar_band_touched": started.get("taskbar_band_touched"),
        "frame_mode": started.get("frame_mode"),
        "taskbar_edge_px": started.get("taskbar_edge_px"),
        "taskbar_state": started.get("taskbar_state"),
        "visible": bool(started.get("visible")),
        "paint_error": started.get("paint_error"),
        "window_count": started.get("window_count"),
        "ambient_windows": started.get("ambient_windows"),
        "ambient_alpha_max": started.get("ambient_alpha_max"),
        "ambient_fps": started.get("ambient_fps"),
        "ambient_fps_target": started.get("ambient_fps_target"),
        "ambient_fps_actual": started.get("ambient_fps_actual"),
        "frame_ms_avg": started.get("frame_ms_avg"),
        "frame_ms_p95": started.get("frame_ms_p95"),
        "dropped_frames": started.get("dropped_frames"),
        "taskbar_lit": None,
        "ai_view_blue_pixels": None,
        "user_view_blue_pixels": None,
        "band_seen": None,
        "band_excluded": None,
        "error": started.get("error"),
    }
    result.update(extra)
    return result


def _set_display_affinity(hwnd: int, value: int) -> bool:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    return bool(user32.SetWindowDisplayAffinity(int(hwnd), int(value)))


def _rect_text(rect) -> str:
    return ",".join(str(int(v)) for v in rect) if rect else "None"


def run_indicator_probe(mode=None, sound=None) -> dict:
    """Show the indicator frame for ~1.5 s and MEASURE whether it can be captured.

    The decision has a positive control, because "the excluded frame shows no
    band" is also what a window that never painted looks like:

    1. the frame must be visible and ``paint_error`` must be null;
    2. in affinity mode EVERY window's affinity is temporarily turned OFF and the
       frame must then CONTAIN the band (otherwise the probe cannot see it at all);
    3. the affinity is restored (or, in hide mode, ``suspend_capture`` is used)
       and the next frame must NOT contain it.

    Only then is the answer ``true``; a visible leak is ``false``; anything the
    probe could not prove is ``n/a`` with its reason (exit 2).  The band diff is
    measured over the **rcWork** band inside the full-monitor frame.
    """
    from . import capture, dpi
    from .indicator import (
        EDGE_PX,
        WDA_EXCLUDEFROMCAPTURE,
        Indicator,
        blue_introduced,
        blue_stable_introduced,
        monitor_geometry_at,
        probe_band_present,
        probe_decision,
        rect_band_diff,
        taskbar_bands,
    )

    dpi.ensure_dpi_aware()
    # filter_mode="off": the indicator probe isolates the pulse indicator; the
    # session filter has its own --filter-probe.
    indicator = Indicator(mode=mode, sound=sound, panic_state=lambda: "ai", filter_mode="off")
    started = indicator.start()
    if not started.get("enabled") or not started.get("running"):
        reason = started.get("error") or (
            "indicator disabled" if not started.get("enabled") else "indicator thread did not start"
        )
        indicator.stop()
        return _probe_na(reason, started)

    geometry = monitor_geometry_at()
    if geometry is None:
        indicator.stop()
        return _probe_na("no-monitor", started)

    monitor, work = geometry["monitor"], geometry["work"]
    region = [monitor[0], monitor[1], monitor[2], monitor[3]]
    started_at = time.monotonic()
    seen = excluded = None
    suspend_ok = None
    restored = None
    try:
        before = capture.grab(region=region)
        indicator.pulse((work[0] + work[2]) // 2, (work[1] + work[3]) // 2)
        time.sleep(0.45)  # fade-in is <= 150 ms; sample once the breathing frame is up
        shown = indicator.snapshot()
        if not shown.get("visible"):
            return _probe_na("not-visible", shown)
        if shown.get("paint_error"):
            return _probe_na(f"paint-error: {shown['paint_error']}", shown)
        capture_mode = shown.get("capture_mode")

        if capture_mode == "affinity":
            handles = indicator.window_handles
            if not handles:
                return _probe_na("no-hwnd", shown)
            try:
                for hwnd in handles:
                    _set_display_affinity(hwnd, 0)  # positive control: let the frame see it
                time.sleep(0.05)
                seen = capture.grab(region=region)
            finally:
                restored = all(
                    [_set_display_affinity(hwnd, WDA_EXCLUDEFROMCAPTURE) for hwnd in handles]
                )
            if not restored:
                return _probe_na("affinity-restore-failed", shown)
            time.sleep(0.05)
            excluded = capture.grab(region=region)
            time.sleep(0.05)
            excluded_again = capture.grab(region=region)
        elif capture_mode == "hide":
            seen = capture.grab(region=region)  # no affinity: the live frame is the control
            suspend_ok = indicator.suspend_capture()
            try:
                excluded = capture.grab(region=region)
                time.sleep(0.05)
                excluded_again = capture.grab(region=region)
            finally:
                indicator.resume_capture()
        else:
            return _probe_na(f"capture-mode={capture_mode}", shown)

        frame_band = [0, 0, before.width, before.height]
        seen_diff = rect_band_diff(before.raw, seen.raw, before.width, before.height, frame_band, EDGE_PX)
        excluded_diff = rect_band_diff(
            before.raw, excluded.raw, before.width, before.height, frame_band, EDGE_PX
        )
        seen_visible = probe_band_present(seen_diff)
        excluded_visible = probe_band_present(excluded_diff, control=seen_diff)
        decision = probe_decision(seen_diff, excluded_diff, suspend_ok)
        ai_blue = blue_stable_introduced(
            before.raw, excluded.raw, excluded_again.raw, before.width, before.height
        )
        user_blue = blue_introduced(before.raw, seen.raw, before.width, before.height)
        taskbar_blue = 0
        for band in taskbar_bands(monitor, work):
            offset = (
                band[0] - monitor[0],
                band[1] - monitor[1],
                band[2] - monitor[0],
                band[3] - monitor[1],
            )
            taskbar_blue += blue_introduced(before.raw, seen.raw, before.width, before.height, offset)
        result = dict(shown)
        result.update(
            {
                "excluded_from_capture": (not excluded_visible) if seen_visible else None,
                "positive_control": seen_visible,
                "band_seen": seen_diff,
                "band_excluded": excluded_diff,
                "suspend_ok": suspend_ok,
                "affinity_restored": restored,
                "ai_view_blue_pixels": ai_blue,
                "user_view_blue_pixels": user_blue,
                "taskbar_lit": bool(taskbar_blue > 0),
                "error": shown.get("error"),
            }
        )
        if decision == "not-painted":
            result.update(
                verdict="n/a",
                reason="positive-control-not-painted",
                excluded_from_capture=None,
            )
        elif decision == "suspend-timeout":
            # The hide fallback failed to take the frame down, so the same failure
            # in server._shot would let the band into a screenshot.  That is a
            # false exclusion even if this particular frame looks clean.
            result.update(verdict="false", reason="suspend-timeout")
        elif decision == "leaked":
            result.update(verdict="false", reason="border-was-captured")
        else:
            result.update(verdict="true", reason=None)
        if ai_blue > 0:
            # The AI view must contain ZERO of our overlay.  A frame that still
            # shows a stable blue blob is a leak even when the border diff looked
            # quiet, so `true` may never be printed over it.
            result.update(verdict="false", reason="ai-view-contaminated", excluded_from_capture=False)
        result["decision"] = decision
        return result
    except Exception as exc:
        return _probe_na(f"{type(exc).__name__}: {exc}", started)
    finally:
        remaining = 1.5 - (time.monotonic() - started_at)
        if remaining > 0:
            time.sleep(remaining)  # keep the frame up for ~1.5 s in total
        indicator.stop()


def run_filter_probe(style=None, env=None) -> dict:
    """Show the session filter and MEASURE that AI captures stay clean.

    Exit-code contract matches --indicator-probe: 0 = true (excluded),
    1 = false (failed/leaked), 2 = n/a (not a Windows interactive desktop or
    CU_SCREEN_FILTER=off).
    """
    from . import dpi
    from .indicator import (
        IS_WINDOWS,
        SessionFilterBackend,
        interactive_desktop,
        resolve_filter_mode,
        resolve_filter_style,
    )

    resolved_style = resolve_filter_style(style, env)
    mode = resolve_filter_mode(None, env)
    base = {"style": resolved_style, "capture_mode": None, "probe": None, "reason": None}
    if not IS_WINDOWS:
        return dict(base, verdict="n/a", reason="not-windows")
    if mode == "off":
        return dict(base, verdict="n/a", reason="filter-off", capture_mode="off")
    # Any non-off mode on a non-interactive desktop is n/a (not a failure).
    if not interactive_desktop():
        return dict(base, verdict="n/a", reason="not-interactive-desktop", capture_mode="off")
    dpi.ensure_dpi_aware()
    backend = SessionFilterBackend(style=resolved_style, mode=mode, env=env, interactive=True)
    started = time.monotonic()
    try:
        result = backend.start_session_filter()
        probe = result.get("probe") or backend.status().get("probe") or {}
        ok = bool(result.get("ok")) and bool(result.get("enabled"))
        out = dict(base)
        out.update(
            verdict="true" if ok else "false",
            capture_mode=result.get("capture_mode") or probe.get("capture_mode"),
            probe=probe,
            reason=result.get("error") or probe.get("reason"),
            enabled=bool(result.get("enabled")),
            elapsed_s=round(time.monotonic() - started, 3),
        )
        return out
    except Exception as exc:
        # A crash on an interactive desktop is a FAILURE (exit 1), not n/a.
        return dict(base, verdict="false", reason=f"probe-threw: {type(exc).__name__}: {exc}")
    finally:
        try:
            backend.close()
        except Exception:
            pass


def _combine_exit(current: int, verdict) -> int:
    """Priority: a hard failure (1) always wins over n/a (2), which wins over ok (0)."""
    if verdict == "true":
        return current
    if verdict == "n/a":
        return current if current == 1 else 2
    return 1


def run_selftest(
    capture_probe: bool = False,
    indicator_probe: bool = False,
    indicator_mode: str | None = None,
    indicator_sound: str | None = None,
    filter_probe: bool = False,
    filter_style: str | None = None,
) -> tuple[dict, int]:
    from . import capture, dpi, uia as uia_mod

    report = dpi.dpi_report()
    versions = _versions()
    uia_info = uia_mod.availability_probe()
    payload: dict = {
        "server": SERVER_NAME,
        "version": __version__,
        "runtime": versions,
        "uia_available": uia_info["uia_available"],
        "uia_reason": uia_info["uia_reason"],
        "dpi_aware": report["dpi_aware"],
        "dpi_method": report["method"],
        "dpi_error": report["error"],
        "dpi": report["dpi"],
        "scale": report["scale"],
        "virtual_screen": None,
        "monitors": None,
        "capture": None,
        "indicator": None,
        "filter": None,
    }
    exit_code = 0 if report["dpi_aware"] else 1
    try:
        payload["virtual_screen"] = capture.virtual_screen()
        payload["monitors"] = capture.monitors()
    except Exception as exc:
        payload["screen_error"] = f"{type(exc).__name__}: {exc}"
        exit_code = 1
    if capture_probe:
        try:
            payload["capture"] = capture.probe()["capture"]
        except Exception as exc:
            payload["capture"] = {"error": f"{type(exc).__name__}: {exc}"}
            exit_code = 1
    if indicator_probe:
        try:
            payload["indicator"] = run_indicator_probe(mode=indicator_mode, sound=indicator_sound)
        except Exception as exc:
            payload["indicator"] = {
                "verdict": "n/a",
                "reason": f"probe-threw: {type(exc).__name__}: {exc}",
                "excluded_from_capture": None,
                "enabled": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
        exit_code = _combine_exit(exit_code, payload["indicator"].get("verdict"))
    if filter_probe:
        try:
            payload["filter"] = run_filter_probe(style=filter_style)
        except Exception as exc:
            payload["filter"] = {
                "verdict": "false",
                "reason": f"probe-threw: {type(exc).__name__}: {exc}",
                "capture_mode": None,
                "style": filter_style,
                "probe": None,
            }
        exit_code = _combine_exit(exit_code, payload["filter"].get("verdict"))
    return payload, exit_code


def _print_selftest_text(payload: dict) -> None:
    vs = payload.get("virtual_screen") or {}
    print(f"computeruse-selftest {payload['version']} ({SERVER_NAME})")
    print(f"python: {payload['runtime']['python']}")
    print(f"mss: {payload['runtime']['mss']}")
    print(f"pillow: {payload['runtime']['pillow']}")
    print(f"dpi_aware: {'true' if payload['dpi_aware'] else 'false'}")
    print(f"dpi_method: {payload['dpi_method']}")
    if payload.get("dpi_error"):
        print(f"dpi_error: {payload['dpi_error']}")
    print(f"dpi: {payload['dpi']}  scale: {payload['scale']}")
    if vs:
        print(f"virtual_screen: x={vs['x']} y={vs['y']} w={vs['w']} h={vs['h']}")
    else:
        print(f"virtual_screen: unavailable ({payload.get('screen_error')})")
    print(f"monitors: {len(payload.get('monitors') or [])}")
    print(
        f"uia_available: {'true' if payload.get('uia_available') else 'false'} "
        f"reason={payload.get('uia_reason')}"
    )
    if payload.get("capture"):
        cap = payload["capture"]
        if "error" in cap:
            print(f"capture: FAILED {cap['error']}")
        else:
            print(f"capture: {cap['width']}x{cap['height']} sha1={cap['sha1']} bytes={cap['bytes']}")
    if payload.get("indicator") is not None:
        ind = payload["indicator"]
        verdict = ind.get("verdict") or ("true" if ind.get("excluded_from_capture") else "n/a")
        print(
            f"indicator_capture_excluded: {verdict} mode={ind.get('capture_mode')} "
            f"affinity={ind.get('affinity')} capture_excluded={ind.get('capture_excluded')} "
            f"monitor={_rect_text(ind.get('monitor'))} work_area={_rect_text(ind.get('work_area'))} "
            f"frame_mode={ind.get('frame_mode')} taskbar_edge_px={ind.get('taskbar_edge_px')} "
            f"overlaps_taskbar={str(bool(ind.get('overlaps_taskbar'))).lower()} "
            f"taskbar_band_touched={ind.get('taskbar_band_touched')} "
            f"taskbar_state={ind.get('taskbar_state')} "
            f"window_count={ind.get('window_count')} ambient_windows={ind.get('ambient_windows')} "
            f"ambient_alpha_max={ind.get('ambient_alpha_max')} "
            f"ambient_fps_target={ind.get('ambient_fps_target')} "
            f"ambient_fps_actual={ind.get('ambient_fps_actual')} "
            f"frame_ms_avg={ind.get('frame_ms_avg')} frame_ms_p95={ind.get('frame_ms_p95')} "
            f"dropped_frames={ind.get('dropped_frames')} "
            f"taskbar_lit={str(bool(ind.get('taskbar_lit'))).lower()} "
            f"ai_view_blue_pixels={ind.get('ai_view_blue_pixels')} "
            f"user_view_blue_pixels={ind.get('user_view_blue_pixels')}"
        )
        if ind.get("reason"):
            print(f"indicator_probe_reason: {ind['reason']}")
        if ind.get("error"):
            print(f"indicator_error: {ind['error']}")
    if payload.get("filter") is not None:
        flt = payload["filter"]
        print(
            f"filter_capture_excluded: {flt.get('verdict')} capture_mode={flt.get('capture_mode')} "
            f"style={flt.get('style')} reason={flt.get('reason')}"
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="computeruse",
        description="Session-governed computer-use MCP server (start/stop bracket, before/after evidence).",
    )
    parser.add_argument(
        "--budget",
        type=int,
        default=0,
        help="max mutating actions per process (0 = unlimited, default 0)",
    )
    parser.add_argument(
        "--shared",
        action="store_true",
        help="allow bypassing the cross-process controller lease (same as CU_SHARED=1)",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="reuse the previous action's in-memory after frame as this action's before "
             "baseline when capture conditions are unchanged (default off; noise floor is still "
             "measured live; on a reused action baseline_pct = after frame vs one subsequent "
             "frame, instead of the normal first vs before)",
    )
    parser.add_argument("--audit-ttl-days", type=int, default=7, help="days of audit rows/frames to keep (default 7)")
    parser.add_argument("--audit-dir", default=None, help="override the audit root (default %%LOCALAPPDATA%%/te-river/computeruse/audit)")
    parser.add_argument("--selftest", action="store_true", help="print DPI + virtual screen and exit")
    parser.add_argument("--capture-probe", action="store_true", help="with --selftest: also grab one frame and print its sha1")
    parser.add_argument("--indicator-probe", action="store_true",
                        help="with --selftest: show the indicator edge for ~1.5s and print whether mss captures it")
    parser.add_argument("--filter-probe", action="store_true",
                        help="with --selftest: show the session screen filter and print whether mss captures it")
    parser.add_argument("--indicator-preview", action="store_true",
                        help="export cu-indicator-preview-aurora-user.png / -user-12.png (two bloom phases) and -aurora-ai.png (zero-blue AI view) to %%TEMP%% and exit")
    parser.add_argument("--indicator", choices=["auto", "on", "off"], default=None,
                        help="desktop operation indicator: auto (default; on for a Windows interactive desktop), on, off")
    parser.add_argument("--indicator-sound", choices=["both", "start", "off"], default=None,
                        help="indicator tones: both (default), start, off")
    parser.add_argument("--json", action="store_true", help="with --selftest: print JSON instead of key: value lines")
    parser.add_argument("--version", action="store_true", help="print the package version and exit")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # The probe lights the real screen and needs the selftest's harness; alone it
    # used to fall through into the stdio server and block a terminal with no
    # explanation.  argparse exits 2 and prints the reason.
    if args.indicator_probe and not args.selftest:
        parser.error("--indicator-probe requires --selftest")
    if args.filter_probe and not args.selftest:
        parser.error("--filter-probe requires --selftest")

    if args.version:
        print(f"{SERVER_NAME} {__version__}")
        return 0

    if args.indicator_preview:
        from .indicator import export_previews

        info = export_previews()
        user = info["user"]
        print(
            f"indicator_preview_aurora_user: {user['path']} monitor={_rect_text(user['monitor'])} "
            f"work_area={_rect_text(user['work_area'])} frame_mode={user.get('frame_mode')} "
            f"overlaps_taskbar={str(bool(user['overlaps_taskbar'])).lower()} "
            f"taskbar_band_touched={user.get('taskbar_band_touched')} "
            f"taskbar_state={user.get('taskbar_state')} "
            f"window_count={user.get('window_count')} "
            f"ambient_windows={user.get('ambient_windows')} "
            f"taskbar_lit={str(bool(user.get('taskbar_lit'))).lower()} "
            f"user_view_blue_pixels={user.get('user_view_blue_pixels')} "
            f"bloom_alpha={user.get('bloom_alpha')} "
            f"edge_alpha={user['edge']['edge_alpha']} "
            f"ambient_boundary_delta={user.get('ambient_boundary_delta')}"
        )
        print(
            f"indicator_preview_aurora_user_late: {user['user_late_path']} "
            f"changed={user.get('user_late_changed')} "
            f"bloom_alpha_late={user.get('bloom_alpha_late')} "
            f"edge_late_alpha={user['edge_late']['edge_alpha']} "
            f"edge_peak_shift={user.get('edge_peak_shift')}"
        )
        print(
            f"indicator_preview_aurora_ai: {info['ai']['path']} "
            f"ai_view_blue_pixels={info['ai']['ai_view_blue_pixels']}"
        )
        banner = info.get("banner") or {}
        print(
            f"indicator_preview_codex_banner: {banner.get('path')} "
            f"size={banner.get('size')} box={banner.get('box')} "
            f"font={banner.get('font')} text_bbox={banner.get('text_bbox')} "
            f"text_x={banner.get('text_x')} x={banner.get('x')} y={banner.get('y')} "
            f"dot={banner.get('dot')}"
        )
        cursor = info.get("cursor") or {}
        print(
            f"indicator_preview_codex_cursor: {cursor.get('path')} "
            f"size={cursor.get('size')} box={cursor.get('box')}"
        )
        return 0

    if args.selftest:
        payload, code = run_selftest(
            capture_probe=args.capture_probe,
            indicator_probe=args.indicator_probe,
            indicator_mode=args.indicator,
            indicator_sound=args.indicator_sound,
            filter_probe=args.filter_probe,
        )
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            _print_selftest_text(payload)
        return code

    from .server import ComputerUseServer, serve

    # stdout is the protocol channel from this point on — and that includes
    # `server._ensure_runtime()`, which arms the panic hotkey and sweeps the audit dir.
    # Capture the real buffer FIRST, then point sys.stdout at stderr, so a stray
    # print anywhere below lands in the log instead of inside the JSON-RPC
    # stream (one unparsable line and the host drops the connection).
    protocol_out = getattr(sys.stdout, "buffer", None)
    try:
        sys.stdout = sys.stderr
    except Exception:
        pass

    server = ComputerUseServer(
        budget=args.budget,
        ttl_days=args.audit_ttl_days,
        audit_root=args.audit_dir,
        indicator_mode=args.indicator,
        indicator_sound=args.indicator_sound,
        shared=args.shared,
        fast=args.fast,
    )
    try:
        server._ensure_runtime()
        return serve(server, stdout=protocol_out)
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            server.shutdown()
        except Exception:
            pass


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
