#!/usr/bin/env python
"""Deterministic replay for one computeruse session run (P5).

Usage:
  python scripts/replay.py <run_dir | actions.jsonl> [--json]

Every row that carries `lossless` frames (CU_REPLAY_LOSSLESS=1) is recomputed
from the raw-size PNGs and must match the audit row 100%:

  * reloaded PNG -> raw BGRA sha1 == the row's `raw_bgra_sha1` (per frame);
  * diff.compare(first, before) reproduces `baseline_pct` and
    diff.noise_floor() reproduces `noise_floor_pct` (a `--fast` reuse row
    measured its baseline from after vs one live noise frame: that pair is
    saved as `noise` and `baseline_source` names which pair to use);
  * diff.compare(before, after) reproduces `changed_pixels_pct` and
    diff.verdict(pct, floor) reproduces `verdict`;
  * `pixel_evidence_valid` / `capture_contaminated` / `clean` stay consistent
    (an invalid row must read `capture-contaminated` with no pixel delta).

Rows without lossless frames (daily mode, JPEG 960 q60 evidence frames) get a
different, deliberately weaker contract — never mixed with the 100% one:

  * pure-function determinism: diff.compare over the same JPEG pair (reloaded
    from disk a second time) must be byte-identical (the only HARD daily
    criterion, exit 1 on drift);
  * the JPEG-recomputed verdict agreement rate vs the online verdict is
    reported as an informational number only (lossy frames are not a 100%
    contract); frames that are missing/unreadable count as `jpeg_missing`.

Other buckets: a row whose lossless write was partial carries
`lossless_incomplete` and is reported separately — NEVER as a mismatch.  Frame
paths are resolved safely (lossless: run-dir-relative only, no `..`/absolute;
JPEG: may be absolute but must stay inside the run directory).  `stats_closed`
states whether the row buckets add up to `rows`.

Exit code: 0 when every hard check passed, 1 otherwise.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SRC = ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from PIL import Image  # noqa: E402

from computeruse import capture as capture_mod  # noqa: E402
from computeruse import diff as diff_mod  # noqa: E402


def _load_image(path: Path):
    with Image.open(path) as img:
        img.load()
        return img.convert("RGB").copy()


def _lossless_entry(row: dict) -> dict | None:
    lossless = row.get("lossless")
    return lossless if isinstance(lossless, dict) else None


def _frame_path(run_dir: Path, raw, *, allow_absolute: bool):
    """Resolve an audit frame path SAFELY: (Path | None, reason | None).

    Lossless entries are run-dir-relative by contract -> absolute paths and
    `..` traversal are refused.  JPEG evidence frames are recorded absolute by
    the audit trail, but they must still resolve INSIDE this run directory.
    """
    if not isinstance(raw, str) or not raw.strip():
        return None, "missing-path"
    text = raw.strip()
    rel = text.replace("\\", "/")
    is_absolute = rel.startswith("/") or (len(rel) > 1 and rel[1] == ":")
    if is_absolute:
        if not allow_absolute:
            return None, "unsafe-path"
        path = Path(text)
    else:
        if any(part == ".." for part in Path(rel).parts):
            return None, "unsafe-path"
        path = run_dir / text
    try:
        root = run_dir.resolve()
        path.resolve().relative_to(root)
    except Exception:
        return None, "unsafe-path"
    return path, None


def _check_lossless_row(row: dict, run_dir: Path, mismatches: list) -> None:
    action_id = row.get("action_id")
    lossless = _lossless_entry(row) or {}

    def mismatch(field, expected, got):
        mismatches.append(
            {"action_id": action_id, "field": field, "expected": expected, "got": got}
        )

    images: dict = {}
    for kind in ("first", "before", "after", "noise"):
        entry = lossless.get(kind)
        if not isinstance(entry, dict):
            continue
        rel = entry.get("path")
        path, why = _frame_path(run_dir, rel, allow_absolute=False)
        if path is None:
            mismatch(f"{kind}.path", rel, why)
            continue
        if not path.exists():
            mismatch(f"{kind}.path", rel, "missing")
            continue
        try:
            image = _load_image(path)
        except Exception as exc:
            # A corrupt PNG is a mismatch for THAT frame, never an abort of the
            # whole replay run.
            mismatch(f"{kind}.path", rel, f"unreadable:{type(exc).__name__}")
            continue
        images[kind] = image
        got = capture_mod.raw_bgra_sha1(image)
        expected = entry.get("raw_bgra_sha1")
        if got != expected:
            mismatch(f"{kind}.raw_bgra_sha1", expected, got)

    missing = [k for k in ("first", "before", "after") if k not in images]
    if missing:
        mismatch("frames", ["first", "before", "after"], missing)
        return

    source = str(lossless.get("baseline_source") or "first_vs_before")
    recorded_baseline = row.get("baseline_pct")
    recorded_floor = row.get("noise_floor_pct")
    if recorded_baseline is not None:
        if source == "after_vs_noise" and "noise" in images:
            baseline = diff_mod.compare(images["after"], images["noise"])
        else:
            baseline = diff_mod.compare(images["first"], images["before"])
        if baseline["changed_pixels_pct"] != recorded_baseline:
            mismatch("baseline_pct", recorded_baseline, baseline["changed_pixels_pct"])
        floor = diff_mod.noise_floor(baseline["changed_pixels_pct"])
        if floor != recorded_floor:
            mismatch("noise_floor_pct", recorded_floor, floor)
    elif recorded_floor is not None:
        mismatch("noise_floor_pct", None, recorded_floor)

    valid = row.get("pixel_evidence_valid")
    if valid is True:
        if row.get("clean") is False:
            mismatch("clean", True, False)
        comparison = diff_mod.compare(images["before"], images["after"])
        if comparison["changed_pixels_pct"] != row.get("changed_pixels_pct"):
            mismatch(
                "changed_pixels_pct",
                row.get("changed_pixels_pct"),
                comparison["changed_pixels_pct"],
            )
        verdict = diff_mod.verdict(comparison["changed_pixels_pct"], recorded_floor)
        if verdict != row.get("verdict"):
            mismatch("verdict", row.get("verdict"), verdict)
        if row.get("verdict") == "capture-contaminated":
            mismatch("verdict", "not capture-contaminated (pixel_evidence_valid=true)", row.get("verdict"))
    else:
        if row.get("verdict") != "capture-contaminated":
            mismatch("verdict", "capture-contaminated", row.get("verdict"))
        if row.get("changed_pixels_pct") is not None:
            mismatch("changed_pixels_pct", None, row.get("changed_pixels_pct"))

    if bool(row.get("capture_contaminated")) != (not bool(valid)):
        mismatch("capture_contaminated", not bool(valid), row.get("capture_contaminated"))


def _check_jpeg_row(row: dict, run_dir: Path, stats: dict, mismatches: list) -> None:
    frames = row.get("frames")
    before_raw = frames.get("before") if isinstance(frames, dict) else None
    after_raw = frames.get("after") if isinstance(frames, dict) else None
    pb, _why_b = _frame_path(run_dir, before_raw, allow_absolute=True)
    pa, _why_a = _frame_path(run_dir, after_raw, allow_absolute=True)
    if pb is None or pa is None or not pb.exists() or not pa.exists():
        # Missing/unreadable frames are COUNTED (jpeg_missing), never silently
        # skipped — that keeps the summary buckets closed over every row.
        stats["jpeg_missing"] += 1
        return
    try:
        before_img = _load_image(pb)
        after_img = _load_image(pa)
        # Determinism = two INDEPENDENT loads from disk, not the same in-memory
        # images compared with themselves.
        before_img2 = _load_image(pb)
        after_img2 = _load_image(pa)
    except Exception:
        stats["jpeg_missing"] += 1
        return
    first = diff_mod.compare(before_img, after_img)
    second = diff_mod.compare(before_img2, after_img2)
    stats["jpeg_rows"] += 1
    if first == second:
        stats["jpeg_deterministic"] += 1
    else:
        stats["jpeg_nondeterministic"] += 1
        mismatches.append(
            {
                "action_id": row.get("action_id"),
                "field": "jpeg_determinism",
                "expected": first,
                "got": second,
            }
        )
    if row.get("pixel_evidence_valid") is True:
        stats["jpeg_verdict_checked"] += 1
        verdict = diff_mod.verdict(first["changed_pixels_pct"], row.get("noise_floor_pct"))
        if verdict == row.get("verdict"):
            stats["jpeg_verdict_agree"] += 1


def replay_run(target) -> dict:
    target = Path(target)
    if target.is_dir():
        run_dir = target
        rows_file = target / "actions.jsonl"
    else:
        run_dir = target.parent
        rows_file = target
    if not rows_file.exists():
        raise FileNotFoundError(f"actions.jsonl not found: {rows_file}")
    rows = [
        json.loads(line)
        for line in rows_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    mismatches: list = []
    stats = {
        "rows": len(rows),
        "lossless_rows": 0,
        "lossless_ok": 0,
        "lossless_incomplete": 0,
        "lossless_incomplete_ids": [],
        "jpeg_rows": 0,
        "jpeg_missing": 0,
        "jpeg_deterministic": 0,
        "jpeg_nondeterministic": 0,
        "jpeg_verdict_checked": 0,
        "jpeg_verdict_agree": 0,
        "rows_without_frames": 0,
    }
    for row in rows:
        if _lossless_entry(row) is not None:
            stats["lossless_rows"] += 1
            before = len(mismatches)
            _check_lossless_row(row, run_dir, mismatches)
            if len(mismatches) == before:
                stats["lossless_ok"] += 1
        elif row.get("lossless_incomplete") is True:
            # A partial lossless write is its own bucket, never a mismatch.
            stats["lossless_incomplete"] += 1
            stats["lossless_incomplete_ids"].append(row.get("action_id"))
        elif isinstance(row.get("frames"), dict) and row.get("frames"):
            _check_jpeg_row(row, run_dir, stats, mismatches)
        else:
            stats["rows_without_frames"] += 1
    checked = stats["jpeg_verdict_checked"]
    stats["jpeg_verdict_agreement"] = (
        round(stats["jpeg_verdict_agree"] / checked, 4) if checked else None
    )
    stats["mismatches"] = mismatches
    stats["run_dir"] = str(run_dir)
    stats["actions_file"] = str(rows_file)
    stats["ok"] = not mismatches
    stats["stats_closed"] = stats["rows"] == (
        stats["lossless_rows"] + stats["lossless_incomplete"] + stats["jpeg_rows"]
        + stats["jpeg_missing"] + stats["rows_without_frames"]
    )
    return stats


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    positional = [a for a in argv if not a.startswith("--")]
    unknown = [a for a in argv if a.startswith("--") and a != "--json"]
    if unknown or len(positional) != 1:
        print(
            "usage: replay.py <run_dir | actions.jsonl> [--json]", file=sys.stderr
        )
        return 2
    try:
        summary = replay_run(positional[0])
    except Exception as exc:
        print(f"replay failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"run_dir: {summary['run_dir']}")
        print(
            f"rows: {summary['rows']}  lossless: {summary['lossless_rows']} "
            f"(ok {summary['lossless_ok']}, incomplete {summary['lossless_incomplete']})  "
            f"jpeg: {summary['jpeg_rows']} (missing {summary['jpeg_missing']}, "
            f"deterministic {summary['jpeg_deterministic']}/{summary['jpeg_rows']})  "
            f"frames-less: {summary['rows_without_frames']}  "
            f"closed: {str(summary['stats_closed']).lower()}"
        )
        if summary["jpeg_verdict_agreement"] is not None:
            print(
                "jpeg_verdict_agreement: "
                f"{summary['jpeg_verdict_agreement']} "
                f"({summary['jpeg_verdict_agree']}/{summary['jpeg_verdict_checked']}) "
                "— informational (lossy frames)"
            )
        if summary["mismatches"]:
            for item in summary["mismatches"][:20]:
                print(
                    f"MISMATCH {item.get('action_id')} {item.get('field')}: "
                    f"expected {item.get('expected')!r} got {item.get('got')!r}"
                )
            if len(summary["mismatches"]) > 20:
                print(f"... {len(summary['mismatches']) - 20} more")
        print("ok" if summary["ok"] else "FAILED")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
