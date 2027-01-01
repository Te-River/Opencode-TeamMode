# computer use — the optional desktop-control MCP / 可选的桌面控制 MCP

> This page is deliberately **separate** from [`installation-v2.md`](./installation-v2.md).
> A Team agent installing the plugin must not pick desktop-control instructions up in
> passing; read this page only when the user asked for the feature, or when the install
> guide's Step 0 found `mcp.computeruse` already configured.
>
> 这一页**刻意**不写进 [`installation-v2.md`](./installation-v2.md)。正在安装插件的
> Team agent 不该顺手读到桌面控制的操作规程；只有用户要这个功能，或安装手册第 0 步
> 发现 `mcp.computeruse` 已存在时，才读这里。

| | |
|---|---|
| Package | `computeruse-mcp` (Python), released as a **GitHub Release asset**, never on npm |
| Tag / asset | `computeruse-v<ver>` / `computeruse_mcp-<ver>-py3-none-any.whl` |
| Current | **0.0.10** —— 已发布（tag `computeruse-v0.0.10`；wheel 含 P0–P5 + P0.5 虚拟桌面 workspace（18 工具）+ P5-2 eval；指示器 v6.1）。历史基线：0.0.9 的 v6.1 指示器与 11 工具面、0.0.8 的 11 工具面、0.0.7 的预算旋钮（`CU_AUDIT_MAX_BYTES`、`CU_IMAGE_BUDGET_BYTES`，叙述在下面 **Budgets / 预算与回收旋钮** 一节；那两个环境变量自 0.0.7 起随包发布，0.0.6 及更早没有） |
| MCP server name | `computeruse` (one lowercase token — the host's action prefix stays stable) |
| Tools | **18**: `start` `stop` `screenshot` `click` `type_text` `key` `scroll` `drag` `list_windows` `focus_window` `move` `wait` `control_status` `workspace` `inspect` `click_element` `set_value` `act` |
| Budget split | **2 lifecycle** (`start` `stop` — never budget-gated, `stop` always allowed) + **5 read-only** (`screenshot` `list_windows` `wait` `control_status` `inspect` — no budget) + **1 workspace** (`workspace`: `enter` charges 1, `leave`/`status` free and `leave` is never refused by the budget) + **9 mutating** (`click` `type_text` `key` `scroll` `drag` `focus_window` `move` `click_element` `set_value` — count against the action budget) + **1 composite** (`act` — charges nothing itself; each sub-step pays its own budget/gates). The five sets are disjoint and their union is exactly 18 |
| Allowed roles | `Team` (lead) · `ComputerUser` — the dedicated specialist. `researcher` and `tester` are **not** allowed |
| Runtime | Python 3.12 + `uv` (`mss`, `Pillow`, `comtypes>=1.4,<2`, `ctypes.SendInput`). `comtypes` is pure Python for the UIA static interfaces; without it (or off Windows) the server still imports and answers `uia_available:false` |

---

## Tools / 工具面（18）

| tool | budget | arguments | notes |
|---|---|---|---|
| `start` | lifecycle | `label` (optional, 1..80) | **must be called before any other tool**; idempotent (`already_active:true`); never accepts `window`; answers `session_seq` / `role` / `filter` / `execution_mode` / `session` / `budget` / `audit` / `warnings` |
| `stop` | lifecycle | `reason`: `done` (default) / `abort` / `need_human` | idempotent and **always allowed** (never gated by session/panic/budget); takes the session filter down, releases the controller lease and any still-held keys/buttons; `need_human` hands the desktop back for 2FA / CAPTCHA / passwords / logins |
| `screenshot` | read-only | `display`, `region`, `include_image` (default false), `max_width` (1280), `capture_backend` (`auto` default / `screen-crop` / `print-window`; `print-window` needs `window`), `window` | crops to a window without focusing; returns PNG path + sha1 + active window + `coord_map`; window shots also carry `capture_backend` / `occlusion_free` / `target_visible` / `pixel_evidence_valid` (+ `occluded_fraction` / `occluded_by` / `print_window_failed`) |
| `click` | mutating | `x`, `y`, `button`, `clicks`, `modifiers`, `coord_space` (`capture` default / `image`), `settle_ms`, `window`, `dry_run` | returns before/after sha1 + verdict; a reserved-hotkey modifier combo refuses `reserved-hotkey` |
| `type_text` | mutating | `text`, `expect_title` (required), `interval_ms`, `window`, `dry_run` | focus mismatch types nothing; the text is never echoed; a terminal foreground refuses `sensitive-target` |
| `key` | mutating | `keys`, `expect_title` (required), `repeat`, `window`, `dry_run` | shortcuts such as `ctrl+s`; whole-combo preflight (bad key name = isError text, reserved combo = `reserved-hotkey`, no budget charge) |
| `scroll` | mutating | `x`, `y`, `delta` (120 = one notch), `horizontal`, `coord_space`, `settle_ms`, `window`, `dry_run` | vertical positive scrolls up |
| `drag` | mutating | `from`, `to`, `path` (optional waypoints `<=64`), `button`, `coord_space`, `duration_ms`, `settle_ms`, `window`, `dry_run` | the button is released in a `finally`; `coord_space:"image"` maps `from` / `to` / `path` |
| `list_windows` | read-only | `pattern`, `limit` (8), `window` (extra title filter) | never focuses; call it before guessing a title |
| `focus_window` | mutating | `title` (required), `settle_ms`, `window` (used as the title if omitted), `dry_run` | answers `focus_before`/`focus_after` |
| `move` | mutating | `x`, `y`, `coord_space`, `dry_run` | hover only, never a click; ignores `window` |
| `wait` | read-only | `ms` **or** `window` + `timeout_ms` + `foreground` | event-driven (`SetWinEventHook` foreground/create/show, 150 ms poll fallback; reply `wake:"event"|"poll"`, `events`) — cancel-aware (`stop()` → `interrupted:true`) |
| `control_status` | read-only | none | the authoritative budget/panic/indicator/session/filter/workspace reading |
| `workspace` | workspace | `action` (`enter` / `leave` / `status`), `name` (optional, 1..80) | closed schema (**no `window` / `dry_run` / `expect_after`**; not an `act` sub-tool). `enter` creates/reuses the bound agent virtual desktop and charges 1 budget (refunded on failure); `leave` switches back to the user desktop (free, never budget-refused); `status` reads desktop ids; see the P0.5 chapter |
| `inspect` | read-only | `window`, `max_depth` (6 / max 16), `max_nodes` (80 / max 500), `control_types` (≤24), `include_offscreen` (false), `root_ref`, `annotate` (false), `include_image` (false), `max_width` (1280) | UIA tree of a window or `root_ref` subtree: short refs `e1..`, roles, names, ids, capture-pixel rects, patterns, `tree_sha1`; password values never read; never focuses, no budget |
| `click_element` | mutating | `ref` (required), `expect_tree_sha1`, `method` (`auto` default / `pattern` / `point`), `button`, `clicks` (1..2), `settle_ms`, `window`, `dry_run` | native UIA Pattern (Invoke/Toggle/Select/ExpandCollapse) or point click; `window:` only asserts the ref's window (`target-mismatch`) and **never focuses**; answers `delivery` + `element_after` |
| `set_value` | mutating | `ref` (required), `text`, `expect_tree_sha1`, `window`, `dry_run` | `ValuePattern.SetValue(text)`; disabled / read-only / password / elevated refused; replies `value_matches` / `value_len` / `readback_available`; the text is never echoed or audited |
| `act` | composite | `steps` (1..16 of `{tool, args}`), `include_image` (default true), `max_width` (1280) | controlled sequential short batch; allowed sub-tools `click` `click_element` `type_text` `key` `scroll` `set_value` `focus_window` `move` `wait` (wait: `ms <= 2000` only, no window polling); **no nested `act`, no `dry_run`, no top-level `window` / `dry_run` / `expect_after`**; static errors reject the whole batch with zero actions |

Read-only and mutating tools accept the generic `window: "<title substring>"` (see the next section); **`start` / `stop` / `act` / `workspace` do not** (`act` carries `window:` inside a sub-step; `workspace` has a closed schema with no `window` / `dry_run` / `expect_after` and is not an `act` sub-tool). For `click_element` / `set_value` `window:` is only a check that the ref belongs to that window — it **never takes focus**. Every mutating tool also accepts `dry_run: true`: full preflight (session / keys / reserved hotkey / terminal / hand-off / lease / panic) answering `would_do` + `preflight`, with no injection, no focus change, **no budget charge** and no after-frame — an audit row is still written (`dry_run: true`). Every mutating tool also accepts `expect_after` (structured postcondition, see the P2-1 chapter).

Any tool other than `start` / `stop` called before `start` answers **`refused:"session-not-started"`** (hint: `Call start() before any computeruse tool; stop() is always allowed.`). Refusal codes are one enum in `server.py:REFUSAL_CODES`.

---

## Session bracket & screen filter — `start` / `stop` / 会话括号与屏幕滤镜

**Breaking change (P0): every session is bracketed by `start` then `stop`.** Before P0 the 11 tools could be called directly; now any non-lifecycle tool before `start` is refused with `session-not-started`. Wrap the old calls:

```python
try:
    tools.computeruse.start({})          # idempotent; optional label; no window arg
    ...                                  # screenshot / click / type_text / key / ...
finally:
    tools.computeruse.stop({})           # idempotent; always callable; reason: done|abort|need_human
```

**会话括号**

- `start` (no `window`): `label` optional (1..80). Idempotent — an already ACTIVE session answers `already_active:true` with the same `session_seq`. The reply carries `session_seq`, `role` (`controller` / `observer`), `filter` (status incl. `probe`), `execution_mode`, `execution_mode_requested`, `session{...}`, `budget`, `audit`, `warnings`.
- `stop` (no `window`): `reason` ∈ `done` | `abort` | `need_human`. Idempotent and **always allowed** — never gated by session state, panic or budget. It takes the session filter down, releases the controller lease, **releases keys / mouse buttons still held (KEYUP / mouse-up)**, and rotates the audit back to `s000000`. `need_human` is the hand-back reason for 2FA / CAPTCHA / passwords / logins.
- State machine `IDLE → STARTING → ACTIVE → STOPPING → IDLE`; `session_seq` increments on each `start`. Idle lease `CU_SESSION_IDLE_S` (default 300 s; any tool call refreshes activity) and max lifetime `CU_SESSION_MAX_S` (default 0 = off) auto-teardown like `stop`.
- **Cross-process controller lease**: if another process holds it, this process starts as `observer` — read-only tools and `dry_run` work, mutating calls answer `refused:"controller-busy"`, and no session filter is shown. `--shared` or `CU_SHARED=1` skips the lease (a warning says so).
- `CU_EXECUTION_MODE`: `coexist` (default) and `virtual-desktop` are implemented; `parallel` (child session) and unknown values fall back to `coexist` with the reason in `warnings` and `start`'s `fallback_applied` — never silently. In `virtual-desktop` a controller session enters the workspace on `start` (see the P0.5 chapter); an `observer` session does not enter one and falls back to `coexist` with a warning.
- Per-session image budget `CU_IMAGE_BUDGET_BYTES` (default **16 MiB**, was 4 MiB per process; `0` = unlimited) resets on each `start()`; the counters are reported by `control_status.image_attachments`.

**会话屏幕滤镜（`start` 后开，`stop` 撤）**

- On an interactive Windows desktop `CU_SCREEN_FILTER=auto` (the **default**) turns the filter ON for every `start()`: each monitor gets a full-screen tint + 2 px edge + a top-centre banner (`AI CONTROL` while active, `PAUSED - HUMAN` after the human presses panic Esc). `stop()` removes it. Style is the human's fixed choice via `CU_SCREEN_FILTER_STYLE`: `aurora-tint` (default — cold blue tint alpha 26 + 2 px edge), `minimal-edge` (no tint, 2 px edge only), `high-visibility` (tint alpha 58); a typo falls back to `aurora-tint`.
- **`--indicator off` / `CU_INDICATOR=off` turns off the pulse indicator only — never the session filter.** The way out is the human's `CU_SCREEN_FILTER=off`.
- **Fail-closed** (`CU_SCREEN_FILTER_FAIL_CLOSED`, default `1`): if the filter cannot be enabled, or cannot prove it stays out of AI captures, `start` is refused (`refused:"filter-unavailable"` / `refused:"filter-capture-leak"`), the session rolls back to IDLE and nothing stays armed. Human exits: `CU_SCREEN_FILTER=off` or `CU_SCREEN_FILTER_FAIL_CLOSED=0`.
- The probe result lives in `control_status.filter.probe`; the top-level `control_status.filter` block carries `enabled` / `backend` / `capture_mode` / `style` / `affinity` / `active` / `probe`. The first `start` runs the probe (a few seconds' delay; the result is cached).
- `computeruse --selftest --filter-probe` runs the same check from the CLI and prints `filter_capture_excluded: true|false|n/a capture_mode=… style=… reason=…` (exit 0 pass / 1 fail / 2 n/a); `--selftest --json` gains a `filter` field.
- **The old "4 windows" statement no longer holds**: the pulse indicator still owns 4 windows, but the session filter adds one full-screen window per monitor (`filter_monitor_<i>`). Both are excluded from AI captures the same way (`WDA_EXCLUDEFROMCAPTURE` read-back, hide fallback).
- The filter shares the indicator's capture exclusion, so the human's own screenshots/recordings do not show it either — the same stated trade-off.

---

## Install / 安装

```powershell
.\scripts\install.ps1 -ComputerUse          # Windows
```
```bash
bash scripts/install.sh --computer-use      # POSIX
```

The installer downloads the pinned wheel, **verifies its sha256 before installing**, runs
`--selftest` (which now also prints `uia_available: true|false reason=…` — false only degrades
UIA, never changes the exit code), and only then writes `mcp.computeruse`:

```jsonc
"mcp": { "computeruse": { "type": "local",
  "command": ["<releases>/<版本>/computeruse-mcp/Scripts/computeruse.exe"],
  "environment": {}, "enabled": true, "timeout": 60000 } }
```

A hash that does not match installs nothing and writes zero config bytes. The entry path is
VERSIONED, and that is the whole upgrade mechanism — see the **Upgrade / 升级** section below
(the versioned layout ships with the **1.9.8** installer; an entry left by 1.9.7 or earlier still
points into uv's own tool dir until its next upgrade).

安装器会先校验 sha256，再 `uv tool install`（写进 `<releases>/<版本>/` 这个独立目录），再跑
`--selftest`，最后才写配置 —— 哈希不符、或 `--selftest` 不是 0，就什么都不装、一个配置字节都不写，
并说出「仍是旧版本在跑」。

---

## Window scope — `window:` on the 14 read-only / mutating tools / 窗口作用域

Pass `window: "<substring of the title>"` and the call is about **that window** (`start` / `stop` do not accept it):

| tool | behaviour with `window:` |
|---|---|
| `screenshot` | crops to the window's rect and **never changes focus**; the returned `rect` is absolute, so a local coordinate is `absolute − rect origin` |
| `click` `scroll` `drag` `type_text` `key` | focuses the window, runs the action, then **restores the previous foreground window** |
| `inspect` | picks the UIA root window (reading never takes focus; `root_ref` overrides `window:`) |
| `click_element` `set_value` | **asserts** the ref belongs to this window (`target-mismatch` otherwise); **never focuses** |

Zero matches is an answer, not a crash: `window-not-found` names the pattern and
tells the caller to screenshot and read `active_window` first. Ambiguity resolves
to the largest title match — an app window beats its own dialog.

不传 `window:` 就还是在「最上面那个窗口」上动手，这正是这个角色不打扰用户的关键。
没有匹配不是崩溃：`window-not-found` 会点名你给的那个子串，并让你先截图看 `active_window`。

---

## UIA perception & element actions — `inspect` / `click_element` / `set_value`

UIA runs through `comtypes>=1.4,<2` (pure Python static interfaces) on a dedicated STA worker thread with a CacheRequest. **Without `comtypes` or off Windows the server still imports and degrades**: `inspect` answers `uia_available:false` + `reason` (`comtypes-unavailable` / `not-windows`) and a hint pointing at the coordinate path; `click_element` / `set_value` fail with a ToolFailure (nothing is done). `--selftest` prints `uia_available: true|false reason=…`, `--selftest --json` adds `uia_available` / `uia_reason`; **the exit code is unchanged**.

**`inspect`** (read-only, no action budget, never takes focus): `inspect(window?, max_depth=6, max_nodes=80, control_types?, include_offscreen=false, root_ref?, annotate=false, include_image=false, max_width=1280)`. The reply carries `tree_sha1`, `ref_count`, `nodes_returned`, `truncated`, `uia_available`, `source:"uia"`, `root_hwnd`, `coord_map` and `nodes[]` with `ref` (`e1..`), `role`, `name`, `automation_id`, `class`, `rect`, `enabled`, `focused`, `offscreen`, `patterns`, `is_password`, `value` (**password fields never read their value**; a missing `is_password` flag is treated as a password field). A truncated tree adds `truncated_root_refs` + hint (pass a container's ref as `root_ref` instead of raising `max_nodes`). `annotate:true` draws SoM-style ref labels on the attached-image copy (best effort); only `include_image:true` attaches a JPEG (still under the image budget and dedup). **`tree_sha1` is the DEFAULT-projection hash** (depth 6, 80 nodes, offscreen filtered, no `control_types` / `root_ref`) — pass THAT value as `expect_tree_sha1`; a sha from a filtered or `root_ref` snapshot will not match. The audit row is a summary (node/ref counts, `tree_sha1`, fingerprinted title, `uia_available`) and **never stores node name/value**. Chromium/Electron may expose very few nodes: the hint names the coordinate path (and `print-window` when occluded).

**`click_element`** (mutating; `click_element(ref, expect_tree_sha1?, method="auto"|"pattern"|"point", button="left", clicks=1, settle_ms=250)`): `method="auto"` prefers a native UIA Pattern (no mouse, no focus, no cursor move): CheckBox→Toggle, otherwise Invoke, ListItem/TabItem→Select, ComboBox/TreeItem→Expand/Collapse; an offscreen element or no applicable pattern falls back to a point click. `method="pattern"` never touches the mouse and fails with a ToolFailure when no pattern applies (no fallback); `method="point"` scrolls an offscreen element into view via `ScrollIntoView` **after the gates and the budget**, refuses `element-offscreen` when still offscreen and `element-occluded` when another window covers the centre (`WindowFromPoint` is not the target window). The reply carries `delivery:{method: uia-invoke|uia-toggle|uia-select|uia-expand|mouse, pattern_used, [pattern_action]}` and `element_after` (a UIA action may land in the background: a pixel `no-observable-change` does not mean it failed — read `element_after` / the postcondition). `expect_tree_sha1` has three outcomes: RuntimeId alive and identity preserved → proceed and report `tree_changed` / `target_identity_preserved`; RuntimeId alive but ControlType/AutomationId changed, or RuntimeId gone with a same-shape candidate → `element-stale`; RuntimeId gone with `expect_tree_sha1` still matching or no candidate → `element-not-found`. Disabled elements → `element-disabled`; elevated targets → `needs-elevation`; `window:` naming a different window than the ref → `target-mismatch`. `dry_run` runs the read-only preflight (`would_refuse`, `mode`, `delivery_plan`).

**`set_value`** (mutating; `set_value(ref, text, expect_tree_sha1?)`): `ValuePattern.SetValue(text)` — no keystrokes, so it bypasses TSF/IME. IsPassword (or a password-manager process) → `refused:"sensitive-target"`; `IsEnabled=false` → `element-disabled`; elevated target → `needs-elevation`; no ValuePattern → ToolFailure; read-only (`CurrentIsReadOnly` true or unreadable) → ToolFailure text `element-readonly: …` (nothing injected). After writing it reads the value back in memory and answers `value_matches` / `value_len` / `readback_available`; a mismatch adds `value_normalized_hint` (the control may mask or reformat it — verify through the UI or `inspect`, never assume the exact text landed). **Audit stores only `text_len` / `text_sha1_8`, never the text.**

---

## Coordinate contract: `coord_map`, `coord_space`, zoom / 坐标与放大

- **`coord_map`** (in both `screenshot` and `inspect` replies): `{space:"capture-pixels", origin:[x,y], capture_size:[w,h], attached_image_size:[w,h]|null, attached_to_capture_scale:[sx,sy]|null, formula:"screen_x = origin_x + attached_px_x * attached_to_capture_scale_x; screen_y likewise"}`. No attached image → `attached_image_size` / scale are `null`. **Coordinates read off an attached image must go through this formula** — the image may be downscaled by `max_width`.
- **`coord_space`: `"capture"` (default) | `"image"`** on `click` / `scroll` / `drag` / `move`: `"image"` means the numbers are pixels on the **last successfully attached image of that target**; the server maps them with that image's basis (`screen = origin + image_px * capture/image`) and echoes `coord_mapping:{used_from_sha1, image_size, capture_origin, capture_size, mapped_xy, [mapped_path]}`. No basis → **`refused:"coord-basis-missing"`** (take `screenshot(..., include_image=true)` first, with the same `window:` for a window target). On a multi-display desktop with no `full` basis, several `display:N` bases coexisting **does not default to display:0** → also `coord-basis-missing` (use `coord_space:"capture"` or a `window:` basis).
- **`drag` `path`**: optional intermediate waypoints (`<=64` `[x,y]`), steps spaced along the whole polyline; `coord_space:"image"` maps `from` / `to` / `path` together.
- **Zoom recipe (no new tool)**: to read a small control precisely, take `screenshot(region=[x0,y0,x1,y1], include_image=true, max_width=3840)`. The reply's `rect` is that crop's top-left corner in capture pixels and `coord_map` gives the image→capture scale; convert pixels read off the enlarged image with `coord_map.formula` into capture pixels before clicking. (A `region` crop records no `coord_space:"image"` basis, so use the formula rather than `coord_space:"image"`.)

---

## Capture backends & occlusion evidence / 捕获后端与遮挡证据

`screenshot(window="…", capture_backend="auto"|"screen-crop"|"print-window")` (default `auto`; a screenshot without `window:` always uses `screen-crop`):

- `screen-crop`: mss crop + occlusion check (EnumWindows Z-order, our own overlay windows skipped).
- `print-window`: `user32.PrintWindow`, first `flags=0`, then `flags=2` (`PW_RENDERFULLCONTENT`) after a failure/black/white result; it runs on a dedicated worker thread with a **1500 ms** per-call timeout; all-black / all-white bitmaps are **rejected** (a degenerate bitmap is never returned as window content); any failure falls back to `screen-crop` with `print_window_failed`. `capture_backend:"print-window"` requires `window:` (ToolFailure otherwise). `auto` probes PrintWindow whenever the target is occluded, hidden, or its occlusion state is unknown (`occlusion_free !== true`).

A window-target screenshot can carry `capture_backend` / `occlusion_free` / `target_visible` / `occluded_fraction` / `occluded_by` / `print_window_failed` / `pixel_evidence_valid`. Under `screen-crop`, unless the target is visible and unoccluded, a mutating tool's verdict is **`capture-contaminated`** with `capture_reason` = `"occluded-target-window"` (covered by a higher Z-order window) / `"occlusion-unknown"` (cannot tell) / `"target-not-visible"` (hidden or minimized) and `pixel_evidence_valid:false`; only an unoccluded clean frame gets `changed` / `no-observable-change`. A `print-window` frame of the window's own content has `pixel_evidence_valid:true`. `inspect` with an image carries the same fields and may be marked `capture_contaminated`.

---

## P0.5 — virtual desktop workspace (`workspace` tool)

**Model.** `workspace(action: enter|leave|status, name?)` has a closed schema (no `window` / `dry_run` / `expect_after`) and is NOT an `act` sub-tool. The workspace is the non-parallel isolation channel: the agent gets its own Windows virtual desktop, and `start`/`stop` own the enter/leave bracket when `CU_EXECUTION_MODE=virtual-desktop`.

- **Mode**: only `CU_EXECUTION_MODE=virtual-desktop` enables it. In that mode a controller `start` auto-enters (`Win+Ctrl+D`, binds the desktop id, `workspace_entered_by_session`) and `stop` auto-leaves; a failed leave still takes the session filter down and reports `workspace_left:false` + a warning. An `observer` session does not enter a workspace (falls back to `coexist` + warning); `parallel` still falls back to `coexist` + warning.
- `start` reply carries the `workspace` block plus `execution_mode` / `execution_mode_requested` / `fallback_applied`; `stop` reply carries `workspace_left` (true / false / `"n/a"` when the session never entered one).
- **`workspace(enter)`** is available only in a session whose `exec_mode_effective == "virtual-desktop"`; otherwise it is refused with `workspace-unavailable` **before any budget charge** (a `coexist` session has no desktop gate protecting the user's desktop). `enter` charges 1 action budget (refunded on failure); `leave` and `status` are free, and `leave` is never refused by the budget. Re-entering with the same `name` (or no name) reuses the bound desktop; a different name creates a new one.
- **`workspace-not-active` gate** (only in `virtual-desktop` sessions): when the active desktop id differs from the session's bound desktop id (or cannot be read back), every non-lifecycle call — including `control_status` and `list_windows` — is refused in preflight with **zero side effects** (no focus, no injection, no budget charge, no action audit row). The `workspace` tool's three actions are exempt (`status` is a pure read, `enter` switches back to the bound desktop — the only way back, `leave` returns to the user desktop) and `stop` is never blocked. Before injecting, the desktop id is re-checked immediately inside the inject lock (TOCTOU guard). Virtual-desktop audit rows carry `active_desktop_id`.
- **Switch method**: this build uses **hotkey only**. The undocumented `IVirtualDesktopManagerInternal` vtable is a seam only: `INTERNAL_WHITELIST_BUILDS` lists Win11 23H2 (22631) / 24H2 (26100) / 25H2 (26200), read via `ntdll!RtlGetVersion` (not the manifest-shimmed version APIs), but `_INTERNAL_CALIBRATION` is empty (no child-process probe calibrated any build), so every build — including this machine's 26320 / 26H2 — reports `method:"hotkey"`. The public COM `IVirtualDesktopManager` (statically declared through comtypes, never `GetModule`) provides `GetWindowDesktopId` / `IsWindowOnCurrentVirtualDesktop` / `MoveWindowToDesktop`; switching uses `Win+Ctrl+D` (new desktop) and `Win+Ctrl+Right` (cycle, at most 12 steps), reading the active desktop id back through `GetForegroundWindow → GetShellWindow`'s `GetWindowDesktopId`; a switch settles only after two consecutive equal reads post-animation. If `enter` creates a desktop and the read-back fails, it best-effort switches back to the user desktop.
- **Refusal codes**: `workspace-not-active` / `workspace-unavailable` / `workspace-unverified` / `workspace-switch-failed` / `workspace-error`.
- **`control_status.workspace`**: `entered` / `mode` / `exec_mode` / `name` / `active_desktop_id` / `bound_desktop_id` / `user_desktop_id` / `method` / `allow_move` / `idle_s` / `idle_effective_s` (0 while the session is ACTIVE; the idle timer itself acts only when `state == IDLE` — `STARTING` / `ACTIVE` / `STOPPING` suspend it).
- **Env**: `CU_WORKSPACE_IDLE_S` (default 0 = off; only when the session state is `IDLE` (the timer is suspended in `STARTING` / `ACTIVE` / `STOPPING` — `CU_SESSION_IDLE_S` owns the lease while ACTIVE, and STARTING/STOPPING avoid racing enter/teardown) and the workspace was entered and idle ≥ `idle_s`, an independent timer thread `computeruse-workspace-idle` performs an automatic `leave` + an audit row with `trigger:"idle"`; stopped in `shutdown()`). `CU_WORKSPACE_ALLOW_MOVE` (default 0): only unlocks the `move_window_to_desktop` seam's `MoveWindowToDesktop`; **no tool action in this build moves an existing window** — the agent starts a new instance on its desktop by default. Browser note: opening a new window on another virtual desktop with the default profile is fine (same Windows session), but the focus-restore logic on returning to the user desktop only works within one desktop.
- **Panic hand-off**: `PanicHotkey(on_user_takeover=…)` only queues `request_leave()` on the hotkey thread (never touches COM); the next `call_tool` on the server thread drains it and runs the leave, bypassing `workspace-not-active`.
- **Audit**: `workspace` writes an audit row (`action:"workspace"`, `workspace_action`, `entered`, `name`, `active_desktop_id`, `bound_desktop_id`, `steps`, `reused`); `enter`/`leave` get an `action_id`, `status` writes with `action_id: null`; the idle timer's leave row has `trigger:"idle"`.
- **Known limits**: `name` reuse is process-local only (cross-process reuse by name needs a desktop-enumeration seam the public COM interface does not provide); `workspace(status)` also writes an audit row; real-machine acceptance items (COM behaviour on an empty desktop for `GetForegroundWindow`/`GetShellWindow`, hotkey conflicts with third-party shortcuts, gate zero-side-effect, TOCTOU re-check) still need manual verification on a Windows VM.

---

## P1.5 — physical-input yield, mid-action interrupt, cursor courtesy

- New env (read once at startup): `CU_HUMAN_YIELD` (default 1), `CU_HUMAN_YIELD_MS` (250), `CU_YIELD_MAX_WAIT_MS` (1500), `CU_RESTORE_CURSOR` (0), `CU_APP_ALLOWLIST` / `CU_APP_DENYLIST` (default empty).
- **Physical-input monitor**: a dedicated thread owns `WH_KEYBOARD_LL` + `WH_MOUSE_LL`; only PHYSICAL events count (our own `SendInput` carries `LLKHF_INJECTED` / `LLKHF_LOWER_IL_INJECTED` / `LLMHF_INJECTED` and is ignored). `GetLastInputInfo` is NOT the gate (`SendInput` refreshes it); it is only the `system_idle_ms` reference in `control_status.human_yield`.
- **Yield gate** (SendInput actions, including `click_element` `method:"point"` and `move`; native UIA patterns and `set_value` pass `yield_gate=False`): if the human typed or pressed within `CU_HUMAN_YIELD_MS`, or holds a physical button down, wait up to `CU_YIELD_MAX_WAIT_MS` (interruptible by `stop()`), then refuse **`user-input-busy`** (now reachable; `detail.human_yield.reason` = `buttons-down` / `recent-input`) or proceed once idle. Waits / total-waited / busy-refusals are counted.
- **Mid-action interrupt**: a physical input event (or `stop()`) during a segmented `type_text`, `key` repeat or `drag` stops immediately: `interrupted:"user-input"` or `"stop"`, `ok:false`, plus `chars_sent_before_interrupt` / `keys_sent_before_interrupt` / `steps_sent_before_interrupt` (audit `chars_sent` / `keys_sent` / `steps_sent`, `interrupted`).
- **Cursor courtesy**: `click` / `drag` report `cursor_before` / `cursor_after` / `cursor_restored`; the pointer is restored only when the human sets `CU_RESTORE_CURSOR=1` (`cursor_restored` stays false otherwise).
- **App policy**: `CU_APP_ALLOWLIST` / `CU_APP_DENYLIST` (process names) refuse with `refused:"sensitive-target"` and `detail.reason:"app-not-allowed"` (a non-empty allowlist fails closed for unknown processes; the denylist wins).
- **`control_status.human_yield`**: `armed` / `hook_armed` / `last_physical_input_age_ms` / `physical_buttons_down` / `enabled` / `yield_ms` / `max_wait_ms` / `restore_cursor` / `waits` / `total_waited_ms` / `busy_refusals` / `system_idle_ms` / `note` (+ `error`). If the hook thread cannot start, the gate degrades to the focus/target gates and the reply carries `warnings:["human-yield hook unavailable"]`.
- `CU_HUMAN_YIELD=0` installs no LL hooks at all — **unless `CU_CONFIRM_RISK=1`** (physical confirmation still needs the same keyboard hook).

---

## P2-1 — postconditions (`expect_after`) and `changed_regions`

- **`expect_after`** (optional on all 9 MUTATING tools): an object with any of four keys — `window_title_contains`, `foreground_title_contains`, `element_exists{role?,name?,ref?}`, `element_value{ref,equals}`. The reply carries **`postcondition: "pass"|"fail"|"unknown"`** and `checks:[{name, ok:true|false|null, evidence}]`. With no `expect_after`, `postcondition:"n/a"` and `checks:[]` (not checked never looks like checked). Any check false → `fail`; all true and at least one → `pass`; otherwise `unknown` — IsPassword, unavailable UIA, unknown ref, truncated search and unreadable values are `unknown`, never `pass`. `equals` is compared in memory only; evidence and audit store `equals_len` / `equals_sha1_8` and never the string or the live value.
- **`changed_regions`**: on every pixel-valid action reply and audit row — a 16×16 grid top-k (≤5) list of `{rect, changed_pct}` where `rect` is in frame-local pixels; `null` when `pixel_evidence_valid` is false.
- Audit rows carry `postcondition` / `checks` / `changed_regions`; `args_echo.expect_after` is redacted. `dry_run` reports `would_do.expect_after = {present, keys, evaluated:false}` — never evaluated without an action.
- A UIA Invoke whose `postcondition` is `fail` returns a hint saying the effect may be asynchronous: wait and re-check (or `inspect` again) rather than retrying blindly.

---

## P2-A — `act` (controlled batch; the surface is 18 tools)

- `act(steps[≤16, {tool,args}], include_image=true, max_width=1280)`. Allowed sub-tools: `click` `click_element` `type_text` `key` `scroll` `set_value` `focus_window` `move` `wait`. Inside a batch `wait` accepts **only `ms <= 2000`** (no `window` / `timeout_ms` / `foreground`); nested `act` and `dry_run` are forbidden; the top level carries no `window` / `dry_run` / `expect_after` (a sub-step's args validate against its own tool schema, so a mutating sub-step may carry its own `window` / `expect_after`).
- **Static errors reject the WHOLE batch with zero actions**: any invalid step raises a ToolFailure naming the step index (`act step N (tool): …`) and writes no audit rows (including reserved-hotkey `key` combos).
- Each executed step runs the **full gates and action budget** through the normal entry. **First stop wins**: `error` (isError / `injection_error`), `refused:<code>`, `interrupted:user-input|stop`, `postcondition-fail`, `session-stopped`, `batch-time-budget` (45 s wall-clock cap per batch) — remaining steps become `skipped` with `skipped_reason: "not-executed: earlier step stopped (<reason>)"`, so `results` always has one entry per input step. A step entry is `{index, tool, status: ok|refused|error|skipped, result}`.
- Top-level reply: `ok` (= `completed`), `completed`, `stopped_at`, `stop_reason`, `total_steps`, `executed_steps`, `skipped_steps`, `results`, `batch_id`, `screenshot`, `duration_ms`, `budget`, `audit`, `hint`. After the batch one screenshot is taken (`include_image` default **true**, subject to repeat-frame dedup and the per-session image budget; path + `coord_map` always returned). If the session was stopped mid-batch, the trailing screenshot is skipped: `screenshot:{ok:false, skipped:"session-stopped"}`.
- Audit: each sub-step row carries `batch_id` + `step_index`; the batch writes one `action:"act"` summary row (`batch_id`, counts, `stop_reason`, step tool names). `act` charges no budget itself — sub-steps pay individually. The 16-step cap is per batch, never a task-wide cap.

---

## P3 — risk grading and physical confirmation

**Risk grading (server-side; the model can never self-report it).** Env: `CU_CONFIRM_RISK` (default 0), `CU_CONFIRM_TIMEOUT_S` (15, clamped 3..45), `CU_RISK_PATTERNS` (extra regexes; an invalid regex fails closed to `consequential` with reason `risk-patterns-invalid-fallback-consequential`).

| risk | what | matrix |
|---|---|---|
| `sensitive` | terminal typing without `CU_ALLOW_TERMINAL_TYPING=1` (`terminal-input`), elevated (`elevation`), secure desktop (`secure-desktop`), IsPassword / password manager (`password-field` / `password-manager`), login-credential windows for `type_text`/`key` (`login-credential`), native CAPTCHA (`captcha`), `CU_APP_DENYLIST` (`app-denylist`) | **always hard-refused** — human confirmation cannot unlock it |
| `consequential` | risky names/ids (`consequential-pattern`), sensitive-input fields (`sensitive-input-field`), agreement/consent (`agreement-or-consent`), CAPTCHA submit (`captcha-submit`), recycle-bin or cross-process drag (`recycle-bin-drop` / `cross-process-drag`), `CU_RISK_PATTERNS` (`risk-patterns`), classifier exception (`classification-error-fallback-consequential`) | `CU_CONFIRM_RISK=0`: executes, marked `risk:"consequential"`, `confirmation:"not-required-by-config"`; `=1`: **blocks** for physical confirmation |
| `reversible` | everything else | normal execution, zero friction |

Envelopes and audit add `risk` / `risk_reason` / `confirmation_required` / `confirmation`. `control_status.confirmation` reports `confirm_risk` / `confirm_timeout_s` / `confirm_armed` / `risk_patterns_error_count` / `note`. `dry_run` `would_do` gains `target`, `capture_xy`, `delivery`, `risk`, `risk_reason`, `confirmation_required`, `confirmation`, `would_refuse`, `would_wait_confirmation` (plus `preflight.risk` / `preflight.would_refuse`).

**Physical confirmation (P3-2).** With `CU_CONFIRM_RISK=1` a `consequential` step blocks until the human presses **`Ctrl+Alt+Shift+F9` (approve)** or **`Ctrl+Alt+Shift+F8` (deny)** on the existing `WH_KEYBOARD_LL` hook thread — **physical keys only** (`LLKHF_INJECTED` filtered, modifiers re-checked with `GetAsyncKeyState`; never `RegisterHotKey`, so there is no err=1409 reservation conflict). `control_status.confirmation.confirm_armed` says whether it armed.

Refusals: `confirmation-timeout` (after `CU_CONFIRM_TIMEOUT_S`), `confirmation-denied`, `confirmation-unavailable` (hook not armed — `CU_CONFIRM_RISK=1` hard-refuses instead of proceeding), `confirmation-stale` with `detail` naming why the approved snapshot no longer holds (`session-stopped`, `session-not-started`, `session-seq-changed`, `target-window-gone`, `target-changed`, `binding-mismatch`, `ref-gone`, …). The binding (`binding_sha256` of action + full args + target hwnd + ref/`expect_tree_sha1` + `session_seq`) stays in memory only — never written or returned; it is re-checked after approval and again right before execution. Confirmation runs **before** `window:` focusing (a refused confirmation never moves focus). The 50 ms wait loop is interrupted by `stop()` (→ `confirmation-stale`) or by panic (→ `user-took-control`). The indicator banner shows a pending summary with the FULL hotkey names and never the typed body (`type_text` / `set_value` show only the char count), plus the configured indicator sound (`CU_INDICATOR_SOUND`). An approved call carries `confirmation:"approved"` into envelope and audit.

---

## P4 — `--fast`, event-driven wait, lease and cancel details

- **`--fast`** (CLI, default off): reuse the previous action's in-memory after frame as this action's before baseline only when every capture condition is unchanged — `capture_backend`, `rect`, `display`, `virtual_screen`, `dpi`, `filter_version`, `desktop_id`, `indicator.capture_mode`, `session_seq`, the stored frame was clean, the raw frame is retained, and it is younger than **2 s**. Replies and audit carry `fast_reused`; on a reused row `baseline_pct` is measured **after vs one live noise frame** (not first vs before), while the noise floor is still measured live.
- **Event-driven `wait`**: `wait(window)` uses `SetWinEventHook` (`foreground` / `create` / `show`, OUTOFCONTEXT) with the original 150 ms polling as fallback; the reply reports `wake:"event"|"poll"` and `events` (count). Both `wait(ms)` and `wait(window)` are cancel-aware: `stop()` ends them early with `interrupted:true`.
- `control_status` adds `lease` (`held` / `observer` / `shared` / `recovered_from_crash` / `mutex.name_sha256_12` / `note`), `fast` (`enabled` / `last_reused` / `max_age_s`), `wait_events` (armed / events / waiters / hooks / watched) and `replay` (below).
- `--shared` / `CU_SHARED=1` puts an explicit warning into `start.warnings` (controller mutex bypassed: concurrent instances can interleave actions and pollute pixel verdict evidence). An `observer` keeps its mutex handle so a `WAIT_ABANDONED` crash takeover stays observable (`recovered_from_crash`).
- Cancellation: a `settle_ms` sleep cut short by `stop()` sets `settle_interrupted:true` and makes the frame `capture-contaminated`; `interrupted` distinguishes `"stop"` from `"user-input"`.

---

## P5 — lossless replay and the evaluation set

- **`CU_REPLAY_LOSSLESS=1`** (default 0): `_mutate` writes raw-size lossless PNGs `frames/<seq6>-first.png` / `-before.png` / `-after.png` (a `--fast` reuse row also writes `-noise.png`) and the audit row carries `lossless{first,before,after[,noise]:{path, raw_bgra_sha1, size}, baseline_source}` plus `baseline_source` — **the 960 px JPEG evidence frames are NOT written** in this mode. Cost: 3–4 full-resolution PNGs per action (disk + privacy); meant for evaluation/debugging. A partial write is reported as `lossless_incomplete` (never a half-verifiable `lossless` block).
- **`python scripts/replay.py <run_dir | actions.jsonl> [--json]`** (exit 0 pass / 1 fail / 2 usage or unreadable path): lossless rows are recomputed from the PNGs and must match the row 100 % (BGRA sha1, `baseline_pct`, `noise_floor_pct`, `changed_pixels_pct`, `verdict`, `clean` / `capture_contaminated` consistency). Daily JPEG rows get the deliberately weaker contract: pure-function determinism (the same JPEG pair recomputed twice) is the only hard check; the JPEG-recomputed verdict agreement rate is informational.
- Audit rows: mutating action rows carry `clean` (screenshot rows carry `capture_contaminated` / `capture_reason` instead; inspect rows carry neither); every row carries `session_seq` (the audit appender stamps it). `control_status.replay = {lossless, frames_written, failures}`.
- **P5-2 evaluation harness (`eval/`)**: `cd computer-use; .\.venv\Scripts\python.exe -m eval.run_eval --mode baseline|uia_act|parallel [--dry-run|--live] [--json] [--task <id>] [--audit-root <dir>]` (also `eval\run_eval.py`; exit **0** = selected tasks passed, **1** = task failed / mode or path unavailable, **2** = usage error). `baseline` and `uia_act` `--dry-run` (default) run an in-process deterministic fake world (a Notepad-like window with `e2` Edit "Body", `e3` Save, `e4` Delete) driving the real `ComputerUseServer` without touching the real desktop; `parallel` reports `status:"not_available"` honestly (no parallel in this build); `--live` returns `status:"manual_required"` and never fabricates a score. Tasks: `eval/tasks.py` (3 tasks: `notepad-type-and-save`, `replace-and-save`, `clear-with-delete-button`); pure metrics in `eval/metrics.py` (existing metrics + imperceptibility + filter + 8 parallel/human-entry items; missing data is always `null` / `not_measured`). Details and the manual Windows-VM acceptance checklist live in `computer-use/eval/README.md`.

---

## Indicator / 桌面操作指示器（source v6.1；0.0.9 wheel 即 v6.1）

> This chapter describes the **v6.1 source** (faint aurora + 2 px gold edge + top banner + 84 px cursor glow).
> The published `computeruse_v0.0.9` wheel carries v6.1; 0.0.8 carried v4 (hard 30 px edge + 7 windows).

每次注入前，屏幕四周出现**极淡的极光 inner glow**（外缘极弱、向内 60–160px 柔和渐隐）+ 物理四边 **2px 暖金细线**；屏幕顶部居中显示深色 banner
「● Computer Use 正在操作 · Esc 停止」；人类按 Esc 后改为琥珀点 +「● 已暂停：你已接管 · 再按 Esc 交还」；一个 84×84 蓝色 glow 跟随鼠标。
一次动作后 `CU_INDICATOR_IDLE_S`（默认 8 s，clamp 3..60）无新动作即淡出；起止音由 `CU_INDICATOR_SOUND` 控制。

**v6 design / v6 设计**

- **4 indicator windows** (`ambient_work` (rcWork), `ambient_taskbar` (the band), `banner` (top capsule), `cursor_glow` (84×84)) **plus one session-filter window per monitor** (`filter_monitor_<i>`, see the session-bracket chapter) — so "4 windows in the process" is no longer true; `control_status.indicator.window_count` counts the indicator's own windows only. The indicator's bloom windows are adjacent slices of ONE monitor-sized image generated from `seed + t`, so the seam is continuous
  (`ambient_boundary_delta` ≤ 2/255). The normal layout never has a monitor-sized window.
- **Very low aurora, 2 px gold edge.** Outer alpha ~0.24 fading inward:
  `0.02 + 0.22 * (0.75·e^(−d/70) + 0.25·e^(−d/160))`, centre ~0.02. Palette stays
  **#3B82F6 blue → #22D3EE cyan → #8B5CF6 violet**. A 2 px `#E6B450` line at alpha ~0.85 closes the physical monitor edges.
  Animation targets **60 fps** (`CU_INDICATOR_FPS`, 24..60); snapshot/probe report
  `ambient_fps_target/actual`, `frame_ms_avg/p95`, `dropped_frames`.
- **Banner:** top-centre 360×36 dark capsule `#141518` alpha ~230, radius 12, 1 px white 0.10 border, no glow; 13 px
  regular `msyh.ttc` white text, centred 7 px dot (#4C9AFF active / #F59E0B paused), **Esc** toggles control. The hook
  never swallows a key: while visible each fresh **physical** Esc press toggles (take over / hand back while paused), auto-repeat does
  not re-toggle, an **injected** Esc (hook flag `LLKHF_INJECTED`) is ignored, and `Ctrl+Alt+Shift+F12` remains as fallback.
- **Cursor glow:** soft blue radial, centre alpha ~0.35, follows `GetCursorPos` at 60 fps; the real cursor is never changed.
- **Standing-wave breathing, no marquee.** The plasma field localises the edge brightness; 36 sampled phases keep local lobes
  and the global peak jumps between fixed lobes (it does not slide around the frame).
- **Taskbar is tinted but stays visible.** `Shell_TrayWnd` remains visible; its rect and `SPI_GETWORKAREA` are unchanged.
- Layered/topmost/tool-window/no-activate/transparent: click-through, no Alt-Tab entry, no focus steal.

**Screenshot zero-pollution / 截图零污染（hard requirement / 硬要求）**

- `capture_mode="affinity"`: every indicator window AND every session-filter window gets `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`
  and a `GetWindowDisplayAffinity` read-back; only an all-`WDA_EXCLUDEFROMCAPTURE` read-back selects this mode.
- `capture_mode="hide"`: any read-back that is not `true` (including `unknown`) falls back to real hiding with a 50 ms
  event wait. bloom rendering runs on its own render thread, so the window thread answers `suspend` immediately even with the
  4 indicator windows plus the per-monitor filter windows up (measured: 10/10 suspends confirmed; 30/30 `_shot` clean, timeout delta 0).
- **Third verdict `capture-contaminated`**: if the indicator cannot be proven excluded during a grab (hide failed/timed out), the
  frame is NOT used as evidence — the reply names contamination instead of claiming `changed`.
- **Probe evidence**: `--selftest --indicator-probe` prints `capture_excluded` plus `ai_view_blue_pixels` (must be `0`: our overlay
  did not enter the AI capture) and `user_view_blue_pixels` (>0: the overlay really painted). Exit codes: **0** = true /
  **1** = false (leak) / **2** = n/a (no decidable desktop or seam).
- **Trade-off, stated out loud**: `WDA_EXCLUDEFROMCAPTURE` also hides the indicator from the USER's own screenshots/recordings.
  That is the price of zero blue in the AI view; the light stays visible on the physical screen.

**CLI / previews**

```powershell
computeruse --indicator auto|on|off          # CLI overrides CU_INDICATOR
computeruse --indicator-sound both|start|off # CLI overrides CU_INDICATOR_SOUND
CU_INDICATOR_FPS=60                          # 24..60; measured value wins over the target
computeruse --selftest --indicator-probe     # ~1.5 s of light, AI/user view pixel counts, exit 0/1/2
computeruse --indicator-preview              # writes aurora user (two phases)/ai PNGs to %TEMP%, prints paths+sizes
# session filter (see the session-bracket chapter): CU_SCREEN_FILTER=auto|on|off (default auto),
# CU_SCREEN_FILTER_STYLE=aurora-tint|minimal-edge|high-visibility, CU_SCREEN_FILTER_FAIL_CLOSED=1|0 (default 1)
computeruse --selftest --filter-probe        # session filter probe: filter_capture_excluded: ..., exit 0/1/2
```

`--indicator-preview` writes `cu-indicator-preview-aurora-user.png` / `-aurora-user-12.png` (two phases, 1280×720 =
1.5× downscale), `-aurora-ai.png` (zero blue), `-codex-banner.png` (720×110, 1:1) and `-codex-cursor.png`
(168×168, 1:1). The printed `bloom_alpha` samples alpha at `0/20/40/80/120 px` from the rim.

---

## Upgrade / 升级 —— 一次重启（不是一步都不需要，也不是两次）

> **发版状态 / release status:** 这一节（每版本一个 `<releases>/<version>/` 目录、一次重启是下限、
> `-ComputerUseReclaim` 两趟回收）自 **1.9.8** 起是发布安装器的行为（`b3393a3`）。1.9.7 及更早的安装器
> 是原地 `uv tool install --force`——Windows 上它换不掉宿主正占着的 exe（`os error 32/5`），
> 所以那些版本要走下面"为什么以前非要两次重启"描述的那两趟（历史）。
> This section describes the installer **as shipped since 1.9.8** (`b3393a3`); 1.9.7 and earlier
> installed in place and needed the two-pass procedure explained further down (history).

Every version gets its OWN directory, and the upgrade is the single edit that moves the
config entry onto it:

```
%LOCALAPPDATA%\te-river\computeruse\releases\<version>\computeruse-mcp\Scripts\computeruse.exe
```

`uv tool install` writes into `<UV_TOOL_DIR>/<dist name>/`, and that `<dist name>` directory
is not ours to name — it comes from the wheel's metadata (measured: `computeruse-mcp`, while
the console script is `computeruse`), and uv itself reads name/version/tag out of the wheel
**filename**. So the version rides on the directory one level UP: the installer sets
`UV_TOOL_DIR=<releases>/<version>` (and `UV_TOOL_BIN_DIR` inside it, so no shim lands in
uv's shared bin dir), the new version lands where nothing has it open, and
`mcp.computeruse.command` is repointed through `scripts\lib\config-surgery.cjs mcp-set` —
which writes nothing when the bytes already match and reads the entry back off the disk.

```powershell
.\scripts\install.ps1 -ComputerUse      # Windows — 一条命令装新版本
opencode service restart                # 一次，不是两次
```
```bash
bash scripts/install.sh --computer-use  # POSIX — 同一套布局、同一个顺序
opencode service restart
```

Verify with `tools.computeruse.control_status({})` over `execute`: `version` must equal the
release you just installed, and `panic_armed` must be `true` (it names the hotkey that
actually registered). The same reply carries the newer blocks — `human_yield`, `confirmation`,
`lease`, `fast`, `wait_events`, `replay`, `session`, `filter`, `workspace` — so a degraded seam is a read,
not a rumour.

**为什么以前非要两次重启** — the old layout upgraded IN PLACE, so `uv tool install` had to
replace an executable the host was still running as its child process, and Windows refuses
that with `os error 32/5`. Renaming a loaded image was tried and measured refused (sharing
violation, 2026-10-30), so the only procedure that worked was: remove the entry → restart so
the host does not respawn the server → install → restart again. The first restart carried no
information; it only freed the file. With a directory per version nothing has to be freed, and
the procedure collapses to install → one restart.

旧的「两次重启」不是因为升级需要重启两次，而是因为**覆盖同一个文件**需要先让占着它的进程退出：
删条目 → 重启（旧进程退出、且不会被重新拉起）→ 安装 → 再重启（加载新进程）。第一次重启的唯一
作用就是释放文件。现在每个版本自己一个目录，新版本写进一个没人打开的路径，升级就退化成一次配置
编辑，于是只剩第二次重启那一次。

**零次重启做不到，而且原因在宿主身上**：正在跑的 server 进程是宿主在启动时按配置条目拉起来的，
插件不能在活进程底下换映像，本安装器也从不杀进程（kill 是被拒绝的 R2 面，不是被询问的）。一次
重启是下限。想让旧目录连同进程一起消失，可以先完全退出 OpenCode 再装 —— 但那只省磁盘，不省重启。

`TEAMMODE_CU_RELEASE_DIR` overrides the releases root (POSIX default:
`${XDG_DATA_HOME:-~/.local/share}/te-river/computeruse/releases`), which is what makes a
sandboxed test of this code path possible without touching uv's real tool dir.

### 回收旧目录 / reclaim（两趟，绝不当场强删）

The version you just left behind is NOT force-deleted — a live process may still be running
from it, and half-deleting a release is worse than keeping it. The reclaim pass is therefore
TWO phases, in TWO runs:

1. a release that nothing points at (`current.json`), that neither global config file still
   names in its text, and that no process is running from, is **renamed** into
   `releases/.pending-delete/<version>.<timestamp>` — a rename is all-or-nothing, so a
   directory something has open simply refuses to move and is kept with the reason printed;
2. the NEXT pass (the next install, or the next `-ComputerUseReclaim`) deletes what is
   already sitting in `.pending-delete`. What this pass moved aside it never deletes itself.

Every decision prints a line — `keep … — <reason>` / `move …` / `✔ reclaim …` — so a silent
keep is impossible. Run the pass on its own whenever you like; it writes zero config bytes:

```powershell
.\scripts\install.ps1 -ComputerUseReclaim
```
```bash
bash scripts/install.sh --computer-use-reclaim
```

`releases/current.json` is the do-not-touch marker ("the entry points here");
`releases/<version>/receipt.json` is the idempotence key — repeating an install of the same
wheel prints `OK already at <version>`, runs no `uv`, and writes no config byte (the helper
answers `已存在，未改动` for the entry). A `--selftest` that fails writes no entry at all and
says which version is still the one running, and drops that version's receipt so the next
run re-installs and re-verifies instead of trusting a claim this machine contradicted.

Installs made by the OLD layout still sit in uv's own tool dir (`uv tool dir` →
`computeruse-mcp`); `uv tool uninstall computeruse-mcp` clears that one, and the next install
writes a versioned directory in its place.

## Auto-update / 自动更新（插件侧 · `mcpAuto`）

安装器负责「装某一个钉住的版本」；这一节是插件侧的补充——让**已装好**的 computeruse MCP 不
落后于最新发布。它不替代安装器：安装器拥有钉住的 wheel 哈希与配置写入，自动更新只把条目跟到
最新的 `computeruse-v` 标签。

**键**（`team-mode.jsonc` 注册表，均非红线，项目层可设）：

| key | default | meaning |
|---|---|---|
| `mcpAuto` | `"on"` | `on` = 每次宿主启动检测一次；`off` = 完全不检测（用户出口） |
| `mcpAutoServerName` | `"computeruse"` | 管理的 MCP server 名（`mcp.<name>` / `mcp.servers.<name>` 条目） |
| `mcpReleasesDir` | `""` | releases 目录；非空即优先；空 = 自动（先读 env `TEAMMODE_CU_RELEASE_DIR`——安装器 `CU-ReleasesRoot` 同名旋钮；再平台默认：win32 `%LOCALAPPDATA%\te-river\computeruse\releases`；POSIX `${XDG_DATA_HOME:-~/.local/share}/te-river/computeruse/releases`） |

**流程**（`src/host/v2-mcp.ts`，每进程只检测一次；`ctx.mcp.reload()` 重放 transform 回调时不重跑、
不循环）：查 GitHub `releases`（一次 GET，newest-first）里最高的 `computeruse-v` release → 取它的
资产 `computeruse_mcp-<ver>-py3-none-any.whl` 的 `digest`（sha256）与下载地址 → 下载 → **sha256 与
digest 比对** → `uv tool install --force`（`UV_TOOL_DIR`/`UV_TOOL_BIN_DIR` 与安装器同一布局）→
新 exe 由与安装器 `CU-FindExe` 相同的扫描定位（子目录优先、三种拼写），`--selftest` 必须退出 0 →
经 `ctx.mcp` 的 `editor.set` 把 `command` 改指新路径（条目自带的参数保留）并
`reload()` 一次（实测：旧进程退出；新进程接管未在真实宿主验证）。

**分支与失败语义**（每一条都保留原条目在跑的版本，且每个分支在轨迹里都有自己的名字）：网络失败/超时 → 目标回落
本地最新；远端==本地且条目已指向本地最新 → 零写入（`up-to-date`）；digest 不符（`hash-mismatch`）、
uv 不在 PATH（`uv-missing`）、selftest 失败（`selftest-failed`）、安装失败（`install-failed`）、
任何异常（`threw`）→ 保留原条目，一个配置字节都不改。

**信任锚**是 GitHub Release 资产的 `digest`：下载件哈希对不上就什么都不装——与安装器
「先校验再安装」同一条纪律。**可观测**：每次检测写一行轨迹 `{tool:"host", step_id:"v2-mcp",
event:"mcp_auto", server, found_remote, found_local, switched, reload_failed?, reason, hash_ok, threw,
target_version, from_version, to_version}`；`tm_stats` 有「computeruse MCP 自动更新」小节，
没有行时点名三个真实原因（旧构建没有此功能 / 轨迹写入失败 / 行落在统计窗口边界之外），
不是「检测过且无变化」，当然也不是 0。

---

## Budgets / 预算与回收旋钮（**历史：随 computer-use 0.0.7 引入；0.0.8 起仍有效**）

两个环境变量，都在**生成侧**生效，都遵循"非法值回落默认而非关掉闸门"。（动作预算的 `--budget` 自 P0 起**默认 0 = 不限**，旧的 200 硬顶已去掉；`control_status.budget` 用 `limit` / `used` / `unlimited` 如实报告。P1 起 **9 个变动工具**计预算：`click` / `type_text` / `key` / `scroll` / `drag` / `focus_window` / `move` / `click_element` / `set_value`；5 个只读工具 `screenshot` / `list_windows` / `wait` / `control_status` / `inspect` 与 `start` / `stop` 不计；`workspace(enter)` 计 1 次（失败退款）、`leave`/`status` 不计且 `leave` 永不被预算拒；P2-A 的 `act` 自身不扣预算，子步各自扣。）

- `CU_AUDIT_MAX_BYTES`（默认 64 MiB；`0` = 不设上限）：审计轨的**总量**上限——TTL 只回答"多旧"，
  从不回答"多少"（本机实测过 27 MB 而时钟远未到点的 run 目录）。回收单位是**整个 run 目录**，
  最旧优先，**活跃 run 按身份豁免、不按位置**；TTL 先跑，两趟共用一次扫描。删不动时报**失败**
  （`usage()` 里 `over_cap=1` 挨着 `evicted_runs=0` 就是这个读数），绝不说"已回收"。
  已知边界：单个活跃 run 自身超限时本进程内无可驱逐对象，等下个进程回收。非法值（非整数）回落
  **默认**而不是 0 —— 一次拼写错不能把唯一的体量闸门悄悄关掉；`usage()` 另带 `cap_reason`，
  说清这一趟到底为什么没动。
- `CU_IMAGE_BUDGET_BYTES`（默认 **16 MiB**，自 P0 起是**每个 `start()` 会话**的额度，旧的是单进程 4 MiB；`0`/负 = 不设上限）：附图字节预算，每次 `start()` 新会话重置本会话计数（repeat-frame 去重始终保留）；同一 target 上
  与上一帧内容等价的画面不再重复附图（截图是非文本部件，JIT 卸载管不到，只能生成侧省）。
  **未附图 ≠ 屏幕空白 ≠ 屏幕没有变化**——PNG 路径、sha1、verdict 与预算无关，照常落盘照常被判定；
  `control_status` 报附图/去重/预算计数，`image_attachments.session_seq` 指明这份计数属于哪次 `start()` 会话。被预算挡下的那一帧在返回里点名：`image_omitted` +
  `image_omitted_reason:"budget"`；去重记忆只在同一 target 内生效（memo 上限 64 个 target），
  换窗口不等于上一张没发过，这不是跨会话的图像缓存。默认 16 MiB ≈ 40 张全屏帧（按 400 KB/张算）
  或约 140 张典型小图；非法值同样回落默认，而不是回落成"不设上限"。

两个值都只在**进程启动时读一次**：改完要重启这个 MCP 服务器才生效，正在跑的进程不会自己重置预算。
实现事实源：`audit.py`（上限与 `usage()`）、`capture.py` + `server.py`（附图预算与去重）。
这两个旋钮已随 **0.0.7** 发布（审计上限的实现自 `c6d2285` 起）；0.0.6 及更早没有它们——别把它们写进给 0.0.6 的安装说明里。

---

## Undo / 撤销

```bash
node scripts/lib/config-surgery.cjs <cfg> mcp-remove computeruse # 1. remove the key
rm -rf <releases>                                   # 2. 全部版本目录（见上：LOCALAPPDATA / XDG_DATA_HOME）
rm -rf "%LOCALAPPDATA%/te-river/computeruse"        # 3. 整个 te-river 树（releases + audit 一起）
uv tool uninstall computeruse-mcp                   #    仅旧布局：清 uv 自己工具目录里的那份
rm -f <config dir>/team-mode.computeruse-declined   # 4. only if you declined
```

---

## Boundaries / 边界（it is a blast-radius limiter, not a security boundary）

- **Elevated (UAC) windows are unreachable.** Only a Windows process can touch the secure desktop.
- **Typed text bypasses the R2/R6 classifiers.** `type_text` sends keystrokes, not a shell
  string, so `shellGuard` / `pathGuard` never see it and the env-variable red line does not
  exist on that path. A terminal foreground is refused by default (`refused:"sensitive-target"`)
  unless the human sets `CU_ALLOW_TERMINAL_TYPING=1`; non-terminal editors/browser fields are
  never refused. Never type credentials with it.
- **Screenshots are not JIT-governed.** They are non-text parts, so the offload layer passes
  them through. Prefer `include_image:false` unless the model can read pixels.
- **The role split is three layers, and only the first two are hard**: `permission.evaluate`
  (the host does fire it for MCP actions), the inner `execute` event, and a program-text scan
  that a dynamically assembled name can slip past — a bypass is recorded as
  `computeruse_bypass`, never silently allowed. It is **not** an isolation boundary.
- **Screen content is untrusted input.** `researcher` is the role that reads web pages, so a
  page saying "type X into the terminal" is aimed exactly at it.
- **UIA is a read/act convenience, not an extra guard.** `inspect` never returns password values
  (a missing `is_password` flag is treated as password) and `set_value` refuses password fields
  with `sensitive-target`, but UIA still drives whatever the target window exposes; stale refs
  after a rebuild are caught only when `expect_tree_sha1` is passed.
- **Human yield and physical confirmation are hook-based, not airtight.** The yield gate depends on
  `WH_KEYBOARD_LL` / `WH_MOUSE_LL` (a failed hook degrades to focus/target gates with a warning);
  physical confirmation is detected on the same hook and cannot be triggered by injected input, but
  it is a courtesy/consent gate on `consequential` actions — `risk` grading is deterministic pattern
  matching, so `sensitive` is the only class with no confirmation path. `--shared` deliberately
  bypasses the controller mutex and says so in `start.warnings`.
- **`--fast` reuses an in-memory frame.** A reused baseline is only valid under the logged signature
  (same capture conditions, clean raw frame, < 2 s); the noise floor is still measured live.
- **The virtual-desktop workspace is a hotkey/COM convenience, not an isolation boundary.**
  This build switches with the documented hotkeys only (`IVirtualDesktopManagerInternal` is an
  uncalibrated seam; `_INTERNAL_CALIBRATION` is empty), reads ids through the public
  `IVirtualDesktopManager`, reuses a `name` only within this process, and does not move existing
  user windows (`CU_WORKSPACE_ALLOW_MOVE=0`; no tool action moves one). `workspace-not-active` is a
  gate on the desktop id, not a sandbox; on an empty desktop `GetForegroundWindow`/`GetShellWindow`
  COM behaviour and hotkey conflicts still need manual VM verification.

---

## Runtime behaviour / 运行时

| | |
|---|---|
| Session | bracketed by `start` / `stop`; non-lifecycle calls before `start` refuse `session-not-started`; `stop` is idempotent and always allowed; idle `CU_SESSION_IDLE_S` (300 s) / max `CU_SESSION_MAX_S` (0 = off); cross-process controller lease (`observer` unless `--shared` / `CU_SHARED=1`); `CU_EXECUTION_MODE` `coexist` + `virtual-desktop` implemented (`parallel` falls back to `coexist` with a warning) |
| Workspace | `workspace(action: enter / leave / status, name?)` (closed schema, not an `act` sub-tool); `virtual-desktop` sessions auto-enter on `start` / auto-leave on `stop` (`workspace_left`); `workspace-not-active` gate refuses every non-lifecycle call (incl. `control_status`/`list_windows`) with zero side effects when the active desktop ≠ bound desktop; `enter` charges 1 budget (refunded on failure), `leave`/`status` free; hotkey method only (`Win+Ctrl+D` / `Win+Ctrl+Right` ≤12 steps, two equal read-backs to settle; `_INTERNAL_CALIBRATION` empty, no `internal`); public COM `IVirtualDesktopManager`; `CU_WORKSPACE_IDLE_S` (0 = off) timer thread; `CU_WORKSPACE_ALLOW_MOVE` (0) seam only (no tool action moves an existing window); panic queues `request_leave` drained on the next `call_tool`; `control_status.workspace` |
| Budget | `--budget` default **0 = unlimited** (was 200); 9 mutating tools (`click` `type_text` `key` `scroll` `drag` `focus_window` `move` `click_element` `set_value`) count; `workspace(enter)` charges 1 (refunded on failure) while `leave`/`status` are free and `leave` is never budget-refused; 5 read-only (`screenshot` `list_windows` `wait` `control_status` `inspect`) + `start`/`stop` + composite `act` do not (`act` sub-steps pay individually); optional `dry_run: true` previews without charging; exhaustion refuses mutating calls and keeps read-only ones working |
| Audit | `<audit-root>\<date>\<pid>-<sid8>\s<session_seq:06d>\actions.jsonl` (`s000000` outside a session; `start` enters, `stop` rotates back), one row per action incl. `screenshot`, an `inspect` summary row (counts + `tree_sha1`, never node name/value) and `workspace` rows (`action_id: null` for `status`; `trigger:"idle"` for the timer's leave), plus `session-start` / `session-stop`, `dry_run`, `act` summary and per-step-atom rows; every row carries `session_seq` (appender-stamped), mutating action rows carry `clean` (screenshot rows carry `capture_contaminated`, inspect rows neither); `action_id` six-digit per session (`a000001`), plus process-wide monotonic `global_seq`; window titles and `expect_title` stored as length + sha1 **fingerprint**, never text; `type_text` and `set_value` record `text_len` + `text_sha1_8`; mutating rows add `postcondition` / `checks` / `changed_regions` / `risk` / `risk_reason` / `confirmation_required` / `confirmation` / `fast_reused` / `cursor_*` / `batch_id`+`step_index` / `chars_sent`·`keys_sent`·`steps_sent`·`interrupted`, and virtual-desktop rows carry `active_desktop_id`; `CU_REPLAY_LOSSLESS=1` adds `lossless` (and drops the 960 px JPEG evidence frames); 7-day TTL |
| UIA | `comtypes>=1.4,<2` static interfaces on a STA worker (CacheRequest); missing `comtypes` / non-Windows → `uia_available:false` + `uia_reason` (`comtypes-unavailable` / `not-windows`), server still imports; `inspect` returns `tree_sha1` (DEFAULT projection: depth 6, 80 nodes, no offscreen, no filters), refs `e1..`, password `value` never read; `click_element` patterns Invoke/Toggle/Select/ExpandCollapse, point fallback checks occlusion/offscreen; `set_value` uses `ValuePattern.SetValue` and reports `value_matches` / `value_len` / `readback_available`; new refusal codes `element-stale` `element-not-found` `element-disabled` `element-occluded` `element-offscreen` `coord-basis-missing` `target-mismatch` |
| Capture | `screenshot(window=…, capture_backend="auto"|"screen-crop"|"print-window")`; `print-window` tries `PrintWindow` flags 0→2 on a 1500 ms worker, rejects all-black/all-white, falls back to `screen-crop` with `print_window_failed`; `auto` probes PrintWindow when occlusion is not proven clean; occluded/hidden target → `capture-contaminated` + `capture_reason` `occluded-target-window` / `occlusion-unknown` / `target-not-visible` and `pixel_evidence_valid:false` |
| Coordinates | `coord_map` on `screenshot` / `inspect`; `coord_space:"capture"|"image"` on `click`/`scroll`/`drag`/`move` with `coord_mapping` echo (`used_from_sha1`, `mapped_xy`); no basis or ambiguous multi-display bases → `coord-basis-missing` (never defaults to `display:0`); `drag` `path` waypoints `<=64` |
| Filter | session screen filter on by default on an interactive desktop (`CU_SCREEN_FILTER=auto`, style via `CU_SCREEN_FILTER_STYLE`, default `aurora-tint`); fail-closed `CU_SCREEN_FILTER_FAIL_CLOSED=1` refuses `start` (`filter-unavailable` / `filter-capture-leak`); probe in `control_status.filter.probe`; `--indicator off` does **not** affect it; one extra window per monitor |
| Input safety | injected Esc (`LLKHF_INJECTED`) never toggles panic; reserved combo (`Ctrl+Alt+Shift` + `F6..F12`) via `key`/`click` modifiers refuses `reserved-hotkey`; `key` whole-combo preflight (bad key name → isError text, no budget charge); terminal foreground `type_text` / `key` refuses `sensitive-target` unless `CU_ALLOW_TERMINAL_TYPING=1`; `CU_APP_ALLOWLIST`/`CU_APP_DENYLIST` refuse `sensitive-target` with `detail.reason:"app-not-allowed"`; `stop` releases still-held keys/buttons |
| Human yield | `CU_HUMAN_YIELD` (1) / `CU_HUMAN_YIELD_MS` (250) / `CU_YIELD_MAX_WAIT_MS` (1500) gate SendInput actions on a physical-input LL hook (never `GetLastInputInfo`); refuses `user-input-busy`; mid-action physical input or `stop()` yields `interrupted:"user-input"|"stop"` with `*_sent_before_interrupt`; `CU_RESTORE_CURSOR` (0) restores cursor; `control_status.human_yield`; hook failure → `warnings:["human-yield hook unavailable"]`; `CU_HUMAN_YIELD=0` installs no hooks unless `CU_CONFIRM_RISK=1` |
| Postconditions | `expect_after` on the 9 mutating tools → `postcondition: pass|fail|unknown` (or `n/a` when absent) + `checks[]`; password/unavailable/unknown ref → `unknown`; `element_value.equals` only compared in memory (evidence len/sha1_8); `changed_regions` 16×16 top-k ≤5 `{rect, changed_pct}` (frame-local pixels, null when `pixel_evidence_valid` false); `dry_run.would_do.expect_after.evaluated=false` |
| Act | `act` (≤16 steps) allows click/click_element/type_text/key/scroll/set_value/focus_window/move/wait (`wait` ms ≤ 2000 only; no nested act/dry_run; no top-level window/dry_run/expect_after); static error = whole batch zero actions; first error/refusal/interrupt/postcondition-fail/session-stopped/batch-time-budget (45 s) stops the batch, rest skipped; `results` always one per step; audit `batch_id` + `step_index` and one `action:"act"` row |
| Risk & confirmation | server-side `risk` = `sensitive` (always refused) / `consequential` / `reversible` with `risk_reason`; `CU_CONFIRM_RISK` (0) / `CU_CONFIRM_TIMEOUT_S` (15, clamp 3..45) / `CU_RISK_PATTERNS` (invalid regex → fail-closed consequential); `CU_CONFIRM_RISK=1` blocks consequential on physical `Ctrl+Alt+Shift+F9` approve / `F8` deny (LL hook, `LLKHF_INJECTED` filtered, no RegisterHotKey); refusals `confirmation-timeout` / `confirmation-denied` / `confirmation-stale` (detail) / `confirmation-unavailable`; binding in memory only, re-checked before execution and before `window:` focus; `confirmation:"approved"` in envelope/audit; `control_status.confirmation` |
| Fast | `--fast` (default off) reuses the previous after frame as before baseline when the signature matches (`capture_backend`/`rect`/`display`/`virtual_screen`/`dpi`/`filter_version`/`desktop_id`/`indicator.capture_mode`/`session_seq`, clean, raw frame kept, age < 2 s); `fast_reused` in envelope/audit; reused row's `baseline_pct` = after vs live noise frame; noise floor always measured live; `control_status.fast` |
| Wait & lease | `wait(window)` is event-driven (`SetWinEventHook` foreground/create/show, OUTOFCONTEXT) with 150 ms poll fallback → `wake:"event"|"poll"`, `events`; `wait(ms)`/`wait(window)` cancelled by `stop()` → `interrupted:true`; `control_status.lease` (`held`/`observer`/`shared`/`recovered_from_crash`/`mutex.name_sha256_12`) and `wait_events`; `--shared` warns in `start.warnings`; `settle_ms` cut short → `settle_interrupted:true` + `capture-contaminated` |
| Replay | `CU_REPLAY_LOSSLESS=1` writes `frames/<seq6>-first/before/after.png` (+`noise.png` on a `--fast` reuse) with `lossless{...,raw_bgra_sha1,size}` + `baseline_source` and no JPEG evidence frames; partial → `lossless_incomplete`; `scripts/replay.py <run_dir|actions.jsonl> [--json]` (exit 0/1/2) recomputes lossless rows 100 %, daily JPEG rows only pin pure-function determinism; `control_status.replay` |
| Eval | `python -m eval.run_eval --mode baseline / uia_act / parallel [--dry-run / --live] [--json] [--task <id>] [--audit-root <dir>]` (exit 0/1/2); `baseline`/`uia_act` `--dry-run` (default) drive an in-process deterministic fake world (nothing touches the real desktop), `parallel` → `status:"not_available"`, `--live` → `status:"manual_required"`; 3 tasks in `eval/tasks.py`, pure metrics in `eval/metrics.py` (missing data `null`/`not_measured`); manual VM checklist in `eval/README.md` |
| Panic | a global hotkey toggles model ↔ human control; the ladder tries `Ctrl+Alt+Shift+F12`, then `F11`, then `F10` — `control_status` reports the one that **actually armed**, and `panic_armed:false` with an `error` means none did |
| Verdict | every mutating tool returns `{before_sha1, after_sha1, changed_pixels_pct, verdict}`; `verdict` is `changed`, `no-observable-change` (an answer, not a failure) or `capture-contaminated` (the frame is not evidence: the indicator could not be excluded, a window target is occluded / not visible / occlusion unknown, or `settle_interrupted` — `capture_reason` says which); `pixel_evidence_valid` is the boolean |
| DPI | the process is per-monitor-v2 aware; coordinates are capture pixels of the same space |

---

## Troubleshooting / 排错

| Symptom | Cause / next move |
|---|---|
| `uv tool install failed (exit …)` + `os error 5/32` | 只有一种情况还会撞它：**同一个版本号被重复构建**，而旧进程正是从那个版本目录跑起来的（新机制不会覆盖别的目录）。`opencode service restart` 释放它，或按新版本号重新构建，再重跑 |
| `--selftest exited N` + `仍是旧版本在跑` | 新目录装上了但在这台机器上跑不起来（多半是没有真实桌面的会话）。配置条目没动，旧版本继续工作；`keep`/`reclaim` 行会说出留下的目录是哪一个 |
| `panic_armed: false`, `RegisterHotKey failed err=1409` | every candidate hotkey is taken; pick a different app's shortcut to release one, or accept "no panic key" and say so out loud |
| `control_status.version` ≠ the release you installed | the host is still running the old process → restart once more |
| `keep <dir> — 有进程从这个目录跑着` | 正常：旧版本还在宿主手里活着。回收从不杀进程；重启之后再来一趟（或直接删 `<releases>` 整棵树） |
| `computeruse_absent: "declaration-unread"` | the config file could not be parsed; a UTF-8 BOM is handled, anything else is reported rather than guessed |
| Tools missing from the Code Mode catalog while `mcp connected … tools=18` appears in the log | the request surface and the catalog are different layers — `tm_stats` names which one is empty |
| `refused:"workspace-not-active"` | a `virtual-desktop` session's active desktop is not its bound agent desktop (or the id could not be read): nothing was done. `workspace(action:"enter")` switches back to the bound desktop, `workspace(action:"status")` is a look, `workspace(action:"leave")` returns to the user desktop, `stop()` is never blocked |
| `refused:"workspace-unavailable"` / `workspace-unverified` / `workspace-switch-failed` / `workspace-error` | workspace unavailable (non-Windows / COM init failed, or `workspace(enter)` called in a session that is not `CU_EXECUTION_MODE=virtual-desktop`); the switch could not be read back (`workspace-unverified`); `Win+Ctrl+D`/`Win+Ctrl+Right` did not reach the target within 12 steps — a third-party shortcut may conflict (`workspace-switch-failed`); or an unexpected error. Nothing else changed; check `workspace(action:"status")` |
| `refused:"user-input-busy"` | a physical human key press / held mouse button is active (yield gate). Wait for the human to go idle; `control_status.human_yield` shows `last_physical_input_age_ms` / `physical_buttons_down` / waits |
| `interrupted:"user-input"` / `"stop"` | a physical input or `stop()` interrupted segmented `type_text`/`key`/`drag`; read `chars_sent_before_interrupt` / `keys_sent_before_interrupt` / `steps_sent_before_interrupt` before retrying |
| `refused:"confirmation-timeout"` / `confirmation-denied` / `confirmation-stale` / `confirmation-unavailable` | `CU_CONFIRM_RISK=1` blocks consequential actions: the human did not press `Ctrl+Alt+Shift+F9` in time, pressed `F8`, the approved snapshot changed (`detail` names why), or the keyboard hook is not armed. Nothing was injected; ask the human or set `CU_CONFIRM_RISK=0` |
| `act` returned `ok:false` / `stop_reason` set | the batch stopped at `stopped_at`; `stop_reason` is one of `error` / `refused:<code>` / `interrupted:user-input|stop` / `postcondition-fail` / `session-stopped` / `batch-time-budget`; the remaining entries are `skipped` with `skipped_reason` |
| `warnings:["human-yield hook unavailable"]` | the `WH_KEYBOARD_LL`/`WH_MOUSE_LL` hook thread could not start; the yield gate degrades to the focus/target gates (`control_status.human_yield.armed:false`) |
| `fast_reused:true` and a different `baseline_pct` | `--fast` reused the previous after frame; on a reused row `baseline_pct` is after vs one live noise frame, not first vs before (noise floor is still live) |
| `lossless_incomplete` in an audit row | `CU_REPLAY_LOSSLESS=1` could not write all PNG frames for that action; `replay.py` reports it in its own bucket, never as a mismatch |
| `uia_available: false` in `--selftest` / `inspect` | `comtypes` missing (`comtypes-unavailable`) or not Windows (`not-windows`); server still runs: use `screenshot` + coordinates (scale by `coord_map`) instead of UIA |
| `refused:"coord-basis-missing"` | `coord_space:"image"` needs a basis from the last **attached** image of that target (or multi-display `display:N` bases are ambiguous). Take `screenshot(..., include_image=true)` (same `window:`), or use `coord_space:"capture"` |
| `refused:"element-stale"` / `element-not-found` | the UIA tree changed and the ref's element is gone (or its ControlType/AutomationId changed): call `inspect` again and use the fresh ref — never act on a look-alike |
| `refused:"element-disabled"` / `element-offscreen` / `element-occluded` | the live element is disabled; or offscreen and could not be scrolled into view; or its centre is covered by another window (restore/focus it or use `method:"pattern"`) |
| `refused:"target-mismatch"` | `window:` names a different window than the ref belongs to; call `inspect` for that window or drop `window:` |
| `print_window_failed: …` on a `screenshot` | PrintWindow failed/timed out (flags 0→2, 1500 ms worker) or returned an all-black/all-white bitmap; the frame fell back to `screen-crop` |
| `refused:"session-not-started"` | the caller did not bracket the work: call `start({})` first (see **Session bracket & screen filter**). `stop({})` is always allowed |
| `refused:"filter-unavailable"` / `refused:"filter-capture-leak"` on `start` | the session screen filter could not be enabled, or could not prove it stays out of AI captures, with `CU_SCREEN_FILTER_FAIL_CLOSED=1` (default). Check `control_status.filter.probe` / `computeruse --selftest --filter-probe`; the human exits are `CU_SCREEN_FILTER=off` or `CU_SCREEN_FILTER_FAIL_CLOSED=0` |
| `refused:"reserved-hotkey"` | the combo is `Ctrl+Alt+Shift` + `F6..F12` (human-only panic ladder); nothing was injected and no budget was charged |
| `refused:"sensitive-target"` | the foreground window is a terminal (use `stop(reason:"need_human")` or have the human set `CU_ALLOW_TERMINAL_TYPING=1`), or the target process is excluded by `CU_APP_ALLOWLIST`/`CU_APP_DENYLIST` (`detail.reason:"app-not-allowed"`) |
| Audit path changed after P0 | rows now live under `<date>\<pid>-<sid8>\s<session_seq:06d>\actions.jsonl` with 6-digit `action_id` (`a000001`) and a `global_seq`; legacy `<date>\<sid8>` directories are still recognised and swept |
