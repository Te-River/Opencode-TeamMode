"""P1-C: click_element + set_value (UIA pattern / point / value), expect_tree_sha1.

All COM behaviour is exercised through fake UIA objects on a fake worker; no
real desktop call is made.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest
from PIL import Image

from computeruse import capture as capture_mod
from computeruse import capture_backend as cb
from computeruse import input as input_mod
from computeruse import safety as safety_mod
from computeruse import server as cu_server
from computeruse import uia as uia_mod
from computeruse.capture import Frame, ImageLedger
from computeruse.server import ComputerUseServer, ToolFailure

needs_comtypes = pytest.mark.skipif(
    not (uia_mod.IS_WINDOWS and uia_mod.COMTYPES_AVAILABLE),
    reason="UIA static interface declarations need Windows + comtypes",
)

HWND = 222
WIN = {
    "hwnd": HWND,
    "title": "Target - Notepad",
    "process": "notepad.exe",
    "pid": 42,
    "rect": [0, 0, 800, 600],
}
_TARGET_Z = {
    "hwnd": HWND,
    "rect": [0, 0, 800, 600],
    "visible": True,
    "minimized": False,
    "class": "App",
    "process": None,
}


# =========================================================================
# Fake UIA objects
# =========================================================================

_PID_TO_KIND = {
    uia_mod.UIA_InvokePatternId: "invoke",
    uia_mod.UIA_ValuePatternId: "value",
    uia_mod.UIA_ExpandCollapsePatternId: "expand-collapse",
    uia_mod.UIA_SelectionItemPatternId: "selection-item",
    uia_mod.UIA_TogglePatternId: "toggle",
    uia_mod.UIA_ScrollItemPatternId: "scroll-item",
}


class _FakeCache:
    def __init__(self):
        self.TreeScope = 0
        self.properties = []

    def AddProperty(self, pid):
        self.properties.append(pid)

    def AddPattern(self, pid):
        pass


class _FakeChildren:
    def __init__(self, items):
        self._items = list(items)

    @property
    def Length(self):
        return len(self._items)

    def GetElement(self, index):
        return self._items[index]


class _FakeInvoke:
    def __init__(self, el):
        self.el = el

    def Invoke(self):
        self.el.calls.append("invoke")


class _FakeToggle:
    def __init__(self, el):
        self.el = el

    def Toggle(self):
        self.el.calls.append("toggle")
        self.el.checked = 0 if self.el.checked else 1

    @property
    def CurrentToggleState(self):
        return self.el.checked


class _FakeSelectionItem:
    def __init__(self, el):
        self.el = el

    def Select(self):
        self.el.calls.append("select")
        self.el.selected = True

    @property
    def CurrentIsSelected(self):
        return 1 if self.el.selected else 0


class _FakeExpandCollapse:
    def __init__(self, el):
        self.el = el

    def Expand(self):
        self.el.calls.append("expand")
        self.el.expand_state = uia_mod.EXPAND_COLLAPSE_EXPANDED

    def Collapse(self):
        self.el.calls.append("collapse")
        self.el.expand_state = uia_mod.EXPAND_COLLAPSE_COLLAPSED

    @property
    def CurrentExpandCollapseState(self):
        return self.el.expand_state


class _FakeScrollItem:
    def __init__(self, el):
        self.el = el

    def ScrollIntoView(self):
        self.el.calls.append("scroll-into-view")
        if self.el.scroll_error:
            raise RuntimeError(self.el.scroll_error)
        if self.el.on_scroll:
            self.el.on_scroll(self.el)


class _FakeValuePattern:
    def __init__(self, el):
        self.el = el

    def SetValue(self, text):
        self.el.calls.append(("set-value", text))
        self.el.value = self.el.normalizer(text) if self.el.normalizer else text

    @property
    def CurrentValue(self):
        return self.el.value

    @property
    def CurrentIsReadOnly(self):
        return 1 if self.el.readonly else 0


_PATTERN_CLASSES = {
    "invoke": _FakeInvoke,
    "toggle": _FakeToggle,
    "selection-item": _FakeSelectionItem,
    "expand-collapse": _FakeExpandCollapse,
    "scroll-item": _FakeScrollItem,
    "value": _FakeValuePattern,
}


class _El:
    def __init__(
        self,
        rid,
        control_type,
        automation_id="",
        *,
        name="",
        rect=(0, 0, 10, 10),
        enabled=True,
        offscreen=False,
        focused=False,
        is_password=False,
        patterns=(),
        children=(),
        value="",
        readonly=False,
        class_name="App",
        checked=0,
        expand_state=0,
        normalizer=None,
        scroll_error=None,
        on_scroll=None,
    ):
        self.rid = tuple(rid)
        self.control_type = int(control_type)
        self.automation_id = str(automation_id)
        self.name = name
        self.rect = list(rect)
        self.enabled = bool(enabled)
        self.offscreen = bool(offscreen)
        self.focused = bool(focused)
        self.is_password = bool(is_password)
        self.pattern_kinds = list(patterns)
        self.children = list(children)
        self.value = value
        self.readonly = bool(readonly)
        self.class_name = class_name
        self.checked = int(checked)
        self.expand_state = int(expand_state)
        self.normalizer = normalizer
        self.scroll_error = scroll_error
        self.on_scroll = on_scroll
        self.selected = False
        self.calls = []
        self.pattern_requests = []
        self._pattern_objects = {}

    # runtime id / traversal
    def GetRuntimeId(self):
        return list(self.rid)

    def FindAllBuildCache(self, scope, condition, cache):
        return _FakeChildren(self.children)

    def GetCurrentPattern(self, pid):
        kind = _PID_TO_KIND.get(int(pid))
        self.pattern_requests.append(kind)
        if kind in self.pattern_kinds:
            if kind not in self._pattern_objects:
                self._pattern_objects[kind] = _PATTERN_CLASSES[kind](self)
            return self._pattern_objects[kind]
        return None

    def GetCachedPropertyValue(self, pid):
        for name, prop_id in uia_mod.PATTERN_AVAILABILITY:
            if prop_id == int(pid):
                return name in self.pattern_kinds
        return None

    def GetCurrentPropertyValue(self, pid):
        return None

    # cached props (_walk_com / hash)
    @property
    def CachedControlType(self):
        return self.control_type

    @property
    def CachedName(self):
        return self.name

    @property
    def CachedAutomationId(self):
        return self.automation_id

    @property
    def CachedClassName(self):
        return self.class_name

    @property
    def CachedBoundingRectangle(self):
        return list(self.rect)

    @property
    def CachedBoundingRect(self):
        return list(self.rect)

    @property
    def CachedIsEnabled(self):
        return 1 if self.enabled else 0

    @property
    def CachedHasKeyboardFocus(self):
        return 1 if self.focused else 0

    @property
    def CachedIsOffscreen(self):
        return 1 if self.offscreen else 0

    @property
    def CachedIsPassword(self):
        return 1 if self.is_password else 0

    # current props (_live_state / _element_after)
    @property
    def CurrentControlType(self):
        return self.control_type

    @property
    def CurrentAutomationId(self):
        return self.automation_id

    @property
    def CurrentClassName(self):
        return self.class_name

    @property
    def CurrentBoundingRectangle(self):
        return list(self.rect)

    @property
    def CurrentIsEnabled(self):
        return 1 if self.enabled else 0

    @property
    def CurrentIsOffscreen(self):
        return 1 if self.offscreen else 0

    @property
    def CurrentHasKeyboardFocus(self):
        return 1 if self.focused else 0

    @property
    def CurrentIsPassword(self):
        return 1 if self.is_password else 0


class _FakeUia:
    def __init__(self, root, hwnd=HWND):
        self.root = root
        self.hwnd = hwnd

    def CreateCacheRequest(self):
        return _FakeCache()

    def CreateTrueCondition(self):
        return object()

    def ElementFromHandle(self, hwnd):
        return self.root if int(hwnd or 0) == self.hwnd else None

    def ElementFromHandleBuildCache(self, hwnd, cache):
        return self.ElementFromHandle(hwnd)


class _FakeWorker:
    def __init__(self, uia):
        self.uia = uia
        self.calls = 0

    def submit(self, fn, timeout=None, cancel_event=None, abandon_event=None):
        self.calls += 1
        return fn(self.uia)

    def close(self):
        pass


def _tree(root, uia):
    return root, _FakeWorker(_FakeUia(root))


def _entry(refs, el, hwnd=HWND):
    ref = refs.ref_for(el.rid, hwnd, control_type=el.control_type,
                       automation_id=el.automation_id)
    return ref, refs.get(ref)


def _inspect_sha(root, hwnd=HWND):
    """The tree_sha1 inspect would report for this fake tree (default args)."""
    raws = []

    def visit(el, depth, sibling):
        if el.offscreen:
            return
        raws.append(
            {
                "runtime_id": el.rid,
                "control_type": el.control_type,
                "automation_id": el.automation_id,
                "class": el.class_name,
                "sibling_index": sibling,
            }
        )
        if depth >= uia_mod.DEFAULT_MAX_DEPTH:
            return
        for index, child in enumerate(el.children):
            visit(child, depth + 1, index)

    visit(root, 0, 0)
    payload = uia_mod.inspect_from_raw(raws, root_hwnd=hwnd, ref_map=uia_mod.RefMap())
    return payload["tree_sha1"]


def _notepad_tree(button=None):
    button = button or _El([1, 2], 50000, "ok", name="OK", rect=[100, 100, 200, 130],
                           patterns=("invoke",))
    edit = _El([1, 3], 50004, "edit", name="Body", rect=[100, 140, 300, 180],
               patterns=("value",), value="")
    root = _El([1, 1], 50032, "win", name="Target - Notepad", rect=[0, 0, 800, 600],
               patterns=(), children=[button, edit])
    return root, button, edit


# =========================================================================
# Pure: pattern mapping, tree hash projection, geometry
# =========================================================================


def test_choose_click_pattern_deterministic_mapping():
    avail = lambda *names: {n: object() for n in names}
    assert uia_mod.choose_click_pattern("Button", avail("invoke")) == {
        "pattern_used": "invoke", "delivery_method": "uia-invoke", "action": "invoke",
    }
    # CheckBox prefers Toggle even when both are available
    assert uia_mod.choose_click_pattern("CheckBox", avail("invoke", "toggle"))["pattern_used"] == "toggle"
    assert uia_mod.choose_click_pattern("CheckBox", avail("invoke"))["pattern_used"] == "invoke"
    assert uia_mod.choose_click_pattern("ListItem", avail("selection-item"))["delivery_method"] == "uia-select"
    # Invoke has priority over SelectionItem for ListItem/TabItem
    assert uia_mod.choose_click_pattern("ListItem", avail("invoke", "selection-item"))["pattern_used"] == "invoke"
    assert uia_mod.choose_click_pattern("TabItem", avail("selection-item"))["pattern_used"] == "selection-item"
    collapsed = uia_mod.choose_click_pattern(
        "ComboBox", avail("expand-collapse"), uia_mod.EXPAND_COLLAPSE_COLLAPSED
    )
    assert collapsed == {"pattern_used": "expand-collapse", "delivery_method": "uia-expand", "action": "expand"}
    expanded = uia_mod.choose_click_pattern(
        "TreeItem", avail("expand-collapse"), uia_mod.EXPAND_COLLAPSE_EXPANDED
    )
    assert expanded["action"] == "collapse"
    assert uia_mod.choose_click_pattern(
        "ComboBox", avail("expand-collapse"), uia_mod.EXPAND_COLLAPSE_LEAF_NODE
    ) is None
    assert uia_mod.choose_click_pattern("ComboBox", avail("expand-collapse"), None) is None
    assert uia_mod.choose_click_pattern("Button", avail()) is None


def test_tree_sha1_from_raw_matches_inspect_projection():
    raw = [
        {"runtime_id": [1, 1], "control_type": 50032, "automation_id": "win", "class": "App",
         "sibling_index": 0, "name": "a"},
        {"runtime_id": [1, 2], "control_type": 50000, "automation_id": "ok", "class": "Button",
         "sibling_index": 0, "name": "OK"},
    ]
    inspected = uia_mod.inspect_from_raw(raw, root_hwnd=HWND, ref_map=uia_mod.RefMap())
    assert uia_mod.tree_sha1_from_raw(raw, root_hwnd=HWND) == inspected["tree_sha1"]
    volatile = [dict(raw[0], name="changed", value="v", focused=True, rect=[9, 9, 9, 9]), dict(raw[1])]
    assert uia_mod.tree_sha1_from_raw(volatile, root_hwnd=HWND) == inspected["tree_sha1"]
    moved = [dict(raw[0]), dict(raw[1], sibling_index=1)]
    assert uia_mod.tree_sha1_from_raw(moved, root_hwnd=HWND) != inspected["tree_sha1"]
    # missing runtime id gets the same synthetic key inspect would use
    no_rid = [{"control_type": 50032, "automation_id": "win", "class": "App", "sibling_index": 0}]
    assert (
        uia_mod.tree_sha1_from_raw(no_rid, root_hwnd=HWND)
        == uia_mod.inspect_from_raw(no_rid, root_hwnd=HWND, ref_map=uia_mod.RefMap())["tree_sha1"]
    )


def test_rect_center_and_identity_preserved():
    assert uia_mod.rect_center([10, 20, 30, 60]) == [20, 40]
    assert uia_mod.rect_center([10, 20, 10, 60]) is None
    assert uia_mod.rect_center(None) is None
    entry = {"control_type": 50000, "automation_id": "ok"}
    assert uia_mod.identity_preserved(entry, {"control_type": 50000, "automation_id": "ok"}) is True
    assert uia_mod.identity_preserved(entry, {"control_type": 50004, "automation_id": "ok"}) is False
    assert uia_mod.identity_preserved(entry, {"control_type": 50000, "automation_id": "other"}) is False
    assert uia_mod.identity_preserved({"control_type": None, "automation_id": ""}, {}) is True


@needs_comtypes
def test_static_pattern_interfaces_declare_iid_and_vtable_order():
    expected = {
        "IUIAutomationInvokePattern": ("{FB377FBE-8EA6-46D5-9C73-6499642D3059}", ["Invoke"]),
        "IUIAutomationTogglePattern": (
            "{94CF8058-9B8D-4AB9-8BFD-4CD0A33C8C70}",
            ["Toggle", "_get_CurrentToggleState", "_get_CachedToggleState"],
        ),
        "IUIAutomationSelectionItemPattern": (
            "{A8EFA66A-0FDA-421A-9194-38021F3578EA}",
            ["Select", "AddToSelection", "RemoveFromSelection", "_get_CurrentIsSelected",
             "_get_CurrentSelectionContainer", "_get_CachedIsSelected",
             "_get_CachedSelectionContainer"],
        ),
        "IUIAutomationExpandCollapsePattern": (
            "{619BE086-1F4E-4EE4-BAFA-210128738730}",
            ["Expand", "Collapse", "_get_CurrentExpandCollapseState",
             "_get_CachedExpandCollapseState"],
        ),
        "IUIAutomationScrollItemPattern": ("{B488300F-D015-4F19-9C29-BB595E3645EF}", ["ScrollIntoView"]),
        "IUIAutomationValuePattern": (
            "{A94CD8B1-0844-4CD6-9D2D-640537AB39E9}",
            ["SetValue", "_get_CurrentValue", "_get_CurrentIsReadOnly", "_get_CachedValue",
             "_get_CachedIsReadOnly"],
        ),
    }
    for name, (iid, methods) in expected.items():
        cls = getattr(uia_mod, name)
        assert str(cls._iid_).upper() == iid.upper(), name
        assert [m.name for m in cls._methods_] == methods, name


# =========================================================================
# Runtime: prepare / execute against fakes
# =========================================================================


def test_pattern_invoke_plan_execute_and_element_after():
    root, button, _edit = _notepad_tree()
    _root, worker = _tree(root, None)
    refs = uia_mod.RefMap()
    _ref, entry = _entry(refs, button)
    plan = uia_mod.prepare_click_element({"hwnd": HWND}, entry, method="auto", worker=worker)
    assert plan["mode"] == "pattern"
    assert plan["pattern"] == {
        "pattern_used": "invoke", "delivery_method": "uia-invoke", "action": "invoke",
    }
    assert plan["state"]["enabled"] is True
    result = uia_mod.execute_pattern_click(
        {"hwnd": HWND}, entry, plan["pattern"], worker=worker
    )
    assert button.calls == ["invoke"]
    assert result["delivery"] == {
        "method": "uia-invoke", "pattern_used": "invoke", "pattern_action": "invoke",
    }
    assert result["element_after"] == {"enabled": True, "focused": False}


def test_pattern_toggle_select_and_expand_collapse_execute():
    checkbox = _El([2, 1], 50002, "chk", patterns=("invoke", "toggle"), checked=0)
    item = _El([2, 2], 50007, "li", patterns=("selection-item",))
    combo = _El([2, 3], 50003, "combo", patterns=("expand-collapse",),
                expand_state=uia_mod.EXPAND_COLLAPSE_COLLAPSED)
    root = _El([2, 0], 50032, "win", children=[checkbox, item, combo])
    refs = uia_mod.RefMap()
    worker = _FakeWorker(_FakeUia(root))

    _r, chk_entry = _entry(refs, checkbox)
    plan = uia_mod.prepare_click_element({"hwnd": HWND}, chk_entry, worker=worker)
    assert plan["pattern"]["pattern_used"] == "toggle"  # CheckBox prefers Toggle
    res = uia_mod.execute_pattern_click({"hwnd": HWND}, chk_entry, plan["pattern"], worker=worker)
    assert checkbox.checked == 1 and "toggle" in checkbox.calls
    assert res["element_after"]["checked_state"] == "on"
    assert res["delivery"]["method"] == "uia-toggle"

    _r, item_entry = _entry(refs, item)
    plan = uia_mod.prepare_click_element({"hwnd": HWND}, item_entry, worker=worker)
    assert plan["pattern"]["pattern_used"] == "selection-item"
    res = uia_mod.execute_pattern_click({"hwnd": HWND}, item_entry, plan["pattern"], worker=worker)
    assert item.selected is True and res["delivery"]["method"] == "uia-select"

    _r, combo_entry = _entry(refs, combo)
    plan = uia_mod.prepare_click_element({"hwnd": HWND}, combo_entry, worker=worker)
    assert plan["pattern"]["action"] == "expand"
    res = uia_mod.execute_pattern_click({"hwnd": HWND}, combo_entry, plan["pattern"], worker=worker)
    assert combo.expand_state == uia_mod.EXPAND_COLLAPSE_EXPANDED
    assert res["element_after"]["expanded"] is True
    assert res["delivery"]["method"] == "uia-expand"

    # expanded -> the same deterministic mapping collapses
    plan2 = uia_mod.prepare_click_element({"hwnd": HWND}, combo_entry, worker=worker)
    assert plan2["pattern"]["action"] == "collapse"
    res2 = uia_mod.execute_pattern_click({"hwnd": HWND}, combo_entry, plan2["pattern"], worker=worker)
    assert combo.expand_state == uia_mod.EXPAND_COLLAPSE_COLLAPSED
    assert res2["element_after"]["expanded"] is False


def test_pattern_method_without_pattern_is_tool_failure_and_never_falls_back():
    plain = _El([3, 1], 50000, "plain", rect=[0, 0, 100, 100], patterns=())
    root = _El([3, 0], 50032, "win", children=[plain])
    refs = uia_mod.RefMap()
    worker = _FakeWorker(_FakeUia(root))
    _r, entry = _entry(refs, plain)
    with pytest.raises(uia_mod.UiaActionError) as err:
        uia_mod.prepare_click_element({"hwnd": HWND}, entry, method="pattern", worker=worker)
    assert str(err.value) == "element has no invokable/toggle/select pattern"
    # auto falls back to the point plan instead of failing
    plan = uia_mod.prepare_click_element({"hwnd": HWND}, entry, method="auto", worker=worker)
    assert plan["mode"] == "point"
    assert plan["pattern"] is None
    assert plan["center"] == [50, 50]


def test_point_offscreen_scroll_into_view_and_refusals():
    def make(offscreen=True, scroll=True, scroll_error=None, on_scroll=None):
        el = _El([4, 1], 50000, "off", rect=[10, 10, 30, 30], offscreen=offscreen,
                 patterns=("scroll-item",) if scroll else (),
                 scroll_error=scroll_error, on_scroll=on_scroll)
        root = _El([4, 0], 50032, "win", children=[el])
        refs = uia_mod.RefMap()
        _r, entry = _entry(refs, el)
        return el, entry, _FakeWorker(_FakeUia(root))

    # planning never scrolls: would_scroll advertises the inject-time scroll
    el, entry, worker = make(offscreen=True, scroll=True, on_scroll=lambda e: setattr(e, "offscreen", False))
    plan = uia_mod.prepare_click_element({"hwnd": HWND}, entry, method="point", worker=worker)
    assert plan["mode"] == "point" and plan["offscreen"] is True and plan["would_scroll"] is True
    assert el.calls == [], "prepare must not ScrollIntoView before gates/budget"

    # scroll_element_into_view is the inject-time call
    scrolled = uia_mod.scroll_element_into_view({"hwnd": HWND}, entry, worker=worker)
    assert "scroll-into-view" in el.calls
    assert scrolled["state"]["offscreen"] is False
    assert scrolled["center"] == [20, 20]

    el2, entry2, worker2 = make(offscreen=True, scroll=False)
    plan2 = uia_mod.prepare_click_element({"hwnd": HWND}, entry2, method="point", worker=worker2)
    assert plan2["offscreen"] is True and plan2["would_scroll"] is False
    with pytest.raises(uia_mod.UiaActionRefused) as err:
        uia_mod.scroll_element_into_view({"hwnd": HWND}, entry2, worker=worker2)
    assert err.value.code == "element-offscreen"

    el3, entry3, worker3 = make(offscreen=True, scroll=True, scroll_error="scroll blocked")
    with pytest.raises(uia_mod.UiaActionRefused) as err3:
        uia_mod.scroll_element_into_view({"hwnd": HWND}, entry3, worker=worker3)
    assert err3.value.code == "element-offscreen"

    el4, entry4, worker4 = make(offscreen=True, scroll=True)  # stays offscreen
    with pytest.raises(uia_mod.UiaActionRefused) as err4:
        uia_mod.scroll_element_into_view({"hwnd": HWND}, entry4, worker=worker4)
    assert err4.value.code == "element-offscreen"


def test_auto_offscreen_falls_to_point_but_pattern_method_allows_offscreen():
    el = _El([4, 2], 50000, "off", rect=[10, 10, 30, 30], offscreen=True,
             patterns=("invoke", "scroll-item"),
             on_scroll=lambda e: setattr(e, "offscreen", False))
    root = _El([4, 3], 50032, "win", children=[el])
    refs = uia_mod.RefMap()
    _r, entry = _entry(refs, el)
    worker = _FakeWorker(_FakeUia(root))
    auto_plan = uia_mod.prepare_click_element({"hwnd": HWND}, entry, method="auto", worker=worker)
    assert auto_plan["mode"] == "point", "auto requires a non-offscreen element for pattern"
    assert auto_plan["offscreen"] is True and auto_plan["would_scroll"] is True
    assert el.calls == [], "prepare never scrolls; the scroll runs in the inject closure"

    pattern_plan = uia_mod.prepare_click_element({"hwnd": HWND}, entry, method="pattern", worker=worker)
    assert pattern_plan["mode"] == "pattern", "pattern mode works on offscreen elements"
    assert pattern_plan["pattern"]["pattern_used"] == "invoke"


def test_expect_tree_sha1_branches():
    root, button, _edit = _notepad_tree()
    refs = uia_mod.RefMap()
    _ref, entry = _entry(refs, button)
    current_sha = _inspect_sha(root)
    worker = _FakeWorker(_FakeUia(root))

    # 1a: expect matches + live RuntimeId -> allowed, not changed
    plan = uia_mod.prepare_click_element(
        {"hwnd": HWND}, entry, expect_tree_sha1=current_sha, worker=worker
    )
    assert plan["tree_changed"] is False and plan["target_identity_preserved"] is True

    # 1b: expect differs, but target RuntimeId alive + identity preserved -> allowed + flags
    plan = uia_mod.prepare_click_element(
        {"hwnd": HWND}, entry, expect_tree_sha1="0" * 64, worker=worker
    )
    assert plan["tree_changed"] is True and plan["target_identity_preserved"] is True

    # runtime id alive but ControlType changed -> stale
    changed = _El([1, 2], 50004, "ok", name="OK", rect=[100, 100, 200, 130])
    root2 = _El([1, 1], 50032, "win", children=[changed])
    worker2 = _FakeWorker(_FakeUia(root2))
    with pytest.raises(uia_mod.UiaActionRefused) as stale:
        uia_mod.prepare_click_element({"hwnd": HWND}, entry, worker=worker2)
    assert stale.value.code == "element-stale"

    # 2: RuntimeId dead + tree differs + relocatable candidate -> element-stale
    dead_entry = {
        "ref": "e99", "runtime_id": (9, 9), "hwnd": HWND,
        "control_type": 50000, "automation_id": "ok",
    }
    with pytest.raises(uia_mod.UiaActionRefused) as stale2:
        uia_mod.prepare_click_element(
            {"hwnd": HWND}, dead_entry, expect_tree_sha1="0" * 64, worker=worker
        )
    assert stale2.value.code == "element-stale"

    # 3: expect matches the current tree but the RuntimeId is gone -> element-not-found
    with pytest.raises(uia_mod.UiaActionRefused) as missing:
        uia_mod.prepare_click_element(
            {"hwnd": HWND}, dead_entry, expect_tree_sha1=current_sha, worker=worker
        )
    assert missing.value.code == "element-not-found"

    # no candidate at all (unknown automation id) -> element-not-found
    ghost = {
        "ref": "e98", "runtime_id": (9, 8), "hwnd": HWND,
        "control_type": 50000, "automation_id": "not-there",
    }
    with pytest.raises(uia_mod.UiaActionRefused) as missing2:
        uia_mod.prepare_click_element(
            {"hwnd": HWND}, ghost, expect_tree_sha1="0" * 64, worker=worker
        )
    assert missing2.value.code == "element-not-found"

    # without expect_tree_sha1 a dead RuntimeId that would need relocation is stale too
    with pytest.raises(uia_mod.UiaActionRefused) as stale3:
        uia_mod.prepare_click_element({"hwnd": HWND}, dead_entry, worker=worker)
    assert stale3.value.code == "element-stale"


def test_set_value_prepare_execute_readback_and_mismatch_hint():
    edit = _El([5, 1], 50004, "edit", patterns=("value",), value="", is_password=False)
    root = _El([5, 0], 50032, "win", children=[edit])
    refs = uia_mod.RefMap()
    _r, entry = _entry(refs, edit)
    worker = _FakeWorker(_FakeUia(root))

    prep = uia_mod.prepare_set_value({"hwnd": HWND}, entry, worker=worker)
    assert prep["has_value_pattern"] is True and prep["readonly"] is False
    assert prep["state"]["is_password"] is False
    assert all(c != ("set-value", "hello") for c in edit.calls)

    result = uia_mod.execute_set_value({"hwnd": HWND}, entry, "hello", worker=worker)
    assert edit.value == "hello"
    assert result["value_matches"] is True and result["value_len"] == 5
    assert result["readback_available"] is True
    assert "value_normalized_hint" not in result

    # a formatting control normalises the text -> value_matches False + hint, never the text
    edit.normalizer = lambda text: "01/23" if text == "0123" else text
    result2 = uia_mod.execute_set_value({"hwnd": HWND}, entry, "0123", worker=worker)
    assert result2["value_matches"] is False
    assert result2["value_len"] == len("01/23")
    assert "value_normalized_hint" in result2
    assert "0123" not in result2["value_normalized_hint"]
    assert "0123" not in json.dumps(result2)

    # read-only execution re-checks before SetValue
    edit.readonly = True
    edit.value = "unchanged"
    with pytest.raises(uia_mod.UiaActionError) as err:
        uia_mod.execute_set_value({"hwnd": HWND}, entry, "x", worker=worker)
    assert "element-readonly" in str(err.value)
    assert edit.value == "unchanged"


def test_set_value_password_never_fetches_value_pattern():
    pw = _El([5, 2], 50004, "pw", patterns=("value",), is_password=True, value="secret")
    root = _El([5, 3], 50032, "win", children=[pw])
    refs = uia_mod.RefMap()
    _r, entry = _entry(refs, pw)
    worker = _FakeWorker(_FakeUia(root))
    prep = uia_mod.prepare_set_value({"hwnd": HWND}, entry, worker=worker)
    assert prep["state"]["is_password"] is True
    assert prep["has_value_pattern"] is False
    assert "value" not in pw.pattern_requests, "password field never fetches the ValuePattern"


# =========================================================================
# Server wiring: click_element / set_value / dry_run / audit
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


def _make_server(tmp_path, monkeypatch):
    srv = ComputerUseServer(
        budget=0,
        ttl_days=1,
        audit_root=str(tmp_path / "audit"),
        log=lambda _m: None,
        indicator=None,
        filter_backend=_FakeFilter(),
        shared=True,
        image_ledger=ImageLedger(),
    )
    srv._runtime_ready = True
    monkeypatch.setattr(cu_server, "DEFAULT_SET_VALUE_SETTLE_MS", 0)
    monkeypatch.setattr(
        safety_mod, "secure_desktop_probe",
        lambda frame_image=None: {"active": False, "reason": None},
    )
    monkeypatch.setattr(
        safety_mod, "target_elevation",
        lambda x, y, **kw: {"verdict": "ok", "detail": None, "target": None},
    )
    monkeypatch.setattr(safety_mod, "own_integrity_rid", lambda: 0x2000)
    monkeypatch.setattr(safety_mod, "integrity_rid_of_pid", lambda pid: 0x2000)
    monkeypatch.setattr(input_mod, "describe_window", lambda hwnd: dict(WIN, hwnd=int(hwnd)))
    monkeypatch.setattr(input_mod, "foreground_window", lambda: dict(WIN))
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [dict(WIN)])
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: True)
    monkeypatch.setattr(input_mod, "window_rect", lambda hwnd: [0, 0, 800, 600])
    monkeypatch.setattr(
        input_mod, "window_at_skip_own",
        lambda x, y, own=None: dict(WIN),
    )
    monkeypatch.setattr(input_mod, "root_window", lambda hwnd: int(hwnd or 0))
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: None)
    monkeypatch.setattr(cb, "visible_window_rect", lambda hwnd: [0, 0, 800, 600])
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [dict(_TARGET_Z)])
    monkeypatch.setattr(capture_mod, "virtual_screen", lambda: {"x": 0, "y": 0, "w": 800, "h": 600})
    monkeypatch.setattr(
        "computeruse.dpi.dpi_report",
        lambda: {"scale": 1.0, "dpi": 96, "dpi_aware": True, "method": "test"},
    )
    image = Image.new("RGB", (800, 600), (10, 20, 30))
    frame = Frame(
        raw=image.tobytes(), width=800, height=600, left=0, top=0,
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


def _bind_worker(monkeypatch, root):
    worker = _FakeWorker(_FakeUia(root, HWND))
    monkeypatch.setattr(uia_mod, "default_worker", lambda: worker)
    return worker


def _register(srv, el, hwnd=HWND):
    return srv._uia_refs.ref_for(
        el.rid, hwnd, control_type=el.control_type, automation_id=el.automation_id
    )


def test_click_element_pattern_reply_audit_budget_and_no_mouse(tmp_path, monkeypatch):
    root, button, _edit = _notepad_tree()
    _bind_worker(monkeypatch, root)
    clicks = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    focuses = []
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: focuses.append(hwnd) or True)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, button)

    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is True
    assert body["delivery"] == {
        "method": "uia-invoke", "pattern_used": "invoke", "pattern_action": "invoke",
    }
    assert body["element_after"] == {"enabled": True, "focused": False}
    assert button.calls == ["invoke"]
    assert clicks == [] and focuses == [], "pattern mode never moves the mouse or focuses"
    assert body["verdict"] in ("changed", "no-observable-change")
    assert body["pixel_evidence_valid"] is True and body["occlusion_free"] is True
    assert body["budget"]["used"] == 1
    row = _rows(srv)[-1]
    assert row["action"] == "click_element" and row["verdict"] == body["verdict"]
    assert row["args_echo"]["ref"] == ref
    srv.call_tool("stop", {})


def test_click_element_pattern_background_pixel_evidence_false_hint(tmp_path, monkeypatch):
    root, button, _edit = _notepad_tree()
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    occluder = {"hwnd": 111, "rect": [0, 0, 900, 700], "visible": True, "minimized": False,
                "class": "Explorer", "process": "explorer.exe"}
    monkeypatch.setattr(cb, "enumerate_z_windows", lambda: [occluder, dict(_TARGET_Z)])
    srv.call_tool("start", {})
    ref = _register(srv, button)
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is True
    assert body["delivery"]["method"] == "uia-invoke"
    assert body["verdict"] == "capture-contaminated"
    assert body["pixel_evidence_valid"] is False
    assert body["capture_reason"] == "occluded-target-window"
    assert "postcondition" in body["hint"] or "element_after" in body["hint"]
    assert button.calls == ["invoke"]
    srv.call_tool("stop", {})


def test_click_element_point_occluded_then_click_delivery(tmp_path, monkeypatch):
    button = _El([6, 1], 50000, "plain", rect=[100, 100, 200, 130], patterns=())
    root = _El([6, 0], 50032, "win", children=[button])
    _bind_worker(monkeypatch, root)
    click_calls = []
    srv = _make_server(tmp_path, monkeypatch)
    monkeypatch.setattr(
        input_mod,
        "click",
        lambda x, y, button="left", clicks=1, modifiers=None: click_calls.append(
            (x, y, button, clicks, modifiers)
        ),
    )
    srv.call_tool("start", {})
    ref = _register(srv, button)

    # covered by another window -> element-occluded, nothing clicked, budget untouched
    monkeypatch.setattr(
        input_mod, "window_at_skip_own",
        lambda x, y, own=None: {"hwnd": 333, "title": "Cover", "process": "other.exe", "pid": 7,
                                "rect": [0, 0, 800, 600]},
    )
    covered = _body(srv.call_tool("click_element", {"ref": ref, "method": "auto", "settle_ms": 0}))
    assert covered["ok"] is False and covered["refused"] == "element-occluded"
    assert "verdict" not in covered
    assert srv.budget.used == 0
    assert click_calls == []

    # not covered -> mouse delivery + element_after
    monkeypatch.setattr(input_mod, "window_at_skip_own", lambda x, y, own=None: dict(WIN))
    body = _body(srv.call_tool("click_element", {"ref": ref, "method": "auto", "settle_ms": 0}))
    assert body["ok"] is True, (body.get("injection_error"), body.get("refused"), body.get("hint"))
    assert body["delivery"] == {"method": "mouse", "pattern_used": None}
    assert click_calls == [(150, 115, "left", 1, [])]
    assert body["element_after"] == {"enabled": True, "focused": False}
    assert body["budget"]["used"] == 1
    srv.call_tool("stop", {})


def test_click_element_point_offscreen_refusal(tmp_path, monkeypatch):
    button = _El([6, 2], 50000, "off", rect=[100, 100, 200, 130], patterns=(), offscreen=True)
    root = _El([6, 3], 50032, "win", children=[button])
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, button)
    body = _body(srv.call_tool("click_element", {"ref": ref, "method": "point", "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "element-offscreen"
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_click_element_method_pattern_no_pattern_is_tool_failure(tmp_path, monkeypatch):
    button = _El([6, 4], 50000, "plain", rect=[100, 100, 200, 130], patterns=())
    root = _El([6, 5], 50032, "win", children=[button])
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, button)
    with pytest.raises(ToolFailure) as err:
        srv.call_tool("click_element", {"ref": ref, "method": "pattern"})
    assert str(err.value) == "element has no invokable/toggle/select pattern"
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_click_element_expect_sha_flags_and_refusals(tmp_path, monkeypatch):
    root, button, _edit = _notepad_tree()
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, button)
    good_sha = _inspect_sha(root)

    matched = _body(
        srv.call_tool("click_element",
                      {"ref": ref, "expect_tree_sha1": good_sha, "settle_ms": 0})
    )
    assert matched["ok"] is True
    assert matched["tree_changed"] is False and matched["target_identity_preserved"] is True

    changed = _body(
        srv.call_tool("click_element",
                      {"ref": ref, "expect_tree_sha1": "0" * 64, "settle_ms": 0})
    )
    assert changed["ok"] is True
    assert changed["tree_changed"] is True and changed["target_identity_preserved"] is True

    # stale: RuntimeId gone + candidate + expect mismatch -> element-stale
    stale_ref = srv._uia_refs.ref_for([9, 9], HWND, control_type=50000, automation_id="ok")
    stale = _body(
        srv.call_tool("click_element",
                      {"ref": stale_ref, "expect_tree_sha1": "0" * 64, "settle_ms": 0})
    )
    assert stale["ok"] is False and stale["refused"] == "element-stale"
    assert "verdict" not in stale

    # expect matches the current tree but the RuntimeId is gone -> element-not-found
    missing = _body(
        srv.call_tool("click_element",
                      {"ref": stale_ref, "expect_tree_sha1": good_sha, "settle_ms": 0})
    )
    assert missing["ok"] is False and missing["refused"] == "element-not-found"

    # unknown ref -> element-not-found
    unknown = _body(srv.call_tool("click_element", {"ref": "e404"}))
    assert unknown["ok"] is False and unknown["refused"] == "element-not-found"
    srv.call_tool("stop", {})


def test_click_element_disabled_and_needs_elevation(tmp_path, monkeypatch):
    disabled = _El([7, 1], 50000, "ok", rect=[100, 100, 200, 130], patterns=("invoke",),
                   enabled=False)
    root = _El([7, 0], 50032, "win", children=[disabled])
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, disabled)
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "element-disabled"
    assert disabled.calls == [] and srv.budget.used == 0

    disabled.enabled = True
    monkeypatch.setattr(safety_mod, "integrity_rid_of_pid", lambda pid: 0x3000)
    elevated = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert elevated["ok"] is False and elevated["refused"] == "needs-elevation"
    assert disabled.calls == [] and srv.budget.used == 0
    srv.call_tool("stop", {})


def test_click_element_window_argument_checks_ref_window_and_never_focuses(tmp_path, monkeypatch):
    root, button, _edit = _notepad_tree()
    _bind_worker(monkeypatch, root)
    focuses = []
    monkeypatch.setattr(input_mod, "focus_window", lambda hwnd: focuses.append(hwnd) or True)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, button, hwnd=HWND)

    ok = _body(srv.call_tool("click_element", {"ref": ref, "window": "Target", "settle_ms": 0}))
    assert ok["ok"] is True and focuses == []

    other = {"hwnd": 333, "title": "Other window", "process": "other.exe", "pid": 7,
             "rect": [0, 0, 400, 300]}
    monkeypatch.setattr(input_mod, "find_windows", lambda pattern, limit=8: [other])
    mismatch = _body(srv.call_tool("click_element", {"ref": ref, "window": "Other"}))
    assert mismatch["ok"] is False and mismatch["refused"] == "target-mismatch"
    assert focuses == []
    srv.call_tool("stop", {})


def test_set_value_end_to_end_readback_audit_privacy_and_budget(tmp_path, monkeypatch):
    root, _button, edit = _notepad_tree()
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, edit)
    marker = "S3CRET-TEXT-9c1f"
    body = _body(srv.call_tool("set_value", {"ref": ref, "text": marker}))
    assert body["ok"] is True
    assert body["value_matches"] is True
    assert body["value_len"] == len(marker)
    assert body["readback_available"] is True
    assert body["delivery"] == {"method": "uia-value", "pattern_used": "value"}
    assert edit.value == marker
    assert body["verdict"] == "no-observable-change" and body["pixel_evidence_valid"] is True
    assert "value_matches" in body["hint"] and "改用 key" not in body["hint"]
    assert body["budget"]["used"] == 1
    assert marker not in json.dumps(body), "set_value reply never echoes the text"
    assert body["args_echo"]["text_len"] == len(marker)
    assert "text" not in body["args_echo"]
    raw_audit = json.dumps(_rows(srv), ensure_ascii=False)
    assert marker not in raw_audit, "set_value audit row never stores the text"
    row = _rows(srv)[-1]
    assert row["action"] == "set_value"
    assert row["args_echo"]["text_len"] == len(marker)
    assert len(row["args_echo"]["text_sha1_8"]) == 8
    srv.call_tool("stop", {})


def test_set_value_mismatch_hint_password_readonly_and_elevation(tmp_path, monkeypatch):
    root, _button, edit = _notepad_tree()
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, edit)

    edit.normalizer = lambda text: "01/23"
    body = _body(srv.call_tool("set_value", {"ref": ref, "text": "0123"}))
    assert body["ok"] is True and body["value_matches"] is False
    assert body["value_len"] == len("01/23")
    assert "value_normalized_hint" in body
    assert "0123" not in json.dumps(body)
    assert "0123" not in json.dumps(_rows(srv), ensure_ascii=False)

    # password field -> sensitive-target (never SetValue, no budget)
    edit.normalizer = None
    edit.is_password = True
    edit.value = "secret"
    before_calls = list(edit.calls)
    pw = _body(srv.call_tool("set_value", {"ref": ref, "text": "hunter2"}))
    assert pw["ok"] is False and pw["refused"] == "sensitive-target"
    assert "need_human" in pw["hint"]
    assert edit.calls == before_calls and edit.value == "secret"
    used_before = srv.budget.used
    assert used_before == 1

    # password-manager process refuses even when IsPassword is false
    edit.is_password = False
    monkeypatch.setattr(
        input_mod, "describe_window",
        lambda hwnd: dict(WIN, hwnd=int(hwnd), process="keepass.exe"),
    )
    pm = _body(srv.call_tool("set_value", {"ref": ref, "text": "x"}))
    assert pm["refused"] == "sensitive-target"
    monkeypatch.setattr(input_mod, "describe_window", lambda hwnd: dict(WIN, hwnd=int(hwnd)))

    # read-only -> ToolFailure, nothing written
    edit.readonly = True
    edit.value = "keep"
    with pytest.raises(ToolFailure) as ro:
        srv.call_tool("set_value", {"ref": ref, "text": "new"})
    assert "element-readonly" in str(ro.value)
    assert edit.value == "keep"

    # no ValuePattern -> ToolFailure
    edit.readonly = False
    edit.pattern_kinds = []
    with pytest.raises(ToolFailure) as novp:
        srv.call_tool("set_value", {"ref": ref, "text": "new"})
    assert "no ValuePattern" in str(novp.value)

    # elevated target -> needs-elevation
    edit.pattern_kinds = ["value"]
    monkeypatch.setattr(safety_mod, "integrity_rid_of_pid", lambda pid: 0x3000)
    elev = _body(srv.call_tool("set_value", {"ref": ref, "text": "new"}))
    assert elev["ok"] is False and elev["refused"] == "needs-elevation"
    srv.call_tool("stop", {})


def test_dry_run_click_element_and_set_value_resolve_without_acting(tmp_path, monkeypatch):
    root, button, edit = _notepad_tree()
    _bind_worker(monkeypatch, root)
    clicks = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: clicks.append(a))
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, button)
    marker = "S3CRET-DRY-77a1"

    dry = _body(srv.call_tool("click_element", {"ref": ref, "dry_run": True}))
    assert dry["ok"] is True and dry["dry_run"] is True
    assert dry["would_do"]["requires_focus"] is False
    assert dry["would_do"]["inject"] is True
    uia_plan = dry["would_do"]["uia"]
    assert uia_plan["mode"] == "pattern"
    assert uia_plan["delivery_plan"]["pattern_used"] == "invoke"
    assert uia_plan["element"]["role"] == "Button"
    assert "name" not in uia_plan["element"]
    assert uia_plan["ref"] == ref
    assert button.calls == [] and clicks == [], "dry run never invokes a pattern or clicks"
    assert srv.budget.used == 0

    edit_ref = _register(srv, edit)
    dry_sv = _body(srv.call_tool("set_value", {"ref": edit_ref, "text": marker, "dry_run": True}))
    assert dry_sv["ok"] is True and dry_sv["dry_run"] is True
    assert dry_sv["would_do"]["uia"]["has_value_pattern"] is True
    assert dry_sv["would_do"]["uia"]["readonly"] is False
    assert edit.value == ""
    assert marker not in json.dumps(dry_sv)
    assert marker not in json.dumps(_rows(srv), ensure_ascii=False)
    assert dry_sv["args_echo"]["text_len"] == len(marker)
    assert srv.budget.used == 0

    stale_ref = srv._uia_refs.ref_for([9, 9], HWND, control_type=50000, automation_id="ok")
    stale = _body(srv.call_tool("click_element", {"ref": stale_ref, "dry_run": True}))
    assert stale["ok"] is False and stale["refused"] == "element-stale"
    missing = _body(srv.call_tool("set_value", {"ref": "e404", "text": "x", "dry_run": True}))
    assert missing["ok"] is False and missing["refused"] == "element-not-found"
    srv.call_tool("stop", {})


def test_dry_run_click_element_reports_would_refuse_when_disabled(tmp_path, monkeypatch):
    button = _El([8, 1], 50000, "ok", rect=[10, 10, 50, 40], patterns=("invoke",), enabled=False)
    root = _El([8, 0], 50032, "win", children=[button])
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, button)
    dry = _body(srv.call_tool("click_element", {"ref": ref, "dry_run": True}))
    assert dry["ok"] is True
    assert dry["would_do"]["uia"]["would_refuse"] == "element-disabled"
    assert dry["preflight"]["would_refuse"] == "element-disabled"
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_dry_run_offscreen_point_does_not_scroll_or_invoke(tmp_path, monkeypatch):
    button = _El([8, 2], 50000, "off", rect=[10, 10, 50, 40], offscreen=True,
                 patterns=("scroll-item",),
                 on_scroll=lambda e: setattr(e, "offscreen", False))
    root = _El([8, 3], 50032, "win", children=[button])
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, button)
    dry = _body(srv.call_tool("click_element", {"ref": ref, "dry_run": True}))
    assert dry["ok"] is True
    uia_plan = dry["would_do"]["uia"]
    assert uia_plan["mode"] == "point"
    assert uia_plan["offscreen"] is True and uia_plan["would_scroll"] is True
    assert button.calls == [], "dry run must not ScrollIntoView or click"
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


def test_click_element_needs_elevation_refuses_and_budget_stays_zero(tmp_path, monkeypatch):
    root, button, _edit = _notepad_tree()
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, button)
    monkeypatch.setattr(safety_mod, "integrity_rid_of_pid", lambda pid: 0x3000)
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "needs-elevation"
    assert "verdict" not in body
    assert button.calls == []
    assert srv.budget.used == 0
    srv.call_tool("stop", {})


# =========================================================================
# Fix pack: inject refusals refund budget, scroll ordering, dry-run occlusion
# =========================================================================


def test_execute_set_value_second_guards_refuse_password_and_readonly():
    edit = _El([9, 1], 50004, "edit", patterns=("value",), value="keep")
    root = _El([9, 0], 50032, "win", children=[edit])
    refs = uia_mod.RefMap()
    _r, entry = _entry(refs, edit)
    worker = _FakeWorker(_FakeUia(root))

    edit.readonly = True
    with pytest.raises(uia_mod.UiaActionError) as err:
        uia_mod.execute_set_value({"hwnd": HWND}, entry, "x", worker=worker)
    assert "element-readonly" in str(err.value)
    assert edit.value == "keep"
    assert not any(isinstance(c, tuple) and c[0] == "set-value" for c in edit.calls)

    edit.readonly = False
    edit.is_password = True
    edit.value = "secret"
    with pytest.raises(uia_mod.UiaActionRefused) as pw:
        uia_mod.execute_set_value({"hwnd": HWND}, entry, "x", worker=worker)
    assert pw.value.code == "sensitive-target"
    assert edit.value == "secret"

    edit.is_password = False
    with pytest.raises(uia_mod.UiaActionRefused) as pm:
        uia_mod.execute_set_value(
            {"hwnd": HWND}, entry, "x", worker=worker, password_process=True
        )
    assert pm.value.code == "sensitive-target"
    assert edit.value == "secret"


def test_click_element_inject_refusal_is_structured_and_refunds_budget(tmp_path, monkeypatch):
    root, button, _edit = _notepad_tree()
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, button)

    def boom(*a, **k):
        raise uia_mod.UiaActionRefused("element-stale", "gone during inject")

    monkeypatch.setattr(uia_mod, "execute_pattern_click", boom)
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "element-stale"
    assert "verdict" not in body and "delivery" not in body
    assert body["budget"]["used"] == 0 and srv.budget.used == 0
    assert _rows(srv)[-1]["refused"] == "element-stale"
    srv.call_tool("stop", {})


def test_set_value_inject_refusal_is_structured_and_refunds_budget(tmp_path, monkeypatch):
    root, _button, edit = _notepad_tree()
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, edit)

    def boom(*a, **k):
        raise uia_mod.UiaActionRefused("sensitive-target", "became a password field")

    monkeypatch.setattr(uia_mod, "execute_set_value", boom)
    body = _body(srv.call_tool("set_value", {"ref": ref, "text": "hello"}))
    assert body["ok"] is False and body["refused"] == "sensitive-target"
    assert "need_human" in body["hint"]
    assert "verdict" not in body and "delivery" not in body
    assert body["budget"]["used"] == 0 and srv.budget.used == 0
    assert "hello" not in json.dumps(body)
    assert "hello" not in json.dumps(_rows(srv), ensure_ascii=False)
    srv.call_tool("stop", {})


def test_click_element_inject_timeout_hint_says_result_unknown(tmp_path, monkeypatch):
    root, button, _edit = _notepad_tree()
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    srv.call_tool("start", {})
    ref = _register(srv, button)

    def boom(*a, **k):
        raise uia_mod.UiaTimeout("uia-timeout")

    monkeypatch.setattr(uia_mod, "execute_pattern_click", boom)
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is False
    assert "injection_error" in body and "UiaTimeout" in body["injection_error"]
    assert "结果未知" in body["hint"]
    assert "inspect" in body["hint"] and "screenshot" in body["hint"]
    assert "什么都没有发生" not in body["hint"]
    assert srv.budget.used == 1, "a timed-out UIA action stays charged (result unknown)"
    srv.call_tool("stop", {})


def _scrollable_button(offscreen=True, after_rect=(300, 200, 340, 240)):
    def on_scroll(el):
        el.offscreen = False
        el.rect = list(after_rect)

    button = _El([10, 1], 50000, "plain", rect=[10, 10, 50, 40], offscreen=offscreen,
                 patterns=("scroll-item",), on_scroll=on_scroll)
    root = _El([10, 0], 50032, "win", children=[button])
    return root, button


def test_click_element_scrolls_inside_inject_after_gates_and_budget(tmp_path, monkeypatch):
    root, button = _scrollable_button()
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    click_calls = []
    monkeypatch.setattr(
        input_mod,
        "click",
        lambda x, y, button="left", clicks=1, modifiers=None: click_calls.append((x, y)),
    )
    srv.call_tool("start", {})
    ref = _register(srv, button)

    # a pre-flight refusal (panic) must not scroll the user's container
    srv.panic.state = "user"
    refused = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert refused["ok"] is False and refused["refused"] == "user-took-control"
    assert button.calls == [] and srv.budget.used == 0
    srv.panic.state = "ai"

    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is True, body
    assert "scroll-into-view" in button.calls, "scroll runs in inject after gates/budget"
    assert click_calls == [(320, 220)], "click uses the post-scroll rect centre"
    assert body["delivery"] == {"method": "mouse", "pattern_used": None}
    assert body["budget"]["used"] == 1
    srv.call_tool("stop", {})


def test_scroll_then_occluded_refuses_element_occluded_and_refunds_budget(tmp_path, monkeypatch):
    root, button = _scrollable_button()
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    monkeypatch.setattr(
        input_mod,
        "window_at_skip_own",
        lambda x, y, own=None: {"hwnd": 333, "title": "Cover", "process": "other.exe", "pid": 7,
                                "rect": [0, 0, 800, 600]},
    )
    click_calls = []
    monkeypatch.setattr(input_mod, "click", lambda *a, **k: click_calls.append(a))
    srv.call_tool("start", {})
    ref = _register(srv, button)
    body = _body(srv.call_tool("click_element", {"ref": ref, "settle_ms": 0}))
    assert body["ok"] is False and body["refused"] == "element-occluded"
    assert "verdict" not in body and "delivery" not in body
    assert "scroll-into-view" in button.calls
    assert click_calls == []
    assert body["budget"]["used"] == 0 and srv.budget.used == 0
    srv.call_tool("stop", {})


def test_dry_run_point_predicts_occlusion(tmp_path, monkeypatch):
    button = _El([11, 1], 50000, "plain", rect=[100, 100, 200, 130], patterns=())
    root = _El([11, 0], 50032, "win", children=[button])
    _bind_worker(monkeypatch, root)
    srv = _make_server(tmp_path, monkeypatch)
    monkeypatch.setattr(
        input_mod,
        "window_at_skip_own",
        lambda x, y, own=None: {"hwnd": 333, "title": "Cover", "process": "other.exe", "pid": 7,
                                "rect": [0, 0, 800, 600]},
    )
    srv.call_tool("start", {})
    ref = _register(srv, button)
    dry = _body(srv.call_tool("click_element", {"ref": ref, "method": "point", "dry_run": True}))
    assert dry["ok"] is True
    assert dry["would_do"]["uia"]["would_refuse"] == "element-occluded"
    assert dry["preflight"]["would_refuse"] == "element-occluded"
    assert srv.budget.used == 0

    monkeypatch.setattr(input_mod, "window_at_skip_own", lambda x, y, own=None: dict(WIN))
    free = _body(srv.call_tool("click_element", {"ref": ref, "method": "point", "dry_run": True}))
    assert free["would_do"]["uia"]["would_refuse"] is None
    srv.call_tool("stop", {})
