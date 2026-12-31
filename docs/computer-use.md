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
| Current | **0.0.9** —— 已发布（tag `computeruse-v0.0.9`；wheel 即 v6.1 指示器）。0.0.8 的 11 工具面与 0.0.7 的预算旋钮作为历史基线保留，0.0.7 的叙述在下面 **Budgets / 预算与回收旋钮** 一节（那两个环境变量自 0.0.7 起随包发布；0.0.6 及更早没有）。**源码已含 P0 会话括号（`start`/`stop`）与会话屏幕滤镜，尚未发版**——在发表前以源码为准 |
| MCP server name | `computeruse` (one lowercase token — the host's action prefix stays stable) |
| Tools | **13**: `start` `stop` `screenshot` `click` `type_text` `key` `scroll` `drag` `list_windows` `focus_window` `move` `wait` `control_status` |
| Budget split | **2 lifecycle** (`start` `stop` — never budget-gated, `stop` always allowed) + **7 mutating** (`click` `type_text` `key` `scroll` `drag` `focus_window` `move`) count against the action budget; **4 read-only** (`screenshot` `list_windows` `wait` `control_status`) do not |
| Allowed roles | `Team` (lead) · `ComputerUser` — the dedicated specialist. `researcher` and `tester` are **not** allowed |
| Runtime | Python 3.12 + `uv` (`mss`, `Pillow`, `ctypes.SendInput`) |

---

## Tools / 工具面（13）

| tool | budget | arguments | notes |
|---|---|---|---|
| `start` | lifecycle | `label` (optional, 1..80) | **must be called before any other tool**; idempotent (`already_active:true`); never accepts `window`; answers `session_seq` / `role` / `filter` / `execution_mode` / `session` / `budget` / `audit` / `warnings` |
| `stop` | lifecycle | `reason`: `done` (default) / `abort` / `need_human` | idempotent and **always allowed** (never gated by session/panic/budget); takes the session filter down, releases the controller lease and any still-held keys/buttons; `need_human` hands the desktop back for 2FA / CAPTCHA / passwords / logins |
| `screenshot` | read-only | `display`, `region`, `include_image` (default false), `max_width` (1280), `window` | crops to a window without focusing; returns PNG path + sha1 + active window |
| `click` | mutating | `x`, `y`, `button`, `clicks`, `modifiers`, `settle_ms`, `window`, `dry_run` | returns before/after sha1 + verdict; a reserved-hotkey modifier combo refuses `reserved-hotkey` |
| `type_text` | mutating | `text`, `expect_title` (required), `interval_ms`, `window`, `dry_run` | focus mismatch types nothing; the text is never echoed; a terminal foreground refuses `sensitive-target` |
| `key` | mutating | `keys`, `expect_title` (required), `repeat`, `window`, `dry_run` | shortcuts such as `ctrl+s`; whole-combo preflight (bad key name = isError text, reserved combo = `reserved-hotkey`, no budget charge) |
| `scroll` | mutating | `x`, `y`, `delta` (120 = one notch), `horizontal`, `settle_ms`, `window`, `dry_run` | vertical positive scrolls up |
| `drag` | mutating | `from`, `to`, `button`, `duration_ms`, `settle_ms`, `window`, `dry_run` | the button is released in a `finally` |
| `list_windows` | read-only | `pattern`, `limit` (8), `window` (extra title filter) | never focuses; call it before guessing a title |
| `focus_window` | mutating | `title` (required), `settle_ms`, `window` (used as the title if omitted), `dry_run` | answers `focus_before`/`focus_after` |
| `move` | mutating | `x`, `y`, `dry_run` | hover only, never a click; ignores `window` |
| `wait` | read-only | `ms` **or** `window` + `timeout_ms` + `foreground` | polls every 150 ms for a window to appear |
| `control_status` | read-only | none | the authoritative budget/panic/indicator/session/filter reading |

Read-only and mutating tools accept the generic `window: "<title substring>"` (see the next section); **`start` / `stop` do not**. Every mutating tool also accepts `dry_run: true`: full preflight (session / keys / reserved hotkey / terminal / hand-off / lease / panic) answering `would_do` + `preflight`, with no injection, no focus change, **no budget charge** and no after-frame — an audit row is still written (`dry_run: true`).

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
- `CU_EXECUTION_MODE`: only `coexist` is effective in this build; any other request falls back with the reason in `warnings` and `start`'s `fallback_applied` — never silently.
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
`--selftest`, and only then writes `mcp.computeruse`:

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

## Window scope — `window:` on the 11 read-only / mutating tools / 窗口作用域

Pass `window: "<substring of the title>"` and the call is about **that window** (`start` / `stop` do not accept it):

| tool | behaviour with `window:` |
|---|---|
| `screenshot` | crops to the window's rect and **never changes focus**; the returned `rect` is absolute, so a local coordinate is `absolute − rect origin` |
| `click` `scroll` `drag` `type_text` `key` | focuses the window, runs the action, then **restores the previous foreground window** |

Zero matches is an answer, not a crash: `window-not-found` names the pattern and
tells the caller to screenshot and read `active_window` first. Ambiguity resolves
to the largest title match — an app window beats its own dialog.

不传 `window:` 就还是在「最上面那个窗口」上动手，这正是这个角色不打扰用户的关键。
没有匹配不是崩溃：`window-not-found` 会点名你给的那个子串，并让你先截图看 `active_window`。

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
actually registered).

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

---

## Budgets / 预算与回收旋钮（**历史：随 computer-use 0.0.7 引入；0.0.8 起仍有效**）

两个环境变量，都在**生成侧**生效，都遵循"非法值回落默认而非关掉闸门"。（动作预算的 `--budget` 自 P0 起**默认 0 = 不限**，旧的 200 硬顶已去掉；`control_status.budget` 用 `limit` / `used` / `unlimited` 如实报告。）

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

---

## Runtime behaviour / 运行时

| | |
|---|---|
| Session | bracketed by `start` / `stop`; non-lifecycle calls before `start` refuse `session-not-started`; `stop` is idempotent and always allowed; idle `CU_SESSION_IDLE_S` (300 s) / max `CU_SESSION_MAX_S` (0 = off); cross-process controller lease (`observer` unless `--shared` / `CU_SHARED=1`); `CU_EXECUTION_MODE` only `coexist` effective |
| Budget | `--budget` default **0 = unlimited** (was 200); 7 mutating tools count, 4 read-only + `start`/`stop` do not; optional `dry_run: true` previews without charging; exhaustion refuses mutating calls and keeps read-only ones working |
| Audit | `<audit-root>\<date>\<pid>-<sid8>\s<session_seq:06d>\actions.jsonl` (`s000000` outside a session; `start` enters, `stop` rotates back), one row per action incl. `screenshot`, plus `session-start` / `session-stop` and `dry_run` rows; `action_id` six-digit per session (`a000001`), plus process-wide monotonic `global_seq`; window titles and `expect_title` stored as length + sha1 **fingerprint**, never text; `type_text` records `text_len` + `text_sha1_8`; 7-day TTL |
| Filter | session screen filter on by default on an interactive desktop (`CU_SCREEN_FILTER=auto`, style via `CU_SCREEN_FILTER_STYLE`, default `aurora-tint`); fail-closed `CU_SCREEN_FILTER_FAIL_CLOSED=1` refuses `start` (`filter-unavailable` / `filter-capture-leak`); probe in `control_status.filter.probe`; `--indicator off` does **not** affect it; one extra window per monitor |
| Input safety | injected Esc (`LLKHF_INJECTED`) never toggles panic; reserved combo (`Ctrl+Alt+Shift` + `F6..F12`) via `key`/`click` modifiers refuses `reserved-hotkey`; `key` whole-combo preflight (bad key name → isError text, no budget charge); terminal foreground `type_text` / `key` refuses `sensitive-target` unless `CU_ALLOW_TERMINAL_TYPING=1`; `stop` releases still-held keys/buttons |
| Panic | a global hotkey toggles model ↔ human control; the ladder tries `Ctrl+Alt+Shift+F12`, then `F11`, then `F10` — `control_status` reports the one that **actually armed**, and `panic_armed:false` with an `error` means none did |
| Verdict | every mutating tool returns `{before_sha1, after_sha1, changed_pixels_pct, verdict}`; `verdict` is `changed`, `no-observable-change` (an answer, not a failure) or `capture-contaminated` (the indicator could not be excluded, so the frame is not evidence) |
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
| Tools missing from the Code Mode catalog while `mcp connected … tools=13` appears in the log | the request surface and the catalog are different layers — `tm_stats` names which one is empty |
| `refused:"session-not-started"` | the caller did not bracket the work: call `start({})` first (see **Session bracket & screen filter**). `stop({})` is always allowed |
| `refused:"filter-unavailable"` / `refused:"filter-capture-leak"` on `start` | the session screen filter could not be enabled, or could not prove it stays out of AI captures, with `CU_SCREEN_FILTER_FAIL_CLOSED=1` (default). Check `control_status.filter.probe` / `computeruse --selftest --filter-probe`; the human exits are `CU_SCREEN_FILTER=off` or `CU_SCREEN_FILTER_FAIL_CLOSED=0` |
| `refused:"reserved-hotkey"` | the combo is `Ctrl+Alt+Shift` + `F6..F12` (human-only panic ladder); nothing was injected and no budget was charged |
| `refused:"sensitive-target"` | the foreground window is a terminal; use `stop(reason:"need_human")` or have the human set `CU_ALLOW_TERMINAL_TYPING=1` |
| Audit path changed after P0 | rows now live under `<date>\<pid>-<sid8>\s<session_seq:06d>\actions.jsonl` with 6-digit `action_id` (`a000001`) and a `global_seq`; legacy `<date>\<sid8>` directories are still recognised and swept |
