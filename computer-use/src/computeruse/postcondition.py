"""P2-B structured postconditions (`expect_after`).

`evaluate()` turns the model's `expect_after` object into
`(postcondition, checks)`:

* `postcondition` is `"pass" | "fail" | "unknown"` (or `"n/a"` when no
  `expect_after` was given — "not checked" must never look like "checked").
* `checks` is `[{"name", "ok": true|false|null, "evidence": {...}}]`.

Rules (roadmap §5 P2-B):
  * any check `false` -> `"fail"`;
  * every check `true` and at least one check -> `"pass"`;
  * otherwise -> `"unknown"` (`unknown` never becomes `pass`, and an empty
    `expect_after` object produces `"unknown"` with zero checks).

Every evidence dict is **audit-safe by construction**: no title text, no
element name text, and for `element_value` only `equals_len` /
`equals_sha1_8` / lengths / booleans — never the `equals` string and never
the element's live value.  The Win32/UIA reads arrive as probe callables so
this module stays pure and testable without a desktop.
"""

from __future__ import annotations

from .audit import sha1_8


def _fingerprint(value) -> dict:
    text = "" if value is None else str(value)
    return {"len": len(text), "sha1_8": sha1_8(text)}


def summarize(checks) -> str:
    """`fail` if any check is false; `pass` if all true and non-empty; else `unknown`."""
    checks = list(checks or ())
    if any(check.get("ok") is False for check in checks):
        return "fail"
    if checks and all(check.get("ok") is True for check in checks):
        return "pass"
    return "unknown"


def _error_name(exc) -> str:
    # Type name only: an exception message can quote a window title or value.
    return type(exc).__name__


def _check_window_title(needle, find_windows) -> dict:
    name = "window_title_contains"
    text = "" if needle is None else str(needle)
    fp = _fingerprint(text)
    evidence = {"needle_len": fp["len"], "needle_sha1_8": fp["sha1_8"]}
    try:
        rows = find_windows(text) or []
    except Exception as exc:
        evidence["error"] = _error_name(exc)
        return {"name": name, "ok": None, "evidence": evidence}
    key = text.casefold()
    matched = sum(
        1
        for row in rows
        if isinstance(row, dict) and key in str(row.get("title") or "").casefold()
    )
    evidence["count"] = matched
    return {"name": name, "ok": matched > 0, "evidence": evidence}


def _check_foreground_title(needle, foreground_window) -> dict:
    name = "foreground_title_contains"
    text = "" if needle is None else str(needle)
    fp = _fingerprint(text)
    evidence = {"needle_len": fp["len"], "needle_sha1_8": fp["sha1_8"]}
    try:
        fg = foreground_window() or {}
    except Exception as exc:
        evidence["error"] = _error_name(exc)
        return {"name": name, "ok": None, "evidence": evidence}
    title = str(fg.get("title") or "") if isinstance(fg, dict) else ""
    matched = text.casefold() in title.casefold()
    evidence["title_len"] = len(title)
    evidence["matched"] = matched
    if isinstance(fg, dict) and fg.get("process") is not None:
        evidence["process"] = fg.get("process")
    return {"name": name, "ok": matched, "evidence": evidence}


def _check_element_exists(spec, probes) -> dict:
    name = "element_exists"
    spec = spec if isinstance(spec, dict) else {}
    ref = spec.get("ref")
    if ref:
        evidence = {"mode": "ref", "ref": str(ref)}
        try:
            res = probes["probe_runtime_alive"](str(ref)) or {}
        except Exception as exc:
            evidence["error"] = _error_name(exc)
            return {"name": name, "ok": None, "evidence": evidence}
        found = res.get("found")
        if not res.get("uia_available", True) or found is None:
            evidence["uia_available"] = bool(res.get("uia_available", True))
            evidence["reason"] = res.get("reason") or "search-incomplete"
            return {"name": name, "ok": None, "evidence": evidence}
        evidence["found"] = bool(found)
        if res.get("reason"):
            evidence["reason"] = res.get("reason")
        return {"name": name, "ok": bool(found), "evidence": evidence}
    role = spec.get("role")
    wanted_name = spec.get("name")
    evidence = {"mode": "role-name"}
    if role is not None:
        evidence["role"] = str(role)
    if wanted_name is not None:
        fp = _fingerprint(wanted_name)
        evidence["name_len"] = fp["len"]
        evidence["name_sha1_8"] = fp["sha1_8"]
    if not role and not wanted_name:
        evidence["reason"] = "no-criteria"
        return {"name": name, "ok": None, "evidence": evidence}
    try:
        res = probes["find_elements"](role, wanted_name) or {}
    except Exception as exc:
        evidence["error"] = _error_name(exc)
        return {"name": name, "ok": None, "evidence": evidence}
    if not res.get("uia_available", True) or res.get("found") is None:
        evidence["uia_available"] = bool(res.get("uia_available", True))
        evidence["reason"] = res.get("reason")
        return {"name": name, "ok": None, "evidence": evidence}
    found = bool(res.get("found"))
    evidence["found"] = found
    if res.get("count") is not None:
        evidence["count"] = int(res.get("count") or 0)
    if res.get("truncated"):
        evidence["truncated"] = True
        if not found:
            # The bounded walk stopped before covering the whole tree: "not
            # seen" is NOT "does not exist" -> unknown, never fail.
            evidence["reason"] = "search-truncated"
            return {"name": name, "ok": None, "evidence": evidence}
    return {"name": name, "ok": found, "evidence": evidence}


def _check_element_value(spec, probes) -> dict:
    name = "element_value"
    spec = spec if isinstance(spec, dict) else {}
    ref = str(spec.get("ref") or "")
    equals = "" if spec.get("equals") is None else str(spec.get("equals"))
    fp = _fingerprint(equals)
    evidence = {
        "ref": ref,
        "equals_len": fp["len"],
        "equals_sha1_8": fp["sha1_8"],
    }
    try:
        res = probes["read_element_value"](ref) or {}
    except Exception as exc:
        evidence["error"] = _error_name(exc)
        return {"name": name, "ok": None, "evidence": evidence}
    if res.get("is_password"):
        evidence["is_password"] = True
        evidence["reason"] = "password-field"
        return {"name": name, "ok": None, "evidence": evidence}
    if not res.get("uia_available", True) or not res.get("available"):
        evidence["available"] = False
        evidence["reason"] = res.get("reason")
        return {"name": name, "ok": None, "evidence": evidence}
    actual = res.get("value")
    if not isinstance(actual, str):
        evidence["available"] = False
        evidence["reason"] = "value-unreadable"
        return {"name": name, "ok": None, "evidence": evidence}
    matched = actual == equals
    evidence["matched"] = matched
    evidence["value_len"] = len(actual)
    return {"name": name, "ok": matched, "evidence": evidence}


def evaluate(expect_after, probes: dict) -> tuple[str, list[dict]]:
    """Evaluate `expect_after`; `(postcondition, checks)` with `"n/a"` when absent."""
    if expect_after is None:
        return "n/a", []
    spec = expect_after if isinstance(expect_after, dict) else {}
    checks: list[dict] = []
    if "window_title_contains" in spec:
        checks.append(_check_window_title(spec["window_title_contains"], probes["find_windows"]))
    if "foreground_title_contains" in spec:
        checks.append(
            _check_foreground_title(spec["foreground_title_contains"], probes["foreground_window"])
        )
    if "element_exists" in spec:
        checks.append(_check_element_exists(spec["element_exists"], probes))
    if "element_value" in spec:
        checks.append(_check_element_value(spec["element_value"], probes))
    return summarize(checks), checks
