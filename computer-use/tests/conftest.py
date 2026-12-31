"""Shared pytest fixtures for the computer-use test suites.

The P3-B `type_text` risk grader reads the focused UIA element.  Real tests do
not own the developer's desktop, so the probe defaults to a benign editable
text control; tests that exercise the probe's own risk paths override it with
`monkeypatch.setattr(uia_mod, "probe_focused_element", ...)`.
"""

import pytest

from computeruse import uia as uia_mod


@pytest.fixture(autouse=True)
def _benign_focused_element_probe(monkeypatch):
    real = uia_mod.probe_focused_element
    monkeypatch.setattr(
        uia_mod,
        "probe_focused_element",
        lambda **kw: {
            "uia_available": True,
            "found": True,
            "reason": None,
            "element": {
                "name": "Body",
                "automation_id": "edit",
                "class": "Edit",
                "role": "Edit",
                "is_password": False,
            },
        },
    )
    return real
