"""UIA native accessibility-tree reader for `inspect` (P1-A).

Design constraints (roadmap §5 P1):

* **Static comtypes declarations only.**  The COM interfaces below are declared
  in this module (IID + ordered `_methods_`); runtime code never calls
  `comtypes.client.GetModule("UIAutomationCore.dll")`, so no `comtypes/gen`
  files are written and no typelib version differences are relied on.
* **Dedicated STA thread.**  Every UIA call runs on one worker thread
  (`CoInitializeEx(COINIT_APARTMENTTHREADED)`); the server thread posts bounded
  requests with a timeout (default 3000 ms, tree scan budget 8000 ms) and a
  `cancel_event`.  A timed-out request is abandoned; repeated timeouts rebuild
  the STA worker (a fresh COM apartment, old objects never shared).
* **Cached properties.**  One `IUIAutomationCacheRequest` batches Name /
  ControlType / AutomationId / ClassName / BoundingRectangle / IsEnabled /
  IsOffscreen / HasKeyboardFocus / IsPassword + pattern availability, read via
  `FindAllBuildCache` so a scan does not cost a dozen cross-process RPCs/node.
* **Password iron law.**  `IsPassword == true` or a password-manager process:
  `ValuePattern.Value` is never read, returned or logged.
* **Pure half first.**  Tree hashing, node formatting, ref map, truncation and
  coord_map are pure functions so tests never need COM.
"""

from __future__ import annotations

import hashlib
import os
import queue
import threading
import time

IS_WINDOWS = os.name == "nt"

try:  # comtypes is a pure-Python COM declaration layer; imported for types only
    import comtypes
    from ctypes import HRESULT, POINTER, c_double, c_int, c_void_p
    from ctypes.wintypes import tagPOINT, tagRECT
    from comtypes import BSTR, COMMETHOD, GUID, IUnknown
    from comtypes.automation import VARIANT, _midlSAFEARRAY

    COMTYPES_AVAILABLE = True
except Exception:  # pragma: no cover - non-Windows / comtypes missing
    comtypes = None
    COMTYPES_AVAILABLE = False

# =========================================================================
# Constants (UIAutomationClient property/pattern IDs + contract limits)
# =========================================================================

CLSID_CUIAutomation = "{FF48DBA4-60EF-4201-AA87-54103EEF594E}"

UIA_RuntimeIdPropertyId = 30000
UIA_BoundingRectanglePropertyId = 30001
UIA_ControlTypePropertyId = 30003
UIA_NamePropertyId = 30005
UIA_HasKeyboardFocusPropertyId = 30008
UIA_IsEnabledPropertyId = 30010
UIA_AutomationIdPropertyId = 30011
UIA_ClassNamePropertyId = 30012
UIA_IsPasswordPropertyId = 30019
UIA_IsOffscreenPropertyId = 30022
UIA_IsExpandCollapsePatternAvailablePropertyId = 30028
UIA_IsInvokePatternAvailablePropertyId = 30031
UIA_IsRangeValuePatternAvailablePropertyId = 30033
UIA_IsScrollItemPatternAvailablePropertyId = 30035
UIA_IsSelectionItemPatternAvailablePropertyId = 30036
UIA_IsSelectionPatternAvailablePropertyId = 30037
UIA_IsTogglePatternAvailablePropertyId = 30041
UIA_IsValuePatternAvailablePropertyId = 30043
UIA_ValueValuePropertyId = 30045

# Pattern IDs (UIAutomationClient.h) used by the P1-C element actions.
UIA_InvokePatternId = 10000
UIA_ValuePatternId = 10002
UIA_ExpandCollapsePatternId = 10005
UIA_SelectionItemPatternId = 10010
UIA_TogglePatternId = 10015
UIA_ScrollItemPatternId = 10017

# TogglePattern.ToggleState / ExpandCollapseState enum values.
TOGGLE_STATE_OFF = 0
TOGGLE_STATE_ON = 1
TOGGLE_STATE_INDETERMINATE = 2
TOGGLE_STATE_NAMES = {
    TOGGLE_STATE_OFF: "off",
    TOGGLE_STATE_ON: "on",
    TOGGLE_STATE_INDETERMINATE: "indeterminate",
}
EXPAND_COLLAPSE_COLLAPSED = 0
EXPAND_COLLAPSE_EXPANDED = 1
EXPAND_COLLAPSE_PARTIALLY_EXPANDED = 2
EXPAND_COLLAPSE_LEAF_NODE = 3

# Pattern name (as in the node `patterns` list) -> (pattern id, static interface name).
PATTERN_IDS = {
    "invoke": (UIA_InvokePatternId, "IUIAutomationInvokePattern"),
    "value": (UIA_ValuePatternId, "IUIAutomationValuePattern"),
    "expand-collapse": (UIA_ExpandCollapsePatternId, "IUIAutomationExpandCollapsePattern"),
    "selection-item": (UIA_SelectionItemPatternId, "IUIAutomationSelectionItemPattern"),
    "toggle": (UIA_TogglePatternId, "IUIAutomationTogglePattern"),
    "scroll-item": (UIA_ScrollItemPatternId, "IUIAutomationScrollItemPattern"),
}

TREE_SCOPE_ELEMENT = 1
TREE_SCOPE_CHILDREN = 2

DEFAULT_MAX_DEPTH = 6
DEFAULT_MAX_NODES = 80
MAX_DEPTH_LIMIT = 16
MAX_NODES_LIMIT = 500
DEFAULT_REQUEST_TIMEOUT_MS = 3000
DEFAULT_SCAN_BUDGET_MS = 8000
NAME_MAX_CHARS = 120
VALUE_MAX_CHARS = 200

TRUNCATED_HINT = "Use root_ref to inspect inside a container without raising max_nodes."
DEGRADED_HINT = (
    "The UIA tree is unavailable for this window (Chromium/Electron may expose few or no "
    "nodes). Fall back to screenshot / list_windows / coordinate actions, or pass expect_title "
    "to key/type_text."
)
DEFAULT_COORD_FORMULA = (
    "screen_x = origin_x + attached_px_x * attached_to_capture_scale_x; screen_y likewise "
    "(use coord_space='image' to let server compute)"
)

CONTROL_TYPE_NAMES = {
    50000: "Button",
    50001: "Calendar",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "Edit",
    50005: "Hyperlink",
    50006: "Image",
    50007: "ListItem",
    50008: "List",
    50009: "Menu",
    50010: "MenuBar",
    50011: "MenuItem",
    50012: "ProgressBar",
    50013: "RadioButton",
    50014: "ScrollBar",
    50015: "Slider",
    50016: "Spinner",
    50017: "StatusBar",
    50018: "Tab",
    50019: "TabItem",
    50020: "Text",
    50021: "ToolBar",
    50022: "ToolTip",
    50023: "Tree",
    50024: "TreeItem",
    50025: "Custom",
    50026: "Group",
    50027: "Thumb",
    50028: "DataGrid",
    50029: "DataItem",
    50030: "Document",
    50031: "SplitButton",
    50032: "Window",
    50033: "Pane",
    50034: "Header",
    50035: "HeaderItem",
    50036: "Table",
    50037: "TitleBar",
    50038: "Separator",
    50039: "SemanticZoom",
    50040: "AppBar",
}

# Pattern availability -> lowercase pattern name in the node's `patterns` list.
PATTERN_AVAILABILITY = (
    ("invoke", UIA_IsInvokePatternAvailablePropertyId),
    ("toggle", UIA_IsTogglePatternAvailablePropertyId),
    ("expand-collapse", UIA_IsExpandCollapsePatternAvailablePropertyId),
    ("selection-item", UIA_IsSelectionItemPatternAvailablePropertyId),
    ("selection", UIA_IsSelectionPatternAvailablePropertyId),
    ("scroll-item", UIA_IsScrollItemPatternAvailablePropertyId),
    ("range-value", UIA_IsRangeValuePatternAvailablePropertyId),
    ("value", UIA_IsValuePatternAvailablePropertyId),
)

# Cached properties requested up-front.  `UIA_ValueValuePropertyId` is
# deliberately NOT cached here: a password field's value must never be pulled
# across the process boundary into our cache at all.
CACHE_PROPERTY_IDS = (
    UIA_ControlTypePropertyId,
    UIA_NamePropertyId,
    UIA_AutomationIdPropertyId,
    UIA_ClassNamePropertyId,
    UIA_BoundingRectanglePropertyId,
    UIA_IsEnabledPropertyId,
    UIA_IsOffscreenPropertyId,
    UIA_HasKeyboardFocusPropertyId,
    UIA_IsPasswordPropertyId,
) + tuple(pid for _name, pid in PATTERN_AVAILABILITY)

PASSWORD_MANAGER_PROCESSES = frozenset({
    "keepass.exe",
    "keepassxc.exe",
    "keepassxc-proxy.exe",
    "keepassx.exe",
    "1password.exe",
    "1passwordbeta.exe",
    "bitwarden.exe",
    "dashlane.exe",
    "lastpass.exe",
    "keeper.exe",
    "roboform.exe",
    "enpass.exe",
    "protonpass.exe",
})

if COMTYPES_AVAILABLE:
    class IAccessible(IUnknown):
        pass

    class IUIAutomationEventHandler(IUnknown):
        pass

    class IUIAutomationFocusChangedEventHandler(IUnknown):
        pass

    class IUIAutomationPropertyChangedEventHandler(IUnknown):
        pass

    class IUIAutomationProxyFactory(IUnknown):
        pass

    class IUIAutomationProxyFactoryEntry(IUnknown):
        pass

    class IUIAutomationProxyFactoryMapping(IUnknown):
        pass

    class IUIAutomationStructureChangedEventHandler(IUnknown):
        pass

    class IUIAutomationTreeWalker(IUnknown):
        pass


    TreeScope = c_int
    PropertyConditionFlags = c_int
    AutomationElementMode = c_int
    OrientationType = c_int
    ToggleState = c_int
    ExpandCollapseState = c_int

    class IUIAutomation(IUnknown):
        _case_insensitive_ = True
        _iid_ = GUID('{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}')
        _idlflags_ = []

    class IUIAutomationElement(IUnknown):
        _case_insensitive_ = True
        _iid_ = GUID('{D22108AA-8AC5-49A5-837B-37BBB3D7591E}')
        _idlflags_ = []

    class IUIAutomationElementArray(IUnknown):
        _case_insensitive_ = True
        _iid_ = GUID('{14314595-B4BC-4055-95F2-58F2E42C9855}')
        _idlflags_ = []

    class IUIAutomationCacheRequest(IUnknown):
        _case_insensitive_ = True
        _iid_ = GUID('{B32A92B5-BC25-4078-9C08-D7EE95C48E03}')
        _idlflags_ = []

    class IUIAutomationCondition(IUnknown):
        _case_insensitive_ = True
        _iid_ = GUID('{352FFBA8-0973-437C-A61F-F64CAFD81DF9}')
        _idlflags_ = []

    # Pattern interfaces used by click_element / set_value (P1-C).  IIDs and
    # vtable order taken from the system UIAutomationCore typelib once and
    # frozen here as static declarations (no runtime GetModule).
    class IUIAutomationInvokePattern(IUnknown):
        _case_insensitive_ = True
        _iid_ = GUID('{FB377FBE-8EA6-46D5-9C73-6499642D3059}')
        _idlflags_ = []

    class IUIAutomationTogglePattern(IUnknown):
        _case_insensitive_ = True
        _iid_ = GUID('{94CF8058-9B8D-4AB9-8BFD-4CD0A33C8C70}')
        _idlflags_ = []

    class IUIAutomationSelectionItemPattern(IUnknown):
        _case_insensitive_ = True
        _iid_ = GUID('{A8EFA66A-0FDA-421A-9194-38021F3578EA}')
        _idlflags_ = []

    class IUIAutomationExpandCollapsePattern(IUnknown):
        _case_insensitive_ = True
        _iid_ = GUID('{619BE086-1F4E-4EE4-BAFA-210128738730}')
        _idlflags_ = []

    class IUIAutomationScrollItemPattern(IUnknown):
        _case_insensitive_ = True
        _iid_ = GUID('{B488300F-D015-4F19-9C29-BB595E3645EF}')
        _idlflags_ = []

    class IUIAutomationValuePattern(IUnknown):
        _case_insensitive_ = True
        _iid_ = GUID('{A94CD8B1-0844-4CD6-9D2D-640537AB39E9}')
        _idlflags_ = []

    IUIAutomation._methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            'CompareElements',
            (['in'], POINTER(IUIAutomationElement), 'el1'),
            (['in'], POINTER(IUIAutomationElement), 'el2'),
            (['out', 'retval'], POINTER(c_int), 'areSame')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CompareRuntimeIds',
            (['in'], _midlSAFEARRAY(c_int), 'runtimeId1'),
            (['in'], _midlSAFEARRAY(c_int), 'runtimeId2'),
            (['out', 'retval'], POINTER(c_int), 'areSame')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetRootElement',
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'root')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'ElementFromHandle',
            (['in'], c_void_p, 'hwnd'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'element')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'ElementFromPoint',
            (['in'], tagPOINT, 'pt'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'element')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetFocusedElement',
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'element')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetRootElementBuildCache',
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'root')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'ElementFromHandleBuildCache',
            (['in'], c_void_p, 'hwnd'),
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'element')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'ElementFromPointBuildCache',
            (['in'], tagPOINT, 'pt'),
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'element')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetFocusedElementBuildCache',
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'element')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateTreeWalker',
            (['in'], POINTER(IUIAutomationCondition), 'pCondition'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationTreeWalker)), 'walker')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'ControlViewWalker',
            (['out', 'retval'], POINTER(POINTER(IUIAutomationTreeWalker)), 'walker')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'ContentViewWalker',
            (['out', 'retval'], POINTER(POINTER(IUIAutomationTreeWalker)), 'walker')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'RawViewWalker',
            (['out', 'retval'], POINTER(POINTER(IUIAutomationTreeWalker)), 'walker')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'RawViewCondition',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'condition',
            )
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'ControlViewCondition',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'condition',
            )
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'ContentViewCondition',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'condition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateCacheRequest',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCacheRequest)),
                'cacheRequest',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateTrueCondition',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'newCondition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateFalseCondition',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'newCondition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreatePropertyCondition',
            (['in'], c_int, 'propertyId'),
            (['in'], VARIANT, 'value'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'newCondition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreatePropertyConditionEx',
            (['in'], c_int, 'propertyId'),
            (['in'], VARIANT, 'value'),
            (['in'], PropertyConditionFlags, 'flags'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'newCondition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateAndCondition',
            (['in'], POINTER(IUIAutomationCondition), 'condition1'),
            (['in'], POINTER(IUIAutomationCondition), 'condition2'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'newCondition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateAndConditionFromArray',
            (['in'], _midlSAFEARRAY(POINTER(IUIAutomationCondition)), 'conditions'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'newCondition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateAndConditionFromNativeArray',
            (['in'], POINTER(POINTER(IUIAutomationCondition)), 'conditions'),
            (['in'], c_int, 'conditionCount'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'newCondition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateOrCondition',
            (['in'], POINTER(IUIAutomationCondition), 'condition1'),
            (['in'], POINTER(IUIAutomationCondition), 'condition2'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'newCondition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateOrConditionFromArray',
            (['in'], _midlSAFEARRAY(POINTER(IUIAutomationCondition)), 'conditions'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'newCondition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateOrConditionFromNativeArray',
            (['in'], POINTER(POINTER(IUIAutomationCondition)), 'conditions'),
            (['in'], c_int, 'conditionCount'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'newCondition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateNotCondition',
            (['in'], POINTER(IUIAutomationCondition), 'condition'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCondition)),
                'newCondition',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'AddAutomationEventHandler',
            (['in'], c_int, 'eventId'),
            (['in'], POINTER(IUIAutomationElement), 'element'),
            (['in'], TreeScope, 'scope'),
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (['in'], POINTER(IUIAutomationEventHandler), 'handler')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'RemoveAutomationEventHandler',
            (['in'], c_int, 'eventId'),
            (['in'], POINTER(IUIAutomationElement), 'element'),
            (['in'], POINTER(IUIAutomationEventHandler), 'handler')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'AddPropertyChangedEventHandlerNativeArray',
            (['in'], POINTER(IUIAutomationElement), 'element'),
            (['in'], TreeScope, 'scope'),
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (['in'], POINTER(IUIAutomationPropertyChangedEventHandler), 'handler'),
            (['in'], POINTER(c_int), 'propertyArray'),
            (['in'], c_int, 'propertyCount')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'AddPropertyChangedEventHandler',
            (['in'], POINTER(IUIAutomationElement), 'element'),
            (['in'], TreeScope, 'scope'),
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (['in'], POINTER(IUIAutomationPropertyChangedEventHandler), 'handler'),
            (['in'], _midlSAFEARRAY(c_int), 'propertyArray')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'RemovePropertyChangedEventHandler',
            (['in'], POINTER(IUIAutomationElement), 'element'),
            (['in'], POINTER(IUIAutomationPropertyChangedEventHandler), 'handler')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'AddStructureChangedEventHandler',
            (['in'], POINTER(IUIAutomationElement), 'element'),
            (['in'], TreeScope, 'scope'),
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (['in'], POINTER(IUIAutomationStructureChangedEventHandler), 'handler')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'RemoveStructureChangedEventHandler',
            (['in'], POINTER(IUIAutomationElement), 'element'),
            (['in'], POINTER(IUIAutomationStructureChangedEventHandler), 'handler')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'AddFocusChangedEventHandler',
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (['in'], POINTER(IUIAutomationFocusChangedEventHandler), 'handler')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'RemoveFocusChangedEventHandler',
            (['in'], POINTER(IUIAutomationFocusChangedEventHandler), 'handler')
        ),
        COMMETHOD([], HRESULT, 'RemoveAllEventHandlers'),
        COMMETHOD(
            [],
            HRESULT,
            'IntNativeArrayToSafeArray',
            (['in'], POINTER(c_int), 'array'),
            (['in'], c_int, 'arrayCount'),
            (['out', 'retval'], POINTER(_midlSAFEARRAY(c_int)), 'safeArray')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'IntSafeArrayToNativeArray',
            (['in'], _midlSAFEARRAY(c_int), 'intArray'),
            (['out'], POINTER(POINTER(c_int)), 'array'),
            (['out', 'retval'], POINTER(c_int), 'arrayCount')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'RectToVariant',
            (['in'], tagRECT, 'rc'),
            (['out', 'retval'], POINTER(VARIANT), 'var')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'VariantToRect',
            (['in'], VARIANT, 'var'),
            (['out', 'retval'], POINTER(tagRECT), 'rc')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'SafeArrayToRectNativeArray',
            (['in'], _midlSAFEARRAY(c_double), 'rects'),
            (['out'], POINTER(POINTER(tagRECT)), 'rectArray'),
            (['out', 'retval'], POINTER(c_int), 'rectArrayCount')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CreateProxyFactoryEntry',
            (['in'], POINTER(IUIAutomationProxyFactory), 'factory'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationProxyFactoryEntry)),
                'factoryEntry',
            )
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'ProxyFactoryMapping',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationProxyFactoryMapping)),
                'factoryMapping',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetPropertyProgrammaticName',
            (['in'], c_int, 'property'),
            (['out', 'retval'], POINTER(BSTR), 'name')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetPatternProgrammaticName',
            (['in'], c_int, 'pattern'),
            (['out', 'retval'], POINTER(BSTR), 'name')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'PollForPotentialSupportedPatterns',
            (['in'], POINTER(IUIAutomationElement), 'pElement'),
            (['out'], POINTER(_midlSAFEARRAY(c_int)), 'patternIds'),
            (['out'], POINTER(_midlSAFEARRAY(BSTR)), 'patternNames')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'PollForPotentialSupportedProperties',
            (['in'], POINTER(IUIAutomationElement), 'pElement'),
            (['out'], POINTER(_midlSAFEARRAY(c_int)), 'propertyIds'),
            (['out'], POINTER(_midlSAFEARRAY(BSTR)), 'propertyNames')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'CheckNotSupported',
            (['in'], VARIANT, 'value'),
            (['out', 'retval'], POINTER(c_int), 'isNotSupported')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'ReservedNotSupportedValue',
            (['out', 'retval'], POINTER(POINTER(IUnknown)), 'notSupportedValue')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'ReservedMixedAttributeValue',
            (['out', 'retval'], POINTER(POINTER(IUnknown)), 'mixedAttributeValue')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'ElementFromIAccessible',
            (['in'], POINTER(IAccessible), 'accessible'),
            (['in'], c_int, 'childId'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'element')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'ElementFromIAccessibleBuildCache',
            (['in'], POINTER(IAccessible), 'accessible'),
            (['in'], c_int, 'childId'),
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'element')
        ),
    ]

    IUIAutomationElement._methods_ = [
        COMMETHOD([], HRESULT, 'SetFocus'),
        COMMETHOD(
            [],
            HRESULT,
            'GetRuntimeId',
            (['out', 'retval'], POINTER(_midlSAFEARRAY(c_int)), 'runtimeId')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'FindFirst',
            (['in'], TreeScope, 'scope'),
            (['in'], POINTER(IUIAutomationCondition), 'condition'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'found')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'FindAll',
            (['in'], TreeScope, 'scope'),
            (['in'], POINTER(IUIAutomationCondition), 'condition'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationElementArray)),
                'found',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'FindFirstBuildCache',
            (['in'], TreeScope, 'scope'),
            (['in'], POINTER(IUIAutomationCondition), 'condition'),
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'found')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'FindAllBuildCache',
            (['in'], TreeScope, 'scope'),
            (['in'], POINTER(IUIAutomationCondition), 'condition'),
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationElementArray)),
                'found',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'BuildUpdatedCache',
            (['in'], POINTER(IUIAutomationCacheRequest), 'cacheRequest'),
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationElement)),
                'updatedElement',
            )
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetCurrentPropertyValue',
            (['in'], c_int, 'propertyId'),
            (['out', 'retval'], POINTER(VARIANT), 'retVal')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetCurrentPropertyValueEx',
            (['in'], c_int, 'propertyId'),
            (['in'], c_int, 'ignoreDefaultValue'),
            (['out', 'retval'], POINTER(VARIANT), 'retVal')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetCachedPropertyValue',
            (['in'], c_int, 'propertyId'),
            (['out', 'retval'], POINTER(VARIANT), 'retVal')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetCachedPropertyValueEx',
            (['in'], c_int, 'propertyId'),
            (['in'], c_int, 'ignoreDefaultValue'),
            (['out', 'retval'], POINTER(VARIANT), 'retVal')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetCurrentPatternAs',
            (['in'], c_int, 'patternId'),
            (
                ['in'],
                POINTER(GUID),
                'riid',
            ),
            (['out', 'retval'], POINTER(c_void_p), 'patternObject')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetCachedPatternAs',
            (['in'], c_int, 'patternId'),
            (
                ['in'],
                POINTER(GUID),
                'riid',
            ),
            (['out', 'retval'], POINTER(c_void_p), 'patternObject')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetCurrentPattern',
            (['in'], c_int, 'patternId'),
            (['out', 'retval'], POINTER(POINTER(IUnknown)), 'patternObject')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetCachedPattern',
            (['in'], c_int, 'patternId'),
            (['out', 'retval'], POINTER(POINTER(IUnknown)), 'patternObject')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetCachedParent',
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'parent')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetCachedChildren',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationElementArray)),
                'children',
            )
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentProcessId',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentControlType',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentLocalizedControlType',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentName',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentAcceleratorKey',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentAccessKey',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentHasKeyboardFocus',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentIsKeyboardFocusable',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentIsEnabled',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentAutomationId',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentClassName',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentHelpText',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentCulture',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentIsControlElement',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentIsContentElement',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentIsPassword',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentNativeWindowHandle',
            (['out', 'retval'], POINTER(c_void_p), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentItemType',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentIsOffscreen',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentOrientation',
            (['out', 'retval'], POINTER(OrientationType), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentFrameworkId',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentIsRequiredForForm',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentItemStatus',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentBoundingRectangle',
            (['out', 'retval'], POINTER(tagRECT), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentLabeledBy',
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentAriaRole',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentAriaProperties',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentIsDataValidForForm',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentControllerFor',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationElementArray)),
                'retVal',
            )
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentDescribedBy',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationElementArray)),
                'retVal',
            )
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentFlowsTo',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationElementArray)),
                'retVal',
            )
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentProviderDescription',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedProcessId',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedControlType',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedLocalizedControlType',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedName',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedAcceleratorKey',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedAccessKey',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedHasKeyboardFocus',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedIsKeyboardFocusable',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedIsEnabled',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedAutomationId',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedClassName',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedHelpText',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedCulture',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedIsControlElement',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedIsContentElement',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedIsPassword',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedNativeWindowHandle',
            (['out', 'retval'], POINTER(c_void_p), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedItemType',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedIsOffscreen',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedOrientation',
            (['out', 'retval'], POINTER(OrientationType), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedFrameworkId',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedIsRequiredForForm',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedItemStatus',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedBoundingRectangle',
            (['out', 'retval'], POINTER(tagRECT), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedLabeledBy',
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedAriaRole',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedAriaProperties',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedIsDataValidForForm',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedControllerFor',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationElementArray)),
                'retVal',
            )
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedDescribedBy',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationElementArray)),
                'retVal',
            )
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedFlowsTo',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationElementArray)),
                'retVal',
            )
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedProviderDescription',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetClickablePoint',
            (['out'], POINTER(tagPOINT), 'clickable'),
            (['out', 'retval'], POINTER(c_int), 'gotClickable')
        ),
    ]

    IUIAutomationElementArray._methods_ = [
        COMMETHOD(
            ['propget'],
            HRESULT,
            'Length',
            (['out', 'retval'], POINTER(c_int), 'Length')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetElement',
            (['in'], c_int, 'index'),
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'element')
        ),
    ]

    IUIAutomationCacheRequest._methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            'AddProperty',
            (['in'], c_int, 'propertyId')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'AddPattern',
            (['in'], c_int, 'patternId')
        ),
        COMMETHOD(
            [],
            HRESULT,
            'Clone',
            (
                ['out', 'retval'],
                POINTER(POINTER(IUIAutomationCacheRequest)),
                'clonedRequest',
            )
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'TreeScope',
            (['out', 'retval'], POINTER(TreeScope), 'scope')
        ),
        COMMETHOD(
            ['propput'],
            HRESULT,
            'TreeScope',
            (['in'], TreeScope, 'scope')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'TreeFilter',
            (['out', 'retval'], POINTER(POINTER(IUIAutomationCondition)), 'filter')
        ),
        COMMETHOD(
            ['propput'],
            HRESULT,
            'TreeFilter',
            (['in'], POINTER(IUIAutomationCondition), 'filter')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'AutomationElementMode',
            (['out', 'retval'], POINTER(AutomationElementMode), 'mode')
        ),
        COMMETHOD(
            ['propput'],
            HRESULT,
            'AutomationElementMode',
            (['in'], AutomationElementMode, 'mode')
        ),
    ]

    IUIAutomationCondition._methods_ = [
    ]

    IUIAutomationInvokePattern._methods_ = [
        COMMETHOD([], HRESULT, 'Invoke'),
    ]

    IUIAutomationTogglePattern._methods_ = [
        COMMETHOD([], HRESULT, 'Toggle'),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentToggleState',
            (['out', 'retval'], POINTER(ToggleState), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedToggleState',
            (['out', 'retval'], POINTER(ToggleState), 'retVal')
        ),
    ]

    IUIAutomationSelectionItemPattern._methods_ = [
        COMMETHOD([], HRESULT, 'Select'),
        COMMETHOD([], HRESULT, 'AddToSelection'),
        COMMETHOD([], HRESULT, 'RemoveFromSelection'),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentIsSelected',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentSelectionContainer',
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedIsSelected',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedSelectionContainer',
            (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'retVal')
        ),
    ]

    IUIAutomationExpandCollapsePattern._methods_ = [
        COMMETHOD([], HRESULT, 'Expand'),
        COMMETHOD([], HRESULT, 'Collapse'),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentExpandCollapseState',
            (['out', 'retval'], POINTER(ExpandCollapseState), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedExpandCollapseState',
            (['out', 'retval'], POINTER(ExpandCollapseState), 'retVal')
        ),
    ]

    IUIAutomationScrollItemPattern._methods_ = [
        COMMETHOD([], HRESULT, 'ScrollIntoView'),
    ]

    IUIAutomationValuePattern._methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            'SetValue',
            (['in'], BSTR, 'val')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentValue',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CurrentIsReadOnly',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedValue',
            (['out', 'retval'], POINTER(BSTR), 'retVal')
        ),
        COMMETHOD(
            ['propget'],
            HRESULT,
            'CachedIsReadOnly',
            (['out', 'retval'], POINTER(c_int), 'retVal')
        ),
    ]

# =========================================================================
# Errors
# =========================================================================


class UiaTimeout(RuntimeError):
    """A UIA request or tree scan exceeded its deadline / was cancelled."""


class UiaUnavailable(RuntimeError):
    """UIA could not be started or the target tree could not be read."""


class UiaRefNotFound(LookupError):
    """`root_ref` is not in the session ref map."""


class UiaElementNotFound(RuntimeError):
    """`root_ref` was known but its element is gone (window rebuilt / tree changed)."""


class UiaActionRefused(RuntimeError):
    """A formal refusal code from an element action (§3.4)."""

    def __init__(self, code: str, detail: str | None = None):
        super().__init__(detail or code)
        self.code = str(code)
        self.detail = detail


class UiaActionError(RuntimeError):
    """A static ToolFailure reason for an element action (reported as isError)."""


# =========================================================================
# Pure helpers (no COM): password gate, text, hashing, refs, coord map
# =========================================================================


def availability_probe() -> dict:
    """Static UIA availability for --selftest (no COM call, no exit-code effect)."""
    if not IS_WINDOWS:
        return {"uia_available": False, "uia_reason": "not-windows"}
    if not COMTYPES_AVAILABLE:
        return {"uia_available": False, "uia_reason": "comtypes-unavailable"}
    return {"uia_available": True, "uia_reason": None}


def control_type_name(control_type_id) -> str:
    try:
        return CONTROL_TYPE_NAMES.get(int(control_type_id), "Unknown")
    except Exception:
        return "Unknown"


def is_password_process(process: str | None) -> bool:
    """Is this process a password manager (never read/return ValuePattern)?."""
    name = str(process or "").strip().lower().replace("\\", "/").rsplit("/", 1)[-1]
    return name in PASSWORD_MANAGER_PROCESSES


def truncate_text(value, limit: int) -> str:
    text = "" if value is None else str(value)
    limit = max(1, int(limit))
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def runtime_id_digest(runtime_id) -> str:
    """A short stable digest of a UIA RuntimeId array (never the raw array)."""
    if runtime_id is None:
        return ""
    if isinstance(runtime_id, str):
        raw = runtime_id
    elif isinstance(runtime_id, (bytes, bytearray)):
        raw = runtime_id.decode("utf-8", "replace")
    else:
        try:
            raw = ",".join(str(int(v)) for v in runtime_id)
        except Exception:
            raw = str(runtime_id)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def tree_sha1(nodes) -> str:
    """Structure-only hash: (runtime_id digest, role, automation_id, class, sibling index).

    Deliberately excludes name / value / focused / rect / enabled, so a clock
    ticking or a focus move does not change the tree hash; a structural change
    or a re-created element (new RuntimeId) does.
    """
    digest = hashlib.sha256()
    for index, node in enumerate(nodes or ()):
        rid = node.get("runtime_id", "")
        rid_text = rid if isinstance(rid, str) else runtime_id_digest(rid)
        try:
            sibling = int(node.get("sibling_index", index))
        except Exception:
            sibling = index
        line = "|".join(
            (
                rid_text,
                str(node.get("role", "")),
                str(node.get("automation_id", "")),
                str(node.get("class", "")),
                str(sibling),
            )
        )
        digest.update(line.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


EMPTY_TREE_SHA1 = tree_sha1([])


def tree_sha1_from_raw(raw_nodes, *, root_hwnd: int = 0, max_nodes: int | None = None) -> str:
    """Same projection as `inspect_from_raw`'s tree hash, from raw `_walk_com` nodes.

    Used by the P1-C `expect_tree_sha1` check: recompute the *current* structure
    hash without touching the session RefMap or reading names/values.
    """
    sha_input = []
    for index, raw in enumerate(raw_nodes or ()):
        raw = dict(raw or {})
        if max_nodes is not None and len(sha_input) >= int(max_nodes):
            break
        role = raw.get("role") or control_type_name(raw.get("control_type"))
        rid = raw.get("runtime_id")
        if not rid:
            rid = ("rid-missing", int(root_hwnd), index, str(role))
        sha_input.append(
            {
                "runtime_id": runtime_id_digest(rid),
                "role": str(role),
                "automation_id": truncate_text(raw.get("automation_id", ""), NAME_MAX_CHARS),
                "class": truncate_text(raw.get("class", ""), NAME_MAX_CHARS),
                "sibling_index": raw.get("sibling_index", index),
            }
        )
    return tree_sha1(sha_input)


def choose_click_pattern(role: str, available: dict, expand_state=None) -> dict | None:
    """Deterministic UIA Pattern mapping for `click_element` (§5 P1-C).

    - CheckBox prefers TogglePattern.Toggle();
    - otherwise InvokePattern.Invoke() has priority;
    - ListItem / TabItem with SelectionItemPattern -> Select();
    - ComboBox / TreeItem with ExpandCollapsePattern -> Expand or Collapse by
      its current state (LeafNode/unknown -> not applicable).
    Returns `{"pattern_used", "delivery_method", "action"}` or None.
    """
    role = str(role or "")
    if role == "CheckBox" and available.get("toggle") is not None:
        return {"pattern_used": "toggle", "delivery_method": "uia-toggle", "action": "toggle"}
    if available.get("invoke") is not None:
        return {"pattern_used": "invoke", "delivery_method": "uia-invoke", "action": "invoke"}
    if role in ("ListItem", "TabItem") and available.get("selection-item") is not None:
        return {"pattern_used": "selection-item", "delivery_method": "uia-select", "action": "select"}
    if role in ("ComboBox", "TreeItem") and available.get("expand-collapse") is not None:
        try:
            state = int(expand_state) if expand_state is not None else None
        except Exception:
            state = None
        if state in (EXPAND_COLLAPSE_COLLAPSED, EXPAND_COLLAPSE_PARTIALLY_EXPANDED):
            return {
                "pattern_used": "expand-collapse",
                "delivery_method": "uia-expand",
                "action": "expand",
            }
        if state == EXPAND_COLLAPSE_EXPANDED:
            return {
                "pattern_used": "expand-collapse",
                "delivery_method": "uia-expand",
                "action": "collapse",
            }
    return None


def rect_center(rect) -> list[int] | None:
    """Integer centre of `[l, t, r, b]`, or None for an unusable rect."""
    try:
        left, top, right, bottom = (int(v) for v in rect)
    except Exception:
        return None
    if right <= left or bottom <= top:
        return None
    return [(left + right) // 2, (top + bottom) // 2]


def identity_preserved(entry: dict, state: dict) -> bool:
    """ControlType + AutomationId unchanged vs the RefMap entry (unknown entry fields skipped)."""
    entry_ct = entry.get("control_type")
    if entry_ct is not None:
        try:
            if int(entry_ct) != int(state.get("control_type") or 0):
                return False
        except Exception:
            return False
    entry_aid = str(entry.get("automation_id") or "")
    if entry_aid and str(state.get("automation_id") or "") != entry_aid:
        return False
    return True


class RefMap:
    """Session-scoped `ref -> {runtime_id, hwnd, ...}` map (model only sees `e12`)."""

    def __init__(self, max_entries: int = 4096):
        self.max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()
        self._by_ref: dict = {}
        self._by_key: dict = {}
        self._order: list = []
        self._next = 0

    @staticmethod
    def _norm_runtime(runtime_id) -> tuple:
        if runtime_id is None:
            return ()
        if isinstance(runtime_id, str):
            return (runtime_id,)
        try:
            return tuple(int(v) for v in runtime_id)
        except Exception:
            return tuple(str(v) for v in runtime_id)

    def ref_for(self, runtime_id, hwnd, *, control_type=None, automation_id="") -> str:
        norm = self._norm_runtime(runtime_id)
        key = (int(hwnd or 0), norm)
        with self._lock:
            existing = self._by_key.get(key)
            if existing is not None:
                return existing
            self._next += 1
            ref = f"e{self._next}"
            entry = {
                "ref": ref,
                "runtime_id": norm,
                "hwnd": int(hwnd or 0),
                "control_type": control_type,
                "automation_id": str(automation_id or ""),
            }
            self._by_ref[ref] = entry
            self._by_key[key] = ref
            self._order.append(ref)
            while len(self._order) > self.max_entries:
                old = self._order.pop(0)
                evicted = self._by_ref.pop(old, None)
                if evicted is not None:
                    self._by_key.pop(
                        (int(evicted.get("hwnd") or 0), evicted.get("runtime_id", ())), None
                    )
            return ref

    def get(self, ref: str):
        with self._lock:
            entry = self._by_ref.get(str(ref))
            return dict(entry) if entry else None

    def clear(self) -> None:
        with self._lock:
            self._by_ref.clear()
            self._by_key.clear()
            self._order.clear()
            self._next = 0

    def __len__(self) -> int:
        with self._lock:
            return len(self._by_ref)


def build_coord_map(origin, capture_size, attached_image_size=None) -> dict:
    """The shared capture-pixels coordinate contract (screenshot + inspect)."""
    try:
        ox, oy = int(origin[0]), int(origin[1])
    except Exception:
        ox, oy = 0, 0
    try:
        cw, ch = int(capture_size[0]), int(capture_size[1])
    except Exception:
        cw, ch = 0, 0
    size = None
    scale = None
    if attached_image_size is not None:
        try:
            iw, ih = int(attached_image_size[0]), int(attached_image_size[1])
        except Exception:
            iw, ih = 0, 0
        if iw > 0 and ih > 0:
            size = [iw, ih]
            scale = [round(cw / float(iw), 6), round(ch / float(ih), 6)]
    return {
        "space": "capture-pixels",
        "origin": [ox, oy],
        "capture_size": [cw, ch],
        "attached_image_size": size,
        "attached_to_capture_scale": scale,
        "formula": DEFAULT_COORD_FORMULA,
    }


def map_image_coords(origin, capture_size, image_size, x, y) -> list[int]:
    """One attached-image pixel -> rounded capture pixel (screen coordinates).

    The companion to `build_coord_map`: `screen_x = origin_x + image_x * (W / iw)`
    and likewise for y.  A degenerate basis returns the input unchanged rather
    than guessing a scale.
    """
    try:
        ox, oy = int(origin[0]), int(origin[1])
        cw, ch = int(capture_size[0]), int(capture_size[1])
        iw, ih = int(image_size[0]), int(image_size[1])
    except Exception:
        return [int(x), int(y)]
    if iw <= 0 or ih <= 0:
        return [int(x), int(y)]
    sx = cw / float(iw)
    sy = ch / float(ih)
    return [int(round(ox + float(x) * sx)), int(round(oy + float(y) * sy))]


def build_node(raw: dict, ref: str, *, password_process: bool = False) -> dict:
    """Format one raw node into the public shape; the password iron law lives here."""
    raw = raw or {}
    # Fail closed: a missing is_password flag is treated as a password field.
    is_password = bool(raw.get("is_password", True))
    role = raw.get("role") or control_type_name(raw.get("control_type"))
    rect = raw.get("rect")
    if rect is not None:
        try:
            rect = [int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])]
        except Exception:
            rect = None
    patterns = sorted({str(p) for p in (raw.get("patterns") or ()) if str(p)})
    node = {
        "ref": str(ref),
        "runtime_id": runtime_id_digest(raw.get("runtime_id")),
        "role": str(role),
        "name": truncate_text(raw.get("name", ""), NAME_MAX_CHARS),
        "automation_id": truncate_text(raw.get("automation_id", ""), NAME_MAX_CHARS),
        "class": truncate_text(raw.get("class", ""), NAME_MAX_CHARS),
        "rect": rect,
        "enabled": bool(raw.get("enabled", True)),
        "focused": bool(raw.get("focused", False)),
        "offscreen": bool(raw.get("offscreen", False)),
        "patterns": patterns,
        "is_password": is_password,
    }
    value = raw.get("value")
    if value is not None and not is_password and not password_process:
        node["value"] = truncate_text(value, VALUE_MAX_CHARS)
    return node


def build_inspect_payload(
    nodes,
    *,
    root_hwnd: int = 0,
    ref_count: int | None = None,
    uia_available: bool = True,
    truncated: bool = False,
    truncated_root_refs=(),
    coord_map: dict | None = None,
    hint: str | None = None,
    sha_input=None,
    nodes_returned: int | None = None,
    extra: dict | None = None,
) -> dict:
    nodes = list(nodes or ())
    payload = {
        "source": "uia",
        "uia_available": bool(uia_available),
        "root_hwnd": int(root_hwnd or 0),
        "nodes": nodes,
        "nodes_returned": int(nodes_returned if nodes_returned is not None else len(nodes)),
        "ref_count": int(ref_count if ref_count is not None else len(nodes)),
        "truncated": bool(truncated),
        "tree_sha1": tree_sha1(sha_input if sha_input is not None else nodes),
        "coord_map": coord_map,
    }
    if truncated:
        payload["truncated_root_refs"] = [str(r) for r in (truncated_root_refs or ())][:5]
        payload["hint"] = hint or TRUNCATED_HINT
    elif hint:
        payload["hint"] = hint
    if extra:
        payload.update(extra)
    return payload


def degraded_payload(reason: str, *, root_hwnd: int = 0, coord_map: dict | None = None,
                     hint: str | None = None, error: str | None = None) -> dict:
    payload = build_inspect_payload(
        [],
        root_hwnd=root_hwnd,
        uia_available=False,
        truncated=False,
        coord_map=coord_map,
        hint=hint or DEGRADED_HINT,
    )
    payload["reason"] = str(reason)
    if error:
        payload["error"] = str(error)
    return payload


def inspect_from_raw(
    raw_nodes,
    *,
    root_hwnd: int = 0,
    password_process: bool = False,
    coord_map: dict | None = None,
    truncated: bool = False,
    truncated_root_refs=(),
    truncated_root_runtime_ids=(),
    control_types=None,
    max_nodes: int | None = None,
    ref_map: RefMap | None = None,
    uia_available: bool = True,
    hint: str | None = None,
) -> dict:
    """Turn a flat ordered raw node list into the public inspect payload."""
    ref_map = ref_map if isinstance(ref_map, RefMap) else RefMap()
    wanted = None
    if control_types:
        wanted = {str(c).strip().casefold() for c in control_types if str(c).strip()} or None
    nodes: list = []
    sha_input: list = []
    refs: list = []
    cut = False
    raw_list = list(raw_nodes or ())
    for index, raw in enumerate(raw_list):
        raw = dict(raw or {})
        role = raw.get("role") or control_type_name(raw.get("control_type"))
        if wanted is not None and str(role).casefold() not in wanted:
            continue
        if max_nodes is not None and len(nodes) >= int(max_nodes):
            cut = True
            break
        if not raw.get("runtime_id"):
            # A missing RuntimeId gets a unique synthetic key per node so two
            # such nodes never collapse into one ref / one tree_sha1 line.
            raw["runtime_id"] = ("rid-missing", root_hwnd, index, str(role))
        ref = ref_map.ref_for(
            raw.get("runtime_id"),
            root_hwnd,
            control_type=raw.get("control_type"),
            automation_id=raw.get("automation_id", ""),
        )
        node = build_node(raw, ref, password_process=password_process)
        nodes.append(node)
        sha_input.append(
            {
                "runtime_id": node["runtime_id"],
                "role": node["role"],
                "automation_id": node["automation_id"],
                "class": node["class"],
                "sibling_index": raw.get("sibling_index", index),
            }
        )
    refs = [str(r) for r in (truncated_root_refs or ())]
    for rid in truncated_root_runtime_ids or ():
        try:
            refs.append(ref_map.ref_for(rid, root_hwnd))
        except Exception:
            continue
    payload = build_inspect_payload(
        nodes,
        root_hwnd=root_hwnd,
        ref_count=len(nodes),
        uia_available=uia_available,
        truncated=bool(truncated or cut),
        truncated_root_refs=refs,
        coord_map=coord_map,
        hint=hint,
        sha_input=sha_input,
    )
    # Chromium/Electron with a11y off exposes only the root (or nothing): say so
    # honestly and point at the coordinate path instead of implying an empty UI.
    # Only for an UNFILTERED snapshot: a control_types filter returning 0/1
    # nodes is a normal answer, not an inaccessible app.
    if (
        uia_available
        and wanted is None
        and not payload["truncated"]
        and payload["nodes_returned"] <= 1
        and not payload.get("hint")
    ):
        payload["hint"] = DEGRADED_HINT
    return payload


# =========================================================================
# STA worker + COM traversal (real Windows UIA)
# =========================================================================


class _Request:
    __slots__ = ("fn", "done", "result", "error", "cancelled", "abandon")

    def __init__(self, fn, cancelled: threading.Event, abandon: threading.Event):
        self.fn = fn
        self.done = threading.Event()
        self.result = None
        self.error: BaseException | None = None
        self.cancelled = cancelled   # the CALLER's cancel signal (never set by us)
        self.abandon = abandon       # set only when THIS request is abandoned


def _com_initialize() -> None:
    comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)


def _com_uninitialize() -> None:
    comtypes.CoUninitialize()


def _create_automation():
    clsid = GUID(CLSID_CUIAutomation)
    return comtypes.CoCreateInstance(clsid, IUIAutomation, comtypes.CLSCTX_INPROC_SERVER)


class UiaWorker:
    """One dedicated STA thread owning one IUIAutomation COM apartment."""

    def __init__(self, timeout_s: float = DEFAULT_REQUEST_TIMEOUT_MS / 1000.0,
                 rebuild_after: int = 3, automation_factory=None,
                 initialize=_com_initialize, uninitialize=_com_uninitialize):
        self.timeout_s = float(timeout_s)
        self.rebuild_after = max(1, int(rebuild_after))
        self._automation_factory = automation_factory or _create_automation
        self._initialize = initialize
        self._uninitialize = uninitialize
        self._lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue(maxsize=4)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._init_error: str | None = None
        self._timeout_streak = 0
        self.generation = 0

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._queue = queue.Queue(maxsize=4)
            self._stop = threading.Event()
            self._init_error = None
            self.generation += 1
            gen = self.generation
            thread = threading.Thread(
                target=self._loop, args=(self._queue, self._stop, gen),
                name="computeruse-uia", daemon=True,
            )
            self._thread = thread
            thread.start()

    def _loop(self, q: queue.Queue, stop: threading.Event, generation: int) -> None:
        uia = None
        init_error = None
        try:
            if self._initialize is not None:
                self._initialize()
        except Exception as exc:
            init_error = f"{type(exc).__name__}: {exc}"
        if init_error is None:
            try:
                uia = self._automation_factory()
            except Exception as exc:
                init_error = f"{type(exc).__name__}: {exc}"
        self._init_error = init_error
        try:
            while not stop.is_set():
                # Blocking get: no 20 Hz idle wake-up.  close()/rebuild() put a
                # None sentinel; a stop set mid-wait exits on the next item.
                req = q.get()
                if req is None or stop.is_set():
                    break
                if req.cancelled.is_set() or req.abandon.is_set():
                    req.error = UiaTimeout("uia-cancelled")
                    req.done.set()
                    continue
                if uia is None:
                    req.error = UiaUnavailable(init_error or "uia-init-failed")
                    req.done.set()
                    continue
                try:
                    req.result = req.fn(uia)
                except BaseException as exc:  # noqa: BLE001 - handed back to the caller
                    req.error = exc
                finally:
                    req.done.set()
        finally:
            try:
                uia = None
            except Exception:
                pass
            try:
                if self._uninitialize is not None:
                    self._uninitialize()
            except Exception:
                pass

    def _record_timeout(self) -> None:
        self._timeout_streak += 1
        if self._timeout_streak >= self.rebuild_after:
            self.rebuild()

    def rebuild(self) -> None:
        """Drop the (possibly wedged) STA worker; the next request starts a fresh one."""
        with self._lock:
            self._stop.set()
            try:
                self._queue.put_nowait(None)
            except Exception:
                pass
            old = self._thread
            self._thread = None
            self._timeout_streak = 0
        if old is not None and old is not threading.current_thread():
            old.join(0.1)

    def submit(self, fn, timeout: float | None = None, cancel_event: threading.Event | None = None,
               abandon_event: threading.Event | None = None):
        self._ensure_thread()
        timeout = self.timeout_s if timeout is None else max(0.001, float(timeout))
        req = _Request(fn, cancel_event or threading.Event(), abandon_event or threading.Event())
        try:
            self._queue.put(req, timeout=min(0.2, timeout))
        except queue.Full:
            req.abandon.set()
            self._record_timeout()
            raise UiaTimeout("uia-queue-full") from None
        if req.done.wait(timeout):
            if req.error is not None:
                if isinstance(req.error, UiaTimeout):
                    self._record_timeout()
                raise req.error
            self._timeout_streak = 0
            return req.result
        # Abandon THIS request only: the caller's cancel_event belongs to the
        # caller (for inspect it is session.stop_event) and must not be set.
        req.abandon.set()
        self._record_timeout()
        raise UiaTimeout("uia-timeout")

    def close(self) -> None:
        with self._lock:
            self._stop.set()
            try:
                self._queue.put_nowait(None)
            except Exception:
                pass
            thread = self._thread
            self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(0.2)


_default_lock = threading.Lock()
_default_worker: UiaWorker | None = None


def default_worker() -> UiaWorker:
    global _default_worker
    with _default_lock:
        if _default_worker is None:
            _default_worker = UiaWorker()
        return _default_worker


def reset_default_worker() -> None:
    global _default_worker
    with _default_lock:
        worker = _default_worker
        _default_worker = None
    if worker is not None:
        worker.close()


def _rect_of(value):
    if value is None:
        return None
    try:
        if hasattr(value, "left"):
            return [int(value.left), int(value.top), int(value.right), int(value.bottom)]
        return [int(value[0]), int(value[1]), int(value[2]), int(value[3])]
    except Exception:
        return None


def _safe_attr(element, name, default=None):
    try:
        value = getattr(element, name)
    except Exception:
        return default
    return default if value is None else value


def _cached_prop(element, pid, default=None):
    try:
        return element.GetCachedPropertyValue(pid)
    except Exception:
        return default


def _element_runtime_id(element) -> tuple:
    try:
        rid = element.GetRuntimeId()
    except Exception:
        return ()
    if rid is None:
        return ()
    try:
        return tuple(int(v) for v in rid)
    except Exception:
        return tuple(str(v) for v in rid)


def _element_to_raw(element, *, password_process: bool = False, read_values: bool = True) -> dict:
    control_type = int(_safe_attr(element, "CachedControlType", 0) or 0)
    # Fail closed: if IsPassword cannot be read, assume it IS a password field.
    is_password = bool(_safe_attr(element, "CachedIsPassword", 1))
    patterns: list = []
    for name, pid in PATTERN_AVAILABILITY:
        if bool(_cached_prop(element, pid, False)):
            patterns.append(name)
    value = None
    # Password iron law: never read ValuePattern.Value for a password field or
    # for a password-manager process, not even from the current (non-cached) value.
    if read_values and not is_password and not password_process and "value" in patterns:
        try:
            raw_value = element.GetCurrentPropertyValue(UIA_ValueValuePropertyId)
        except Exception:
            raw_value = None
        if isinstance(raw_value, str) and raw_value:
            value = raw_value
    return {
        "runtime_id": _element_runtime_id(element),
        "control_type": control_type,
        "name": str(_safe_attr(element, "CachedName", "") or ""),
        "automation_id": str(_safe_attr(element, "CachedAutomationId", "") or ""),
        "class": str(_safe_attr(element, "CachedClassName", "") or ""),
        "rect": _rect_of(_safe_attr(element, "CachedBoundingRectangle", None)),
        "enabled": bool(_safe_attr(element, "CachedIsEnabled", 1)),
        "focused": bool(_safe_attr(element, "CachedHasKeyboardFocus", 0)),
        "offscreen": bool(_safe_attr(element, "CachedIsOffscreen", 0)),
        "patterns": patterns,
        "is_password": is_password,
        "value": value,
    }


def _check_deadline(deadline: float, cancel_event, abandon_event, where: str) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise UiaTimeout("uia-cancelled")
    if abandon_event is not None and abandon_event.is_set():
        raise UiaTimeout("uia-abandoned")
    if time.monotonic() > deadline:
        raise UiaTimeout(where)


def _find_runtime_id_checked(uia, root, target_runtime: tuple, cache, condition, deadline,
                             cancel_event, abandon_event=None):
    """`(element | None, incomplete)`: bounded DFS by RuntimeId.

    `incomplete=True` means the scan hit its visit cap before exhausting the
    tree — "not found" then does not mean "does not exist".
    """
    if not target_runtime:
        return None, False
    stack = [root]
    visited = 0
    while stack:
        _check_deadline(deadline, cancel_event, abandon_event, "uia-scan-budget")
        element = stack.pop()
        visited += 1
        if visited > 4000:
            return None, True
        if _element_runtime_id(element) == tuple(target_runtime):
            return element, False
        try:
            children = element.FindAllBuildCache(TREE_SCOPE_CHILDREN, condition, cache)
            count = int(children.Length)
        except Exception:
            continue
        for i in reversed(range(count)):
            try:
                child = children.GetElement(i)
            except Exception:
                child = None
            if child is not None:
                stack.append(child)
    return None, False


def _find_runtime_id(uia, root, target_runtime: tuple, cache, condition, deadline, cancel_event,
                     abandon_event=None):
    """Locate an element by RuntimeId in the window's raw view (bounded DFS)."""
    element, _incomplete = _find_runtime_id_checked(
        uia, root, target_runtime, cache, condition, deadline, cancel_event, abandon_event
    )
    return element


def _walk_cache(uia):
    """The shared `IUIAutomationCacheRequest` + true condition for tree walks."""
    cache = uia.CreateCacheRequest()
    try:
        cache.TreeScope = TREE_SCOPE_ELEMENT
    except Exception:
        pass
    for pid in CACHE_PROPERTY_IDS:
        try:
            cache.AddProperty(pid)
        except Exception:
            pass
    return cache, uia.CreateTrueCondition()


def _walk_com(uia, hwnd: int, *, max_depth: int, max_nodes: int, control_types=None,
              include_offscreen: bool = False, root_entry: dict | None = None,
              deadline: float, cancel_event=None, abandon_event=None,
              password_process: bool = False, read_values: bool = True) -> dict:
    """Traverse the window's UIA tree on the STA thread, cached properties only."""
    cache, condition = _walk_cache(uia)
    try:
        root = uia.ElementFromHandleBuildCache(int(hwnd), cache)
    except Exception as exc:
        raise UiaUnavailable(f"ElementFromHandle failed: {type(exc).__name__}: {exc}") from exc
    if root is None:
        raise UiaUnavailable("ElementFromHandle returned no root")
    if root_entry is not None:
        found = _find_runtime_id(
            uia, root, tuple(root_entry.get("runtime_id") or ()), cache, condition,
            deadline, cancel_event, abandon_event,
        )
        if found is None:
            raise UiaElementNotFound("root_ref element not found")
        root = found
    wanted = None
    if control_types:
        wanted = {str(c).strip().casefold() for c in control_types if str(c).strip()} or None
    nodes: list = []
    truncated = False
    truncated_runtime_ids: list = []
    max_visited = max(2000, int(max_nodes) * 12)
    visited = 0
    stack = [(root, 0, 0, None)]
    while stack:
        _check_deadline(deadline, cancel_event, abandon_event, "uia-scan-budget")
        element, depth, sibling_index, parent_rid = stack.pop()
        visited += 1
        if visited > max_visited:
            truncated = True
            if parent_rid is not None and parent_rid not in truncated_runtime_ids:
                truncated_runtime_ids.append(parent_rid)
            break
        try:
            raw = _element_to_raw(element, password_process=password_process, read_values=read_values)
        except Exception:
            continue
        if not include_offscreen and raw.get("offscreen"):
            continue
        if not raw.get("runtime_id"):
            # Missing RuntimeId: unique synthetic key so trees/refs never collide.
            raw["runtime_id"] = ("rid-missing", visited, depth, sibling_index)
        role = control_type_name(raw.get("control_type"))
        matches = wanted is None or str(role).casefold() in wanted
        emitted_rid = None
        if matches:
            if len(nodes) >= int(max_nodes):
                truncated = True
                if parent_rid is not None and parent_rid not in truncated_runtime_ids:
                    truncated_runtime_ids.append(parent_rid)
                break
            raw["sibling_index"] = sibling_index
            nodes.append(raw)
            emitted_rid = raw["runtime_id"]
        container_rid = emitted_rid if emitted_rid is not None else parent_rid
        try:
            children = element.FindAllBuildCache(TREE_SCOPE_CHILDREN, condition, cache)
            count = int(children.Length) if children is not None else 0
        except Exception:
            children = None
            count = 0
        if depth >= int(max_depth):
            if count > 0:
                truncated = True
                rid = container_rid
                if rid is not None and rid not in truncated_runtime_ids:
                    truncated_runtime_ids.append(rid)
            continue
        if count <= 0:
            continue
        if len(nodes) >= int(max_nodes):
            truncated = True
            if container_rid is not None and container_rid not in truncated_runtime_ids:
                truncated_runtime_ids.append(container_rid)
            break
        for i in reversed(range(count)):
            try:
                child = children.GetElement(i)
            except Exception:
                child = None
            if child is not None:
                stack.append((child, depth + 1, i, container_rid))
    return {
        "nodes": nodes,
        "truncated": truncated,
        "truncated_root_runtime_ids": truncated_runtime_ids,
        "uia_available": True,
    }


def inspect_window(
    window_info: dict | None,
    *,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_nodes: int = DEFAULT_MAX_NODES,
    control_types=None,
    include_offscreen: bool = False,
    root_ref: str | None = None,
    ref_map: RefMap | None = None,
    password_process: bool | None = None,
    timeout_ms: int | None = None,
    scan_budget_ms: int = DEFAULT_SCAN_BUDGET_MS,
    cancel_event=None,
    worker: UiaWorker | None = None,
) -> dict:
    """Read a window's UIA tree; degraded (uia_available:false) instead of raising."""
    window_info = window_info or {}
    hwnd = int(window_info.get("hwnd") or 0)
    process = window_info.get("process")
    if not IS_WINDOWS or not COMTYPES_AVAILABLE:
        return degraded_payload(
            "not-windows" if not IS_WINDOWS else "comtypes-unavailable",
            root_hwnd=hwnd,
        )
    if not hwnd:
        return degraded_payload("no-window", root_hwnd=0)
    ref_map = ref_map if isinstance(ref_map, RefMap) else RefMap()
    root_entry = None
    target_hwnd = hwnd
    if root_ref:
        root_entry = ref_map.get(root_ref)
        if root_entry is None:
            raise UiaRefNotFound(f"unknown root_ref: {root_ref}")
        target_hwnd = int(root_entry.get("hwnd") or hwnd)
        hwnd = target_hwnd
    pw_proc = is_password_process(process) if password_process is None else bool(password_process)
    max_depth = max(0, min(MAX_DEPTH_LIMIT, int(max_depth)))
    max_nodes = max(1, min(MAX_NODES_LIMIT, int(max_nodes)))
    budget = max(100, int(scan_budget_ms))
    # The request timeout must cover the whole scan budget (the 8s budget could
    # never fire under a 3s request timeout); an explicit timeout can only raise it.
    if timeout_ms is None:
        request_timeout_ms = max(DEFAULT_REQUEST_TIMEOUT_MS, budget)
    else:
        request_timeout_ms = max(int(timeout_ms), budget)
    deadline = time.monotonic() + budget / 1000.0
    abandon = threading.Event()
    try:
        w = worker or default_worker()

        def run(uia):
            return _walk_com(
                uia,
                target_hwnd,
                max_depth=max_depth,
                max_nodes=max_nodes,
                control_types=control_types,
                include_offscreen=include_offscreen,
                root_entry=root_entry,
                deadline=deadline,
                cancel_event=cancel_event,
                abandon_event=abandon,
                password_process=pw_proc,
            )

        raw = w.submit(
            run,
            timeout=max(0.05, request_timeout_ms / 1000.0),
            cancel_event=cancel_event,
            abandon_event=abandon,
        )
    except UiaTimeout:
        return degraded_payload(
            "uia-timeout", root_hwnd=hwnd, error="uia-timeout",
            hint="uia-timeout: the UIA scan did not finish in time. " + DEGRADED_HINT,
        )
    except UiaElementNotFound as exc:
        payload = build_inspect_payload(
            [], root_hwnd=hwnd, uia_available=True, truncated=False,
            hint=(
                "element-not-found: the root_ref element is gone (the window may have been "
                "rebuilt). Call inspect again to refresh refs."
            ),
        )
        payload["reason"] = "element-not-found"
        payload["error"] = str(exc)
        return payload
    except UiaUnavailable as exc:
        return degraded_payload("uia-unavailable", root_hwnd=hwnd, error=str(exc))
    except Exception as exc:
        return degraded_payload(
            "uia-error", root_hwnd=hwnd,
            error=f"{type(exc).__name__}: {exc}",
        )
    raw = raw or {}
    return inspect_from_raw(
        raw.get("nodes", []),
        root_hwnd=hwnd,
        password_process=pw_proc,
        truncated=bool(raw.get("truncated", False)),
        truncated_root_runtime_ids=raw.get("truncated_root_runtime_ids", ()),
        control_types=control_types,
        max_nodes=max_nodes,
        ref_map=ref_map,
        uia_available=bool(raw.get("uia_available", True)),
    )


# =========================================================================
# Element actions (P1-C): resolve, pattern planning, pattern/value execution
# =========================================================================


_DEFAULT_WORKER_FACTORY = default_worker


def _run_action_on_worker(run, *, timeout_ms=None, cancel_event=None, worker=None,
                          budget_ms: int = DEFAULT_SCAN_BUDGET_MS):
    """One bounded STA request; `run(uia, deadline, abandon)` runs on the worker."""
    budget = max(100, int(budget_ms))
    if timeout_ms is None:
        request_timeout_ms = max(DEFAULT_REQUEST_TIMEOUT_MS, budget)
    else:
        request_timeout_ms = max(int(timeout_ms), budget)
    deadline = time.monotonic() + budget / 1000.0
    abandon = threading.Event()
    if worker is not None:
        w = worker
    else:
        # A fake worker (tests) needs no COM at all; only the REAL factory is
        # refused when the platform cannot provide UIA.
        if default_worker is _DEFAULT_WORKER_FACTORY and (not IS_WINDOWS or not COMTYPES_AVAILABLE):
            raise UiaUnavailable("not-windows" if not IS_WINDOWS else "comtypes-unavailable")
        w = default_worker()
    return w.submit(
        lambda uia: run(uia, deadline, abandon),
        timeout=max(0.05, request_timeout_ms / 1000.0),
        cancel_event=cancel_event,
        abandon_event=abandon,
    )


def _get_pattern(element, pattern_id: int, interface):
    """Fetch one pattern object from an element; None when unsupported/unreadable."""
    getter = getattr(element, "GetCurrentPattern", None)
    if not callable(getter):
        return None
    try:
        raw = getter(int(pattern_id))
    except Exception:
        return None
    if raw is None:
        return None
    if interface is None:
        return raw
    query = getattr(raw, "QueryInterface", None)
    if callable(query):
        try:
            return query(interface)
        except Exception:
            return None
    return raw


def _fetch_patterns(element, names) -> dict:
    out = {}
    for name in names or ():
        spec = PATTERN_IDS.get(str(name))
        if not spec:
            continue
        pid, iface_name = spec
        iface = globals().get(iface_name) if COMTYPES_AVAILABLE else None
        obj = _get_pattern(element, pid, iface)
        if obj is not None:
            out[str(name)] = obj
    return out


def _live_state(element) -> dict:
    """Current (non-cached) state of an element right before an action."""
    return {
        "runtime_id": _element_runtime_id(element),
        "control_type": int(_safe_attr(element, "CurrentControlType", 0) or 0),
        "name": str(_safe_attr(element, "CurrentName", "") or ""),
        "automation_id": str(_safe_attr(element, "CurrentAutomationId", "") or ""),
        "class": str(_safe_attr(element, "CurrentClassName", "") or ""),
        "rect": _rect_of(_safe_attr(element, "CurrentBoundingRectangle", None)),
        "enabled": bool(_safe_attr(element, "CurrentIsEnabled", 1)),
        "offscreen": bool(_safe_attr(element, "CurrentIsOffscreen", 0)),
        "focused": bool(_safe_attr(element, "CurrentHasKeyboardFocus", 0)),
        # Fail closed: an unreadable IsPassword is treated as a password field.
        "is_password": bool(_safe_attr(element, "CurrentIsPassword", 1)),
    }


def _element_after(element, *, password_process: bool = False) -> dict:
    """Non-sensitive element state after an action (decoded, never a value)."""
    state = _live_state(element)
    after = {"enabled": bool(state["enabled"]), "focused": bool(state["focused"])}
    names = ["toggle", "expand-collapse"]
    if not state["is_password"] and not password_process:
        names.append("value")
    patterns = _fetch_patterns(element, names)
    toggle = patterns.get("toggle")
    if toggle is not None:
        raw = _safe_attr(toggle, "CurrentToggleState", None)
        if raw is not None:
            try:
                after["checked_state"] = TOGGLE_STATE_NAMES.get(int(raw), str(int(raw)))
            except Exception:
                pass
    expand = patterns.get("expand-collapse")
    if expand is not None:
        raw = _safe_attr(expand, "CurrentExpandCollapseState", None)
        if raw is not None:
            try:
                value = int(raw)
                if value in (EXPAND_COLLAPSE_COLLAPSED, EXPAND_COLLAPSE_EXPANDED,
                             EXPAND_COLLAPSE_PARTIALLY_EXPANDED):
                    after["expanded"] = value != EXPAND_COLLAPSE_COLLAPSED
            except Exception:
                pass
    value_pattern = patterns.get("value")
    if value_pattern is not None and not state["is_password"] and not password_process:
        raw = _safe_attr(value_pattern, "CurrentValue", None)
        if isinstance(raw, str):
            after["value_len"] = len(raw)
    return after


def _invoke_pattern_action(pattern_obj, action: str) -> None:
    action = str(action)
    if action == "invoke":
        pattern_obj.Invoke()
    elif action == "toggle":
        pattern_obj.Toggle()
    elif action == "select":
        pattern_obj.Select()
    elif action == "expand":
        pattern_obj.Expand()
    elif action == "collapse":
        pattern_obj.Collapse()
    else:
        raise ValueError(f"unsupported pattern action: {action}")


def _locate_live_element(uia, hwnd: int, runtime_id: tuple, deadline: float,
                         cancel_event=None, abandon_event=None):
    if not hwnd or not runtime_id:
        return None
    cache, condition = _walk_cache(uia)
    try:
        root = uia.ElementFromHandle(int(hwnd))
    except Exception:
        return None
    if root is None:
        return None
    return _find_runtime_id(
        uia, root, tuple(runtime_id), cache, condition, deadline, cancel_event, abandon_event
    )


def _cached_or_current(element, cached_name: str, current_name: str, default=None):
    value = _safe_attr(element, cached_name, None)
    if value is None:
        value = _safe_attr(element, current_name, default)
    return default if value is None else value


def _find_candidate(uia, root, control_type, automation_id, cache, condition,
                    deadline, cancel_event, abandon_event=None):
    """Relocation candidate: first element with the same ControlType + AutomationId."""
    aid = str(automation_id or "")
    if not aid:
        return None
    try:
        target_ct = int(control_type if control_type is not None else 0)
    except Exception:
        target_ct = 0
    stack = [root]
    visited = 0
    while stack:
        _check_deadline(deadline, cancel_event, abandon_event, "uia-scan-budget")
        element = stack.pop()
        visited += 1
        if visited > 4000:
            return None
        try:
            ct = int(_cached_or_current(element, "CachedControlType", "CurrentControlType", 0) or 0)
        except Exception:
            ct = 0
        aid_now = str(_cached_or_current(element, "CachedAutomationId", "CurrentAutomationId", "") or "")
        if ct == target_ct and aid_now == aid:
            return element
        try:
            children = element.FindAllBuildCache(TREE_SCOPE_CHILDREN, condition, cache)
            count = int(children.Length) if children is not None else 0
        except Exception:
            count = 0
        for i in reversed(range(count)):
            try:
                child = children.GetElement(i)
            except Exception:
                child = None
            if child is not None:
                stack.append(child)
    return None


def _action_tree_sha1(uia, hwnd: int, deadline: float, cancel_event=None,
                      abandon_event=None) -> str:
    """Current structure hash using inspect's default projection (depth 6, 80 nodes)."""
    raw = _walk_com(
        uia,
        int(hwnd),
        max_depth=DEFAULT_MAX_DEPTH,
        max_nodes=DEFAULT_MAX_NODES,
        include_offscreen=False,
        deadline=deadline,
        cancel_event=cancel_event,
        abandon_event=abandon_event,
        read_values=False,
    )
    return tree_sha1_from_raw(raw.get("nodes", []), root_hwnd=int(hwnd))


def _resolve_action_target(uia, hwnd: int, ref_entry: dict, *, expect_tree_sha1=None,
                           deadline: float, cancel_event=None, abandon_event=None) -> dict:
    """Resolve a RefMap entry to a live element, applying the expect_tree_sha1 rules.

    Branch 1: RuntimeId alive + identity preserved -> allow (tree_changed flags
              reported when expect_tree_sha1 was given);
              RuntimeId alive but ControlType/AutomationId changed -> element-stale.
    Branch 2: RuntimeId dead + tree differs + relocatable candidate -> element-stale.
    Branch 3: RuntimeId dead + expect matches (or no candidate) -> element-not-found.
    """
    runtime_id = tuple(ref_entry.get("runtime_id") or ())
    if not hwnd or not runtime_id:
        raise UiaActionRefused("element-not-found", "ref has no runtime id/hwnd")
    cache, condition = _walk_cache(uia)
    try:
        root = uia.ElementFromHandle(int(hwnd))
    except Exception as exc:
        raise UiaActionRefused(
            "element-not-found", f"target window element unavailable: {type(exc).__name__}"
        ) from exc
    if root is None:
        raise UiaActionRefused("element-not-found", "target window element unavailable")
    live = _find_runtime_id(
        uia, root, runtime_id, cache, condition, deadline, cancel_event, abandon_event
    )
    tree_sha = None
    if expect_tree_sha1:
        tree_sha = _action_tree_sha1(uia, hwnd, deadline, cancel_event, abandon_event)
    if live is not None:
        state = _live_state(live)
        if not identity_preserved(ref_entry, state):
            raise UiaActionRefused(
                "element-stale",
                "target RuntimeId is alive but ControlType/AutomationId changed — re-inspect",
            )
        changed = None
        preserved = None
        if expect_tree_sha1:
            changed = bool(tree_sha != expect_tree_sha1)
            preserved = True
        return {
            "element": live,
            "state": state,
            "tree_changed": changed,
            "target_identity_preserved": preserved,
        }
    candidate = _find_candidate(
        uia,
        root,
        ref_entry.get("control_type"),
        str(ref_entry.get("automation_id") or ""),
        cache,
        condition,
        deadline,
        cancel_event,
        abandon_event,
    )
    stale_detail = (
        "target RuntimeId is gone; a same ControlType/AutomationId candidate exists — "
        "call inspect again and use the fresh ref"
    )
    if expect_tree_sha1:
        if tree_sha == expect_tree_sha1:
            raise UiaActionRefused(
                "element-not-found",
                "target RuntimeId is gone although expect_tree_sha1 matches — re-inspect",
            )
        if candidate is not None:
            raise UiaActionRefused("element-stale", stale_detail)
        raise UiaActionRefused(
            "element-not-found", "target RuntimeId is gone and no candidate was found"
        )
    if candidate is not None:
        raise UiaActionRefused("element-stale", stale_detail)
    raise UiaActionRefused(
        "element-not-found", "target RuntimeId is gone and no candidate was found"
    )


def _prepare_click_com(uia, hwnd, ref_entry, *, expect_tree_sha1=None, method="auto",
                       deadline: float, cancel_event=None,
                       abandon_event=None) -> dict:
    target = _resolve_action_target(
        uia, hwnd, ref_entry,
        expect_tree_sha1=expect_tree_sha1,
        deadline=deadline, cancel_event=cancel_event, abandon_event=abandon_event,
    )
    element = target["element"]
    state = target["state"]
    role = control_type_name(state["control_type"])
    available = _fetch_patterns(
        element, ("invoke", "toggle", "selection-item", "expand-collapse", "scroll-item")
    )
    method = str(method or "auto")
    pattern_plan = None
    if method in ("auto", "pattern"):
        expand_state = None
        if role in ("ComboBox", "TreeItem") and available.get("expand-collapse") is not None:
            raw = _safe_attr(available["expand-collapse"], "CurrentExpandCollapseState", None)
            if raw is not None:
                try:
                    expand_state = int(raw)
                except Exception:
                    expand_state = None
        pattern_plan = choose_click_pattern(role, available, expand_state)
    if method == "pattern":
        if pattern_plan is None:
            raise UiaActionError("element has no invokable/toggle/select pattern")
        mode = "pattern"
    elif method == "auto" and pattern_plan is not None and not state.get("offscreen"):
        mode = "pattern"
    else:
        mode = "point"
    base = {
        "state": state,
        "role": role,
        "tree_changed": target["tree_changed"],
        "target_identity_preserved": target["target_identity_preserved"],
        "mode": mode,
        "pattern": pattern_plan if mode == "pattern" else None,
        "center": None,
        "rect": state.get("rect"),
        "offscreen": bool(state.get("offscreen")),
        "would_scroll": False,
    }
    if mode == "pattern":
        return base
    if state.get("offscreen"):
        # Planning only: ScrollIntoView is a mutation and runs inside the
        # inject closure AFTER gates and budget (see scroll_element_into_view).
        base["would_scroll"] = available.get("scroll-item") is not None
        base["center"] = rect_center(state.get("rect"))
        return base
    center = rect_center(state.get("rect"))
    if center is None:
        raise UiaActionRefused("element-offscreen", "element has no usable bounding rectangle")
    base["center"] = center
    base["rect"] = state.get("rect")
    return base


def prepare_click_element(
    window_info: dict | None,
    ref_entry: dict | None,
    *,
    expect_tree_sha1: str | None = None,
    method: str = "auto",
    password_process: bool = False,
    timeout_ms: int | None = None,
    cancel_event=None,
    worker: UiaWorker | None = None,
) -> dict:
    """Resolve a click_element ref and plan the action without acting (no scroll/click)."""
    hwnd = int((window_info or {}).get("hwnd") or 0)
    if not hwnd:
        raise UiaActionRefused("element-not-found", "ref has no target window hwnd")
    entry = dict(ref_entry or {})
    return _run_action_on_worker(
        lambda uia, deadline, abandon: _prepare_click_com(
            uia,
            hwnd,
            entry,
            expect_tree_sha1=expect_tree_sha1,
            method=method,
            deadline=deadline,
            cancel_event=cancel_event,
            abandon_event=abandon,
        ),
        timeout_ms=timeout_ms,
        cancel_event=cancel_event,
        worker=worker,
    )


def execute_pattern_click(
    window_info: dict | None,
    ref_entry: dict | None,
    pattern_plan: dict,
    *,
    password_process: bool = False,
    timeout_ms: int | None = None,
    cancel_event=None,
    worker: UiaWorker | None = None,
) -> dict:
    """Run the planned UIA Pattern on the STA thread (no mouse, no focus)."""
    hwnd = int((window_info or {}).get("hwnd") or 0)
    runtime_id = tuple((ref_entry or {}).get("runtime_id") or ())
    plan = dict(pattern_plan or {})

    def run(uia, deadline, abandon):
        element = _locate_live_element(uia, hwnd, runtime_id, deadline, cancel_event, abandon)
        if element is None:
            raise UiaActionRefused(
                "element-not-found", "target RuntimeId is gone before the pattern call"
            )
        name = str(plan.get("pattern_used") or "")
        action = str(plan.get("action") or "")
        spec = PATTERN_IDS.get(name)
        if spec is None:
            raise UiaActionError(f"unsupported pattern: {name}")
        pid, iface_name = spec
        iface = globals().get(iface_name) if COMTYPES_AVAILABLE else None
        pattern_obj = _get_pattern(element, pid, iface)
        if pattern_obj is None:
            raise UiaActionError(f"element has no {name} pattern anymore")
        _invoke_pattern_action(pattern_obj, action)
        return {
            "delivery": {
                "method": str(plan.get("delivery_method") or ""),
                "pattern_used": name,
                "pattern_action": action,
            },
            "element_after": _element_after(element, password_process=password_process),
        }

    return _run_action_on_worker(
        run, timeout_ms=timeout_ms, cancel_event=cancel_event, worker=worker
    )


def read_element_after(
    window_info: dict | None,
    ref_entry: dict | None,
    *,
    password_process: bool = False,
    timeout_ms: int | None = None,
    cancel_event=None,
    worker: UiaWorker | None = None,
) -> dict | None:
    """Read non-sensitive element state after an action; None when unreadable."""
    hwnd = int((window_info or {}).get("hwnd") or 0)
    runtime_id = tuple((ref_entry or {}).get("runtime_id") or ())

    def run(uia, deadline, abandon):
        element = _locate_live_element(uia, hwnd, runtime_id, deadline, cancel_event, abandon)
        if element is None:
            return None
        return _element_after(element, password_process=password_process)

    return _run_action_on_worker(
        run, timeout_ms=timeout_ms, cancel_event=cancel_event, worker=worker
    )


def probe_runtime_alive(
    window_info: dict | None,
    ref_entry: dict | None,
    *,
    timeout_ms: int | None = None,
    cancel_event=None,
    worker: UiaWorker | None = None,
) -> dict:
    """P2-B postcondition probe: is this ref's RuntimeId still alive in its window?

    Returns `{uia_available, found: bool|None, reason}`.  UIA unavailable or a
    timeout yields `found: None` (the caller must report `unknown`, never `pass`).
    """
    hwnd = int((window_info or {}).get("hwnd") or 0)
    runtime_id = tuple((ref_entry or {}).get("runtime_id") or ())
    if not hwnd or not runtime_id:
        return {"uia_available": True, "found": False, "reason": "ref-missing-runtime-id"}

    def run(uia, deadline, abandon):
        cache, condition = _walk_cache(uia)
        try:
            root = uia.ElementFromHandle(int(hwnd))
        except Exception as exc:
            raise UiaUnavailable(
                f"ElementFromHandle failed: {type(exc).__name__}"
            ) from exc
        if root is None:
            return {"found": False, "incomplete": False}
        element, incomplete = _find_runtime_id_checked(
            uia, root, runtime_id, cache, condition, deadline, cancel_event, abandon
        )
        if element is not None:
            return {"found": True, "incomplete": False}
        if incomplete:
            return {"found": None, "incomplete": True}
        return {"found": False, "incomplete": False}

    try:
        res = _run_action_on_worker(
            run, timeout_ms=timeout_ms, cancel_event=cancel_event, worker=worker
        )
    except UiaTimeout:
        return {"uia_available": False, "found": None, "reason": "uia-timeout"}
    except UiaUnavailable as exc:
        return {"uia_available": False, "found": None, "reason": str(exc)}
    except Exception as exc:
        return {
            "uia_available": False,
            "found": None,
            "reason": f"{type(exc).__name__}: {exc}",
        }
    res = res or {}
    if res.get("incomplete") and res.get("found") is None:
        return {"uia_available": True, "found": None, "reason": "search-incomplete"}
    return {
        "uia_available": True,
        "found": bool(res.get("found")),
        "reason": None,
    }


def find_elements(
    window_info: dict | None,
    *,
    role: str | None = None,
    name: str | None = None,
    max_nodes: int = MAX_NODES_LIMIT,
    max_depth: int = DEFAULT_MAX_DEPTH,
    include_offscreen: bool = True,
    timeout_ms: int | None = None,
    cancel_event=None,
    worker: UiaWorker | None = None,
) -> dict:
    """P2-B postcondition probe: bounded UIA search for `role` / `name` matches.

    `role` compares case-insensitively with the control-type name ("Button");
    `name` compares case-insensitively with the element Name (exact match).
    Returns `{uia_available, found: bool|None, count, truncated, reason}`;
    degraded/timeout -> `found: None`.
    """
    window_info = window_info or {}
    hwnd = int(window_info.get("hwnd") or 0)
    if not hwnd:
        return {
            "uia_available": False, "found": None, "count": 0, "reason": "no-window",
        }
    role_key = str(role).casefold() if role else None
    name_key = str(name).casefold() if name else None
    max_nodes = max(1, min(MAX_NODES_LIMIT, int(max_nodes)))
    max_depth = max(0, min(MAX_DEPTH_LIMIT, int(max_depth)))

    def run(uia, deadline, abandon):
        raw = _walk_com(
            uia,
            hwnd,
            max_depth=max_depth,
            max_nodes=max_nodes,
            include_offscreen=include_offscreen,
            deadline=deadline,
            cancel_event=cancel_event,
            abandon_event=abandon,
            read_values=False,
        )
        count = 0
        for node in raw.get("nodes", []):
            if (
                role_key is not None
                and control_type_name(node.get("control_type")).casefold() != role_key
            ):
                continue
            if (
                name_key is not None
                and str(node.get("name") or "").casefold() != name_key
            ):
                continue
            count += 1
        return {"count": count, "truncated": bool(raw.get("truncated", False))}

    try:
        res = _run_action_on_worker(
            run, timeout_ms=timeout_ms, cancel_event=cancel_event, worker=worker
        )
    except UiaTimeout:
        return {
            "uia_available": False, "found": None, "count": 0, "reason": "uia-timeout",
        }
    except UiaUnavailable as exc:
        return {
            "uia_available": False, "found": None, "count": 0, "reason": str(exc),
        }
    except Exception as exc:
        return {
            "uia_available": False,
            "found": None,
            "count": 0,
            "reason": f"{type(exc).__name__}: {exc}",
        }
    res = res or {}
    count = int(res.get("count") or 0)
    return {
        "uia_available": True,
        "found": count > 0,
        "count": count,
        "truncated": bool(res.get("truncated", False)),
        "reason": None,
    }


def read_element_value(
    window_info: dict | None,
    ref_entry: dict | None,
    *,
    password_process: bool = False,
    timeout_ms: int | None = None,
    cancel_event=None,
    worker: UiaWorker | None = None,
) -> dict:
    """P2-B postcondition probe: read the live ValuePattern value for comparison.

    Password iron law: a password field (`CurrentIsPassword`, fail-closed) or a
    password-manager process returns `is_password: True`, `available: False`
    and `value: None` — the value is never read.  Any failure to read returns
    `available: False` with a reason; never raises.
    """
    hwnd = int((window_info or {}).get("hwnd") or 0)
    runtime_id = tuple((ref_entry or {}).get("runtime_id") or ())
    if not hwnd or not runtime_id:
        return {
            "uia_available": True,
            "available": False,
            "is_password": None,
            "value": None,
            "reason": "ref-missing-runtime-id",
        }

    def run(uia, deadline, abandon):
        element = _locate_live_element(uia, hwnd, runtime_id, deadline, cancel_event, abandon)
        if element is None:
            return {
                "available": False, "is_password": None, "value": None,
                "reason": "element-not-found",
            }
        state = _live_state(element)
        if bool(state.get("is_password", True)) or password_process:
            return {
                "available": False, "is_password": True, "value": None,
                "reason": "password-field",
            }
        pattern = _fetch_patterns(element, ("value",)).get("value")
        if pattern is None:
            return {
                "available": False, "is_password": False, "value": None,
                "reason": "no-value-pattern",
            }
        raw = _safe_attr(pattern, "CurrentValue", None)
        if not isinstance(raw, str):
            return {
                "available": False, "is_password": False, "value": None,
                "reason": "value-unreadable",
            }
        return {"available": True, "is_password": False, "value": raw, "reason": None}

    try:
        res = _run_action_on_worker(
            run, timeout_ms=timeout_ms, cancel_event=cancel_event, worker=worker
        )
    except UiaTimeout:
        return {
            "uia_available": False, "available": False, "is_password": None,
            "value": None, "reason": "uia-timeout",
        }
    except UiaUnavailable as exc:
        return {
            "uia_available": False, "available": False, "is_password": None,
            "value": None, "reason": str(exc),
        }
    except Exception as exc:
        return {
            "uia_available": False,
            "available": False,
            "is_password": None,
            "value": None,
            "reason": f"{type(exc).__name__}: {exc}",
        }
    res = res or {}
    return {
        "uia_available": True,
        "available": bool(res.get("available")),
        "is_password": res.get("is_password"),
        "value": res.get("value"),
        "reason": res.get("reason"),
    }


def probe_focused_element(
    *,
    timeout_ms: int | None = None,
    budget_ms: int = 1500,
    cancel_event=None,
    worker: UiaWorker | None = None,
) -> dict:
    """P3-B read-only probe: focused UIA element metadata for `type_text` risk.

    Uses `IUIAutomation.GetFocusedElement` and returns `{uia_available,
    found: bool|None, element: {name, automation_id, class, role,
    is_password}|None, reason}`.  UIA unavailable / timeout -> `found: None`
    (the caller falls back to consequential, never reversible).  Never raises.
    """
    def run(uia, deadline, abandon):
        _check_deadline(deadline, cancel_event, abandon, "uia-focused-probe")
        try:
            element = uia.GetFocusedElement()
        except Exception as exc:
            raise UiaUnavailable(
                f"GetFocusedElement failed: {type(exc).__name__}"
            ) from exc
        if element is None:
            return {"found": False}
        state = _live_state(element)
        return {
            "found": True,
            "element": {
                "name": state.get("name", ""),
                "automation_id": state.get("automation_id", ""),
                "class": state.get("class", ""),
                "role": control_type_name(state.get("control_type")),
                "is_password": bool(state.get("is_password", True)),
            },
        }

    try:
        res = _run_action_on_worker(
            run, timeout_ms=timeout_ms, cancel_event=cancel_event, worker=worker,
            budget_ms=budget_ms,
        )
    except UiaTimeout:
        return {
            "uia_available": False, "found": None, "element": None,
            "reason": "uia-timeout",
        }
    except UiaUnavailable as exc:
        return {
            "uia_available": False, "found": None, "element": None, "reason": str(exc),
        }
    except Exception as exc:
        return {
            "uia_available": False, "found": None, "element": None,
            "reason": f"{type(exc).__name__}: {exc}",
        }
    res = res or {}
    if not res.get("found"):
        return {
            "uia_available": True, "found": False, "element": None,
            "reason": "no-focused-element",
        }
    return {
        "uia_available": True,
        "found": True,
        "element": res.get("element") or {},
        "reason": None,
    }


def scroll_element_into_view(
    window_info: dict | None,
    ref_entry: dict | None,
    *,
    timeout_ms: int | None = None,
    cancel_event=None,
    worker: UiaWorker | None = None,
) -> dict:
    """ScrollItemPattern.ScrollIntoView + re-read rect, on the STA thread.

    Runs inside the inject closure (after gates/budget).  Returns
    `{"state", "center", "rect"}`; refused `element-offscreen` when the element
    has no ScrollItemPattern, ScrollIntoView fails, or it stays offscreen.
    """
    hwnd = int((window_info or {}).get("hwnd") or 0)
    runtime_id = tuple((ref_entry or {}).get("runtime_id") or ())

    def run(uia, deadline, abandon):
        element = _locate_live_element(uia, hwnd, runtime_id, deadline, cancel_event, abandon)
        if element is None:
            raise UiaActionRefused(
                "element-not-found", "target RuntimeId is gone before ScrollIntoView"
            )
        state = _live_state(element)
        if state.get("offscreen"):
            scroll = _fetch_patterns(element, ("scroll-item",)).get("scroll-item")
            if scroll is None:
                raise UiaActionRefused(
                    "element-offscreen", "element is offscreen and has no ScrollItemPattern"
                )
            try:
                scroll.ScrollIntoView()
            except Exception as exc:
                raise UiaActionRefused(
                    "element-offscreen",
                    f"ScrollIntoView failed: {type(exc).__name__}: {exc}",
                ) from exc
            state = _live_state(element)
            if state.get("offscreen"):
                raise UiaActionRefused(
                    "element-offscreen", "element is still offscreen after ScrollIntoView"
                )
        center = rect_center(state.get("rect"))
        if center is None:
            raise UiaActionRefused("element-offscreen", "element has no usable bounding rectangle")
        return {"state": state, "center": center, "rect": state.get("rect")}

    return _run_action_on_worker(
        run, timeout_ms=timeout_ms, cancel_event=cancel_event, worker=worker
    )


def _prepare_set_value_com(uia, hwnd, ref_entry, *, expect_tree_sha1=None,
                           password_process=False, deadline: float, cancel_event=None,
                           abandon_event=None) -> dict:
    target = _resolve_action_target(
        uia, hwnd, ref_entry,
        expect_tree_sha1=expect_tree_sha1,
        deadline=deadline, cancel_event=cancel_event, abandon_event=abandon_event,
    )
    element = target["element"]
    state = target["state"]
    has_value = False
    readonly = None
    # Password iron law: a password field / password-manager process never even
    # fetches the ValuePattern here (server refuses sensitive-target first).
    if not state.get("is_password", True) and not password_process:
        value = _fetch_patterns(element, ("value",)).get("value")
        if value is not None:
            has_value = True
            raw = _safe_attr(value, "CurrentIsReadOnly", None)
            if raw is not None:
                try:
                    readonly = bool(raw)
                except Exception:
                    readonly = None
    return {
        "state": state,
        "tree_changed": target["tree_changed"],
        "target_identity_preserved": target["target_identity_preserved"],
        "has_value_pattern": has_value,
        "readonly": readonly,
    }


def prepare_set_value(
    window_info: dict | None,
    ref_entry: dict | None,
    *,
    expect_tree_sha1: str | None = None,
    password_process: bool = False,
    timeout_ms: int | None = None,
    cancel_event=None,
    worker: UiaWorker | None = None,
) -> dict:
    """Resolve a set_value ref and check ValuePattern/IsReadOnly without writing."""
    hwnd = int((window_info or {}).get("hwnd") or 0)
    if not hwnd:
        raise UiaActionRefused("element-not-found", "ref has no target window hwnd")
    entry = dict(ref_entry or {})
    return _run_action_on_worker(
        lambda uia, deadline, abandon: _prepare_set_value_com(
            uia,
            hwnd,
            entry,
            expect_tree_sha1=expect_tree_sha1,
            password_process=password_process,
            deadline=deadline,
            cancel_event=cancel_event,
            abandon_event=abandon,
        ),
        timeout_ms=timeout_ms,
        cancel_event=cancel_event,
        worker=worker,
    )


def _execute_set_value_com(uia, hwnd, runtime_id, text, *, password_process=False,
                           deadline: float, cancel_event=None, abandon_event=None) -> dict:
    element = _locate_live_element(uia, hwnd, runtime_id, deadline, cancel_event, abandon_event)
    if element is None:
        raise UiaActionRefused("element-not-found", "target RuntimeId is gone before SetValue")
    state = _live_state(element)
    if state.get("is_password", True) or password_process:
        raise UiaActionRefused("sensitive-target", "password field or password-manager process")
    value = _fetch_patterns(element, ("value",)).get("value")
    if value is None:
        raise UiaActionError("element has no ValuePattern for set_value")
    if bool(_safe_attr(value, "CurrentIsReadOnly", 1)):
        raise UiaActionError(
            "element-readonly: ValuePattern.CurrentIsReadOnly is true — set_value refused, no input was injected"
        )
    value.SetValue(str(text))
    raw = _safe_attr(value, "CurrentValue", None)
    readback = raw if isinstance(raw, str) else None
    matches = bool(readback is not None and readback == str(text))
    out = {
        "value_matches": matches,
        "value_len": len(readback) if readback is not None else 0,
        "readback_available": readback is not None,
    }
    if not matches:
        out["value_normalized_hint"] = (
            f"write-back read differs from the requested text (readback length {out['value_len']}); "
            "the control may mask or reformat the value — verify with the UI or inspect, do not "
            "assume the exact text landed"
        )
    return out


def execute_set_value(
    window_info: dict | None,
    ref_entry: dict | None,
    text: str,
    *,
    password_process: bool = False,
    timeout_ms: int | None = None,
    cancel_event=None,
    worker: UiaWorker | None = None,
) -> dict:
    """ValuePattern.SetValue(text) + in-memory readback compare on the STA thread."""
    hwnd = int((window_info or {}).get("hwnd") or 0)
    runtime_id = tuple((ref_entry or {}).get("runtime_id") or ())
    text = str(text)

    return _run_action_on_worker(
        lambda uia, deadline, abandon: _execute_set_value_com(
            uia,
            hwnd,
            runtime_id,
            text,
            password_process=password_process,
            deadline=deadline,
            cancel_event=cancel_event,
            abandon_event=abandon,
        ),
        timeout_ms=timeout_ms,
        cancel_event=cancel_event,
        worker=worker,
    )
