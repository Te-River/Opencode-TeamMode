"""P1-A UIA static layer: interface declarations, tree hash, ref map, formatting.

No COM call is made here except the (Windows-only) declaration import: every
behaviour is pinned through the pure half or a fake worker.
"""

from __future__ import annotations

import ast
import inspect as py_inspect
import json
import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from computeruse import uia as uia_mod
from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse.capture import Frame
from computeruse.server import ComputerUseServer, ToolFailure


# =========================================================================
# Static comtypes interface declarations (no GetModule at runtime)
# =========================================================================

def test_static_interfaces_declare_iid_and_ordered_methods():
    if not uia_mod.COMTYPES_AVAILABLE:
        pytest.skip("comtypes not available")
    expected_iids = {
        "IUIAutomation": "{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}",
        "IUIAutomationElement": "{D22108AA-8AC5-49A5-837B-37BBB3D7591E}",
        "IUIAutomationElementArray": "{14314595-B4BC-4055-95F2-58F2E42C9855}",
        "IUIAutomationCacheRequest": "{B32A92B5-BC25-4078-9C08-D7EE95C48E03}",
        "IUIAutomationCondition": "{352FFBA8-0973-437C-A61F-F64CAFD81DF9}",
    }
    for name, iid in expected_iids.items():
        cls = getattr(uia_mod, name)
        assert str(cls._iid_).upper() == iid.upper(), name

    autom = [m.name for m in uia_mod.IUIAutomation._methods_]
    for method in ("ElementFromHandleBuildCache", "CreateCacheRequest", "CreateTrueCondition", "GetRootElement"):
        assert method in autom, method
    element = [m.name for m in uia_mod.IUIAutomationElement._methods_]
    for method in ("FindAllBuildCache", "FindFirstBuildCache", "GetRuntimeId", "GetCachedPropertyValue", "BuildUpdatedCache"):
        assert method in element, method
    array = [m.name for m in uia_mod.IUIAutomationElementArray._methods_]
    assert array == ["_get_Length", "GetElement"], "vtable order is load-bearing"
    cache = [m.name for m in uia_mod.IUIAutomationCacheRequest._methods_]
    assert cache[0] == "AddProperty" and cache[1] == "AddPattern"
    # vtable order: ElementFromHandleBuildCache precedes CreateTreeWalker etc.
    assert autom.index("ElementFromHandleBuildCache") < autom.index("CreateCacheRequest")


def test_module_never_calls_comtypes_client_getmodule_at_runtime():
    source = py_inspect.getsource(uia_mod)
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            assert name != "GetModule", "runtime code must not call comtypes.client.GetModule"
    # no comtypes/gen import either
    assert "comtypes.gen" not in source.replace("`comtypes/gen`", "")


# =========================================================================
# Pure helpers
# =========================================================================

def test_control_type_name_and_password_process_matrix():
    assert uia_mod.control_type_name(50000) == "Button"
    assert uia_mod.control_type_name(50004) == "Edit"
    assert uia_mod.control_type_name(99999) == "Unknown"
    assert uia_mod.is_password_process("keepass.exe") is True
    assert uia_mod.is_password_process(r"C:\Program Files\1Password\1password.exe") is True
    assert uia_mod.is_password_process("Bitwarden.EXE") is True
    assert uia_mod.is_password_process("notepad.exe") is False
    assert uia_mod.is_password_process(None) is False


def test_truncate_text_bounds_length():
    assert uia_mod.truncate_text("abc", 10) == "abc"
    long = "x" * 300
    cut = uia_mod.truncate_text(long, 120)
    assert len(cut) == 120 and cut.endswith("…") and cut.startswith("xxxx")


def test_runtime_id_digest_is_short_stable_and_not_the_raw_array():
    a = uia_mod.runtime_id_digest([42, 66056])
    b = uia_mod.runtime_id_digest((42, 66056))
    assert a == b and len(a) == 16
    assert a != uia_mod.runtime_id_digest([42, 66057])
    assert "66056" not in a


def test_tree_sha1_ignores_volatile_fields_and_tracks_structure():
    base = [
        {"runtime_id": [1, 2], "role": "Window", "automation_id": "win", "class": "Notepad", "sibling_index": 0,
         "name": "a.txt - Notepad", "value": "", "focused": True, "rect": [0, 0, 10, 10], "enabled": True},
        {"runtime_id": [1, 3], "role": "Button", "automation_id": "ok", "class": "Button", "sibling_index": 0},
    ]
    h0 = uia_mod.tree_sha1(base)
    volatile = [dict(base[0], name="b.txt - Notepad", value="typed", focused=False, rect=[9, 9, 99, 99], enabled=False),
                dict(base[1])]
    assert uia_mod.tree_sha1(volatile) == h0, "name/value/focus/rect/enabled must not move the tree hash"
    assert uia_mod.tree_sha1([dict(base[0], role="Pane"), base[1]]) != h0
    assert uia_mod.tree_sha1([dict(base[0], automation_id="other"), base[1]]) != h0
    assert uia_mod.tree_sha1([dict(base[0], **{"class": "Other"}), base[1]]) != h0
    assert uia_mod.tree_sha1([dict(base[0], sibling_index=1), base[1]]) != h0
    assert uia_mod.tree_sha1([dict(base[0], runtime_id=[1, 9]), base[1]]) != h0
    assert uia_mod.tree_sha1([]) == uia_mod.EMPTY_TREE_SHA1


def test_ref_map_stable_refs_lookup_and_eviction():
    refs = uia_mod.RefMap(max_entries=2)
    assert refs.ref_for([1, 2], 100, control_type=50000) == "e1"
    assert refs.ref_for((1, 2), 100) == "e1", "same runtime id + hwnd keeps its ref"
    assert refs.ref_for([1, 2], 200) == "e2", "different hwnd is a different ref"
    entry = refs.get("e1")
    assert entry["runtime_id"] == (1, 2) and entry["hwnd"] == 100
    assert refs.get("e404") is None
    assert refs.ref_for([9, 9], 100) == "e3"
    assert refs.get("e1") is None, "oldest ref evicted past max_entries"
    assert refs.get("e3") is not None
    refs.clear()
    assert len(refs) == 0 and refs.get("e3") is None


def test_build_node_fields_truncation_and_password_iron_law():
    raw = {
        "runtime_id": [7, 8],
        "control_type": 50004,
        "name": "N" * 200,
        "automation_id": "edit1",
        "class": "RichEdit",
        "rect": [1, 2, 300, 40],
        "enabled": True,
        "focused": False,
        "offscreen": False,
        "patterns": ["value", "invoke", "value"],
        "is_password": True,
        "value": "hunter2-secret",
    }
    node = uia_mod.build_node(raw, "e1")
    assert node["ref"] == "e1" and node["role"] == "Edit"
    assert len(node["name"]) == uia_mod.NAME_MAX_CHARS
    assert node["patterns"] == ["invoke", "value"]
    assert node["rect"] == [1, 2, 300, 40] and node["is_password"] is True
    assert "value" not in node, "a password field's value is NEVER returned"
    assert "sibling_index" not in node
    assert node["runtime_id"] == uia_mod.runtime_id_digest([7, 8])
    assert isinstance(node["runtime_id"], str), "raw RuntimeId array is not exposed"

    non_pw = dict(raw, is_password=False, value="hello")
    assert uia_mod.build_node(non_pw, "e2")["value"] == "hello"
    long_value = dict(raw, is_password=False, value="v" * 300)
    assert len(uia_mod.build_node(long_value, "e3")["value"]) == uia_mod.VALUE_MAX_CHARS
    # password manager process: value suppressed even if IsPassword is false
    assert "value" not in uia_mod.build_node(non_pw, "e4", password_process=True)
    # None value keeps the key absent
    assert "value" not in uia_mod.build_node(dict(raw, is_password=False, value=None), "e5")
    # fail closed: a raw node with NO is_password key is treated as a password field
    no_flag = {k: v for k, v in raw.items() if k != "is_password"}
    assert "value" not in uia_mod.build_node(no_flag, "e6")
    assert uia_mod.build_node(no_flag, "e6")["is_password"] is True


def test_element_to_raw_password_flag_fails_closed():
    class El:
        CachedControlType = 50004
        CachedName = "Secret"
        CachedAutomationId = "pw"
        CachedClassName = "Edit"
        CachedBoundingRectangle = [0, 0, 10, 10]
        CachedIsEnabled = 1
        CachedHasKeyboardFocus = 0
        CachedIsOffscreen = 0
        read_value_calls = 0

        @property
        def CachedIsPassword(self):
            raise RuntimeError("IsPassword getter wedged")

        def GetRuntimeId(self):
            return (1, 2)

        def GetCachedPropertyValue(self, pid):
            if pid == uia_mod.UIA_IsValuePatternAvailablePropertyId:
                return True
            return False

        def GetCurrentPropertyValue(self, pid):
            type(self).read_value_calls += 1
            raise AssertionError("password fail-closed must not read the value")

    el = El()
    raw = uia_mod._element_to_raw(el)
    assert raw["is_password"] is True, "unreadable IsPassword fails closed"
    assert raw["value"] is None
    assert El.read_value_calls == 0


def test_build_coord_map_contract_with_and_without_attachment():
    cmap = uia_mod.build_coord_map([10, 20], [400, 300], None)
    assert cmap["space"] == "capture-pixels"
    assert cmap["origin"] == [10, 20] and cmap["capture_size"] == [400, 300]
    assert cmap["attached_image_size"] is None and cmap["attached_to_capture_scale"] is None
    assert "screen_x = origin_x" in cmap["formula"]
    attached = uia_mod.build_coord_map([10, 20], [400, 300], [200, 150])
    assert attached["attached_image_size"] == [200, 150]
    assert attached["attached_to_capture_scale"] == [2.0, 2.0]


def _raw_nodes():
    return [
        {"runtime_id": [1, 1], "control_type": 50032, "name": "Notepad", "automation_id": "win",
         "class": "Notepad", "rect": [0, 0, 800, 600], "patterns": [], "sibling_index": 0,
         "is_password": False},
        {"runtime_id": [1, 2], "control_type": 50004, "name": "Body", "automation_id": "edit",
         "class": "Edit", "rect": [10, 40, 700, 200], "patterns": ["value"], "value": "hello",
         "sibling_index": 0, "is_password": False},
        {"runtime_id": [1, 3], "control_type": 50000, "name": "OK", "automation_id": "ok",
         "class": "Button", "rect": [700, 500, 780, 540], "patterns": ["invoke"], "sibling_index": 1,
         "is_password": False},
    ]


def test_inspect_from_raw_formats_nodes_refs_hash_and_truncation():
    refs = uia_mod.RefMap()
    payload = uia_mod.inspect_from_raw(_raw_nodes(), root_hwnd=1234, ref_map=refs,
                                       coord_map=uia_mod.build_coord_map([0, 0], [800, 600]))
    assert payload["source"] == "uia" and payload["uia_available"] is True
    assert payload["root_hwnd"] == 1234
    assert payload["nodes_returned"] == 3 and payload["ref_count"] == 3
    assert payload["truncated"] is False
    assert [n["ref"] for n in payload["nodes"]] == ["e1", "e2", "e3"]
    assert [n["role"] for n in payload["nodes"]] == ["Window", "Edit", "Button"]
    assert payload["nodes"][1]["value"] == "hello"
    expected = uia_mod.tree_sha1([
        {
            "runtime_id": node["runtime_id"],
            "role": node["role"],
            "automation_id": node["automation_id"],
            "class": node["class"],
            "sibling_index": raw.get("sibling_index", index),
        }
        for index, (node, raw) in enumerate(zip(payload["nodes"], _raw_nodes()))
    ])
    assert payload["tree_sha1"] == expected
    # structure-only: renaming a node or its value does not move the hash
    renamed = _raw_nodes()
    renamed[1]["name"] = "totally different"
    renamed[1]["value"] = "changed"
    renamed[1]["focused"] = True
    assert uia_mod.inspect_from_raw(renamed, root_hwnd=1234, ref_map=uia_mod.RefMap())["tree_sha1"] == payload["tree_sha1"]
    assert payload["coord_map"]["capture_size"] == [800, 600]

    # stable refs across calls on the same runtime ids
    again = uia_mod.inspect_from_raw(_raw_nodes(), root_hwnd=1234, ref_map=refs)
    assert [n["ref"] for n in again["nodes"]] == ["e1", "e2", "e3"]

    # control_types filter is case-insensitive and children stay in order
    filtered = uia_mod.inspect_from_raw(_raw_nodes(), root_hwnd=1234, ref_map=refs,
                                         control_types=["button", " EDIT "])
    assert [n["role"] for n in filtered["nodes"]] == ["Edit", "Button"]
    assert filtered["nodes_returned"] == 2

    # max_nodes cut -> truncated + truncated_root_refs + hint
    cut = uia_mod.inspect_from_raw(_raw_nodes(), root_hwnd=1234, ref_map=refs, max_nodes=2)
    assert cut["truncated"] is True and cut["nodes_returned"] == 2
    assert cut["truncated_root_refs"] == [] and cut["hint"] == uia_mod.TRUNCATED_HINT
    hints = uia_mod.inspect_from_raw(
        _raw_nodes(), root_hwnd=1234, ref_map=refs, truncated=True,
        truncated_root_refs=["e1", "e2", "e3", "e4", "e5", "e6"],
    )
    assert hints["truncated"] is True
    assert hints["truncated_root_refs"] == ["e1", "e2", "e3", "e4", "e5"]
    assert hints["hint"] == "Use root_ref to inspect inside a container without raising max_nodes."

    # truncated_root_runtime_ids are mapped to their refs (root_ref containers)
    by_rid = uia_mod.inspect_from_raw(_raw_nodes(), root_hwnd=1234, ref_map=refs,
                                      truncated=True, truncated_root_runtime_ids=[[1, 1]])
    assert by_rid["truncated_root_refs"] == ["e1"]

    # password process suppresses every node's value
    pw = uia_mod.inspect_from_raw(_raw_nodes(), root_hwnd=1234, ref_map=refs, password_process=True)
    assert all("value" not in n for n in pw["nodes"])

    # sparse/empty trees (Chromium with a11y off) stay honest and point at coordinates
    sparse = uia_mod.inspect_from_raw(_raw_nodes()[:1], root_hwnd=1234, ref_map=uia_mod.RefMap())
    assert sparse["uia_available"] is True and sparse["nodes_returned"] == 1
    assert "screenshot" in sparse["hint"] and "coordinate" in sparse["hint"]
    empty = uia_mod.inspect_from_raw([], root_hwnd=1234, ref_map=uia_mod.RefMap())
    assert empty["nodes_returned"] == 0 and "screenshot" in empty["hint"]
    # a control_types filter returning 0/1 nodes is a normal answer, NOT a
    # Chromium-degraded hint
    filtered_none = uia_mod.inspect_from_raw(
        _raw_nodes(), root_hwnd=1234, ref_map=uia_mod.RefMap(), control_types=["Hyperlink"]
    )
    assert filtered_none["nodes_returned"] == 0
    assert "hint" not in filtered_none

    # two nodes without a RuntimeId must never share one ref / one tree hash line
    no_rid = [
        {"control_type": 50004, "name": "a", "is_password": False},
        {"control_type": 50004, "name": "b", "is_password": False},
    ]
    missing = uia_mod.inspect_from_raw(no_rid, root_hwnd=1, ref_map=uia_mod.RefMap())
    assert [n["ref"] for n in missing["nodes"]] == ["e1", "e2"]
    assert missing["nodes"][0]["runtime_id"] != missing["nodes"][1]["runtime_id"]


def test_degraded_payload_and_inspect_window_degradation_paths(monkeypatch):
    degraded = uia_mod.degraded_payload("not-windows", root_hwnd=5)
    assert degraded["uia_available"] is False and degraded["nodes"] == []
    assert degraded["tree_sha1"] == uia_mod.EMPTY_TREE_SHA1
    assert degraded["source"] == "uia" and degraded["hint"]

    monkeypatch.setattr(uia_mod, "IS_WINDOWS", False)
    out = uia_mod.inspect_window({"hwnd": 5, "process": "notepad.exe"})
    assert out["uia_available"] is False and out["reason"] == "not-windows"

    monkeypatch.setattr(uia_mod, "IS_WINDOWS", True)
    monkeypatch.setattr(uia_mod, "COMTYPES_AVAILABLE", False)
    out = uia_mod.inspect_window({"hwnd": 5, "process": "notepad.exe"})
    assert out["uia_available"] is False and out["reason"] == "comtypes-unavailable"

    monkeypatch.setattr(uia_mod, "COMTYPES_AVAILABLE", True)
    out = uia_mod.inspect_window({"hwnd": 0, "process": "x.exe"})
    assert out["reason"] == "no-window" and out["uia_available"] is False

    refs = uia_mod.RefMap()
    with pytest.raises(uia_mod.UiaRefNotFound):
        uia_mod.inspect_window({"hwnd": 5, "process": "x.exe"}, root_ref="e999", ref_map=refs)


class _FakeWorker:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def submit(self, fn, timeout=None, cancel_event=None, abandon_event=None):
        self.calls.append((timeout, cancel_event, abandon_event))
        if self.error is not None:
            raise self.error
        return self.result


def test_inspect_window_formats_raw_walk_and_maps_timeout_errors(monkeypatch):
    walked = {"nodes": _raw_nodes(), "truncated": True,
              "truncated_root_runtime_ids": [[1, 1]], "uia_available": True}
    monkeypatch.setattr(uia_mod, "_walk_com", lambda *a, **k: walked)
    worker = _FakeWorker(result=None)
    worker.submit = lambda fn, timeout=None, cancel_event=None, abandon_event=None: fn(object())
    refs = uia_mod.RefMap()
    # the request timeout must cover the whole scan budget; abandon Event is handed in
    captured = {}
    worker.submit = lambda fn, timeout=None, cancel_event=None, abandon_event=None: (
        captured.update(timeout=timeout, abandon=abandon_event) or fn(object())
    )
    out = uia_mod.inspect_window(
        {"hwnd": 77, "process": "cmd.exe"}, worker=worker, ref_map=refs,
        control_types=None, max_nodes=3,
    )
    assert out["uia_available"] is True and out["nodes_returned"] == 3
    assert out["truncated"] is True
    assert out["truncated_root_refs"] == ["e1"]
    assert out["hint"] == uia_mod.TRUNCATED_HINT
    assert [n["ref"] for n in out["nodes"]] == ["e1", "e2", "e3"]
    assert captured["timeout"] >= uia_mod.DEFAULT_SCAN_BUDGET_MS / 1000.0, (
        "request timeout must cover the 8s scan budget"
    )
    assert isinstance(captured["abandon"], threading.Event)

    timeout_worker = _FakeWorker(error=uia_mod.UiaTimeout("uia-timeout"))
    t_out = uia_mod.inspect_window({"hwnd": 7, "process": "x.exe"}, worker=timeout_worker)
    assert t_out["uia_available"] is False
    assert t_out["reason"] == "uia-timeout" and t_out["error"] == "uia-timeout"
    assert t_out["hint"].startswith("uia-timeout")

    unavailable = _FakeWorker(error=uia_mod.UiaUnavailable("no oom"))
    u_out = uia_mod.inspect_window({"hwnd": 7, "process": "x.exe"}, worker=unavailable)
    assert u_out["uia_available"] is False and u_out["reason"] == "uia-unavailable"
    assert u_out["error"] == "no oom"

    # an expired root_ref element is element-not-found with uia_available still true
    gone_worker = _FakeWorker()
    gone_worker.submit = lambda fn, timeout=None, cancel_event=None, abandon_event=None: (
        (_ for _ in ()).throw(uia_mod.UiaElementNotFound("gone"))
    )
    gone = uia_mod.inspect_window({"hwnd": 7, "process": "x.exe"}, worker=gone_worker)
    assert gone["uia_available"] is True
    assert gone["reason"] == "element-not-found"
    assert "inspect again" in gone["hint"]


# =========================================================================
# STA worker (fake automation object; no real COM)
# =========================================================================

def test_worker_timeout_abandons_and_rebuilds_after_threshold():
    calls = []

    def factory():
        calls.append("create")
        return object()

    worker = uia_mod.UiaWorker(
        timeout_s=0.03, rebuild_after=2, automation_factory=factory,
        initialize=lambda: None, uninitialize=lambda: None,
    )
    try:
        assert worker.submit(lambda _uia: 41 + 1) == 42
        gen0 = worker.generation

        def slow(_uia):
            time.sleep(0.12)
            return "late"

        with pytest.raises(uia_mod.UiaTimeout):
            worker.submit(slow, timeout=0.03)
        with pytest.raises(uia_mod.UiaTimeout):
            worker.submit(slow, timeout=0.03)
        assert worker._thread is None, "repeated timeouts dropped the wedged STA worker"
        assert worker.submit(lambda _uia: "fresh", timeout=0.5) == "fresh"
        assert worker.generation > gen0, "the rebuilt worker is a fresh STA generation"
        assert calls.count("create") >= 2
    finally:
        worker.close()


def test_submit_timeout_never_sets_the_callers_cancel_event():
    worker = uia_mod.UiaWorker(
        timeout_s=0.02, rebuild_after=5, automation_factory=lambda: object(),
        initialize=lambda: None, uninitialize=lambda: None,
    )
    cancel_evt = threading.Event()
    abandon_evt = threading.Event()
    try:
        with pytest.raises(uia_mod.UiaTimeout):
            worker.submit(
                lambda _u: time.sleep(0.08), timeout=0.02,
                cancel_event=cancel_evt, abandon_event=abandon_evt,
            )
        assert cancel_evt.is_set() is False, "a timeout must not touch the caller's cancel event"
        assert abandon_evt.is_set() is True, "only the request's own abandon flag is set"
        # a fresh request on the same worker still works
        assert worker.submit(lambda _u: "ok", timeout=0.5) == "ok"
    finally:
        worker.close()


def test_worker_reports_init_failure_as_uia_unavailable():
    def broken():
        raise RuntimeError("no UIAutomationCore")

    worker = uia_mod.UiaWorker(
        timeout_s=0.2, automation_factory=broken,
        initialize=lambda: None, uninitialize=lambda: None,
    )
    try:
        with pytest.raises(uia_mod.UiaUnavailable) as err:
            worker.submit(lambda _uia: 1)
        assert "UIAutomationCore" in str(err.value)
    finally:
        worker.close()


# =========================================================================
# Server wiring (inspect tool)
# =========================================================================

class _FakeFilter:
    def start_session_filter(self):
        return {"ok": True, "enabled": False, "backend": "fake", "capture_mode": "off",
                "style": "aurora-tint", "affinity": None}

    def hide_session_filter(self):
        return {"ok": True, "hidden": True}

    def status(self):
        return {"enabled": False, "backend": "fake", "capture_mode": "off", "style": "aurora-tint",
                "affinity": None, "probe": None}


def _server(tmp_path, monkeypatch):
    srv = ComputerUseServer(
        budget=0, ttl_days=1, audit_root=str(tmp_path / "audit"), log=lambda _m: None,
        indicator=None, filter_backend=_FakeFilter(), shared=True,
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
    win = {"hwnd": 222, "title": "S3CRET-TITLE - Notepad", "process": "notepad.exe", "pid": 42,
           "rect": [10, 20, 410, 320]}
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(win))
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [dict(win)])
    monkeypatch.setattr(
        input_mod, "visible_windows", lambda limit=20: [dict(win)]
    )
    monkeypatch.setattr(input_mod, "cursor_pos", lambda: {"x": 1, "y": 2})
    image = Image.new("RGB", (400, 300), (10, 20, 30))
    frame = Frame(raw=bytes((30, 30, 30, 255)), width=400, height=300, left=10, top=20, sha1="sha")
    srv._shot = lambda region=None, display=None: (frame, image.copy(), True, None)
    monkeypatch.setattr("computeruse.capture.virtual_screen",
                        lambda: {"x": 0, "y": 0, "w": 1920, "h": 1080})
    return srv, win


def _body(result):
    return json.loads(result["content"][0]["text"])


def test_inspect_is_registered_read_only_and_requires_session(tmp_path, monkeypatch):
    from computeruse.server import READ_ONLY, TOOL_SPECS

    spec = next(t for t in TOOL_SPECS if t["name"] == "inspect")
    assert "inspect" in READ_ONLY
    assert spec["inputSchema"]["additionalProperties"] is False
    assert "window" in spec["inputSchema"]["properties"]
    assert "dry_run" not in spec["inputSchema"]["properties"]
    assert set(spec["inputSchema"]["properties"]) >= {
        "max_depth", "max_nodes", "control_types", "include_offscreen", "root_ref",
        "annotate", "include_image", "max_width", "window",
    }
    srv, _win = _server(tmp_path, monkeypatch)
    monkeypatch.setattr(
        uia_mod, "inspect_window",
        lambda *a, **k: pytest.fail("session gate must refuse inspect before the UIA call"),
    )
    refused = _body(srv.call_tool("inspect", {}))
    assert refused["refused"] == "session-not-started"
    assert "verdict" not in refused


def test_inspect_tool_returns_tree_audit_summary_and_never_logs_names(tmp_path, monkeypatch):
    srv, win = _server(tmp_path, monkeypatch)
    raw_payload = uia_mod.inspect_from_raw(
        _raw_nodes(), root_hwnd=222, ref_map=srv._uia_refs,
    )
    seen = {}

    def fake_inspect(window_info, **kwargs):
        seen.update(window_info=window_info, kwargs=kwargs)
        out = dict(raw_payload)
        out["coord_map"] = None
        return out

    monkeypatch.setattr(uia_mod, "inspect_window", fake_inspect)
    started = _body(srv.call_tool("start", {}))
    assert started["ok"] is True
    body = _body(srv.call_tool("inspect", {"max_nodes": 50, "control_types": ["Edit", "Button"]}))
    assert body["ok"] is True and body["source"] == "uia"
    assert body["uia_available"] is True and body["root_hwnd"] == 222
    assert body["nodes_returned"] == 3
    assert [n["role"] for n in body["nodes"]] == ["Window", "Edit", "Button"]
    assert body["coord_map"]["space"] == "capture-pixels"
    assert body["coord_map"]["attached_image_size"] is None
    assert seen["window_info"] == {"hwnd": 222, "process": "notepad.exe"}
    assert seen["kwargs"]["max_nodes"] == 50 and seen["kwargs"]["control_types"] == ["Edit", "Button"]

    rows = []
    for path in Path(srv.audit.root).rglob("actions.jsonl"):
        rows.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    inspect_rows = [row for row in rows if row.get("action") == "inspect"]
    assert inspect_rows, "inspect writes one summary audit row"
    row = inspect_rows[-1]
    assert row["hwnd"] == 222 and row["node_count"] == 3
    assert row["tree_sha1"] == body["tree_sha1"]
    assert row["uia_available"] is True and isinstance(row["duration_ms"], int)
    assert row["window_title_len"] == len(win["title"])
    assert row["window_title_sha1_8"] and len(row["window_title_sha1_8"]) == 8
    raw_audit = json.dumps(rows, ensure_ascii=False)
    assert "S3CRET-TITLE" not in raw_audit, "window title is fingerprinted, never plaintext"
    assert "hello" not in raw_audit, "node names/values never enter actions.jsonl"
    assert "Notepad" not in raw_audit
    srv.call_tool("stop", {})


def test_inspect_degraded_and_include_image_paths(tmp_path, monkeypatch):
    srv, _win = _server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    monkeypatch.setattr(
        uia_mod, "inspect_window",
        lambda window_info, **kwargs: uia_mod.degraded_payload("uia-unavailable", root_hwnd=222),
    )
    degraded = _body(srv.call_tool("inspect", {}))
    assert degraded["ok"] is True and degraded["uia_available"] is False
    assert degraded["nodes"] == [] and degraded["hint"]
    assert degraded["coord_map"]["origin"] == [0, 0]
    assert degraded["coord_map"]["capture_size"] == [1920, 1080]

    ready = uia_mod.inspect_from_raw(_raw_nodes(), root_hwnd=222, ref_map=srv._uia_refs)
    monkeypatch.setattr(uia_mod, "inspect_window", lambda window_info, **kwargs: dict(ready, coord_map=None))
    result = srv.call_tool("inspect", {"include_image": True, "annotate": True, "max_width": 640})
    parts = result["content"]
    body = json.loads(parts[0]["text"])
    assert body["annotated"] is True
    assert body["coord_map"]["origin"] == [10, 20]
    assert body["coord_map"]["capture_size"] == [400, 300]
    assert body["image"] is not None
    assert body["coord_map"]["attached_image_size"] == [body["image"]["width"], body["image"]["height"]]
    assert body["coord_map"]["attached_to_capture_scale"] is not None
    assert any(part.get("type") == "image" for part in parts)
    assert body["path"] and body["path"].endswith(".png")
    srv.call_tool("stop", {})


def test_inspect_unknown_root_ref_is_a_tool_failure(tmp_path, monkeypatch):
    srv, _win = _server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    with pytest.raises(ToolFailure) as err:
        srv.call_tool("inspect", {"root_ref": "e999"})
    assert "root_ref" in str(err.value)
    srv.call_tool("stop", {})


def test_inspect_root_ref_uses_the_ref_windows_hwnd_and_process(tmp_path, monkeypatch):
    srv, _win = _server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = srv._uia_refs.ref_for([9, 9], 555, control_type=50033)
    ref_win = {"hwnd": 555, "title": "Vault", "process": "keepass.exe", "pid": 9,
               "rect": [0, 0, 100, 100]}
    monkeypatch.setattr(input_mod, "describe_window", lambda hwnd: dict(ref_win) if int(hwnd) == 555 else None)
    seen = {}

    def fake_inspect(window_info, **kwargs):
        seen.update(window_info=window_info, kwargs=kwargs)
        return uia_mod.inspect_from_raw(
            _raw_nodes(), root_hwnd=555, ref_map=srv._uia_refs, password_process=True,
        )

    monkeypatch.setattr(uia_mod, "inspect_window", fake_inspect)
    body = _body(srv.call_tool("inspect", {"root_ref": ref}))
    assert seen["window_info"]["hwnd"] == 555
    assert seen["window_info"]["process"] == "keepass.exe"
    assert seen["kwargs"]["root_ref"] == ref
    assert body["root_hwnd"] == 555
    assert body["window"]["hwnd"] == 555 and body["window"]["process"] == "keepass.exe"
    assert all("value" not in n for n in body["nodes"]), "password manager process suppresses values"
    srv.call_tool("stop", {})


def test_inspect_without_window_skips_own_overlay_foreground(tmp_path, monkeypatch):
    srv, _win = _server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    own = {"hwnd": 999, "title": "computeruse-filter", "process": "python.exe", "pid": 1,
           "rect": [0, 0, 1920, 1080]}
    real = {"hwnd": 222, "title": "Target - Notepad", "process": "notepad.exe", "pid": 42,
            "rect": [10, 20, 410, 320]}
    monkeypatch.setattr(srv, "_own_overlay_hwnds", lambda: {999})
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(own))
    monkeypatch.setattr(input_mod, "visible_windows", lambda limit=20: [dict(own), dict(real)])
    seen = {}
    monkeypatch.setattr(
        uia_mod, "inspect_window",
        lambda window_info, **kwargs: seen.update(window_info=window_info) or uia_mod.inspect_from_raw(
            _raw_nodes(), root_hwnd=222, ref_map=srv._uia_refs
        ),
    )
    body = _body(srv.call_tool("inspect", {}))
    assert seen["window_info"]["hwnd"] == 222
    assert body["root_hwnd"] == 222
    srv.call_tool("stop", {})


def test_inspect_timeout_leaves_stop_event_unset_and_session_still_injects(tmp_path, monkeypatch):
    srv, _win = _server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    stop_evt = srv.session.stop_event
    assert stop_evt is not None and stop_evt.is_set() is False
    monkeypatch.setattr(uia_mod, "_walk_com", lambda *a, **k: time.sleep(0.3))
    worker = uia_mod.UiaWorker(
        timeout_s=0.05, rebuild_after=5, automation_factory=lambda: object(),
        initialize=lambda: None, uninitialize=lambda: None,
    )
    try:
        out = uia_mod.inspect_window(
            {"hwnd": 222, "process": "notepad.exe"},
            cancel_event=stop_evt, worker=worker, timeout_ms=60, scan_budget_ms=60,
        )
    finally:
        worker.close()
    assert out["uia_available"] is False and out["reason"] == "uia-timeout"
    assert stop_evt.is_set() is False, "an inspect timeout must not stop the session"
    clicked = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicked.append(a))
    body = _body(srv.call_tool("click", {"x": 5, "y": 6, "settle_ms": 0}))
    assert body["ok"] is True, body
    assert clicked == [(5, 6, "left", 1, [])]
    srv.call_tool("stop", {})


def test_uia_refs_are_cleared_on_start_and_shutdown(tmp_path, monkeypatch):
    srv, _win = _server(tmp_path, monkeypatch)
    srv._uia_refs.ref_for([1, 2], 222)
    assert len(srv._uia_refs) == 1
    srv.call_tool("start", {})
    assert len(srv._uia_refs) == 0, "a new session starts with a fresh ref map"
    srv._uia_refs.ref_for([1, 2], 222)
    assert len(srv._uia_refs) == 1
    srv.shutdown()
    assert len(srv._uia_refs) == 0


def test_inspect_annotate_alone_saves_png_but_attaches_no_jpeg(tmp_path, monkeypatch):
    srv, _win = _server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ready = uia_mod.inspect_from_raw(_raw_nodes(), root_hwnd=222, ref_map=srv._uia_refs)
    monkeypatch.setattr(uia_mod, "inspect_window", lambda window_info, **kwargs: dict(ready))
    result = srv.call_tool("inspect", {"annotate": True})
    assert [part["type"] for part in result["content"]] == ["text"]
    body = json.loads(result["content"][0]["text"])
    assert body["annotated"] is True
    assert body["image"] is None
    assert body["path"] and body["path"].endswith(".png")
    assert body["coord_map"]["attached_image_size"] is None
    assert body["coord_map"]["attached_to_capture_scale"] is None
    srv.call_tool("stop", {})


def test_selftest_reports_uia_availability_without_touching_exit_code(tmp_path, monkeypatch):
    from computeruse import capture as capture_mod
    from computeruse import cli as cli_mod
    from computeruse import dpi as dpi_mod

    monkeypatch.setattr(dpi_mod, "dpi_report", lambda: {
        "dpi_aware": True, "method": "test", "error": None, "dpi": 96, "scale": 1.0,
    })
    monkeypatch.setattr(capture_mod, "virtual_screen", lambda: {"x": 0, "y": 0, "w": 800, "h": 600})
    monkeypatch.setattr(capture_mod, "monitors", lambda: [{"x": 0, "y": 0, "w": 800, "h": 600}])
    payload, code = cli_mod.run_selftest()
    info = uia_mod.availability_probe()
    assert payload["uia_available"] is info["uia_available"]
    assert payload["uia_reason"] is info["uia_reason"]
    assert code == 0, "uia availability does not change the exit-code contract"
    text = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: text.append(" ".join(str(x) for x in a)))
    cli_mod._print_selftest_text(payload)
    joined = "\n".join(text)
    assert f"uia_available: {'true' if info['uia_available'] else 'false'}" in joined
    assert "reason=" in joined
