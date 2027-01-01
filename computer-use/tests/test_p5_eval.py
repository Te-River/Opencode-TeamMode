"""P5: evaluation task set, metric pure functions and the dry-run runner.

Covers roadmap §5 P5 item 2 (eval/):
  * eval/metrics.py  — every metric is a pure function; "no data" is None or
    `not_measured`, never a fabricated zero;
  * eval/tasks.py    — the task set schema (modes, steps, ground_truth);
  * eval/run_eval.py — the three-way comparison driver: baseline and uia_act
    run in the deterministic fake world, parallel is reported unavailable.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _path in (str(ROOT), str(ROOT / "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from computeruse.server import ACT_SUB_TOOLS, TOOL_SPECS  # noqa: E402
from eval import metrics as metrics_mod  # noqa: E402
from eval import run_eval  # noqa: E402
from eval import tasks as tasks_mod  # noqa: E402

_TOOL_NAMES = {spec["name"] for spec in TOOL_SPECS}


def _row(action, action_id="a000001", duration_ms=10, **extra):
    row = {"action_id": action_id, "action": action, "duration_ms": duration_ms}
    row.update(extra)
    return row


# ---------------------------------------------------------------- latency ----

def test_action_rows_keep_only_timed_action_rows():
    rows = [
        {"event": "session_start", "duration_ms": 5},
        _row("click", duration_ms=12),
        _row("key", action_id="a000002", duration_ms=None),
        _row("key", action_id="a000003", duration_ms=1.5),
        _row("key", action_id="a000004", duration_ms=True),
        "not-a-row",
    ]
    kept = metrics_mod.action_rows(rows)
    assert [row["action_id"] for row in kept] == ["a000001"]


def test_latency_stats_median_mean_and_empty():
    rows = [_row("click", duration_ms=d, action_id=f"a{i}") for i, d in enumerate((10, 20, 30, 40))]
    stats = metrics_mod.latency_stats(rows)
    assert stats == {"median_ms": 25.0, "mean_ms": 25.0, "count": 4}
    assert metrics_mod.latency_stats([]) == {"median_ms": None, "mean_ms": None, "count": 0}


def test_verdict_distribution_counts_rows_with_a_verdict():
    rows = [
        _row("click", verdict="changed"),
        _row("click", verdict="changed"),
        _row("click", verdict="no-observable-change"),
        _row("click"),
        {"event": "session_stop", "verdict": "changed"},
    ]
    assert metrics_mod.verdict_distribution(rows) == {
        "changed": 3,
        "no-observable-change": 1,
    }


# ---------------------------------------------------------- postcondition ----

def test_postcondition_metrics_count_false_verdicts_and_rates():
    rows = [
        _row("click", verdict="changed", postcondition="pass"),
        _row("click", verdict="changed", postcondition="fail"),
        _row("click", verdict="no-observable-change", postcondition="pass"),
        _row("click", verdict="no-observable-change", postcondition="unknown"),
        _row("click", verdict="changed"),
    ]
    result = metrics_mod.postcondition_metrics(rows)
    assert result["postcondition_coverage"] == 0.8
    assert result["unknown_rate"] == 0.25
    assert result["false_changed"] == 1
    assert result["false_no_change"] == 1


def test_postcondition_metrics_report_none_instead_of_zero_when_unmeasured():
    judged_nothing = metrics_mod.postcondition_metrics([_row("click", verdict="changed")])
    assert judged_nothing["postcondition_coverage"] == 0.0
    assert judged_nothing["unknown_rate"] is None
    assert judged_nothing["false_changed"] is None
    assert judged_nothing["false_no_change"] is None

    empty = metrics_mod.postcondition_metrics([])
    assert empty["postcondition_coverage"] is None
    assert empty["false_changed"] is None


# ------------------------------------------------------- imperceptibility ----

def test_background_action_ratio_splits_uia_from_foreground_actions():
    rows = [
        _row("inspect", action_id="a1"),
        _row("set_value", action_id="a2"),
        _row("click_element", action_id="a3"),
        _row("click", action_id="a4"),
        _row("type_text", action_id="a5"),
        _row("key", action_id="a6"),
        _row("save", action_id="a7"),
    ]
    assert metrics_mod.background_action_ratio(rows) == 0.5
    assert metrics_mod.background_action_ratio([]) is None


def test_focus_steals_per_task_needs_a_task_count():
    rows = [
        _row("focus_window", action_id="a1"),
        _row("focus_window", action_id="a2"),
        _row("click", action_id="a3"),
    ]
    assert metrics_mod.focus_steals_per_task(rows, 4) == 0.5
    assert metrics_mod.focus_steals_per_task(rows, None) is None
    assert metrics_mod.focus_steals_per_task(rows, 0) is None


def test_human_yield_metrics_read_control_status_counters():
    result = metrics_mod.human_yield_metrics(
        {"human_yield": {"waits": 4, "total_waited_ms": 1000, "busy_refusals": 2}}
    )
    assert result == {"user_input_yields": 4, "busy_refusals": 2, "avg_yield_wait_ms": 250.0}

    no_waits = metrics_mod.human_yield_metrics(
        {"human_yield": {"waits": 0, "total_waited_ms": 0, "busy_refusals": 0}}
    )
    assert no_waits["user_input_yields"] == 0
    assert no_waits["avg_yield_wait_ms"] is None

    assert metrics_mod.human_yield_metrics(None) == {
        "user_input_yields": None,
        "busy_refusals": None,
        "avg_yield_wait_ms": None,
    }


def test_human_collision_count_zero_is_a_measurement_none_is_not():
    assert metrics_mod.human_collision_metrics(None) == {"count": None, "measured": False}
    assert metrics_mod.human_collision_metrics({"count": None}) == {"count": None, "measured": False}
    assert metrics_mod.human_collision_metrics({"count": 0}) == {"count": 0, "measured": True}


# ---------------------------------------------------------------- filter ----

def test_filter_metrics_attribute_each_interval_to_the_earlier_sample():
    samples = [
        {"at_ms": 0, "state": "ACTIVE", "filter_visible": True},
        {"at_ms": 100, "state": "ACTIVE", "filter_visible": False},
        {"at_ms": 150, "state": "IDLE", "filter_visible": True},
        {"at_ms": 200, "state": "IDLE", "filter_visible": False},
    ]
    result = metrics_mod.filter_metrics(samples)
    # ACTIVE 0-150 ms, visible 0-100 ms -> 100/150; IDLE-while-visible 150-200 -> 50 ms
    assert result["filter_coverage_ratio"] == round(100 / 150, 4)
    assert result["unrequested_filter_duration_ms"] == 50.0
    assert result["ai_capture_filter_leak_px"] is None


def test_filter_metrics_are_none_without_samples_and_echo_leak_pixels():
    assert metrics_mod.filter_metrics(None) == {
        "filter_coverage_ratio": None,
        "unrequested_filter_duration_ms": None,
        "ai_capture_filter_leak_px": None,
    }
    assert metrics_mod.filter_metrics([{"at_ms": 0, "state": "ACTIVE", "filter_visible": True}])[
        "filter_coverage_ratio"
    ] is None
    assert metrics_mod.filter_metrics(None, leak_px=0)["ai_capture_filter_leak_px"] == 0


# -------------------------------------------------------------- parallel ----

def test_parallel_metrics_are_not_measured_without_a_parallel_session():
    result = metrics_mod.parallel_metrics(None)
    assert result["status"] == "not_measured"
    assert all(result[field] is None for field in metrics_mod.PARALLEL_FIELDS)


def test_parallel_metrics_echo_supplied_samples():
    samples = {field: 0 for field in metrics_mod.PARALLEL_FIELDS}
    samples["entry_open_latency_ms"] = 120
    result = metrics_mod.parallel_metrics(samples)
    assert result["status"] == "measured"
    assert result["entry_open_latency_ms"] == 120
    assert result["main_desktop_focus_steals"] == 0


def test_compute_metrics_report_shape():
    rows = [
        _row("click", action_id="a1", duration_ms=10, verdict="changed", postcondition="pass"),
        _row("inspect", action_id="a2", duration_ms=30, verdict="changed", postcondition="fail"),
    ]
    report = metrics_mod.compute_metrics(
        rows,
        control_status={"human_yield": {"waits": 1, "total_waited_ms": 20, "busy_refusals": 0}},
        tasks=2,
        run_bytes=4096,
    )
    assert set(report) == {"existing", "imperceptibility", "filter", "parallel", "audit_disk"}
    assert report["existing"]["actions"] == 2
    assert report["existing"]["action_latency_ms"]["count"] == 2
    assert report["existing"]["false_changed"] == 1
    assert report["existing"]["postcondition_coverage"] == 1.0
    assert report["imperceptibility"]["background_action_ratio"] == 0.5
    assert report["imperceptibility"]["focus_steals_per_task"] == 0.0
    assert report["imperceptibility"]["avg_yield_wait_ms"] == 20.0
    assert report["imperceptibility"]["human_collisions"] == {"count": None, "measured": False}
    assert report["parallel"]["status"] == "not_measured"
    assert report["audit_disk"] == {"run_bytes": 4096}
    assert metrics_mod.compute_metrics([])["audit_disk"] == {"run_bytes": None}


# ------------------------------------------------------------ task schema ----

def test_task_set_is_well_formed_and_covers_the_two_runnable_modes():
    assert len(tasks_mod.TASKS) >= 2
    assert set(tasks_mod.IMPLEMENTED_MODES) == {"baseline", "uia_act"}
    assert "parallel" in tasks_mod.EVAL_MODES
    assert len({task["id"] for task in tasks_mod.TASKS}) == len(tasks_mod.TASKS)
    for task in tasks_mod.TASKS:
        assert tasks_mod.validate_task(task) == [], task["id"]
        assert set(task["modes"]) <= set(tasks_mod.EVAL_MODES)
        assert set(task["steps"]) == set(task["modes"])
        assert isinstance(task["ground_truth"]["expect_after"], dict)
        assert task["ground_truth"]["expect_after"]


def test_task_steps_reference_registered_tools_only():
    for task in tasks_mod.TASKS:
        for mode in task["modes"]:
            for step in tasks_mod.task_steps(task, mode):
                assert step["tool"] in _TOOL_NAMES
                if step["tool"] == "act":
                    for sub in step["args"]["steps"]:
                        assert sub["tool"] in ACT_SUB_TOOLS


def test_task_lookup_helpers_raise_on_unknown_values():
    with pytest.raises(KeyError):
        tasks_mod.task_by_id("no-such-task")
    with pytest.raises(KeyError):
        tasks_mod.task_steps(tasks_mod.TASKS[0], "parallel")


def test_validate_task_reports_broken_tasks():
    assert tasks_mod.validate_task("nope")
    assert tasks_mod.validate_task({"id": "x"})
    errors = tasks_mod.validate_task(
        {
            "id": "x",
            "description": "d",
            "modes": ["bogus"],
            "steps": {"bogus": [{"tool": "click", "args": {"x": 1, "y": 2}}]},
            "ground_truth": {"expect_after": {}},
        }
    )
    assert any("modes" in error for error in errors)


# ------------------------------------------------------- dry-run end to end ----

@pytest.fixture(scope="module")
def baseline_report():
    return run_eval.run_dry("baseline")


@pytest.fixture(scope="module")
def uia_act_report():
    return run_eval.run_dry("uia_act")


def test_dry_run_baseline_passes_every_task(baseline_report):
    report = baseline_report
    assert report["status"] == "ok"
    assert report["dry_run"] is True
    assert report["tasks_total"] == len(tasks_mod.TASKS)
    assert report["tasks_passed"] == report["tasks_total"]
    for item in report["tasks"]:
        assert item["ok"] is True
        assert item["ground_truth"]["ok"] is True
        assert item["error"] is None
    metrics = report["metrics"]
    assert metrics["existing"]["actions"] > 0
    assert metrics["existing"]["action_latency_ms"]["count"] > 0
    assert metrics["existing"]["verdicts"]
    assert metrics["audit_disk"]["run_bytes"] > 0
    assert metrics["parallel"]["status"] == "not_measured"
    assert metrics["filter"]["filter_coverage_ratio"] is None
    assert metrics["imperceptibility"]["human_collisions"] == {"count": None, "measured": False}


def test_dry_run_uia_act_is_predominantly_background(uia_act_report, baseline_report):
    report = uia_act_report
    assert report["status"] == "ok"
    assert report["tasks_passed"] == report["tasks_total"]
    uia_ratio = report["metrics"]["imperceptibility"]["background_action_ratio"]
    baseline_ratio = baseline_report["metrics"]["imperceptibility"]["background_action_ratio"]
    assert uia_ratio is not None and baseline_ratio is not None
    assert uia_ratio >= 0.5
    assert uia_ratio > baseline_ratio


def test_dry_run_is_deterministic_across_runs(baseline_report):
    again = run_eval.run_dry("baseline")
    assert again["tasks_passed"] == baseline_report["tasks_passed"]
    assert again["metrics"]["existing"]["actions"] == baseline_report["metrics"]["existing"]["actions"]
    assert again["metrics"]["existing"]["verdicts"] == baseline_report["metrics"]["existing"]["verdicts"]


def test_dry_run_task_filter_selects_one_task_or_reports_no_tasks():
    task_id = tasks_mod.TASKS[0]["id"]
    single = run_eval.run_dry("baseline", task_filter=task_id)
    assert single["tasks_total"] == 1
    assert single["tasks"][0]["id"] == task_id

    none = run_eval.run_dry("baseline", task_filter="no-such-task")
    assert none["status"] == "no_tasks"
    assert none["tasks_total"] == 0
    assert none["metrics"]["existing"]["actions"] == 0


def test_dry_run_keeps_the_audit_tree_when_a_root_is_given(tmp_path):
    report = run_eval.run_dry("baseline", task_filter=tasks_mod.TASKS[0]["id"],
                              audit_root=str(tmp_path))
    assert report["audit_root"] == str(tmp_path)
    assert list(tmp_path.rglob("actions.jsonl"))
    assert report["metrics"]["audit_disk"]["run_bytes"] > 0


def test_parallel_mode_is_reported_unavailable_never_faked():
    report = run_eval.run_parallel()
    assert report["status"] == "not_available"
    assert report["tasks_total"] == 0
    assert "ConnectToChildSession" in report["reason"]
    parallel = report["metrics"]["parallel"]
    assert parallel["status"] == "not_measured"
    assert all(parallel[field] is None for field in metrics_mod.PARALLEL_FIELDS)
    assert report["metrics"]["existing"]["actions"] == 0
    assert report["metrics"]["imperceptibility"]["background_action_ratio"] is None


def test_live_mode_is_a_manual_checklist_not_a_result():
    report = run_eval.run_live("baseline")
    assert report["status"] == "manual_required"
    assert report["dry_run"] is False
    assert report["tasks_total"] == 0
    assert report["notes"]
    assert report["metrics"]["existing"]["actions"] == 0


# ------------------------------------------------------------------- CLI ----

def test_main_prints_json_and_returns_zero_on_a_passing_mode(capsys):
    code = run_eval.main(["--mode", "baseline", "--dry-run", "--json", "--task",
                          tasks_mod.TASKS[0]["id"]])
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "baseline"
    assert report["status"] == "ok"
    assert report["tasks_passed"] == 1
    assert "metrics" in report


def test_main_text_summary_names_the_metric_sections(capsys):
    code = run_eval.main(["--mode", "uia_act", "--task", tasks_mod.TASKS[0]["id"]])
    assert code == 0
    out = capsys.readouterr().out
    assert "status: ok" in out
    assert "background_action_ratio=" in out
    assert "parallel.status=not_measured" in out


def test_main_returns_one_when_the_mode_is_unavailable(capsys):
    assert run_eval.main(["--mode", "parallel", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "not_available"


def test_main_returns_one_for_live_manual_mode(capsys):
    assert run_eval.main(["--mode", "baseline", "--live", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "manual_required"


def test_main_rejects_dry_run_and_live_together():
    with pytest.raises(SystemExit) as excinfo:
        run_eval.main(["--mode", "baseline", "--dry-run", "--live"])
    assert excinfo.value.code == 2
