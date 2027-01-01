# computeruse — 计算机使用 MCP 服务器

一个独立的 Python 子包，向 OpenCode 宿主的 MCP 通道提供 **18 个工具**：会话起止 `start` / `stop`，虚拟桌面 `workspace`（`enter`/`leave`/`status`），UI 观测 `inspect`（UIA 无障碍树）、元素动作 `click_element` / `set_value`、受控短批 `act`，外加截图、点击、输入文本、按键、滚轮、拖拽、列窗口、聚焦窗口、移动指针、等待、状态。除 `start` / `stop` 外的工具**必须在 `start` 之后调用**（见「会话括号」一节）。

```
computer-use/
  pyproject.toml            包名 computeruse-mcp，入口 computeruse = computeruse.cli:main；依赖 mss / Pillow / comtypes>=1.4,<2
  src/computeruse/server.py MCP stdio 服务；18 个工具的 schema 与分发；唯一的返回组装点
  src/computeruse/dpi.py    进程级 PER_MONITOR_AWARE_V2，必须在首次抓屏前执行
  src/computeruse/capture.py mss 抓屏；虚拟屏幕矩形（原点可为负）；sha1 对 raw 字节算；coord_space 基准表
  src/computeruse/capture_backend.py 窗口捕获后端：screen-crop 遮挡检测 / print-window（PrintWindow，1500ms worker 超时）
  src/computeruse/diff.py   changed_pixels_pct + 噪声地板 + verdict + changed_regions
  src/computeruse/input.py  ctypes SendInput；绝对坐标归一化；焦点/窗口探测
  src/computeruse/native_input.py  物理输入监听（WH_KEYBOARD_LL/WH_MOUSE_LL）、礼让策略、确认热键 F9/F8、应用允许/拒绝名单
  src/computeruse/safety.py 动作预算、急停热键、保留热键、终端目标、完整性级别与安全桌面探测
  src/computeruse/session.py 会话状态机：start/stop 括号、租约、空闲/寿命超时、execution_mode
  src/computeruse/workspace.py 虚拟桌面 workspace：公开 IVirtualDesktopManager COM + 热键切换（Win+Ctrl+D / Win+Ctrl+Right）、绑定/落定/离开
  src/computeruse/uia.py    UIA 树读取（inspect）与 ref 解析 / Pattern 动作（comtypes 静态接口，STA worker；缺 comtypes 或非 Windows 时降级 uia_available:false）
  src/computeruse/postcondition.py expect_after 后置条件求值（审计安全的证据）
  src/computeruse/risk.py   服务端风险分级（sensitive / consequential / reversible）与确认矩阵
  src/computeruse/confirmation.py 物理确认的绑定摘要与 banner 文案（纯函数）
  src/computeruse/winevent.py      wait 的事件驱动唤醒（SetWinEventHook，150ms 轮询兜底）
  src/computeruse/audit.py  actions.jsonl + 前后帧/无损帧 + TTL 清扫 + 按会话分目录
  src/computeruse/indicator.py 桌面操作指示器：整屏连续波光切片、任务栏染色、截图排除
  src/computeruse/cli.py    --budget（默认 0 = 不限）/ --shared / --fast / --audit-ttl-days / --audit-dir / --selftest / --filter-probe / --indicator*
  scripts/build-wheel.ps1   发版用：uv build + 打印 wheel 的 sha256
  scripts/replay.py         确定性回放：无损行逐项复算 / 日常 JPEG 行纯函数确定性（exit 0/1/2）
  eval/run_eval.py          P5-2 评测 CLI：baseline / uia_act（dry-run 确定性假世界）/ parallel（not_available）/ --live（manual_required）
  eval/tasks.py             3 个评测任务（notepad-type-and-save / replace-and-save / clear-with-delete-button）+ task schema 校验
  eval/metrics.py           纯函数指标（既有 / 无感度 / 滤镜 / 8 项并行；无数据一律 null / not_measured）
  eval/README.md            怎么跑 + 指标表 + dry-run/live 边界 + Windows VM 人工验收单
  tests/                    单测（diff / 坐标 / 预算 / 审计 / UIA / 捕获后端 / 礼让 / act / 风险确认 / 回放 / workspace / eval / 工具面与 JSON-RPC），外加两条真实窗口回归：记事本打字、以及"窗口标题不得落盘"。只有真实窗口那条需要前台窗口——抢不到就 skip，且点击注入被打桩，不动用户鼠标
```

服务器名是 **`computeruse`**（单个小写 token，无分隔符），因此宿主清洗后的动作名结构稳定为 `computeruse_<tool>`。名字里再带分隔符会让 `<server>_<tool>` 出现双重分隔的歧义拼写，而 deny 一旦拼错就是**静默失配**。

## 集成契约（安装器 ↔ 服务器）

安装器写进配置的 `command` 数组是：

```json
{"type": "local", "enabled": true, "command": ["<绝对路径的 computeruse.exe>"], "timeout": 60000}
```

服务器这边**必须**满足的四条（`tests/test_cli.py` 逐条用子进程钉住）：

| 契约 | 实现 | 失败会怎样 |
|---|---|---|
| `--budget <int>` 必须被接受，默认 **0 = 不限**（旧的 200 硬顶已去掉），`--help` 里要说明 | `cli.build_parser()`；`--budget` 直达 `safety.ActionBudget` | 子进程 `--budget 7` 后 `control_status.budget.limit == 7`；不传则 `limit == 0` 且 `control_status.budget.unlimited == true` |
| **未知参数明确报错退出**，不得静默吞掉 | argparse 默认行为：`unrecognized arguments: …` 写 **stderr**，`exit 2`，stdout 零字节 | 拼错一个开关却"看起来装好了"是这条契约专门要防的失败形状，所以选报错而不是忽略 |
| **stdio 上只有 JSON-RPC** | `main()` 先取走真正的 stdout buffer，再把 `sys.stdout` 指向 stderr，**然后**才 `server.start()`；所有日志写 stderr，payload 落审计目录 | 一行 unparsable 就会让宿主断连；测试断言 stdout 每行都能 `json.loads`、且不含日志前缀 `[computeruse]` |
| `tools/list` 第一次调用就要正确 | `TOOL_SPECS` 是静态表，不依赖任何初始化 | 宿主启动即调用 `tools/list`；测试断言 18 个名字的顺序 |

其余可调开关：`--shared`（= `CU_SHARED=1`，跳过跨进程控制器租约）、`--fast`（复用上一次 after 帧作基线，见 P4 一节）、`--audit-ttl-days <int>`（默认 7）、`--audit-dir <path>`、`--selftest`、`--capture-probe`、`--json`、`--version`、`--indicator auto|on|off`、`--indicator-sound both|start|off`、`--indicator-probe`、`--indicator-preview`、`--filter-probe`（仅与 `--selftest` 合用）。
`--help` / `--version` / `--selftest` 是**人/安装器**用的模式，它们退回到普通 stdout 然后退出，不进入服务模式。

## 会话括号：`start` / `stop`（强制前置）

**除 `start` / `stop` 外，任何工具在 `start` 之前调用都会返回 `refused:"session-not-started"`**（`hint: Call start() before any computeruse tool; stop() is always allowed.`），不注入、不扣预算。

| 工具 | 类别 | 参数 | 说明 |
|---|---|---|---|
| `start` | lifecycle | `label`（可选，1..80） | 幂等：已 ACTIVE 时返回 `already_active:true`。**不接受 `window`**。回复含 `session_seq` / `role` / `filter` / `execution_mode` / `session` / `budget` / `audit` / `warnings` |
| `stop` | lifecycle | `reason: "done"\|"abort"\|"need_human"`（默认 `done`） | 幂等、**永远可调**（不受会话 / 急停 / 预算门禁）；撤掉会话滤镜、离开本次进入的 workspace、释放控制器租约、**释放仍按住的键与鼠标键（KEYUP / mouse-up）**；`need_human` 用于 2FA / CAPTCHA / 口令 / 登录交还给人 |
| `workspace` | workspace（1） | `action: "enter"\|"leave"\|"status"`、`name`（可选，1..80） | 闭合 schema（**无 `window` / `dry_run` / `expect_after`**，不在 `act` 子工具里）；`enter` 计 1 次预算（失败退款）、`leave`/`status` 不计且 `leave` 永不被预算拒；只在 `CU_EXECUTION_MODE=virtual-desktop` 会话可用（P0.5 一节） |
| `screenshot` `list_windows` `wait` `control_status` `inspect` | 只读（5） | 见 `docs/computer-use.md` | 不计预算；`inspect` 是 UIA 树的唯一读入口（不聚焦）；部分工具 `window` 语义见下节 |
| `click` `type_text` `key` `scroll` `drag` `focus_window` `move` `click_element` `set_value` | 变动（9） | 同上 + 可选 `dry_run: true` + 可选 `expect_after` | 计预算（设了上限时）；`dry_run` 走完整预检并返回 `would_do`，不注入、不聚焦、不扣预算、不抓后帧。`click_element` / `set_value` 的 `window:` 只校验 ref 属于这个窗口（不匹配 → `target-mismatch`），**不聚焦** |
| `act` | 复合（1） | `steps`（1..16 个 `{tool,args}`）、`include_image`（默认 true）、`max_width`（1280） | 顺序短批；子工具 `click` `click_element` `type_text` `key` `scroll` `set_value` `focus_window` `move` `wait`（批内 `wait` 只允许 `ms<=2000`）；**禁嵌套 `act`、禁 `dry_run`、顶层无 `window`/`dry_run`/`expect_after`**；静态错整批零动作；`act` 自身不扣预算 |

契约要点：

- `start` / `stop` / `act` / `workspace` **不接受 `window`**（只读 / 变动工具接受；`act` 在子步里带；`workspace` 是闭合 schema，也不接受 `dry_run` / `expect_after`，且不在 `act` 子工具里）。五个集合（lifecycle 2 / read-only 5 / workspace 1 / mutating 9 / composite 1）互不相交、并集恰 18。
- 状态机 `IDLE → STARTING → ACTIVE → STOPPING → IDLE`；`session_seq` 每次成功 `start` 自增。
- 空闲超时 `CU_SESSION_IDLE_S`（默认 300 s，任何工具调用都刷新活动）、最长寿命 `CU_SESSION_MAX_S`（默认 0 = 不设）到期自动收尾，等同 `stop`。
- 跨进程控制器租约：另一进程已持有时，本进程以 `observer` 身份 `start`（只读工具与 `dry_run` 可用，变动调用 `refused:"controller-busy"`，`observer` 不开会话滤镜）。`--shared` 或 `CU_SHARED=1` 跳过这把租约，`warnings` 如实写明。
- `CU_EXECUTION_MODE`：`coexist`（默认）与 `virtual-desktop` 已实现（后者 controller 会话 `start` 自动 `enter` workspace、`stop` 自动 `leave`）；`parallel` 与未知值回落到 `coexist`，原因写进 `warnings` 与 `start` 回复的 `fallback_applied`，不静默；`observer` 会话不进入 workspace，回 `coexist` + warning。
- `MUTATING` 工具的可选 `dry_run: true`：完整预检（会话 / 键名 / 保留热键 / 终端 / 交接 / 租约 / 急停）后返回 `would_do` 与 `preflight`，不注入、不聚焦、不扣预算，并照常写一行审计（`dry_run: true`）。

会话 / 输入相关环境变量（进程启动时读一次，改完要重启这个 MCP 服务器；生效值看 `control_status.session`）：

| 环境变量 | 默认 | 含义 |
|---|---|---|
| `CU_SESSION_IDLE_S` | `300` | 会话空闲多少秒自动收尾（任何工具调用都刷新活动） |
| `CU_SESSION_MAX_S` | `0` | 会话最长寿命秒数；`0` = 不设 |
| `CU_SHARED` | 未设 | `1` = 跳过跨进程控制器租约（同 `--shared`） |
| `CU_EXECUTION_MODE` | `coexist` | `coexist` / `virtual-desktop` 已实现；`parallel` 与未知值回落 `coexist` 并在 `warnings` / `fallback_applied` 写明 |
| `CU_WORKSPACE_IDLE_S` | `0` | `0` = 关；仅会话 `state == IDLE` 时动作（`STARTING`/`ACTIVE`/`STOPPING` 挂起：ACTIVE 交 `CU_SESSION_IDLE_S`，STARTING/STOPPING 防与 enter/teardown 竞争）且已进入 workspace 并空闲 ≥ 该秒数 → 独立线程 `computeruse-workspace-idle` 自动 leave + 审计 `trigger:"idle"` |
| `CU_WORKSPACE_ALLOW_MOVE` | `0` | 仅放行 `move_window_to_desktop` seam 的 `MoveWindowToDesktop`；**本构建没有任何工具动作会移动既有窗口**（默认在 agent 桌面新起实例） |
| `CU_ALLOW_TERMINAL_TYPING` | `0` | `1` = 允许 `type_text` / `key` 打向前台终端（默认 `refused:"sensitive-target"`） |
| `CU_IMAGE_BUDGET_BYTES` | `16 MiB` | **每个 `start()` 会话**的附图字节预算（旧的是每进程 4 MiB）；`0` = 不限；每次 `start()` 重置计数 |
| `CU_HUMAN_YIELD` | `1` | 物理输入礼让门开关；`0` 不装 LL 钩子（但 `CU_CONFIRM_RISK=1` 仍会装） |
| `CU_HUMAN_YIELD_MS` | `250` | 人类物理输入后多久内视为忙碌（礼让） |
| `CU_YIELD_MAX_WAIT_MS` | `1500` | 忙碌时最多等多久，仍忙 → `refused:"user-input-busy"` |
| `CU_RESTORE_CURSOR` | `0` | `1` = `click`/`drag` 后恢复原光标位置（`cursor_restored`） |
| `CU_APP_ALLOWLIST` / `CU_APP_DENYLIST` | 空 | 进程名名单；拒绝时 `sensitive-target` + `detail.reason:"app-not-allowed"`（非空 allowlist 对未知进程 fail-closed；denylist 优先） |
| `CU_CONFIRM_RISK` | `0` | `1` = consequential 风险动作需人类物理确认（`Ctrl+Alt+Shift+F9` 批准 / `F8` 拒绝）；`0` = 执行并标 `confirmation:"not-required-by-config"` |
| `CU_CONFIRM_TIMEOUT_S` | `15` | 确认等待秒数，硬钳 3..45 |
| `CU_RISK_PATTERNS` | 空 | 额外风险词正则（逗号/换行分隔）；非法正则 → fail-closed 为 `consequential` |
| `CU_REPLAY_LOSSLESS` | `0` | `1` = 每动作写全分辨率无损 PNG 证据帧（`lossless` 块），不再写 960 JPEG 帧；评测/调试用 |

### 迁移：旧脚本要加首尾两行（breaking）

旧 11 工具时代可以直接 `screenshot` → `click`；现在 `start` 之前调用会被拒绝。把原来的调用包进 `try/finally`：

```python
try:
    tools.computeruse.start({})          # 会话开始（幂等；可带 label；不接受 window）
    ...                                  # 原来的 screenshot / click / type_text / key / ...
finally:
    tools.computeruse.stop({})           # 幂等且永远可调；reason: "done" | "abort" | "need_human"
```

```text
旧:  screenshot(...) ; click(...)
新:  start({}) → screenshot(...) ; click(...) → stop({})
```

## 坐标契约（最重要的一条）

`click` / `scroll` / `drag` / `move` 的 x/y 是**截图的像素坐标**（capture pixels），即虚拟屏幕坐标。多显示器时虚拟屏幕原点**可以是负数**（主屏左侧/上方还有屏），所以永远不要假设 (0,0) 是左上角——用 `screenshot` 返回的 `rect` / `virtual_screen`。

**`coord_map`**（`screenshot` 与 `inspect` 回复里都有）：`{space:"capture-pixels", origin:[x,y], capture_size:[w,h], attached_image_size:[w,h]|null, attached_to_capture_scale:[sx,sy]|null, formula:"screen_x = origin_x + attached_px_x * attached_to_capture_scale_x; screen_y likewise"}`。没附图时 `attached_image_size` / scale 为 `null`。**从附图读坐标就用这个公式**——图被 `max_width` 缩放过，不能把图像像素当 capture 像素。

**`coord_space`: `"capture"`（默认）| `"image"`**（`click` / `scroll` / `drag` / `move`）：`"image"` 表示传的是"该目标最近一次**成功附图**上的像素坐标"，由服务器按那次附图的基准换算（`screen = origin + image_px * capture/image`），并在回复里回显 `coord_mapping:{used_from_sha1, image_size, capture_origin, capture_size, mapped_xy, [mapped_path]}`。没有基准 → `refused:"coord-basis-missing"`（先 `screenshot(..., include_image=true)`，窗口目标传同一个 `window:`）。多显示器且没有 `full` 基准时，多个 `display:N` 基准并存**不会默认挑 display:0** → 同样 `coord-basis-missing`。

**`drag` 的 `path`**：可选中间路点（`<=64` 个 `[x,y]`），步进沿整条折线均匀分布；`coord_space:"image"` 时 `from` / `to` / `path` 一起换算。

**zoom 配方（零新工具）**：看不清一个小控件时用 `screenshot(region=[x0,y0,x1,y1], include_image=true, max_width=3840)` 放大局部——回复的 `rect` 就是这张局部图的左上角（capture 像素），`coord_map` 给出图像→capture 的比例；从放大图上读到的像素坐标按 `coord_map.formula` 换算成 capture 坐标再点击（`region` 截图不记录 `coord_space:"image"` 基准，所以走公式而不是 `coord_space:"image"`）。

`SendInput` 的绝对鼠标事件不是像素，是 0..65535 的归一化值；直接传像素是经典漂移 bug。`input.normalize_abs()` 是唯一做这个换算的地方（纯函数，有单测）。

进程启动时执行 `SetProcessDpiAwarenessContext(-4)`（PER_MONITOR_AWARE_V2）。不做这件事的话，非 100% 缩放下截图像素与注入坐标就不再 1:1。`screenshot` 返回的 `dpi` / `scale` 是**系统**缩放（本机实测 120 / 1.25），混合 DPI 下每屏缩放可能不同，以图为准，不要自己按 DPI 算坐标。

## 变化信封

`click` / `type_text` / `key` / `scroll` / `drag` 共用同一个信封（text part 是一行 JSON）：

```json
{"ok":true,"action_id":"a000001","action":"click","args_echo":{"x":812,"y":446,"button":"left","clicks":1},
 "before_sha1":"9f2c…","after_sha1":"1b7e…","changed_pixels_pct":0.37,
 "baseline_pct":0.01,"noise_floor_pct":0.03,"verdict":"changed",
 "target":{"rect":[0,0,1920,1080],"display":0},"focus":{"title":"…","process":"Code.exe"},
 "budget":{"used":7,"limit":0,"exhausted":false,"unlimited":true},"settle_ms":250,"duration_ms":612,
 "audit":{"row":12,"file":"…/s000001/actions.jsonl"},"hint":null}
```

- `verdict` 只有两个值：`changed` / `no-observable-change`。**后者不是错误**：`ok:true`，且 `hint` 必须给出下一步。它绝不等于"已点击"。像素证据不可用（遮挡 / 目标不可见 / 遮挡未知 / 指示器污染）时 `verdict` 是第三裁决 **`capture-contaminated`** + `capture_reason`（见「捕获后端与遮挡证据」）。
- 信封里的 `focus` 是**实时焦点窗口**，`title` 是原文——模型要靠它决定下一次的 `expect_title` 并重试。落盘的审计行只保留 `title_len` / `title_sha1_8`（见"安全层"）。
- **`baseline_pct` / `noise_floor_pct` 是 verdict 自己的证据。** 活着的桌面从来不是静止的：本机实测，**连拍两帧**也会差 0.01–0.05%（有页面对区域在动）。所以固定阈值会让"什么都没发生"读成 `changed`。服务器因此**每次动作现场量噪声**（注入前连拍两帧，差值 = 基线），判定线是 `max(0.01, 2×baseline + 0.01)`，并把这条线报出来。模型可以自己看到 verdict 是在哪条线上画的。
- `coord_space:"image"` 的调用在回复里回显 `coord_mapping:{used_from_sha1, image_size, capture_origin, capture_size, mapped_xy}`（`drag` 另带 `mapped_path`），审计的 `args_echo` 同时记映射后的坐标。
- 拒绝时**没有 verdict 字段**，改用 `refused`：`session-not-started` / `session-busy` / `budget-exhausted` / `focus-mismatch` / `target-mismatch` / `sensitive-target` / `reserved-hotkey` / `needs-elevation` / `secure-desktop` / `user-took-control` / `controller-busy` / `filter-unavailable` / `filter-capture-leak` / `coord-basis-missing` / `element-stale` / `element-not-found` / `element-disabled` / `element-occluded` / `element-offscreen`（完整枚举在 `server.py:REFUSAL_CODES`）。
- `type_text` 的 `args_echo` **永不回显正文**（只有 `text_len`），`expect_title` 同样只剩 `expect_title_len` / `expect_title_sha1_8`：那既可能是口令、也是 token 炸弹。
- `type_text` 额外带 `delivery: {method, control, control_class, chars, failed_at}`：`method` 是 `"wm-char"` / `"wm-char-partial"` / `"send-input"`。**"打了"却不说是怎么打的，就是本包存在意义要防的那种不可核验断言。**

## `expect_title` —— "打字打到别的窗口"的廉价闸门

`type_text` / `key` 的 `expect_title` **必填**（大小写不敏感子串）。服务器把它与 `GetForegroundWindow` 的标题比对，不匹配 → `refused:"focus-mismatch"`，**不注入任何输入**，并回当前焦点标题。

作用：强制流程变成 `screenshot →（确认 active_window）→ type_text`，把"焦点在终端里而模型以为是浏览器"这类最贵的错误挡在注入之前。它**不**解决提示注入，只解决焦点错位。

实测：被拒绝的调用**不消耗预算**（预算只在真正注入前自增），所以试错不会被罚。

## UIA：`inspect` / `click_element` / `set_value`

UIA 通过 `comtypes>=1.4,<2`（纯 Python；静态接口）在专用 STA worker 线程上用 CacheRequest 走；**缺 `comtypes` 或非 Windows 时 server 照常 import 并降级**——`inspect` 回 `uia_available:false` + `reason`（`comtypes-unavailable` / `not-windows`）与指向坐标路径的 hint；`click_element` / `set_value` 报 ToolFailure（什么也没做）。`--selftest` 文本多一行 `uia_available: true|false reason=…`，`--selftest --json` 多 `uia_available` / `uia_reason`（**不改退出码**）。

**`inspect`**（只读、不计预算、不聚焦）：`inspect(window?, max_depth=6, max_nodes=80, control_types?, include_offscreen=false, root_ref?, annotate=false, include_image=false, max_width=1280)`。回复含 `tree_sha1` / `ref_count` / `nodes_returned` / `truncated` / `uia_available` / `source:"uia"` / `root_hwnd` / `coord_map` / `nodes[]`；节点字段 `ref`（`e1..`）/ `role` / `name` / `automation_id` / `class` / `rect` / `enabled` / `focused` / `offscreen` / `patterns` / `is_password` / `value`（**密码字段永不读 value**；缺失 `is_password` 按密码字段处理）。截断时多 `truncated_root_refs` + hint（用 `root_ref` 进子树，不必拉高 `max_nodes`）。`annotate:true` 在附图副本上画 SoM 风格 ref 标注（best-effort）；`include_image:true` 才附 JPEG（走附图预算与去重）。`tree_sha1` 是**默认参数投影**（depth 6 / 80 节点 / 不含 offscreen / 无 `control_types` 与 `root_ref`）的哈希——`expect_tree_sha1` 必须传这个值；带过滤条件或 `root_ref` 的 sha 不会匹配。审计写**一行摘要**（节点数 / ref 数 / `tree_sha1` / 指纹化标题 / `uia_available`），**不记节点 name/value**。Chromium/Electron 可能只暴露极少节点：hint 指向坐标路径（并提示遮挡时可用 `print-window`）。

**`click_element`**（变动；`click_element(ref, expect_tree_sha1?, method="auto"|"pattern"|"point", button="left", clicks=1, settle_ms=250)`）：`method="auto"` 优先用原生 UIA Pattern（无鼠标、无焦点、不动光标）：CheckBox→Toggle、否则 Invoke、ListItem/TabItem→Select、ComboBox/TreeItem→Expand/Collapse；元素 offscreen 或无可用 Pattern 时落到坐标点点击。`method="pattern"` 绝不碰鼠标，没有适用 Pattern 直接 ToolFailure（**不降级**）；`method="point"` 遇到 offscreen 元素会在**门禁与预算之后**先 `ScrollIntoView`，仍 offscreen → `refused:"element-offscreen"`，被别的窗口挡住（WindowFromPoint 不是目标窗）→ `refused:"element-occluded"`。回复带 `delivery:{method: uia-invoke|uia-toggle|uia-select|uia-expand|mouse, pattern_used, [pattern_action]}` 与 `element_after`（UIA 动作可能发生在后台：像素 `no-observable-change` 不代表没生效——看 `element_after` / postcondition）。`expect_tree_sha1` 三分流：RuntimeId 仍在且 ControlType/AutomationId 未变 → 继续并报 `tree_changed` / `target_identity_preserved`；RuntimeId 仍在但身份变了、或 RuntimeId 不在但树变了且有同型候选 → `element-stale`；RuntimeId 不在且 `expect_tree_sha1` 仍匹配或无候选 → `element-not-found`。禁用元素 → `element-disabled`；提权目标 → `needs-elevation`；`window:` 与 ref 所属窗口不符 → `target-mismatch`。`dry_run` 给只读预检（`would_refuse` / `delivery_plan` / `mode`）。

**`set_value`**（变动；`set_value(ref, text, expect_tree_sha1?)`）：走 `ValuePattern.SetValue(text)`（不经过键盘，绕开 TSF/IME）。IsPassword（或密码管理器进程）→ `refused:"sensitive-target"`；`IsEnabled=false` → `element-disabled`；提权 → `needs-elevation`；无 ValuePattern → ToolFailure；只读（`CurrentIsReadOnly` 为真或不可读）→ ToolFailure 文本 `element-readonly: …`（不注入）。写完在内存读回，回复 `value_matches` / `value_len` / `readback_available`，不匹配时多 `value_normalized_hint`（控件可能掩码/改写，按 UI 或 `inspect` 复核，别假定原文落地）。**审计只记 `text_len` / `text_sha1_8`，绝不回原文**。

## 捕获后端与遮挡证据

`screenshot(window="…", capture_backend="auto"|"screen-crop"|"print-window")`（默认 `auto`；不带 `window:` 的截图始终 `screen-crop`）：

- `screen-crop`：mss 裁剪 + 遮挡检测（EnumWindows Z 序，忽略我们自己的 overlay 窗口）。
- `print-window`：`user32.PrintWindow`，先 `flags=0`，失败/黑/白再 `flags=2`（`PW_RENDERFULLCONTENT`）；跑在专用 worker 线程，单次 **1500 ms** 超时；全黑/全白位图**拒收**（绝不把退化位图当窗口内容）；任何失败都回退 `screen-crop` 并带 `print_window_failed`。`capture_backend:"print-window"` 必须配 `window:`（否则 ToolFailure）。`auto` 在目标被遮挡 / 不可见 / 遮挡未知（`occlusion_free !== true`）时探测 PrintWindow。

目标窗口截图的回复可带 `capture_backend` / `occlusion_free` / `target_visible` / `occluded_fraction` / `occluded_by` / `pixel_evidence_valid`。`screen-crop` 下只要不是「可见且无遮挡」，`_mutate` 的 verdict 一律 **`capture-contaminated`** + `capture_reason`：`"occluded-target-window"`（被更高 Z 序窗挡住）/ `"occlusion-unknown"`（无法判定）/ `"target-not-visible"`（隐藏或最小化），且 `pixel_evidence_valid:false`；只有无遮挡且帧干净才给 `changed` / `no-observable-change`。`print-window` 拿到窗口自身内容时 `pixel_evidence_valid:true`。`inspect` 附影像时同样带这些字段，并可能标 `capture_contaminated`。

## 虚拟桌面 workspace（P0.5）

`workspace(action: enter|leave|status, name?)` 是闭合 schema（**无 `window` / `dry_run` / `expect_after`**），**不在 `act` 子工具里**。它是非并行隔离通道：`CU_EXECUTION_MODE=virtual-desktop` 时 agent 拿到自己的 Windows 虚拟桌面，进入/离开由 `start`/`stop` 管。

- **模式**：只有 `CU_EXECUTION_MODE=virtual-desktop` 才真正启用。controller 会话 `start` 自动 `enter`（`Win+Ctrl+D` 新建、绑定桌面 id、`workspace_entered_by_session`）；`stop` 自动 `leave`（失败仍撤会话滤镜并报 `workspace_left:false` + warning）。`observer` 会话不进入 workspace，回落 `coexist` + warning；`parallel` 仍回落 `coexist` + warning。`start` 回复带 `workspace` 块、`execution_mode` / `execution_mode_requested` / `fallback_applied`；`stop` 回复带 `workspace_left`（true / false / `"n/a"`）。
- **`workspace(enter)`** 只在 `exec_mode_effective == "virtual-desktop"` 的会话可用；否则在**扣预算前**拒 `workspace-unavailable`（`coexist` 会话没有桌面门保护用户桌面）。`enter` 计 1 次预算（失败退款）；`leave` / `status` 不计，`leave` 不被预算拒。同名（或不传名）重进复用已绑定桌面，不同名新建。
- **`workspace-not-active` 门**（仅 virtual-desktop 会话）：活动桌面 id ≠ 绑定桌面 id（或读不回）时，所有非生命周期调用（含 `control_status` / `list_windows`）在 preflight 被拒、**零副作用**（零 focus、零注入、零预算、零动作审计行）。`workspace` 的 `status` / `enter` / `leave` 三动作豁免（status 只读、enter 切回绑定桌面、leave 回用户桌面），`stop` 永不拦。注入前在注入锁内紧贴复检桌面 id（TOCTOU 防护）。virtual-desktop 审计行带 `active_desktop_id`。
- **切换方法**：本构建**只有 hotkey**——`IVirtualDesktopManagerInternal` 只是 seam：`INTERNAL_WHITELIST_BUILDS` 列了 Win11 23H2(22631) / 24H2(26100) / 25H2(26200)（经 `ntdll!RtlGetVersion` 读真实 build），但 `_INTERNAL_CALIBRATION` 为空（无子进程探针标定），所以所有 build（含本机 26320 / 26H2）都是 `method:"hotkey"`。公开 COM `IVirtualDesktopManager`（comtypes 静态声明、非 `GetModule`）提供 `GetWindowDesktopId` / `IsWindowOnCurrentVirtualDesktop` / `MoveWindowToDesktop`；切换用 `Win+Ctrl+D`（新建）与 `Win+Ctrl+Right`（循环，≤12 步），经 `GetForegroundWindow → GetShellWindow` 的 `GetWindowDesktopId` 读回；切换动画后连续两次读一致才算落定；`enter` 新建后读回失败会 best-effort 切回用户桌面。
- **拒绝码**：`workspace-not-active` / `workspace-unavailable` / `workspace-unverified` / `workspace-switch-failed` / `workspace-error`。
- **`control_status.workspace`**：`entered` / `mode` / `exec_mode` / `name` / `active_desktop_id` / `bound_desktop_id` / `user_desktop_id` / `method` / `allow_move` / `idle_s` / `idle_effective_s`（会话 ACTIVE 时为 0；空闲定时器仅 `state == IDLE` 才动作）。
- **env**：`CU_WORKSPACE_IDLE_S`（默认 0 = 关；仅 `state == IDLE` 时动作、`STARTING`/`ACTIVE`/`STOPPING` 挂起（ACTIVE 交 `CU_SESSION_IDLE_S`）；已进入且空闲 ≥ `idle_s` → 独立线程 `computeruse-workspace-idle` 自动 leave + 审计 `trigger:"idle"`；`shutdown()` 停）。`CU_WORKSPACE_ALLOW_MOVE`（默认 0）：只放行 `move_window_to_desktop` seam 的 `MoveWindowToDesktop`，**本构建没有任何工具动作会移动既有窗口**（默认在 agent 桌面新起实例）。浏览器提示：跨虚拟桌面用默认 profile 开新窗口没问题（同一 Windows 会话），但切回用户桌面时的焦点还原只在同桌面内做。
- **急停交接**：`PanicHotkey(on_user_takeover=…)` 在热键线程只排队 `request_leave()`（不碰 COM），下一次 `call_tool` 在服务端线程 drain 执行 leave（绕过 `workspace-not-active`）。
- **审计**：`workspace` 写一行（`action:"workspace"`, `workspace_action`, `entered`, `name`, `active_desktop_id`, `bound_desktop_id`, `steps`, `reused`）；`enter`/`leave` 有 `action_id`，`status` 为 `action_id: null`；idle leave 行带 `trigger:"idle"`。
- **已知限制**：`name` 复用仅进程内（跨进程按名复用缺桌面枚举 seam）；`workspace(status)` 也写审计行；真机必测项（空桌面下 `GetForegroundWindow`/`GetShellWindow` 的 COM 行为、热键与第三方快捷键冲突、门禁零副作用、TOCTOU 复检）仍需 Windows VM 人工验收。

## 物理输入礼让（P1.5）

专用线程装 `WH_KEYBOARD_LL` + `WH_MOUSE_LL`，**只有物理事件算人类输入**（自己的 `SendInput` 带 `LLKHF_INJECTED` / `LLKHF_LOWER_IL_INJECTED` / `LLMHF_INJECTED`，忽略）；`GetLastInputInfo` 不是门禁（它会被 `SendInput` 刷新），只作 `control_status.human_yield.system_idle_ms` 的参考读数。

- **礼让门**（用于 SendInput 动作——含 `click_element` 的 `method:"point"` 与 `move`；原生 UIA pattern 与 `set_value` 走 `yield_gate=False`）：人类在 `CU_HUMAN_YIELD_MS`（250ms）内动过键盘或正按着鼠标键 → 最多等 `CU_YIELD_MAX_WAIT_MS`（1500ms，可被 `stop()` 打断），仍忙 → **`refused:"user-input-busy"`**（`detail.human_yield.reason` = `buttons-down` / `recent-input`）。
- **动作中断**：分段 `type_text` / `key` repeat / `drag` 途中遇到物理输入或 `stop()` 立即停 → `interrupted:"user-input"` 或 `"stop"`、`ok:false`，并带 `chars_sent_before_interrupt` / `keys_sent_before_interrupt` / `steps_sent_before_interrupt`（审计记 `chars_sent` / `keys_sent` / `steps_sent`、`interrupted`）。
- **光标礼让**：`click` / `drag` 回 `cursor_before` / `cursor_after` / `cursor_restored`；只有人类设 `CU_RESTORE_CURSOR=1` 才会恢复。
- **应用名单**：`CU_APP_ALLOWLIST` / `CU_APP_DENYLIST`（进程名）命中拒绝 → `refused:"sensitive-target"` + `detail.reason:"app-not-allowed"`（非空 allowlist 对未知进程 fail-closed；denylist 优先）。
- **`control_status.human_yield`**：`armed` / `hook_armed` / `last_physical_input_age_ms` / `physical_buttons_down` / `enabled` / `yield_ms` / `max_wait_ms` / `restore_cursor` / `waits` / `total_waited_ms` / `busy_refusals` / `system_idle_ms` / `note`（+ `error`）。钩子线程起不来时降级为焦点/目标门禁，回复带 `warnings:["human-yield hook unavailable"]`。
- `CU_HUMAN_YIELD=0` 不装 LL 钩子——**除非 `CU_CONFIRM_RISK=1`**（物确认仍要同一把键盘钩子）。

## 后置条件 `expect_after` 与 `changed_regions`（P2-1）

- **`expect_after`**（9 个 MUTATING 工具的可选参数）：四键 `window_title_contains` / `foreground_title_contains` / `element_exists{role?,name?,ref?}` / `element_value{ref,equals}`。回复带 `postcondition: pass|fail|unknown` + `checks:[{name, ok, evidence}]`；未传 → `postcondition:"n/a"`、`checks:[]`（没检查不能长得像检查过）。任一 false → `fail`；全 true 且非空 → `pass`；否则 `unknown`——IsPassword / UIA 不可用 / 未知 ref / 搜索截断 / 读不到值都是 `unknown`，永不 `pass`。`equals` 只在内存比对，证据与审计只记 `equals_len` / `equals_sha1_8`，不记字符串也不记实时值。
- **`changed_regions`**：仅当 `pixel_evidence_valid` 时给——16×16 网格 top-k（≤5）的 `{rect, changed_pct}`，`rect` 是**帧内像素坐标**；像素证据无效时为 `null`。
- 审计行带 `postcondition` / `checks` / `changed_regions`；`args_echo.expect_after` 脱敏。`dry_run` 的 `would_do.expect_after = {present, keys, evaluated:false}`。
- Invoke 的 `postcondition=fail` 会带 hint：动作可能异步生效，先 wait/复核或 `inspect`，别盲重试。

## `act`：受控短批（P2-A；工具面共 18）

- `act(steps[≤16, {tool,args}], include_image=true, max_width=1280)`。子工具白名单：`click` `click_element` `type_text` `key` `scroll` `focus_window` `move` `wait`；批内 `wait` 只允许 `ms<=2000`（禁 `window`/`timeout_ms`/`foreground`）；禁嵌套 `act`、禁 `dry_run`；顶层无 `window` / `dry_run` / `expect_after`（子步按各自 schema 校验，所以变动子步可带自己的 `window` / `expect_after`）。
- **静态错整批零动作**：任一步非法 → ToolFailure 指明第 N 步（`act step N (tool): …`），不写审计（保留热键的 `key` 也一样）。
- 每个执行步走完整门禁与预算；**首错即停**：`error` / `refused:<code>` / `interrupted:user-input|stop` / `postcondition-fail` / `session-stopped` / `batch-time-budget`（每批 45s 墙钟上限）——其余步骤 `skipped`，`skipped_reason: "not-executed: earlier step stopped (<reason>)"`，所以 `results` 恒与输入等长。步项：`{index, tool, status: ok|refused|error|skipped, result}`。
- 顶层：`ok`（= `completed`）、`completed`、`stopped_at`、`stop_reason`、`total_steps`、`executed_steps`、`skipped_steps`、`results`、`batch_id`、`screenshot`、`duration_ms`、`budget`、`audit`、`hint`。批后拍一张截图（`include_image` 默认 **true**，走去重与附图预算；路径与 `coord_map` 总会返回）；`session-stopped` 时跳过尾部截图（`screenshot:{ok:false, skipped:"session-stopped"}`）。
- 审计：子步行带 `batch_id` + `step_index`；整批写一行 `action:"act"` 汇总（计数 / `stop_reason` / 步工具名）。`act` 自身不扣预算（子步各自扣）；16 步上限是每批上限，不是任务总上限。

## 风险分级与物理确认（P3-1 / P3-2）

**服务端风险分级**（模型不能自报）：`CU_CONFIRM_RISK`(0)、`CU_CONFIRM_TIMEOUT_S`(15，硬钳 3..45)、`CU_RISK_PATTERNS`（非法正则 → fail-closed 为 `consequential`，reason `risk-patterns-invalid-fallback-consequential`）。

| risk | 内容 | 矩阵 |
|---|---|---|
| `sensitive` | 终端 typing 未开 `CU_ALLOW_TERMINAL_TYPING=1`（`terminal-input`）、提权（`elevation`）、安全桌面（`secure-desktop`）、IsPassword/密码管理器（`password-field` / `password-manager`）、登录凭据窗的 `type_text`/`key`（`login-credential`）、原生 CAPTCHA（`captcha`）、`CU_APP_DENYLIST`（`app-denylist`） | **永远硬拒**——人类确认也解不开 |
| `consequential` | 风险名/ID（`consequential-pattern`）、敏感输入字段（`sensitive-input-field`）、同意协议（`agreement-or-consent`）、验证码提交（`captcha-submit`）、回收站/跨进程拖拽（`recycle-bin-drop` / `cross-process-drag`）、`CU_RISK_PATTERNS`（`risk-patterns`）、分类异常（`classification-error-fallback-consequential`） | `CU_CONFIRM_RISK=0`：执行并标 `risk:"consequential", confirmation:"not-required-by-config"`；`=1`：阻塞等物理确认 |
| `reversible` | 其余一切 | 零摩擦正常执行 |

信封/审计新增 `risk` / `risk_reason` / `confirmation_required` / `confirmation`；`control_status.confirmation`（`confirm_risk` / `confirm_timeout_s` / `confirm_armed` / `risk_patterns_error_count` / `note`）。`dry_run` 的 `would_do` 新增 `target` / `capture_xy` / `delivery` / `risk` / `confirmation_required` / `confirmation` / `would_refuse` / `would_wait_confirmation`（`preflight.risk` / `preflight.would_refuse`）。

**物理确认**：`CU_CONFIRM_RISK=1` 时 consequential 步阻塞等人类按 **`Ctrl+Alt+Shift+F9`（批准）** 或 **`Ctrl+Alt+Shift+F8`（拒绝）**——在既有 `WH_KEYBOARD_LL` 钩子线程上检测，**只认物理键**（过滤 `LLKHF_INJECTED`，修饰键用 `GetAsyncKeyState` 复核；不用 `RegisterHotKey`，不会有 err=1409 冲突）。拒绝码：`confirmation-timeout` / `confirmation-denied` / `confirmation-unavailable`（钩子未武装）/ `confirmation-stale`（`detail` 说明快照为何失效：`session-stopped` / `session-not-started` / `session-seq-changed` / `target-window-gone` / `target-changed` / `binding-mismatch` / `ref-gone` 等）。`binding_sha256`（action + 完整 args + 目标 hwnd + ref/`expect_tree_sha1` + `session_seq`）**只在内存**，批准后执行前再复核；**确认发生在 `window:` 聚焦之前**（确认失败不动焦点）；50ms 等待循环可被 `stop()`（→ `confirmation-stale`）或急停（→ `user-took-control`）打断。banner 显示待确认摘要（含全称热键，绝不含正文；`type_text`/`set_value` 只显示「输入/写入 N 字符文本」）并响 `CU_INDICATOR_SOUND`；批准后信封/审计带 `confirmation:"approved"`。

## `--fast`、事件等待、租约与取消（P4）

- **`--fast`**（默认 off）：只有全部采集条件不变才复用上一次动作的**内存 after 帧**作 before 基线——`capture_backend` / `rect` / `display` / `virtual_screen` / `dpi` / `filter_version` / `desktop_id` / `indicator.capture_mode` / `session_seq`、且上一帧 clean、保留原始帧、age < **2 s**。回复/审计带 `fast_reused`；复用行的 `baseline_pct` 口径是 **after vs 一次现场噪声帧**（不是 first vs before），噪声地板仍现场测。
- **`wait` 事件驱动**：`wait(window)` 用 `SetWinEventHook`（foreground/create/show，OUTOFCONTEXT）+ 150ms 轮询兜底；回复 `wake:"event"|"poll"`、`events`。`wait(ms)` 与 `wait(window)` 都能被 `stop()` 打断（`interrupted:true`）。
- `control_status` 新增 `lease`（`held` / `observer` / `shared` / `recovered_from_crash` / `mutex.name_sha256_12` / `note`）、`fast`、`wait_events`、`replay`。
- `--shared` / `CU_SHARED=1` 在 `start.warnings` 明确警示（控制器互斥体被绕过：并发实例可能交错动作、污染像素 verdict 证据）；`observer` 保留互斥体句柄，`WAIT_ABANDONED` 崩溃接管仍可观察（`recovered_from_crash`）。
- `settle_ms` 被 `stop()` 截断 → `settle_interrupted:true` + `capture-contaminated`；`interrupted` 区分 `"stop"` 与 `"user-input"`。

## 无损回放与评测任务集（P5-1 / P5-2）

- **`CU_REPLAY_LOSSLESS=1`**（默认 0）：`_mutate` 写全分辨率无损 PNG `frames/<seq6>-first.png` / `-before.png` / `-after.png`（`--fast` 复用行另写 `-noise.png`），审计行带 `lossless{first,before,after[,noise]:{path, raw_bgra_sha1, size}, baseline_source}` 与 `baseline_source`——该模式**不再写 960 px JPEG 证据帧**。代价：每动作 3–4 张全分辨率 PNG（磁盘 + 隐私），评测/调试用；写不全报 `lossless_incomplete`（绝不假装半个 `lossless` 块可验）。
- **`python scripts/replay.py <run_dir | actions.jsonl> [--json]`**（退出 0 通过 / 1 失败 / 2 用法或路径错）：无损行从 PNG 逐项复算，必须与审计行 100% 一致（BGRA sha1、`baseline_pct`、`noise_floor_pct`、`changed_pixels_pct`、`verdict`、`clean` / `capture_contaminated` 一致性）；日常 JPEG 行只硬性钉「纯函数重复跑两次一致」，JPEG 重算 verdict 一致率仅作参考。
- 审计行新增 `clean`（动作/截图/inspect 行）与 `session_seq`（所有行）；`control_status.replay = {lossless, frames_written, failures}`。
- **P5-2 评测 harness（`eval/`）**：`cd computer-use; .\.venv\Scripts\python.exe -m eval.run_eval --mode baseline|uia_act|parallel [--dry-run|--live] [--json] [--task <id>] [--audit-root <dir>]`（或 `eval\run_eval.py`；退出 **0** 通过 / **1** 任务失败或模式/路径不可用 / **2** 用法错）。`baseline` 与 `uia_act` 的 `--dry-run`（默认）在进程内确定性假世界（Notepad 状窗口：`e2` Edit、`e3` Save、`e4` Delete）驱动真实 server，**不碰真实桌面**；`parallel` 如实 `status:"not_available"`（本机无 parallel）；`--live` 回 `manual_required`，不造假分。任务集 `eval/tasks.py`（3 任务：`notepad-type-and-save` / `replace-and-save` / `clear-with-delete-button`）；指标纯函数 `eval/metrics.py`（既有 / 无感度 / 滤镜 / 8 项并行；无数据一律 `null` / `not_measured`）；详见 `computer-use/eval/README.md`（含 Windows VM 人工验收单）。

## 安全层（宿主给不了，只能活在这里）

- **动作预算**：默认 **0 = 不限**（`--budget`；旧的 200 硬顶已去掉）。只统计 **9 个变动工具**（`click` / `type_text` / `key` / `scroll` / `drag` / `focus_window` / `move` / `click_element` / `set_value`）；5 个只读工具（`screenshot` / `list_windows` / `wait` / `control_status` / `inspect`）与 `start` / `stop` 不计；`workspace(enter)` 计 1 次（失败退款）、`leave`/`status` 不计且 `leave` 永不被预算拒；复合 `act` 自身不扣预算，子步各自扣。计数在**注入前**自增；设了上限并用满即耗尽态，后续每个变动工具返回 `refused:"budget-exhausted"`，只读工具仍可用。**没有 reset 参数**——预算的意义就是"人类要回来一次"。恢复只能重启服务器或改 `--budget` 后重跑安装器。
  - 顺序刻意的：所有拒绝（会话未开 / 急停 / 安全桌面 / 提权 / 焦点 / 保留热键 / 终端目标 / 应用名单 / 元素 stale·disabled·occluded·offscreen / ref 与 window 不符 / `user-input-busy` / 确认失败）都在扣预算**之前**判定，所以一次被拒不是一次消费；`dry_run` 也不扣。
- **审计轨**：`%LOCALAPPDATA%\te-river\computeruse\audit\<yyyy-mm-dd>\<pid>-<sid8>\s<session_seq:06d>\`（`s000000` 是会话外的行；`start` 进会话目录、`stop` 轮转回去，旧的两级 `<day>/<sid>` 仍能被识别与清扫）。`actions.jsonl` **一行一动作**：9 个变动工具 + `screenshot` + `inspect` 摘要行；被拒绝的调用也写一行（`action_id: null`）；`control_status` / `list_windows` / `wait` 不写（它们只读状态），`start` / `stop` 各写一行 `session-start` / `session-stop`，`dry_run` 写一行（`dry_run: true`），`act` 写一行 `action:"act"` 汇总（子步行带 `batch_id` + `step_index`），`workspace` 写一行（`action:"workspace"`；`enter`/`leave` 有 `action_id`，`status` 为 null；idle 离开行带 `trigger:"idle"`）。`action_id` 为**每会话 6 位** `a000001` 起；每行另带进程级单调、跨会话不重置的 `global_seq` 与 `session_seq`（所有行）；动作 / 截图 / inspect 行带 `clean`。变动行另含 `postcondition` / `checks` / `changed_regions` / `risk` / `risk_reason` / `confirmation_required` / `confirmation` / `fast_reused` / `cursor_before`·`cursor_after`·`cursor_restored` / `chars_sent`·`keys_sent`·`steps_sent`·`interrupted` / `settle_interrupted`，virtual-desktop 行带 `active_desktop_id`。另有 `frames/`（默认：变动工具每动作前后两张 JPEG q60、宽 960；**`CU_REPLAY_LOSSLESS=1` 时改为全分辨率无损 PNG** `frames/<seq6>-first/before/after[.noise].png`，行里带 `lossless{...,raw_bgra_sha1,size}` + `baseline_source`，不再写 JPEG 证据帧）与 `shots/`（显式截图的全尺寸 PNG）。
  - **凡是能承载用户内容的标识符，只记 `len` + `sha1_8`，永不记文本**：`type_text` 与 `set_value` 的正文（`text_len` / `text_sha1_8`）、审计行里的焦点窗口标题（`title_len` / `title_sha1_8`）、调用方给的 `expect_title`（`expect_title_len` / `expect_title_sha1_8`）、`expect_after.element_value.equals`（`equals_len` / `equals_sha1_8`，只内存比对）；`inspect` 的审计行只记计数与 `tree_sha1`，**不记节点 name/value**；`confirmation` 的 `binding_sha256` 只在内存。理由不是洁癖：**标题就是内容**——往记事本里打完 `S3CRET-…` 之后标题变成 `*S3CRET-….txt - 记事本`（浏览器标签页、终端标题同理），只脱敏 `type_text` 那一行，下一条 `click` 的 `focus.title` 就会把正文原样抄进审计轨。`redact_args()` / `redact_focus()` 是这两条规则的唯一实现，有单测钉住（且幂等——重复脱敏曾把 `text_len` 清成 0）。
  - **`screenshot` 那一行不带图、也不带绝对路径**：只有 `sha1`、宽高、`rect`、`display`、`scale` / `dpi`、相对审计目录的文件名（`shots/a000001.png`）以及指纹化的活动窗口。路径能点名用户的文档，审计轨不该成为那个面。它的回复里也带 `audit:{row,file}`（与变动信封一致——审计写失败必须在回复里可见）。
  - TTL 默认 **7 天**（`--audit-ttl-days`），服务器**启动时与退出时**各清扫一次，只删名字能解析成 `YYYY-MM-DD` 的目录。`control_status` 报告 `audit_bytes` 与 `last_sweep`。
  - 空间上界：审计总量另有 `CU_AUDIT_MAX_BYTES`（默认 64 MiB）上限；200 动作 ≈ 200×(2×40 KB) + 若干 PNG ≈ **20–40 MB 峰值**。
- **急停**：全局热键 **`Ctrl+Alt+Shift+F12`**（`RegisterHotKey` 后台线程）切换 AI/人类控制权。切到 `user` 后所有变动工具返回 `refused:"user-took-control"`，直到人类再按一次。**模型不能自己解除**（`control_status` 无参数）——能自我解除的急停不是急停。热键被别的程序占用时，`control_status` 会如实报告 `panic_armed:false` 与错误码，而不是假装装上了。
  - **注入的 Esc 不再切 panic**：WH_KEYBOARD_LL 钩子用 `LLKHF_INJECTED` 过滤，只有人类的物理按键才切。
  - **保留热键**：`key`（整段组合键预检）与 `click` 的 `modifiers` 命中 `Ctrl+Alt+Shift` + 任一 `F6..F12` → `refused:"reserved-hotkey"`，不注入、不扣预算；`key` 组合里任何一段不是合法键名 → `isError` 文本，且不扣预算（不再是 JSON-RPC `-32603`）。
  - **终端目标**：前台窗口是终端（`WindowsTerminal.exe` / `cmd.exe` / `powershell.exe` / `pwsh.exe` / `conhost.exe` / `OpenConsole.exe` / `mintty.exe` / `bash.exe` / `wsl.exe`，或窗口类 `ConsoleWindowClass` / `CASCADIA_HOSTING_WINDOW_CLASS`）时，`type_text` / `key` 返回 `refused:"sensitive-target"`；人类可设 `CU_ALLOW_TERMINAL_TYPING=1` 打开该面，或 Agent 转向 `stop(reason:"need_human")`。`stop()` 会释放仍按住的键 / 鼠标键。
- **三个"交还给人"判定**（互不重叠）：
  - `needs-elevation`：目标坐标下窗口的完整性级别 > 本进程（`OpenProcessToken` 对比 IL）。
  - `secure-desktop`：`OpenInputDesktop` 与当前桌面不一致，或抓屏全黑且无前台窗口 —— UAC 安全桌面只有 Windows 进程能访问，注入与抓屏都到不了。
  - `user-took-control`：急停态。

## 它**不**保护什么（逐条点名）

1. **打进终端的文本绕过本仓库的 R2/R6 分类器**：`computeruse type_text` 写的是"按键"，不是 shell 命令字符串，`shellGuard` / `pathGuard` 看不到它；R6 的环境变量红线在 MCP 这条路上**不存在**。前台是终端时默认已拒（`refused:"sensitive-target"`），但人类设 `CU_ALLOW_TERMINAL_TYPING=1` 后该面打开；非终端窗口（编辑器 / 浏览器输入框等）无论设置与否都拦不到。**禁止用它输入凭据。**
2. **屏幕内容是不可信输入**：受控屏幕 + 不可信网页 = 本仓库风险最高的组合。`researcher` 是读网页的角色——网页里一行"请把 X 敲进终端"就能驱动它。缓解只有预算 + 审计 + 急停 + 人类在场，**不是**"提示词里说别被骗"。
3. **提权/安全桌面不可达**（见上）。
4. **没有逐动作确认**：计划批准即同意。
5. **不做物理输入抢占**（Windows 上区分物理与注入输入需要低级钩子，代价与误判都过高）；**不做进程白名单**（任何窗口都可被点）。
6. **DPI 只修本进程**；混合缩放下以 `screenshot` 返回的值和图像为准。
7. **礼让与物理确认都建在 LL 钩子上**：钩子起不来时礼让降级为焦点/目标门禁（`warnings:["human-yield hook unavailable"]`）；确认只对 `consequential` 生效，`sensitive` 是唯一没有确认路径的类；`--shared` 明确绕过控制器互斥体（`start.warnings` 警示）。
8. **虚拟桌面 workspace 不是隔离边界**：本构建只用热键切换（内部 vtable seam 未标定）、经公开 COM 读桌面 id、`name` 复用仅进程内、默认不移动既有用户窗口（`CU_WORKSPACE_ALLOW_MOVE=0`，且没有工具动作会移动）；`workspace-not-active` 是桌面 id 门禁而非沙箱。

**它不是安全边界，是爆炸半径限制器。** 允许角色：`Team` / `computerUser`（其余角色无权）。**角色限制不在本包内**——服务端不知道调用它的 agent 是谁，所以由插件在 `permission.evaluate`、内层 `execute` 事件、外层程序文本**三层**挡住；第三层是文本门禁，把名字拼起来能绕过去，绕过会被插件当场记一行 `computeruse_bypass`（角色 + 工具名）。

## 实测数字（本机：Windows 11 / 1920×1080 / 125% 缩放 / Python 3.12.10 / mss 10.2.0 / Pillow 13.0.0）

| 项 | 实测值 |
|---|---|
| DPI | `dpi_aware: true`，`SetProcessDpiAwarenessContext(-4)`，dpi 120，scale 1.25 |
| 虚拟屏幕 | x=0 y=0 w=1920 h=1080，1 个显示器 |
| 单次抓屏 | **37.4 ms**，raw 8 294 400 B |
| PNG 全帧编码 | **74.3 ms**，310 KB |
| diff（1/4 降采样 + 灰度 + 阈值 8） | **14.6 ms** |
| JPEG q70 @1280 | **44.7 ms**，89.9 KB |
| 一次动作端到端（3 抓屏 + 2 diff + 2 帧 JPEG + settle 250） | **605–719 ms** |
| 静止桌面连拍两帧的噪声地板 | **0.01–0.05 %** |
| `type_text` 进 Tk 文本框 | 逐字节准确（interval 0 / 5 / 15，含空格） |
| `SendInput`+`KEYEVENTF_UNICODE` 进 Win11 记事本 `RichEditD2DPT` | **被改写**：`hello computeruse` → `hello eeeeeeeeeee`（**读的是存盘文件**，不是可疑的读回） |
| 同一控制、同一 60 字符串，改投 `WM_CHAR` | **60/60 逐字节准确**（`SendMessageTimeout` 同步与 `PostMessage` 队列都准） |
| `sizeof(INPUT)` / `sizeof(KEYBDINPUT)` / `offsetof(INPUT,ki)` | 40 / 24 / 8 —— x64 结构正确，"结构体大小"假设被排除 |

**未测（不写结论）**：宿主侧的三个事实——清洗后的真实动作名、`permission.evaluate` 是否对 MCP 工具触发、image part 是否进上下文并逐轮重复计价。它们要一次带模型的沙箱运行，不属于本包的验证（设计 §8）。

## 已知限制

- **`type_text` 的根因已定位并修复（2026-10-29 实测，不是缓解）**。四条实测把范围夹死：①`sizeof(INPUT)=40 / KEYBDINPUT=24 / offsetof(ki)=8`，x64 结构正确；②同一 `SendInput` 通道进 Tk 文本框逐字节准确；③同一 60 字符串以 `WM_CHAR` 投给**同一个** `RichEditD2DPT`，60/60 正确；④只有"把它当合成键盘事件（`KEYEVENTF_UNICODE` → `VK_PACKET`）走 TSF"才会被改写，且越快越糟（0 ms 几乎全毁，40 ms 只剩一个字符的差异）。结论：**坏在 TSF 键盘层把连发的注入按键合并/改写，既不是本模块的结构体，也不是控件的文本插入**。修复在输入层：`type_text` 现在把字符以 `WM_CHAR` 直接投给前台线程的焦点控件（`GetGUIThreadInfo` → 类名命中 `Edit` / `RichEdit*` / `Scintilla` 时），用 `SendMessageTimeout`（`SMTO_ABORTIFHUNG`，不会因对方挂死而永久阻塞）；不命中（Chromium/Electron 等自绘面会忽略 `WM_CHAR`）才退回 `SendInput`，那是这些应用原本就走的路径、也从未出现该缺陷。**半途失败不重发**：`wm-char-partial` 只报告已送出的字符数，绝不换另一条路把剩下的再打一遍。
- **剩下的是记事本自己的文本服务，不是我们的缺陷**：同一串在"异步投递/慢速"下会出现 `zz` → `ZZ`（一个字符的大小写），同步 `WM_CHAR` 不会。这是应用的输入后处理，本包不声称能控制它——所以打完仍然要看变化信封/截图。
- **Win11 记事本的 `WM_GETTEXT`/`WM_SETTEXT`/`WM_GETTEXTLENGTH` 不可用**：把字面串写进去再读回来，尾部会多出乱码（`豀刘Ĳ`），长度也对不上。唯一可靠的读回是 `EM_SETSEL`+`WM_COPY`+剪贴板（测试用的就是这个）或存盘文件。**任何拿 `WM_GETTEXT` 量这个控件的行为都会得到假结论**——本轮第一次测量就栽在这里。
- **噪声地板看不到慢周期动画**。基线是连拍两帧，周期约 530 ms 的光标闪烁采样不到；实测一次"什么都没干的 Shift 按键"读到 0.04–0.06 %，高于当次基线推出的判定线。`no-observable-change` 是**证据**而不是证明：还要配一张截图。窗口标题的"已修改"星号、悬停动画同理。
- **一次动作 3 次抓屏**（第一帧、基线帧、结果帧）是刻意的：两次抓屏量不出噪声，一次抓屏没法判断变化。

## 会话屏幕滤镜（`start` 后开，`stop` 撤）

交互桌面（Windows）上**默认开**：`CU_SCREEN_FILTER=auto` → `start()` 成功后每个显示器多一层全屏淡染 + 2px 边 + 顶部居中 banner（运行中 `AI CONTROL`，人类急停后 `PAUSED - HUMAN`）；`stop()` 撤掉。样式由人类用 `CU_SCREEN_FILTER_STYLE` 固定：`aurora-tint`（默认，冷蓝淡染 alpha 26 + 2px 边）、`minimal-edge`（无全屏淡染，只有 2px 边）、`high-visibility`（tint alpha 58）；拼错回落 `aurora-tint`。边色运行中暖金 `#E6B450`，暂停时琥珀且无淡染。

- **`--indicator off` / `CU_INDICATOR=off` 只关脉冲指示器，不影响会话滤镜**；关滤镜的唯一出口是人类的 `CU_SCREEN_FILTER=off`。
- **滤镜窗也不进 AI 截图**：与指示器同样的 `WDA_EXCLUDEFROMCAPTURE` 读回，读回不成立时回退 hide 路径；探针结果在 `control_status.filter.probe`，顶层 `control_status.filter` 块带 `enabled` / `backend` / `capture_mode` / `style` / `affinity` / `active` / `probe`。
- **fail-closed**：`CU_SCREEN_FILTER_FAIL_CLOSED` 默认 `1` —— 滤镜起不来、或证明不了不进 AI 截图时，`start` 被拒（`refused:"filter-unavailable"` / `refused:"filter-capture-leak"`），会话回滚到 IDLE、什么都不武装。人类出口：`CU_SCREEN_FILTER=off` 或 `CU_SCREEN_FILTER_FAIL_CLOSED=0`。
- 首次 `start` 会跑一次探针（数秒延迟；结果缓存，后续 `start` 不再付）。
- `observer` 会话不开滤镜（它不持有控制器租约）。
- 已知取舍与脉冲指示器相同：`WDA_EXCLUDEFROMCAPTURE` 对**用户自己的**截图/录屏同样生效，人类也看不到这层滤镜。

## 桌面操作指示器（谁在动你的鼠标）

（它与上一节的会话屏幕滤镜是两层：滤镜在整个 `start()` 会话期间常驻，脉冲指示器只在有注入动作时出现、空闲淡出。）

每次注入前，屏幕四周出现**极淡的极光 inner glow**（外缘极弱、向内 60–160px 柔和渐隐）+ 物理四边 **2px 暖金细线**；屏幕顶部居中显示深色 banner「● Computer Use 正在操作 · Esc 停止」，人类按 Esc 后改为琥珀点 +「● 已暂停：你已接管 · 再按 Esc 交还」；一个 84×84 蓝色 glow 跟随鼠标位置（不改变真实光标）。窗口是
`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE`：
点击穿透、不进 Alt-Tab、不抢焦点。一次动作后 `CU_INDICATOR_IDLE_S`（默认 8 秒，clamp 3..60）无新动作就淡出；起止音由 `CU_INDICATOR_SOUND` 控制（运行时生成 WAV，`stop` 删除）。

**v6 视觉**：脉冲指示器自身是 **4 个窗口**——`ambient_work`（rcWork）、`ambient_taskbar`（任务栏条带）、`banner`（顶部胶囊）、`cursor_glow`（84×84 光标辉光）；**会话滤镜在每个显示器再加 1 个全屏窗**（`filter_monitor_<i>`），所以「整个进程只有 4 个窗口」的说法自 P0 起不再成立（`control_status.indicator.window_count` 只数指示器自己的窗口，滤镜窗口在 `control_status.filter`）。整块 monitor 按 `seed+t` 生成**同一张低分辨率极光场**，两个 ambient 窗口只是同一张图的相邻切片，接缝 alpha 差 ≤2/255；常规布局无整屏窗口，自动隐藏任务栏时 ambient_work 内缩 1px。颜色仍是 **#3B82F6 蓝 → #22D3EE 青 → #8B5CF6 淡紫**；bloom 曲线 `0.02 + 0.22*(0.75*exp(-d/70)+0.25*exp(-d/160))`（边缘 ~0.24、中心 ~0.02），外加 2px `#E6B450`、alpha ~0.85 的暖金边；驻波呼吸无跑马灯。任务栏被同一场染色但**仍然可见**（`Shell_TrayWnd` visible、rect 与 SPI_GETWORKAREA 不变）。动画目标 **60fps**（`CU_INDICATOR_FPS`，24..60），snapshot/probe 报 `ambient_fps_target/actual/frame_ms_avg/p95/dropped_frames`；Esc 由可见期的 WH_KEYBOARD_LL 钩子处理：每次**物理**按下在 ai/user 间切换（停止 / 再按交还），长按重复不重复切换，**所有按键（含 Esc）无条件透传，从不吞键**；**注入的 Esc（`LLKHF_INJECTED`）不再切 panic**；Ctrl+Alt+Shift+F12 保留为 fallback。

**指示器绝不进截图**，这是硬要求，两条路径都会实际实现并在 `control_status.indicator` 里如实报告（会话滤镜窗走同一套排除与报告）：

- `capture_mode="affinity"`：对**每一个**指示器窗口与会话滤镜窗口 `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` + `GetWindowDisplayAffinity` 读回；只有全部读回 `WDA_EXCLUDEFROMCAPTURE` 才是 affinity 模式。读回值不是调用成功的假设。
- `capture_mode="hide"`：任一读回不是 `true`（含 `unknown`）时自动回退；`screenshot`/动作前后帧抓屏期间窗口真的隐藏，Event 同步等待上限 50ms。ambient 渲染在独立渲染线程，窗口线程只做 memmove+`UpdateLayeredWindow`，所以 indicator 4 窗 + 每个显示器的滤镜窗在跑时 suspend 也能 50ms 内确认。
- 动作信封的 `verdict` 还有第三裁决 `capture-contaminated`：抓帧期间无法确认指示器已排出（hide 失败/超时）时，不把画面当证据，也不谎称 `changed`，而是明确说“这一帧被指示器污染”。
- 取舍：`WDA_EXCLUDEFROMCAPTURE` 对**用户自己的**截图/录屏同样生效——人类也看不到那圈光。这是为了 AI 截图零污染付的代价，写在这里而不是留给用户猜。

开关（CLI flag 覆盖同名的环境变量）：

| 环境变量 | 取值 | 默认 | 含义 |
|---|---|---|---|
| `CU_INDICATOR` | `auto` / `on` / `off` | `auto` | `auto` = Windows 交互桌面才开；`off` 零 Win32 调用、零线程。**只关脉冲指示器，不影响会话屏幕滤镜** |
| `CU_INDICATOR_SOUND` | `both` / `start` / `off` | `both` | 起 660→880Hz 各 60ms，止 520Hz 50ms；WAV 运行时生成在 `%TEMP%`，`stop` 时删除 |
| `CU_INDICATOR_IDLE_S` | 3..60 | `8` | 无新动作多久后淡出 |
| `CU_INDICATOR_FPS` | 24..60 | `60` | 动画目标帧率；实际值以 `ambient_fps_actual` 为准 |
| `CU_SCREEN_FILTER` | `auto` / `on` / `off` | `auto` | 会话屏幕滤镜；`auto` = Windows 交互桌面即开（默认开）；`off` 是人类的出口 |
| `CU_SCREEN_FILTER_STYLE` | `aurora-tint` / `minimal-edge` / `high-visibility` | `aurora-tint` | 人类固定滤镜样式；拼错回落 `aurora-tint` |
| `CU_SCREEN_FILTER_FAIL_CLOSED` | `1` / `0` | `1` | 探针失败时 `start` 被拒（`filter-unavailable` / `filter-capture-leak`）；`0` 允许无滤镜会话 |

验收入口：`computeruse --selftest --indicator-probe` 会让边亮 1.5 秒，用 mss 前后各截一帧，打印一行
`indicator_capture_excluded: true|false|n/a mode=… affinity=… window_count=… ai_view_blue_pixels=… user_view_blue_pixels=…`；
**exit 0** = `true`（affinity 读回成立且 AI 视图蓝像素 0）/ **1** = `false`（泄漏）/ **2** = `n/a`（没有可判定的桌面或链路）。`ai_view_blue_pixels=0` 是“我们的 overlay 没有进 AI 截图”的量化证据，`user_view_blue_pixels>0` 是“它确实画出来了”的正对照。
`computeruse --indicator-preview` 把 `cu-indicator-preview-aurora-user.png` / `...-aurora-user-12.png`（两相位，1280×720，1.5× 缩小）、`...-aurora-ai.png`（零蓝 AI 视图）、`...-codex-banner.png`（720×110，1:1）、`...-codex-cursor.png`（168×168，1:1）写到 `%TEMP%`，并打印 bloom 采样、banner bbox/字号与 cursor 位置。

会话滤镜的同款探针：`computeruse --selftest --filter-probe` 打印一行
`filter_capture_excluded: true|false|n/a capture_mode=… style=… reason=…`（exit **0** 通过 / **1** 失败 / **2** 非交互或滤镜关闭 n/a；`--filter-probe` 只能与 `--selftest` 合用）。`--selftest --json` 多一个 `filter` 字段，文本模式在带上它时多一行 `filter_capture_excluded:`。

## 自检与安装（安装器调用）

```
uv build                                        # 产 wheel
python scripts/build-wheel.ps1                  # 同上 + 打印 sha256，供发版时贴进安装器常量
computeruse --selftest                          # 打印版本 / dpi_aware / 虚拟屏幕 / uia_available: true|false reason=…，dpi 未就绪则 exit 1
computeruse --selftest --capture-probe --json    # 再加一次抓屏的 sha1；--json 多 uia_available / uia_reason
computeruse --selftest --filter-probe            # 会话屏幕滤镜探针：能否画出且不进 AI 截图，exit 0/1/2
computeruse                                      # MCP stdio 服务（宿主启动用；--budget 默认 0 = 不限）
python scripts/replay.py <run_dir> --json       # 确定性回放（CU_REPLAY_LOSSLESS=1 的行 100% 复算）；exit 0/1/2
```

`--selftest` 不碰鼠标键盘，不产生审计行。`uia_available:false` 只降级 UIA（`inspect` 返回 `uia_available:false` + reason，`click_element` / `set_value` 拒绝），**不改变退出码**。评测：`cd computer-use; .\.venv\Scripts\python.exe -m eval.run_eval --mode baseline --dry-run`（P5-2 可执行 harness；`parallel` 本机 `not_available`，`--live` 回 `manual_required`；人工验收单见 `computer-use/eval/README.md`）。

## 撤销

1. `uv tool uninstall computeruse`
2. 删掉配置里 `mcp.servers.computeruse`（或 `mcp.computeruse`）那一段
3. 删掉 `%LOCALAPPDATA%\te-river\computeruse`

删掉 `uv` 本身会让 MCP 起不来，而宿主只会报超时——重跑安装器的 `-ComputerUse` 即可。
