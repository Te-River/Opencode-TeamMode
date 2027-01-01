"""P5 evaluation metric pure functions (roadmap §5 P5 item 2).

Every function is pure (dict/list in, numbers/dicts out) and takes NO desktop
or audit-file dependency.  "No data" is None / "not_measured" — never a
fabricated zero.

Definitions (pinned by tests/test_p5_eval.py)
---------------------------------------------
* ``action_rows(rows)``: audit rows with an ``action_id`` (the 6-digit
  ``aNNNNNN`` rows) and an integer ``duration_ms``.  Session-start/stop rows,
  the ``act`` batch container row and other bookkeeping rows are excluded.
* ``latency_stats``: median / mean of ``duration_ms`` over ``action_rows``.
* ``verdict_distribution``: count per ``verdict`` value (rows that have one).
* postcondition metrics over the rows that carry a ``verdict``:
    - ``postcondition_coverage`` = rows whose ``postcondition`` is one of
      ``pass|fail|unknown`` / rows with a ``verdict``;
    - ``unknown_rate`` = ``postcondition == "unknown"`` / rows whose
      ``postcondition`` is ``pass|fail|unknown``;
    - ``false_changed`` = ``verdict == "changed"`` AND ``postcondition == "fail"``;
    - ``false_no_change`` = ``verdict == "no-observable-change"`` AND
      ``postcondition == "pass"``;
    the last two are None when NO row carries verdict + postcondition in
    ``pass|fail`` (they were not measured, so they are not reported as 0).
* ``background_action_ratio``: audit rows classified by action class —
    background (no focus / cursor needed): ``inspect``, ``set_value``,
    ``click_element`` (UIA-class; the audit row does not record the actual
    pattern-vs-point delivery path, and this evaluation's tasks only produce
    pattern actions);
    foreground: ``click``, ``scroll``, ``drag``, ``move``, ``type_text``,
    ``key``, ``focus_window``.
    ratio = background / (background + foreground); None when no such rows.
* ``focus_steals_per_task(rows, tasks)``: ``action == "focus_window"`` action
  rows / tasks; None when ``tasks`` is missing or <= 0.
* ``human_yield_metrics(control_status)``: from
  ``control_status["human_yield"]`` counters — ``user_input_yields`` =
  ``waits``, ``busy_refusals``, ``avg_yield_wait_ms`` = ``total_waited_ms /
  waits`` (None when no wait was recorded).
* ``filter_metrics(samples, leak_px)``: ``samples`` is an ordered list of
  ``{"at_ms": number, "state": str, "filter_visible": bool}`` snapshots; the
  interval between consecutive samples belongs to the EARLIER sample:
    - ``filter_coverage_ratio`` = (visible AND ``state == "ACTIVE"``) time /
      ACTIVE time (None when samples are missing, < 2, or ACTIVE time is 0);
    - ``unrequested_filter_duration_ms`` = time visible while ``state !=
      "ACTIVE"`` (None without samples);
    - ``ai_capture_filter_leak_px`` = ``leak_px`` when supplied, else None.
* ``parallel_metrics(samples)``: the eight parallel / human-entry indicators
  (``PARALLEL_FIELDS``).  ``samples is None`` — this build has no parallel
  child session — reports every field None with ``status: "not_measured"``
  instead of inventing numbers.
* ``human_collision_metrics(samples)``: ``{"count": int|None, "measured": bool}``;
  no sample -> ``{"count": None, "measured": False}``.
* ``audit_disk``: ``run_bytes`` (int or None) from the caller.
"""

from __future__ import annotations

import statistics
from collections import Counter

BACKGROUND_ACTIONS = frozenset({"inspect", "set_value", "click_element"})
FOREGROUND_ACTIONS = frozenset(
    {"click", "scroll", "drag", "move", "type_text", "key", "focus_window"}
)

PARALLEL_FIELDS = (
    "main_desktop_focus_steals",
    "main_desktop_cursor_moves",
    "entry_open_latency_ms",
    "handoff_quiesce_ms",
    "handoff_agent_inputs",
    "handoff_esc_leak_count",
    "viewer_close_disconnects",
    "parallel_fallback_unauthorized_count",
)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def action_rows(rows) -> list[dict]:
    return [
        row
        for row in (rows or [])
        if isinstance(row, dict)
        and row.get("action_id") is not None
        and _is_int(row.get("duration_ms"))
    ]


def latency_stats(rows) -> dict:
    values = [int(row["duration_ms"]) for row in action_rows(rows)]
    if not values:
        return {"median_ms": None, "mean_ms": None, "count": 0}
    return {
        "median_ms": statistics.median(values),
        "mean_ms": round(statistics.fmean(values), 3),
        "count": len(values),
    }


def verdict_distribution(rows) -> dict:
    counter = Counter(
        str(row.get("verdict"))
        for row in (rows or [])
        if isinstance(row, dict) and row.get("verdict")
    )
    return dict(sorted(counter.items()))


def postcondition_metrics(rows) -> dict:
    verdict_rows = [
        row for row in (rows or []) if isinstance(row, dict) and row.get("verdict")
    ]
    evaluated = [
        row for row in verdict_rows if row.get("postcondition") in ("pass", "fail", "unknown")
    ]
    coverage = round(len(evaluated) / len(verdict_rows), 4) if verdict_rows else None
    unknown = sum(1 for row in evaluated if row.get("postcondition") == "unknown")
    unknown_rate = round(unknown / len(evaluated), 4) if evaluated else None
    judged = [
        row for row in verdict_rows if row.get("postcondition") in ("pass", "fail")
    ]
    false_changed = sum(
        1
        for row in judged
        if row.get("verdict") == "changed" and row.get("postcondition") == "fail"
    )
    false_no_change = sum(
        1
        for row in judged
        if row.get("verdict") == "no-observable-change" and row.get("postcondition") == "pass"
    )
    return {
        "false_changed": false_changed if judged else None,
        "false_no_change": false_no_change if judged else None,
        "postcondition_coverage": coverage,
        "unknown_rate": unknown_rate,
    }


def background_action_ratio(rows):
    background = 0
    foreground = 0
    for row in (rows or []):
        if not isinstance(row, dict) or row.get("action_id") is None:
            continue
        action = str(row.get("action") or "")
        if action in BACKGROUND_ACTIONS:
            background += 1
        elif action in FOREGROUND_ACTIONS:
            foreground += 1
    total = background + foreground
    return round(background / total, 4) if total else None


def focus_steals_per_task(rows, tasks=None):
    if not _is_int(tasks) or tasks <= 0:
        return None
    steals = sum(
        1
        for row in action_rows(rows)
        if str(row.get("action") or "") == "focus_window"
    )
    return round(steals / tasks, 4)


def human_yield_metrics(control_status) -> dict:
    block = None
    if isinstance(control_status, dict):
        block = control_status.get("human_yield")
    if not isinstance(block, dict):
        return {
            "user_input_yields": None,
            "busy_refusals": None,
            "avg_yield_wait_ms": None,
        }
    waits = int(block.get("waits") or 0)
    total = int(block.get("total_waited_ms") or 0)
    return {
        "user_input_yields": waits,
        "busy_refusals": int(block.get("busy_refusals") or 0),
        "avg_yield_wait_ms": round(total / waits, 2) if waits else None,
    }


def filter_metrics(samples, leak_px=None) -> dict:
    out = {
        "filter_coverage_ratio": None,
        "unrequested_filter_duration_ms": None,
        "ai_capture_filter_leak_px": int(leak_px) if _is_int(leak_px) else None,
    }
    if not isinstance(samples, list) or len(samples) < 2:
        return out
    ordered = sorted(
        (sample for sample in samples if isinstance(sample, dict)),
        key=lambda sample: float(sample.get("at_ms") or 0),
    )
    active_ms = 0.0
    visible_active = 0.0
    unrequested = 0.0
    for current, following in zip(ordered, ordered[1:]):
        try:
            dt = float(following.get("at_ms")) - float(current.get("at_ms"))
        except Exception:
            continue
        if dt <= 0:
            continue
        state = str(current.get("state") or "")
        visible = bool(current.get("filter_visible"))
        if state == "ACTIVE":
            active_ms += dt
            if visible:
                visible_active += dt
        elif visible:
            unrequested += dt
    out["unrequested_filter_duration_ms"] = round(unrequested, 3)
    out["filter_coverage_ratio"] = (
        round(visible_active / active_ms, 4) if active_ms > 0 else None
    )
    return out


def parallel_metrics(samples=None) -> dict:
    if not isinstance(samples, dict):
        out = {field: None for field in PARALLEL_FIELDS}
        out["status"] = "not_measured"
        return out
    out = {field: samples.get(field) for field in PARALLEL_FIELDS}
    out["status"] = "measured"
    return out


def human_collision_metrics(samples=None) -> dict:
    if not isinstance(samples, dict) or not _is_int(samples.get("count")):
        return {"count": None, "measured": False}
    return {"count": int(samples["count"]), "measured": True}


def compute_metrics(
    audit_rows,
    *,
    control_status=None,
    tasks=None,
    filter_samples=None,
    filter_leak_px=None,
    parallel_samples=None,
    human_collisions=None,
    run_bytes=None,
) -> dict:
    rows = list(audit_rows or [])
    existing = {
        "actions": len(action_rows(rows)),
        "action_latency_ms": latency_stats(rows),
        "verdicts": verdict_distribution(rows),
    }
    existing.update(postcondition_metrics(rows))
    imperceptibility = {
        "background_action_ratio": background_action_ratio(rows),
        "focus_steals_per_task": focus_steals_per_task(rows, tasks),
    }
    imperceptibility.update(human_yield_metrics(control_status))
    imperceptibility["human_collisions"] = human_collision_metrics(human_collisions)
    return {
        "existing": existing,
        "imperceptibility": imperceptibility,
        "filter": filter_metrics(filter_samples, filter_leak_px),
        "parallel": parallel_metrics(parallel_samples),
        "audit_disk": {"run_bytes": int(run_bytes) if _is_int(run_bytes) else None},
    }
