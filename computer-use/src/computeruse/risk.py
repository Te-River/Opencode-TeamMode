"""P3-B server-side risk grading (the model can never self-report this).

Three levels, computed deterministically from the target window / UIA element
plus the human's environment policy:

* ``sensitive``      — always hard-refused (human confirmation cannot unlock it):
  terminal typing without ``CU_ALLOW_TERMINAL_TYPING=1``, elevated targets,
  secure desktop, password fields / password-manager windows, native CAPTCHA
  windows/widgets, ``CU_APP_DENYLIST`` hits.
* ``consequential``  — risky-but-allowed: risky element names/ids (delete / pay /
  submit / send / ...), sensitive-info form fields (password/token/card/身份证),
  agreement/consent and CAPTCHA-submit buttons, recycle-bin or cross-process
  drag, and human ``CU_RISK_PATTERNS``.  With ``CU_CONFIRM_RISK=0`` (default) it
  executes and is marked ``confirmation:"not-required-by-config"``; with
  ``CU_CONFIRM_RISK=1`` it is marked ``confirmation_required:true`` (the actual
  physical-confirmation wait is P3-2; until then execution proceeds marked).
* ``reversible``     — everything else: zero-friction normal execution.

Fail-closed: an internal classification exception (or an invalid
``CU_RISK_PATTERNS`` regex) turns the action into ``consequential`` with an
explicit ``risk_reason`` — never quietly back to ``reversible``.
"""

from __future__ import annotations

import math
import os
import re

from .safety import is_terminal_target
from .uia import PASSWORD_MANAGER_PROCESSES

RISK_REVERSIBLE = "reversible"
RISK_CONSEQUENTIAL = "consequential"
RISK_SENSITIVE = "sensitive"

DEFAULT_CONFIRM_RISK = False
DEFAULT_CONFIRM_TIMEOUT_S = 15
MIN_CONFIRM_TIMEOUT_S = 3
MAX_CONFIRM_TIMEOUT_S = 45

FALLBACK_CLASSIFICATION_ERROR = "classification-error-fallback-consequential"
FALLBACK_RISK_PATTERNS_INVALID = "risk-patterns-invalid-fallback-consequential"

# Risky action names / automation ids (case-insensitive).
# English keywords use letter lookarounds instead of \b so identifiers like
# `btn_delete` / `submitBtn`-style ids still match (`_` is a word char for \b).
_CONSEQUENTIAL_SOURCE = (
    r"删除", r"清空", r"卸载", r"格式化", r"支付", r"付款", r"转账", r"购买", r"提交订单",
    r"发送", r"群发", r"发布", r"覆盖", r"替换全部", r"永久删除",
    r"(?<![a-z])delete(?![a-z])", r"(?<![a-z])remove\s+permanently(?![a-z])",
    r"(?<![a-z])pay(?![a-z])", r"(?<![a-z])purchase(?![a-z])",
    r"(?<![a-z])transfer(?![a-z])", r"(?<![a-z])submit(?![a-z])",
    r"(?<![a-z])send(?![a-z])", r"(?<![a-z])publish(?![a-z])",
    r"(?<![a-z])uninstall(?![a-z])", r"(?<![a-z])format(?![a-z])",
    r"(?<![a-z])overwrite(?![a-z])",
)
_AGREEMENT_SOURCE = (
    r"i\s*agree", r"accept\s+(terms|all|cookies|and\s+continue)", r"agree\s+to",
    r"同意协议", r"接受协议", r"隐私政策", r"同意并继续", r"cookie\s*同意", r"同意\s*cookie",
)
_CAPTCHA_WINDOW_SOURCE = (
    r"captcha", r"recaptcha", r"hcaptcha", r"人机验证", r"安全验证", r"验证码",
    r"i\s*am\s+not\s+a\s+robot", r"are\s+you\s+a\s+robot", r"verify\s+you\s+are\s+human",
    r"just\s+a\s+moment", r"attention\s+required",
)
_CAPTCHA_WIDGET_SOURCE = (
    r"recaptcha", r"hcaptcha", r"g-recaptcha", r"cf-turnstile",
    r"captcha[-_ ]?(widget|challenge|frame|box)",
    r"i['’]?m\s+not\s+a\s+robot", r"我不是机器人",
)
_CAPTCHA_SUBMIT_SOURCE = (
    r"(?:提交|确认|submit|verify|continue).{0,12}(?:验证码|captcha)",
    r"(?:验证码|captcha).{0,12}(?:提交|确认|submit|verify)",
    r"提交验证码",
)
_SENSITIVE_INPUT_SOURCE = (
    r"password", r"passwd", r"pwd", r"token", r"secret", r"cvv", r"cvc",
    r"cardnumber", r"card[_-]?number", r"credit.?card", r"身份证", r"银行卡", r"密码",
)
_PASSWORD_MANAGER_HINT_SOURCE = (
    r"keepass", r"1password", r"bitwarden", r"dashlane", r"lastpass", r"keeper",
    r"roboform", r"enpass", r"proton\s*pass",
)
_RECYCLE_SOURCE = (r"recycle\s*bin", r"回收站")
_LOGIN_WINDOW_SOURCE = (
    r"(?<![a-z])login(?![a-z])", r"sign[\s-]?in", r"log[\s-]?on",
    r"登录", r"登陆", r"凭据", r"credentials?",
)


def _compile(patterns) -> tuple:
    return tuple(re.compile(pattern, re.IGNORECASE) for pattern in patterns)


CONSEQUENTIAL_PATTERNS = _compile(_CONSEQUENTIAL_SOURCE)
AGREEMENT_PATTERNS = _compile(_AGREEMENT_SOURCE)
CAPTCHA_WINDOW_PATTERNS = _compile(_CAPTCHA_WINDOW_SOURCE)
CAPTCHA_WIDGET_PATTERNS = _compile(_CAPTCHA_WIDGET_SOURCE)
CAPTCHA_SUBMIT_PATTERNS = _compile(_CAPTCHA_SUBMIT_SOURCE)
SENSITIVE_INPUT_PATTERNS = _compile(_SENSITIVE_INPUT_SOURCE)
PASSWORD_MANAGER_HINT_PATTERNS = _compile(_PASSWORD_MANAGER_HINT_SOURCE)
RECYCLE_PATTERNS = _compile(_RECYCLE_SOURCE)
LOGIN_WINDOW_PATTERNS = _compile(_LOGIN_WINDOW_SOURCE)


def _parse_flag(raw, default: bool = False) -> bool:
    if raw is None or not str(raw).strip():
        return bool(default)
    value = str(raw).strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    return bool(default)


def _parse_timeout(raw) -> int:
    if raw is None or not str(raw).strip():
        return DEFAULT_CONFIRM_TIMEOUT_S
    try:
        value = float(str(raw).strip())
    except (ValueError, OverflowError):
        return DEFAULT_CONFIRM_TIMEOUT_S
    if not math.isfinite(value):  # NaN / inf / -inf (e.g. 1e999) -> default
        return DEFAULT_CONFIRM_TIMEOUT_S
    return int(max(MIN_CONFIRM_TIMEOUT_S, min(MAX_CONFIRM_TIMEOUT_S, round(value))))


def _split_patterns(raw) -> list[str]:
    text = str(raw or "").strip()
    if not text:
        return []
    parts = text.splitlines() if "\n" in text else text.split(",")
    return [part.strip() for part in parts if part.strip()]


def read_policy(env: dict | None = None) -> dict:
    """Read the P3 risk/confirmation knobs ONCE; invalid values stay safe."""
    source = os.environ if env is None else env
    extra = []
    errors = []
    for pattern in _split_patterns(source.get("CU_RISK_PATTERNS")):
        try:
            extra.append(re.compile(pattern, re.IGNORECASE))
        except re.error as exc:
            errors.append(f"{pattern!r}: {exc}")
    return {
        "confirm_risk": _parse_flag(source.get("CU_CONFIRM_RISK"), DEFAULT_CONFIRM_RISK),
        "confirm_timeout_s": _parse_timeout(source.get("CU_CONFIRM_TIMEOUT_S")),
        "extra_patterns": tuple(extra),
        "pattern_errors": list(errors),
    }


def normalise_process(process) -> str:
    return str(process or "").strip().lower().replace("\\", "/").rsplit("/", 1)[-1]


def is_password_manager_window(process=None, title=None, window_class=None) -> bool:
    if normalise_process(process) in PASSWORD_MANAGER_PROCESSES:
        return True
    blob = " ".join(str(value or "") for value in (title, window_class))
    return any(pattern.search(blob) for pattern in PASSWORD_MANAGER_HINT_PATTERNS)


def _match_any(patterns, *values) -> bool:
    blob = " ".join(str(value or "") for value in values)
    if not blob.strip():
        return False
    return any(pattern.search(blob) for pattern in patterns)


def _result(risk: str, reason: str | None) -> dict:
    return {"risk": risk, "risk_reason": reason}


def refusal_code_for(reason: str | None) -> str:
    """The existing hard-refusal code a `sensitive` reason maps to."""
    mapping = {
        "secure-desktop": "secure-desktop",
        "elevation": "needs-elevation",
        "terminal-input": "sensitive-target",
        "password-manager": "sensitive-target",
        "password-field": "sensitive-target",
        "captcha": "sensitive-target",
        "app-denylist": "sensitive-target",
        "login-credential": "sensitive-target",
    }
    return mapping.get(str(reason or ""), "sensitive-target")


def _classify(action: str, context: dict, policy: dict) -> dict:
    window = context.get("window") or {}
    if not isinstance(window, dict):
        window = {}
    element = context.get("element")
    if not isinstance(element, dict):
        element = {}
    title = str(window.get("title") or "")
    process = str(window.get("process") or "")
    wclass = str(window.get("class") or "")
    name = str(element.get("name") or "")
    autoid = str(element.get("automation_id") or "")
    ecls = str(element.get("class") or "")

    # --- sensitive: hard-refused, confirmation can never unlock -------------
    if context.get("secure_desktop"):
        return _result(RISK_SENSITIVE, "secure-desktop")
    if context.get("elevated"):
        return _result(RISK_SENSITIVE, "elevation")
    if context.get("denylisted_app"):
        return _result(RISK_SENSITIVE, "app-denylist")
    if action in ("type_text", "key") and is_terminal_target(process=process, window_class=wclass):
        if not context.get("terminal_typing_allowed"):
            return _result(RISK_SENSITIVE, "terminal-input")
    if is_password_manager_window(process=process, title=title, window_class=wclass):
        return _result(RISK_SENSITIVE, "password-manager")
    if action in ("type_text", "key") and _match_any(
        LOGIN_WINDOW_PATTERNS, title, process, wclass
    ):
        return _result(RISK_SENSITIVE, "login-credential")
    if element.get("is_password") is True or element.get("is_password_process") is True:
        return _result(RISK_SENSITIVE, "password-field")
    if (
        _match_any(CAPTCHA_WINDOW_PATTERNS, title, wclass)
        or _match_any(CAPTCHA_WIDGET_PATTERNS, name, autoid, ecls)
    ):
        return _result(RISK_SENSITIVE, "captcha")

    # --- consequential ------------------------------------------------------
    if _match_any(policy.get("extra_patterns") or (), name, autoid, ecls, title):
        return _result(RISK_CONSEQUENTIAL, "risk-patterns")
    if _match_any(AGREEMENT_PATTERNS, name, autoid):
        return _result(RISK_CONSEQUENTIAL, "agreement-or-consent")
    if _match_any(CAPTCHA_SUBMIT_PATTERNS, name, autoid):
        return _result(RISK_CONSEQUENTIAL, "captcha-submit")
    if action in ("type_text", "set_value") and element:
        if _match_any(SENSITIVE_INPUT_PATTERNS, autoid, ecls, name):
            return _result(RISK_CONSEQUENTIAL, "sensitive-input-field")
    if _match_any(CONSEQUENTIAL_PATTERNS, name, autoid):
        return _result(RISK_CONSEQUENTIAL, "consequential-pattern")
    if action == "drag":
        drag_to = context.get("drag_to") or {}
        drag_from = context.get("drag_from") or {}
        if isinstance(drag_to, dict) and _match_any(
            RECYCLE_PATTERNS, drag_to.get("title"), drag_to.get("class")
        ):
            return _result(RISK_CONSEQUENTIAL, "recycle-bin-drop")
        if isinstance(drag_from, dict) and isinstance(drag_to, dict):
            from_proc = normalise_process(drag_from.get("process"))
            to_proc = normalise_process(drag_to.get("process"))
            if from_proc and to_proc and from_proc != to_proc:
                return _result(RISK_CONSEQUENTIAL, "cross-process-drag")
    if context.get("element_unreadable"):
        # The target window WAS readable and is not sensitive, but the focused
        # element could not be read: fail closed to consequential (never
        # reversible) instead of losing the window-level verdict.
        return _result(RISK_CONSEQUENTIAL, "classification-error-fallback-consequential")
    return _result(RISK_REVERSIBLE, None)


def apply_matrix(classified: dict, policy: dict | None = None) -> dict:
    """`risk x CU_CONFIRM_RISK` matrix, written out in one place."""
    policy = policy or {}
    risk = classified.get("risk") or RISK_REVERSIBLE
    reason = classified.get("risk_reason")
    confirm_risk = bool(policy.get("confirm_risk"))
    out = {
        "risk": risk,
        "risk_reason": reason,
        "confirmation_required": False,
        "confirmation": None,
    }
    if risk == RISK_CONSEQUENTIAL:
        if confirm_risk:
            # P3-2 adds the physical-confirmation wait; until then the verdict
            # is marked `confirmation_required:true` and execution proceeds.
            out["confirmation_required"] = True
            out["confirmation"] = "required"
        else:
            out["confirmation"] = "not-required-by-config"
    return out


def fallback(reason: str, policy: dict | None = None) -> dict:
    return apply_matrix({"risk": RISK_CONSEQUENTIAL, "risk_reason": reason}, policy)


def assess(action: str, context: dict | None, policy: dict | None = None) -> dict:
    """Classify one action and apply the confirmation matrix (never raises)."""
    policy = policy or {}
    try:
        classified = _classify(str(action or ""), context or {}, policy)
    except Exception:
        # Fail closed: an internal classifier error is consequential, never
        # silently reversible.
        classified = {"risk": RISK_CONSEQUENTIAL, "risk_reason": FALLBACK_CLASSIFICATION_ERROR}
    if policy.get("pattern_errors") and classified.get("risk") == RISK_REVERSIBLE:
        classified = {
            "risk": RISK_CONSEQUENTIAL,
            "risk_reason": FALLBACK_RISK_PATTERNS_INVALID,
        }
    return apply_matrix(classified, policy)
