# Changelog

All notable changes to `@te-river/opencode-team-mode` are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versioning is semver (the 1.4.x train shipped under working labels; the
registry saw 1.5.0 as the install-script fix release).

## [Unreleased] - 2027-01-01

### Added

- **computeruse MCP 自动更新（插件侧 · `mcpAuto`）**（`src/host/v2-mcp.ts`，接线于 `src/host/v2.ts` setup 末尾）：已安装的 computeruse MCP 不再落后于最新发布——每次宿主启动（每进程一次）查 GitHub `releases`（一次 GET，newest-first）里最高的 `computeruse-v` release → 取它的资产 `computeruse_mcp-<ver>-py3-none-any.whl` 的 sha256 `digest` → 下载并**比对 digest** → `uv tool install --force`（与安装器同一 `UV_TOOL_DIR`/`UV_TOOL_BIN_DIR` 布局）→ 新 exe 由与安装器 `CU-FindExe` 相同的扫描定位（子目录优先、三种拼写；扫描落空时用条目自身路径里的版本兜底）且 `--selftest` 必须退出 0 → 经 `ctx.mcp` 的 `editor.set` 把 `command` 改指新路径（条目自带的参数保留）并 `reload()` 一次（实测 2.7.0：`set`+`get` 可靠、`update` 不生效故从不调用；实测：旧进程退出，新进程接管未在真实宿主验证；set 成功而 reload 抛 = `switched:true` + `reload_failed:true`，不是整体 `threw`）。任何失败面（digest 不符 / uv 缺失 / selftest 失败 / 安装失败 / 异常）都**保留原条目**；网络失败回落本地最新；远端==本地且条目已对则零写入。新配置键 `mcpAuto`（默认 `on`）/ `mcpAutoServerName`（默认 `computeruse`）/ `mcpReleasesDir`（默认空 = 自动：先读 env `TEAMMODE_CU_RELEASE_DIR`——安装器同名旋钮，再平台默认），注册表 59 → 62。轨迹行 `{tool:"host", step_id:"v2-mcp", event:"mcp_auto", …}`，`tm_stats` 新增「computeruse MCP 自动更新」小节（无行时点名三个真实原因：旧构建没有此功能 / 轨迹写入失败 / 统计窗口边界，不是 0）。默认实现只用 node `https`/`child_process`，**零新依赖**；`deps` 可注入 fetchJson/downloadWheel/installWheel/runSelftest/now。测试：`test-v2-adapter.mjs` group 48（21 例：注册表/纯函数/env 旋钮优先/扫描备选布局/扫描落空兜底/off 零调用/无缝/缺条目/无目录/网络回落/最新零写入/完整升级（releases 单 GET）/哈希不符/uv 缺失/selftest 失败/reload 失败文案/重放不循环/异常保留/二次注册自愈/渲染器/接线锚）。文档：`docs/computer-use.md` 新小节「Auto-update / mcpAuto」、`AGENTS.md`、README 双语对与安装文档的 59→62 口径同步。

## [computer-use 0.0.10] - 2027-01-01

### Added

- **computer-use P0：会话括号 `start` / `stop` 与会话屏幕滤镜**（`computer-use/`：`server.py`、`session.py`、`cli.py`、`safety.py`、`input.py`、`indicator.py`、`audit.py`、`capture.py`）：工具面 **11 → 13**——新增 lifecycle 工具 `start`（幂等，可选 `label`，不接受 `window`；回复 `session_seq` / `role` / `filter` / `execution_mode` / `session` / `budget` / `audit` / `warnings`）与 `stop`（`reason: "done"|"abort"|"need_human"`，幂等且**永远可调**——不受会话/急停/预算门禁；撤下会话滤镜、释放控制器租约、**释放仍按住的键/鼠标键**、审计轮转回 `s000000`）；其余工具在 `start` 之前调用一律 `refused:"session-not-started"`。状态机 `IDLE → STARTING → ACTIVE → STOPPING → IDLE`，`session_seq` 每次 `start` 自增；`CU_SESSION_IDLE_S`（300）与 `CU_SESSION_MAX_S`（0 = 不设）到期自动收尾；跨进程 controller 租约（他进程持有时本进程以 `observer` 启动，变动调用 `refused:"controller-busy"`，`observer` 不开滤镜），`--shared` / `CU_SHARED=1` 跳过；`CU_EXECUTION_MODE` 目前只有 `coexist` 生效（其余回落写进 `warnings` / `fallback_applied`）。变动工具接受可选 `dry_run: true`：完整预检返回 `would_do` / `preflight`，不注入、不聚焦、不扣预算，仍写一行审计（`dry_run: true`）。**会话屏幕滤镜**：交互桌面 `CU_SCREEN_FILTER=auto`（默认开）在每次 `start()` 后为每个显示器开全屏淡染 + 2px 边 + 顶部 banner（运行中 `AI CONTROL`，急停后 `PAUSED - HUMAN`），`stop` 撤；`CU_SCREEN_FILTER_STYLE` = `aurora-tint`（默认）/ `minimal-edge` / `high-visibility`（拼错回落 `aurora-tint`）；fail-closed `CU_SCREEN_FILTER_FAIL_CLOSED=1`（探针失败或证明不了不进 AI 截图 → `start` 被拒 `refused:"filter-unavailable"` / `refused:"filter-capture-leak"`，会话回滚 IDLE）；探针结果在 `control_status.filter.probe`，顶层新增 `control_status.filter` 块；`--selftest --filter-probe`（仅与 `--selftest` 合用，exit 0/1/2）、`--selftest --json` 多 `filter` 字段、文本模式多 `filter_capture_excluded:` 行。审计布局改为 `<root>/<day>/<pid>-<sid8>/s<session_seq:06d>/actions.jsonl`，`action_id` 6 位 `a000001`，新增进程级单调 `global_seq`（旧的两级 `<day>/<sid8>` 仍被识别并清扫）。`control_status` 新增 `session` 块、`budget.unlimited`、`image_attachments.session_seq`。输入安全：注入的 Esc（`LLKHF_INJECTED`）不再切 panic；`key` 整段预检与 `click` 的 `modifiers` 命中保留组合（`Ctrl+Alt+Shift` + `F6..F12`）→ `refused:"reserved-hotkey"`；`key` 非法键名整段预检 → isError 文本（不再 JSON-RPC `-32603`）且不扣预算；前台为终端的 `type_text` / `key` → `refused:"sensitive-target"`（人类可设 `CU_ALLOW_TERMINAL_TYPING=1` 打开）。测试：`computer-use/tests/` 新增 `test_session_bracket.py`、`test_session_filter.py`、`test_key_preflight.py`、`test_p0_hard_properties.py`，并更新既有套件。文档同步：`computer-use/README.md`、`docs/computer-use.md`（新增「Session bracket & screen filter」章节）、`README.md`、`README.zh-CN.md`、`AGENTS.md`。
- **computer-use P1：UIA 感知与元素动作、坐标契约、捕获后端**（`computer-use/`：`uia.py`、`capture_backend.py`、`capture.py`、`input.py`、`safety.py`、`audit.py`、`server.py`、`cli.py`、`pyproject.toml`）：工具面 **13 → 16**——只读新增 `inspect`（UIA 树，`READ_ONLY` 现 5 个），变动新增 `click_element` / `set_value`（`MUTATING` 现 9 个；二者的 `window:` 只校验 ref 所属窗，不匹配 `target-mismatch`，**不聚焦**；`MUTATING` 全部支持 `dry_run` 预检）。新依赖 **`comtypes>=1.4,<2`**（纯 Python，UIA 静态接口，STA worker）；缺它 / 非 Windows 时 server 照常 import 并 `uia_available:false` 降级（`comtypes-unavailable` / `not-windows`），`--selftest` 文本多行 `uia_available: true|false reason=…`、`--selftest --json` 多 `uia_available` / `uia_reason`（**不改退出码**）。`inspect(window?, max_depth=6, max_nodes=80, control_types?, include_offscreen=false, root_ref?, annotate=false, include_image=false, max_width=1280)` 返回 `tree_sha1` / `ref_count` / `nodes_returned` / `truncated` / `uia_available` / `source:"uia"` / `root_hwnd` / `coord_map` / `nodes[]`（`ref`/`role`/`name`/`automation_id`/`class`/`rect`/`enabled`/`focused`/`offscreen`/`patterns`/`is_password`/`value`，**密码永不读**）+ `truncated_root_refs`；审计只记摘要（计数 + `tree_sha1`，不记 name/value）；`tree_sha1` 是默认参数投影，`expect_tree_sha1` 须用默认 inspect 的值。`screenshot` 新增 `coord_map`（`space`/`origin`/`capture_size`/`attached_image_size`/`attached_to_capture_scale`/`formula`，未附图为 null）与 `capture_backend: auto|screen-crop|print-window`，窗口截图可带 `occlusion_free` / `pixel_evidence_valid` / `occluded_fraction` / `occluded_by` / `target_visible` / `print_window_failed`。`click`/`scroll`/`drag`/`move` 新增 `coord_space: "capture"|"image"`（回显 `coord_mapping`；无基准/多显示器多 `display:N` 基准 → `refused:"coord-basis-missing"`，不再默认 `display:0`），`drag` 新增 `path`（`<=64` 路点）。捕获后端：`screen-crop`（mss + 遮挡检测）/ `print-window`（`PrintWindow` flags 0→2，1500 ms worker 超时，全黑/全白拒收，失败回退 `screen-crop` + `print_window_failed`）；遮挡/不可见时 `_mutate` verdict → `capture-contaminated` + `capture_reason`（`occluded-target-window` / `occlusion-unknown` / `target-not-visible`）+ `pixel_evidence_valid:false`。`click_element(ref, expect_tree_sha1?, method="auto"|"pattern"|"point", button, clicks, settle_ms)`：Pattern 映射 Invoke/Toggle/Select/ExpandCollapse（`pattern` 无适用 → ToolFailure 不降级），point 的 offscreen → 门禁/预算后 `ScrollIntoView` → 仍 offscreen `element-offscreen`、被挡 `element-occluded`，回 `delivery` / `element_after`；`expect_tree_sha1` 三分流 → `element-stale` / `element-not-found` / `tree_changed` + `target_identity_preserved`。`set_value(ref, text, expect_tree_sha1?)`：`ValuePattern.SetValue`；IsPassword → `sensitive-target`、`IsEnabled=false` → `element-disabled`、只读/无 ValuePattern → ToolFailure（`element-readonly: …`）、提权 → `needs-elevation`；回 `value_matches` / `value_len` / `readback_available` / `value_normalized_hint`；审计只记 `text_len` / `text_sha1_8`。新拒绝码入枚举：`element-stale` `element-not-found` `element-disabled` `element-occluded` `element-offscreen` `coord-basis-missing` `target-mismatch`。zoom 配方（零新工具）：`screenshot(region=[x0,y0,x1,y1], include_image=true, max_width=3840)` 放大局部，回复 `rect` 即局部图左上角、`coord_map` 给映射；写入文档并给 `COMPUTERUSER_PROMPT` 加一句。测试：`computer-use/tests/` 新增 `test_uia_static.py`、`test_capture_backend.py`、`test_uia_actions.py` 并更新既有套件；`test-blackboard` 加 zoom 锚点。文档同步：`computer-use/README.md`、`docs/computer-use.md`（新增 UIA / 坐标 / 捕获后端章节）、`README.md`、`README.zh-CN.md`、`AGENTS.md`（含 §3 计价按 `estimateTokens` 重测：Team **8 759** · computerUser **4 928** · 合计 **42 038**）。
- **computer-use P1.5：物理输入礼让**（`native_input.py`、`server.py`、`input.py`、`audit.py`）：新 env `CU_HUMAN_YIELD`(1) / `CU_HUMAN_YIELD_MS`(250) / `CU_YIELD_MAX_WAIT_MS`(1500) / `CU_RESTORE_CURSOR`(0) / `CU_APP_ALLOWLIST` / `CU_APP_DENYLIST`（默认空）。专用线程 `WH_KEYBOARD_LL` + `WH_MOUSE_LL`，只认物理事件（`LLKHF_INJECTED`/`LLMHF_INJECTED` 忽略；`GetLastInputInfo` 只作 `system_idle_ms` 参考）。礼让门用于 SendInput 动作（含 `click_element` point 与 `move`；UIA pattern / `set_value` 不触发）：忙碌等至多 `CU_YIELD_MAX_WAIT_MS` → `refused:"user-input-busy"`（`detail.human_yield.reason` = `buttons-down`/`recent-input`）。分段 `type_text` / `key` repeat / `drag` 遇物理输入或 `stop()` 立即停 → `interrupted:"user-input"|"stop"` + `chars_sent_before_interrupt` / `keys_sent_before_interrupt` / `steps_sent_before_interrupt`（审计 `chars_sent`/`keys_sent`/`steps_sent`/`interrupted`）。`click`/`drag` 回 `cursor_before`/`cursor_after`/`cursor_restored`（仅 `CU_RESTORE_CURSOR=1` 恢复）。应用名单命中 → `sensitive-target` + `detail.reason:"app-not-allowed"`。`control_status.human_yield`（armed/hook_armed/last_physical_input_age_ms/physical_buttons_down/enabled/waits/total_waited_ms/busy_refusals/system_idle_ms/note/error）；钩子不可用 → `warnings:["human-yield hook unavailable"]` 降级；`CU_HUMAN_YIELD=0` 不装 LL 钩子（`CU_CONFIRM_RISK=1` 除外）。
- **computer-use P2-1：后置条件 `expect_after` 与 `changed_regions`**（`postcondition.py`、`server.py`、`diff.py`）：`expect_after` 可选加在 9 个 MUTATING 工具上（四键 `window_title_contains` / `foreground_title_contains` / `element_exists{role?,name?,ref?}` / `element_value{ref,equals}`），回 `postcondition: pass|fail|unknown`（未传 `n/a`）+ `checks[]`；IsPassword / UIA 不可用 / 未知 ref / 截断搜索 → `unknown`；`equals` 只内存比对，审计只记 `equals_len`/`equals_sha1_8`。`changed_regions` 16×16 网格 top-k ≤5 `{rect, changed_pct}`（帧内像素坐标；仅 `pixel_evidence_valid` 时给，否则 null）。审计新增 `postcondition`/`checks`/`changed_regions`，`args_echo.expect_after` 脱敏；`dry_run.would_do.expect_after={present,keys,evaluated:false}`；Invoke `postcondition=fail` 带异步 hint。
- **computer-use P2-A：`act` 受控短批**（`server.py`，工具面 **16 → 17**：2 lifecycle + 5 read-only + 9 mutating + 1 composite（当时的四集合并集 17，`workspace` 未实现））：`act(steps[≤16], include_image=true, max_width=1280)`；子工具白名单 click/click_element/type_text/key/scroll/set_value/focus_window/move/wait（批内 wait 只 `ms≤2000`、禁 window/timeout_ms/foreground；禁嵌套 act；子步禁 `dry_run`；顶层无 `window`/`dry_run`/`expect_after`）。静态错整批零动作 + ToolFailure 指明第 N 步；子步走完整门禁与预算；首错即停（`error` / `refused:<code>` / `interrupted:user-input|stop` / `postcondition-fail` / `session-stopped` / `batch-time-budget`，每批墙钟 45s）→ 余步 `skipped` + `skipped_reason`，`results` 恒与输入等长；顶层 `ok=completed` / `completed` / `stopped_at` / `stop_reason` / `total_steps` / `executed_steps` / `skipped_steps` / `results` / `batch_id` / `screenshot`；`session-stopped` 跳过尾部截图（`screenshot:{ok:false,skipped:"session-stopped"}`）。审计子步带 `batch_id`+`step_index`，批次写一行 `action:"act"` 汇总；`act` 自身不扣预算。
- **computer-use P3-1：服务端风险分级 + 矩阵**（`risk.py`、`server.py`）：新 env `CU_CONFIRM_RISK`(0) / `CU_CONFIRM_TIMEOUT_S`(15，硬钳 3..45) / `CU_RISK_PATTERNS`（非法正则 → fail-closed consequential）。`risk` = `sensitive`（终端 typing 未开 / 提权 / 安全桌面 / 密码与密码管理器 / 登录凭据窗 / CAPTCHA / `CU_APP_DENYLIST`，永远硬拒）/ `consequential`（风险词、敏感字段、同意协议、验证码提交、回收站或跨进程拖拽、`CU_RISK_PATTERNS`、分类异常）/ `reversible`；`risk_reason` 词表 + 两个 fail-closed 兜底。矩阵：`CU_CONFIRM_RISK=0` consequential 执行并标 `confirmation:"not-required-by-config"`；`=1` 阻塞确认；sensitive 两档都硬拒。信封/审计新增 `risk`/`risk_reason`/`confirmation_required`/`confirmation`；`control_status.confirmation`（confirm_risk/confirm_timeout_s/confirm_armed/risk_patterns_error_count/note）；`dry_run` 的 `would_do` 增 `target`/`capture_xy`/`delivery`/`risk`/`confirmation_required`/`confirmation`/`would_refuse`/`would_wait_confirmation`（`preflight.risk`/`preflight.would_refuse`）。
- **computer-use P3-2：物理确认**（`confirmation.py`、`native_input.py`、`server.py`）：确认热键 `Ctrl+Alt+Shift+F9` 批准 / `Ctrl+Alt+Shift+F8` 拒绝（既有 `WH_KEYBOARD_LL` 线程，仅物理键：过滤 `LLKHF_INJECTED` + `GetAsyncKeyState` 复核修饰键；不用 `RegisterHotKey`）；`CLI` 无新开关，`control_status.confirmation.confirm_armed` 报告武装。拒绝码 `confirmation-timeout` / `confirmation-denied` / `confirmation-stale`（detail：session-stopped / session-not-started / session-seq-changed / target-window-gone / target-changed / binding-mismatch / ref-gone 等）/ `confirmation-unavailable`。`binding_sha256` 只内存；批准后执行前复核；**确认在 `window:` 聚焦之前**；50ms 等待循环可被 stop（→ stale）或急停（→ `user-took-control`）打断；banner 显示待确认摘要（全称热键、不含正文；`type_text`/`set_value` 只显示字符数）+ `CU_INDICATOR_SOUND` 提示音；`confirmation:"approved"` 进信封/审计。
- **computer-use P4：`--fast`、事件驱动 wait、租约/取消细节**（`winevent.py`、`cli.py`、`server.py`、`session.py`）：`--fast` 复用上一次 after 帧作 before 基线（条件：capture_backend/rect/display/virtual_screen/dpi/filter_version/desktop_id/indicator.capture_mode/session_seq + clean + 原始帧 + age<2s），`fast_reused` 进信封/审计，复用行 `baseline_pct` 口径为 after vs 现场 noise 帧，noise_floor 仍现场测。`wait(window)` 事件驱动（`SetWinEventHook` foreground/create/show，OUTOFCONTEXT）+ 150ms 轮询兜底，回 `wake:"event"|"poll"`/`events`；`wait(ms)`/`wait(window)` 可被 `stop()` 打断（`interrupted:true`）。`control_status` 新增 `lease`（held/observer/shared/recovered_from_crash/mutex.name_sha256_12/note）、`fast`、`wait_events`；`--shared`/`CU_SHARED=1` 在 `start.warnings` 警示；`observer` 保留互斥体句柄（`WAIT_ABANDONED` 可观察）；`settle_ms` 被 stop 截断 → `settle_interrupted:true` + `capture-contaminated`；`interrupted` 区分 `"stop"` 与 `"user-input"`。
- **computer-use P5-1：无损回放、回放脚本、评测说明**（`server.py`、`audit.py`、`scripts/replay.py`、`eval/README.md`）：`CU_REPLAY_LOSSLESS`(0)；=1 时 `_mutate` 写 `frames/<seq6>-first/before/after.png`（fast 行另加 `noise.png`），审计行带 `lossless{...,raw_bgra_sha1,size}` 与 `baseline_source`，**不再写 960 JPEG 证据帧**（每动作 3–4 张全分辨率 PNG 的磁盘/隐私代价，评测调试用）；写失败 → `lossless_incomplete`。`scripts/replay.py <run_dir|actions.jsonl> [--json]`（退出 0/1/2）：无损行逐项 100% 复算，日常 JPEG 模式只钉纯函数确定性 + 参考一致率。审计行新增 `clean` 与 `session_seq`（所有行）；`control_status.replay={lossless,frames_written,failures}`；`eval/README.md` 初版把评测任务集定义为 Windows VM 人工验收单（P5-2 起扩为可执行 harness + 验收单，见下条）。测试新增若干 `test_*`（此处不逐一列举）。文档同步：`computer-use/README.md`、`docs/computer-use.md`（新增 P1.5/P2/P3/P4/P5 章节 + Runtime/排错表）、`README.md`、`README.zh-CN.md`、`AGENTS.md`。
- **computer-use P0.5 + P5-2（2027-01-01）：`workspace` 工具（工具面 18）与可执行 eval harness**（`workspace.py`、`server.py`、`session.py`、`eval/run_eval.py`、`eval/tasks.py`、`eval/metrics.py`、`eval/README.md`）：工具面 **17 → 18**——新增 `workspace(action: enter|leave|status, name?)`（闭合 schema：无 `window`/`dry_run`/`expect_after`；不在 `act` 子工具里），五集合（2 lifecycle + 5 read-only + 1 workspace + 9 mutating + 1 composite）互斥、并集恰 18。**P0.5 虚拟桌面 workspace**：`CU_EXECUTION_MODE=virtual-desktop` 才启用（`coexist` 为默认；`parallel` 仍回落 `coexist` + warning）；controller `start` 自动 `enter`（`Win+Ctrl+D`、绑定桌面 id、`workspace_entered_by_session`；回复带 `workspace` 块 / `execution_mode` / `execution_mode_requested` / `fallback_applied`）、`stop` 自动 `leave`（回复带 `workspace_left`，失败仍撤滤镜并报 `workspace_left:false` + warning）；`observer` 不进 workspace 回 `coexist` + warning。`workspace(enter)` 只在 `virtual-desktop` 会话可用（否则扣预算前拒 `workspace-unavailable`），`enter` 计 1 次预算（失败退款）、`leave`/`status` 不计且 `leave` 永不被预算拒。`workspace-not-active` 门：活动桌面 ≠ 绑定桌面（或读不回）时所有非生命周期调用（含 `control_status`/`list_windows`）在 preflight 被拒且零副作用（零 focus/注入/预算/审计动作行），`workspace` 三动作豁免、`stop` 永不拦；注入前在注入锁内紧贴复检桌面 id（TOCTOU）；virtual-desktop 审计行带 `active_desktop_id`。切换**仅 hotkey**：`IVirtualDesktopManagerInternal` 仅 seam（`INTERNAL_WHITELIST_BUILDS` 23H2/24H2/25H2，经 `ntdll!RtlGetVersion`，`_INTERNAL_CALIBRATION={}` 无标定，含本机 26320/26H2 全 build `method:"hotkey"`）；公开 COM `IVirtualDesktopManager`（comtypes 静态声明：`GetWindowDesktopId`/`IsWindowOnCurrentVirtualDesktop`/`MoveWindowToDesktop`）；`Win+Ctrl+Right` ≤12 步，切换动画后连续两次读一致才落定；`enter` 新建后读回失败 best-effort 切回用户桌面。拒绝码 `workspace-not-active`/`workspace-unavailable`/`workspace-unverified`/`workspace-switch-failed`/`workspace-error`。`control_status.workspace`（entered/mode/exec_mode/name/active_desktop_id/bound_desktop_id/user_desktop_id/method/allow_move/idle_s/idle_effective_s）；env `CU_WORKSPACE_IDLE_S`（默认 0；仅 `state == IDLE` 时动作、`STARTING`/`ACTIVE`/`STOPPING` 挂起（ACTIVE 交 `CU_SESSION_IDLE_S`）；已进入并空闲 ≥ 该值 → 线程 `computeruse-workspace-idle` 自动 leave + 审计 `trigger:"idle"`）、`CU_WORKSPACE_ALLOW_MOVE`（默认 0，仅放行 `move_window_to_desktop` seam；本构建无工具动作移动既有窗口）；`PanicHotkey` 只排队 `request_leave`，下一次 `call_tool` 在服务端线程 drain 执行（绕过门禁）。已知限制：`name` 复用仅进程内、`workspace(status)` 也写审计行、空桌面 COM 行为/热键冲突/门禁零副作用/TOCTOU 仍需真机验收。**P5-2 可执行 eval**：`cd computer-use; .\.venv\Scripts\python.exe -m eval.run_eval --mode baseline|uia_act|parallel [--dry-run|--live] [--json] [--task <id>] [--audit-root <dir>]`（退出 0/1/2）；`baseline`/`uia_act` `--dry-run`（默认）进程内确定性假世界驱动真实 server（不碰真实桌面），`parallel` 如实 `status:"not_available"`，`--live` 返 `manual_required` 不造假分；`eval/tasks.py` 3 任务、`eval/metrics.py` 纯函数指标（无数据一律 null/not_measured）。文档同步：`docs/computer-use.md`（18 工具 + P0.5 章节 + P5-2 eval + Runtime/排错/边界）、`computer-use/README.md`、`README.md`、`README.zh-CN.md`、`AGENTS.md`。

### Changed

- **computer-use P0 breaking 变更**：① 强制 `start` 前置——旧脚本须把调用包进 `start({})` … `stop({})` 的 `try/finally`，否则 `refused:"session-not-started"`；② `--budget` 默认 **0 = 不限**（旧 200 硬顶取消，设了上限才会计耗尽）；③ 默认滤镜开——交互桌面每次 `start()` 屏幕多一层全屏淡染 + 2px 边 + banner，`--indicator off` / `CU_INDICATOR=off` 只关脉冲指示器、**不影响会话滤镜**；④ 审计布局改为按会话分目录（见上）；⑤ `CU_IMAGE_BUDGET_BYTES` 默认 **16 MiB 每 `start()` 会话**（旧 4 MiB 每进程），每次 `start()` 重置本会话计数。
- **computer-use P1 变更**：非窗口重绘后端下，窗口截图的像素 verdict 多了成因约束——`screen-crop` 只要目标被遮挡 / 不可见 / 遮挡未知，`_mutate` 的 verdict 直接是 `capture-contaminated` + `capture_reason`，不再给出可能失真的 `changed` / `no-observable-change`；`coord_space:"image"` 无基准时拒 `coord-basis-missing`；多显示器无 `full` 基准时不再默认 `display:0`；工具面 13 → 16（`inspect` / `click_element` / `set_value`），`--selftest` 新增 `uia_available` 输出。
- **computer-use P1.5–P5 变更**：工具面 16 → 17（新增复合 `act`）；SendInput 动作受物理输入礼让约束（忙碌可拒 `user-input-busy`，动作中可被物理输入打断）；`sensitive-target` 可带 `detail.reason:"app-not-allowed"`；consequential 动作在 `CU_CONFIRM_RISK=1` 下阻塞等物理确认，`sensitive` 两档都硬拒；`wait` 改为事件驱动且可被 `stop()` 打断；`--fast` 下复用行的 `baseline_pct` 口径为 after vs 现场噪声帧；`CU_REPLAY_LOSSLESS=1` 时以无损 PNG 取代 960 JPEG 证据帧；审计行增 `clean`/`session_seq` 与 P2–P4 新键。
- **computer-use P0.5 + P5-2 变更（2027-01-01）**：工具面 17 → 18（新增 `workspace`，集合拆分为 2 lifecycle + 5 read-only + 1 workspace + 9 mutating + 1 composite，互斥并集 18）；`CU_EXECUTION_MODE` 由「仅 coexist」改为 `coexist` + `virtual-desktop`（`parallel` 仍回落 coexist + warning）；`virtual-desktop` 会话的活动桌面不等于绑定桌面时全工具（生命周期与 `workspace` 外）被 `workspace-not-active` 门拦住；`start`/`stop` 回复新增 `workspace` 块与 `workspace_left`；`eval/` 由人工验收单扩为可执行 harness（`parallel` 本机 `not_available`、`--live` `manual_required`）。

### Removed

- computer-use P0 移除：`--budget` 的默认 200 硬顶；`CU_IMAGE_BUDGET_BYTES` 的每进程 4 MiB 口径；旧 11 工具面无括号调用（现由 `start` / `stop` 夹住）；旧审计布局 `<day>/<sid8>/actions.jsonl` 的写入（旧目录仍被识别与清扫）；「进程只有 4 个窗口」的说法（指示器仍 4 窗，会话滤镜每显示器再加 1 个窗）。

## [1.11.6] - 2026-12-20

### Changed

- **Team Leader 提示词：思考强度按任务强度**（用户要求，2026-12-20）：`src/prompts/lead.ts` 的 `## Delegation` 段新增一条 bullet——派子代理时思考强度（宿主 `subagent` 的 `model` 参数 `"<providerID>/<modelID>#<variant>"` 里的 `#variant`）**按任务强度动态选，绝不按子代理角色/类型**；只用与会话相同的模型（`# Your Model`）、不换模型、省略 `model` 则继承会话默认；variant 名只取模型实际列出的 `variants`（`tools.opencode.models` 查；没出现过的名字不猜；无 variants 或查询失败就省略 `model`）；用「用户常设授权（standing authorization）」说明可传该 `model` 参数（宿主通用 `subagent` 描述要求的那个 explicit ask）；让领队自行判断任务强度（只给方向，不写档位表）。为守住 lead ≤ 8,800 token，同文件压缩等量非 pin 散文（10 处 186 字符）：实测 lead **8,787** · 合计 **41,557**。按用户决定未加 `test-blackboard` 断言、未改 `AGENTS.md` 计价/CHANGELOG 以外文档。无版本号变更。

## [1.11.5] - 2026-12-17

### Changed

- **OpenCode 2.6.0 探针驱动的宿主兼容修正**（2026-12-17；本机 `opencode-cli.version` = 2.6.0，零 token 取证）：`src/host/v2-hostns-gate.ts` 的 `WRITE_SEGMENTS` 加入 `prompt` / `rename`——2.6.0 的会话工具是扁平名 `opencode_session_prompt` / `opencode_session_rename`（二进制 `Deprecated: opencode.session.create and opencode.session.prompt are now always available in local sessions.`；上游 `tool/runtime.ts` effectiveName），此前落 `unshaped` 被专家放行，现在都判 `mutation`（非 lead 拒绝）；**无探针证据的动词不写入**（`opencode_session_fork_list` 这类读形工具仍判 `read`）。`src/host/v2-guard.ts` 的 `applyV2BackgroundForce` 把非领队 ours 的 `subagent` 目标封口从黑名单（`team`/`brainstorm`）改为**六专家白名单 `NESTED_ALLOWED`**（`architect` / `implementer` / `reviewer` / `tester` / `researcher` / `computeruser`，强制 `background:false`；其余 `team` / `brainstorm` / `general` / `explore` / 未知 / 空一律抛错拒绝并计 `refusedNested`）——2.6.0 把子代理默认嵌套深度 1→2 且内置 `general` 可派子代理，而 `general` 是 foreign 会话、scope 层看不见；`NESTED_ALLOWED` 导出并加「== `Object.keys(agents)` 归一化去掉 team/brainstorm」绑定断言。`src/prompts/shared.ts` / `lead.ts` / `specialists.ts`：Code Mode 措辞按宿主版本分（2.6.0+ `execute` 可经 `tools.<name>(...)` 调 catalog / offered direct 工具；≤2.5 旧观测 `Unknown tool 'read'` + `typeof` 非证据）；shell 时限改为「默认前台 120 s，可设 `timeout`；2.3.1+ 超时转后台，2.6.0+ 前台约 10 分钟上限后转后台」；brainstorm 目标白名单句；researcher 旧 Code Mode 断言。`scripts/install.ps1` / `install.sh` / `acceptance.mjs`：desktop 版本探测候选加 `@opencode-aidesktop` 根目录（2.6.0 Rune 重写后无 `resources\` 子目录），旧 `resources\` 候选保留（≤2.5.x）。文档同步：`AGENTS.md`（§3 重测：Team **8 799** ≤ 8 800 · architect 4 369 · implementer 4 676 · reviewer 4 839 · tester 4 743 · researcher 5 293 · computerUser 4 419 · brainstorm 4 431 · 合计 **41 569**）、`docs/v2-port-notes.md`（2026-12-17 节：`opencode_session_*` 扁平名 / `subagent_depth` 默认 2 / `claude/openai-context-caps` 已进 `limit.context` / HKLM Policies 与 `CONFIG_KEYS` 零交集 / Console workspace `default_agent` 盲区 / `tools.shell()` 不再返回 `shellID`、`pid` / `experimental.step` 存在）、`README.md`、`README.zh-CN.md`、`docs/installation-v2.md`；测试：`test-v2-adapter`（session 分类表、白名单放行/拒绝、`NESTED_ALLOWED` 绑定、lead 放行表、`opencode_session_prompt`/`_rename` 端到端拒绝）、`test-blackboard`（新 prompt 锚点 + 旧句负向锚）、`test-hosthooks` 标签。未改：limit.context 占用率口径（随宿主 cap）、HKLM 不入层叠。无版本号变更。

## [1.11.4] - 2026-12-15

### Changed

- **`brainstorm` 可派一层嵌套子代理**（用户批准 2026-12-15）：`src/agents.ts` 的 `brainstorm` 权限改为 `whitelist("task")`（v2 投影 `subagent: allow`），其余六位专家保持 `subagent: deny`；`src/host/v2-guard.ts` 的 `applyV2BackgroundForce` 改为按调用者分流——领队继续强制 `background: true`，非领队（brainstorm）强制 `background: false`（同步；子会话的后台唤醒没有接收方），角色取名同 `applyV2NonLeadBackgroundDeny`（`event.agent` → `scope.agentOf(sessionID)`，取不到名则不动参数并计入 `noAgentSkipped`）；**深度结构性封口**：宿主的 `subagent` 权限 resource 是目标 agent id，`resource:"*"` 也会匹配 `team`/`brainstorm`，所以在同一钩子里拒绝（抛错，置于 fail-open try 之外）非领队 ours 调用中目标归一化为 `team` 或 `brainstorm` 的派发（计入 `refusedNested`；领队派发永不做目标检查；六专家与 `explore`/`general` 等外部目标照常放行）；钩子主体包 try/catch fail-open（计 `threw`，输入不动）；新增计数 `subagent_forced_foreground` / `subagent_refused_nested` / `subagent_no_agent_skipped` / `subagent_threw` 随双观测行上报，启动行 `subagent_background` 改为 `lead:true,specialist:false`；`src/prompts/specialists.ts` 的 `BRAINSTORM_PROMPT` 新增一条 Rules 说明（可派 ONE 个嵌套专家、同步返回、其子代理不能再派、守卫拒绝 `team`/`brainstorm` 目标）；`src/tm/stats.ts` 渲染 `子代理强制同步 N 次` / `子代理拒绝嵌套 N 次` / `子代理无名跳过 N 次` / `子代理门禁抛错 N 次`；`test-blackboard` / `test-v2-adapter` / `test-hosthooks` 更新并新增 pin（brainstorm `task` allow + 六专家 deny、领队 → true / brainstorm → false、brainstorm→team/brainstorm 抛错拒绝、brainstorm→architect 放行、lead→brainstorm 放行、fail-open 计 `threw`、投影文件 `brainstorm.md` 的 `subagent: allow`、stats 渲染新计数）；同步 AGENTS.md §3 计价（brainstorm **4,227 → 4,287**，合计 **40,706 → 40,766**，其余不变）与 README / 安装文档 / T3 措辞。无版本号变更。

## [1.11.3] - 2026-12-15

### Added

- **新增第 7 位专家组员 `brainstorm`**（用户批准 2026-12-15）：`src/prompts/specialists.ts` 新增 `BRAINSTORM_PROMPT`（先发散再收敛：最多 3 条真正不同的路径、`always include one deliberately wild option`、假设按 High / Medium / Low 标注、事实与猜测分离、必须给出推荐与下一步）；`src/agents.ts` 新增 `brainstorm` 子代理（`mode: "subagent"`，选择器仍只显示 Team；`whitelist()` 只读 + `tm_*`，无 edit/write/bash/task/网络/桌面授权），并与其他专家一样追加 `REPLY_CONTRACT + SHARED_RULES`；`src/prompts/lead.ts` 的 Step 0a 触发改为用户批准的 **C**（`When the user states a GOAL — or any request whose next step is a plan (≥2 dispatches) or a substantial answer`，`Yes → run the round; no → proceed`，`a one-line question` 不触发），路由表新增 `Open-ended ideation / option exploration | brainstorm (subagent) → then the fitting row` 行，`A team of seven`，并压缩同文件散文把 Team 实测回到 8,800 上限内；安装器 v2 角色清单纳入 `brainstorm`、计数由清单长度推导（不再硬编码 7/7），`opencode agents` 提示列表补 brainstorm；README / README.zh-CN 专家计数与授权名单补 Brainstorm，过期的角色计数注释统一更新；`test-blackboard` 8c 更新 Yes/No pin 并新增 C 触发与路由行断言，`test-v2-adapter` group 8 新增「安装器角色清单 = `Object.keys(agents)` 且计数非硬编码」断言。实测（本仓 `estimateTokens`）：Team **8,799**（压缩后距 8,800 上限 1 token）· architect 4,264 · implementer 4,571 · reviewer 4,734 · tester 4,638 · researcher 5,159 · computerUser 4,314 · brainstorm **4,227** · 合计 **40,706**（7 专家 / 8 角色 / 14 文件）。无版本号变更。

## [1.11.2] - 2026-12-15

### Removed

- **Code Mode 采用率提示（#35）整体删除**（用户决定 2026-12-15，理由是浪费 token）：删除 `src/host/v2-probe-chain.ts`、`v2.ts` 中的注册与 `probe_chain_seen/advised/reset/foreign_skipped/threw` 5 个计数、配置键 `probeChain` / `probeChainAfter`（`CONFIG_KEYS` 61→59）、`test-v2-adapter` group 27，并同步 `AGENTS.md` / README / 安装文档的键数与层表。
- **按需技能回退**（用户决定 2026-12-11）：删除 `skills/team-workflow/SKILL.md` 与 `skills/team-goals/SKILL.md`，流程细节重新内联进角色提示词——实际使用中模型经常跳过按需加载，漏掉规则，用户要求收回 `4873849` 的拆分。
- **生成器不再投影技能**：`gen-v2-config.mjs` 删除 `skills/` 投影与「+ 技能 N 个」摘要；`package.json` 的 `files` 移除 `"skills"`。新增 `reclaimStaleSkills`：重跑生成器会回收旧版本生成的 `<config>/skills/team-*` 目录（只删带我们 marker 的 `SKILL.md`；目录里若有用户文件只删我们的文件；用户自己的技能保留并报告；`--print` 不删任何东西）。
- **`skill` 权限规则删除**：不再发 `{"team-*":"allow"}`；`NEVER_ALLOWED` 也刻意不列 `skill`——宿主的 `deny` 会隐藏技能（连用户自己的一起藏），未提及的 action 落宿主默认 `ask`。

### Changed

- **Step 0a 改为先问用户 + 狂想候选**（2026-12-15，用户批准）：`src/prompts/lead.ts` 的 Step 0a 在计划前先用 `question` 工具问用户要不要跑一轮有界头脑风暴，并明说「It costs a lot of tokens and time」——Yes 才跑、No 直接计划（`Yes → run the round; no → plan directly`）；3 条候选路径中 1 条为 `deliberately wild option`（狂想选项）；Order 改为 `ask → brainstorm → align`；该问句注明是唯一允许的非阻塞提问（`the one allowed non-blocking ask`），不再与 Uncertainty 的 non-blocking 规则冲突；goal WHEN 的 0-1 分支措辞改为 `after the align round (if the brainstorm round ran)`；Step 0a 尾部删去多余从句以抵消新增 token，原有排除范围、一次对齐、审批门、预授权与持久 goal 顺序保留。提示词计价实测（本仓 `estimateTokens`）：Team **8,797**（+4，距 8,800 上限 3 token）· 合计 **36,477**（含豁免措辞清理后净值不变）；`test-blackboard` 8c 新增 6 条 pin 断言（`question` 工具、明说价格、wild option、Yes/No 分支、ask 起始顺序、non-blocking 豁免），旧断言全部保留。
- **分段 goal 指导改为指令式**：`src/prompts/lead.ts` 的 Segmented goal 条目从许可式（"You may split the job into Phase 1..N"）改为指令式——后续请求或本轮已批准的下一个计划即 **Phase N+1**，每阶段一个宿主 goal（`split without being asked` / `one host goal per phase`）：先在 ledger 记与宿主当前目标**逐字一致**的 `phase N: <objective>`，再 `tm_goal { action:"set", objective:<new>, replace:true }`，只替换自己镜像过的 goal，最后阶段复述总 GOAL + ACCEPTANCE。提示词计价实测（本仓 `estimateTokens`）：Team **8,797** · 合计 **36,477**（本条自身 −2；当前数为随后 A′ 与 Step 0a 改写后的实测值）；`test-blackboard` 保留原 3 条断言并新增指令式措辞 3 条断言。
- **A′ 五节压实（共享块）**：`src/prompts/shared.ts` 的 5 节压成单段紧凑块——``## Never spawn a CLI to test something (red line)``、``## No background execution (hard rule)``、``## Memory tiers, dedup and compaction``、``## R6 protected reads``、``## Host goal — `tm_goal` (read only)``；无规则被静默删除。实测（本仓 `estimateTokens`）：共享块（REPLY_CONTRACT + SHARED_RULES）**4,163 → 3,864** / 专家，六专家各 −299（38,269 → 36,475）；连同分段 goal 指令式改写（Team −2）与 Step 0a 先问改写（Team +4），当前全量 **36,477**（Team **8,797** · architect 4,264 · implementer 4,571 · reviewer 4,734 · tester 4,638 · researcher 5,159 · computerUser 4,314；草案按节独立估算的 3,831 / 36,277 为加和近似，以实测为准）；同步 `test-blackboard` pin 断言：8e 的 no-receiver 措辞改为「a settled child's later wake-up has no receiver」并删除已不存在的「smaller calls batched」备选断言，三层记忆优先级改断「precedence session > project > global」，host goal 只读句改断「Never set, pause, resume or clear a goal」。
- **流程回到提示词**：交付流程（Code Mode 批量、呈现、仓库卫生、`tm_memory` 三层、黑板写出）与宿主 goal 读写重新内联进 `src/prompts/lead.ts` / `src/prompts/shared.ts`，无 skill 指针。提示词计价实测（本仓 `estimateTokens`）：Team **8,795** · architect 4,563 · implementer 4,870 · reviewer 5,033 · tester 4,937 · researcher 5,458 · computerUser 4,613 · **合计 38,269**（同日带技能版本为 33,293；内联成本 +4,976）。Lead 自设上限随分段 goal 内联从 8,700 调整为 **8,800**（余 5 token）。
- **分段 goal（Phase 1..N）保留**（2026-12-11，措辞已被上方指令式条目取代）：lead 可自主拆阶段；进入新阶段用 `tm_goal set` + `replace:true`，只替换自己上一阶段镜像的目标（与 ledger 的 `phase N: <objective>` 逐字一致），绝不动用户的；每阶段记 `phase N`、回复一行 `Phase N`，最后阶段复述总 GOAL + ACCEPTANCE。
- **测试**：`test-blackboard` 新增分段 goal 断言与「提示词无 `skill team-*` 指针」负断言；`test-v2-adapter` group 8 新增旧安装技能目录回收用例（带 marker 整目录 / 混合目录 / 用户技能保留）。

## [computer-use 0.0.9] - 2026-12-11

### Added

- **computer-use 0.0.9**（独立版本线，随 `computeruse-v0.0.9` 发布）：指示器视觉 **v6.1**——极光边缘 alpha 0.14→**0.24**（中心 ~0.02，仍明显低于 v5 的 0.37），物理四边 **1px→2px** `#E6B450` 暖金线（alpha ~0.85），顶部 360×36 单行 banner（状态点 #4C9AFF / 暂停琥珀 #F59E0B），**84×84** 蓝色光标辉光（中心 alpha ~0.35），可见期 WH_KEYBOARD_LL **Esc** 停止/交还钩子（自动重复不重复切换，所有按键透传、从不吞键）。4 窗布局保持不变；12 秒实测 **58.6 fps / avg 10.7 ms / p95 16.0 ms / 0 丢帧**，首帧 10.0 ms，`ambient_alpha_max=0.24`、`window_count=4`、`ai_view_blue_pixels=0`。
- 0.0.8 的 **11 工具面**（7 变动 / 4 只读）与审计/截图安全修复保持不变，见下方 0.0.8 段（不重复记账）。

## [computer-use 0.0.8] - 2026-12-11

### Added

- **computer-use 0.0.8**（独立版本线，随 `computeruse-v0.0.8` 发布）：桌面操作指示器 v4——整屏连续等离子场按 `rcWork` + 任务栏条带切片（同一场相邻像素，接缝 ≤2/255）、30px 折角包边、由外向内驻波（4.5/6/9s 局部呼吸、无跑马灯、reach 随亮度 8→30px）、任务栏被染色但 `Shell_TrayWnd` 始终可见、7 窗口（5 边框/状态条 + 2 ambient）、pill 与起止音。
- **computer-use 工具面 7 → 11**：新增 `list_windows` / `focus_window` / `move` / `wait`；预算口径明确为 7 个变动工具 + 4 个只读工具。
- **AI 截图零污染的量化证据**：`--selftest --indicator-probe` 打印 `ai_view_blue_pixels`（必须 0）与 `user_view_blue_pixels`（>0 正对照）；`--indicator-preview` 导出 user 双相位 / AI / ambient 预览。

### Fixed

- **指示器 hide 回退延迟**：ambient 渲染移入独立渲染线程，窗口线程只 memmove+`UpdateLayeredWindow`；7 窗全开时连续 suspend 10/10 在 50ms 内确认，`_shot` 30/30 clean 且 `capture_timeouts` 增量 0。
- **跑马灯**：`strip_intensity` 改为“时间脉动 × 固定空间波纹”的驻波，36 相位扫描每相位 ≥2 个局部峰、全局峰只做局部涨落。
- **审计/截图安全**：活动窗口标题只记长度 + sha1 指纹；`capture-contaminated` 第三裁决；suspend 竞态由渲染线程修复覆盖。

## [1.11.1] - 2026-12-11

### Added

- **两个按需技能（宿主 2.5.x）**：`skills/team-workflow/SKILL.md`（交付流程：Code Mode 批量、呈现、仓库卫生、`tm_memory` 三层、黑板写出）与 `skills/team-goals/SKILL.md`（宿主 goal 读写 + 分段 goal Phase 1..N）。frontmatter 只有 `name` + `description`，description 形如 `<内容>. Load it when: <触发…>.`（194 / 199 字符，**≤200 是硬约束**——宿主每步只广告 ID/name/description，无 description 不广告）；prompt 只留一句按需加载指针（`src/prompts/shared.ts:78`、`src/prompts/lead.ts:15`），第一次写黑板 / memory add、设置或替换 goal 之前才加载，never for its own sake。
- **分段 goal**：lead 可自主拆 Phase 1..N；进入新阶段用 `tm_goal set` + `replace:true`，只替换自己上一阶段镜像的目标（与 ledger 逐字一致），绝不动用户的；每阶段 ledger 记 `phase N`，回复一行"进入 Phase N"，最后阶段复述总 GOAL。
- **生成器投影技能**：`gen-v2-config.mjs` 现在写 7 角色 + 6 命令 + 2 技能到 `<config>/skills/<id>/SKILL.md`（marker、幂等、拒覆盖非本工具文件）；`package.json` `files` 含 `skills`。
- **`skill` 权限只放 `team-*`**：action `skill`、resource = 技能 ID、最后匹配胜；只发 `{"team-*":"allow"}` 一条，**不发** `*` 规则（用户自己的技能不产生我们的规则，落宿主默认 ask；`*` deny 会让技能隐藏，绝不能拿它打底）。`mergeTriples` 仍按 action 合并（回收旧版 `skill:*:deny` 的必需路径）；代价：用户手加到 **Team 角色文件**上的 `skill` 规则会在重生成时被回收（回落宿主默认 ask；用户自己的 agent 不受影响）。

### Changed

- **提示词瘦身**（本仓 `estimateTokens` 口径）：Team **8,193**（距 8,700 自设上限只剩 7 token）· architect 3,834 · implementer 4,141 · reviewer 4,304 · tester 4,208 · researcher 4,729 · computerUser 3,884 · **合计 33,293**（前值 37,967，2026-12-05）。

## [1.11.0] - 2026-12-05

### Added

- **会话内 CLI 禁门（永久门，用户要求）**：新增 `src/host/v2-shell-cli-guard.ts`，注册 `ctx.shell.hook("create.before")`，对 ours 会话拒绝 `opencode` / `opencode-cli` / `claude` / `codex` / `gemini` 为首 token 的调用（含 `cmd /c` 与 `&&`/`;`/`|` 的后续分段）；**放行**两类——`opencode plugin add|list|check|update|remove`（管理命令，不建会话）与文档化零 token 沙箱 boot（`--standalone` + `--model nope/nope`）。新配置键 `nestedCliGuard`（默认 `on`，非红线，注册表 61 键）；12 个 `cli_guard_*` 计数进 surface/shutdown，`tm_stats` 新增「会话内 CLI 拦截」小节，四态文案互不相同（无输入 / 拦了 0 次 / 没地方拦 / 用户关闭）。
- **`agents_merged_conflicts`**：权限三元组合并时若同一 action 出现不同 effect，按 `deny > ask > allow` 取更严，并在启动行上报冲突（出厂矩阵为空）。
- **提示词：CLI 管理命令放行 + 更新口径**：lead 与六专家共享红线里显式允许 `opencode plugin …` 与用户要求的 `opencode service restart`；写入"代码走 `plugin update` / `@latest` 自动升级、prompt/三元组走 `gen-v2-config`、未监视本地依赖才需 restart"的三段口径。

### Fixed

- **权限 action 名（2.4.5 实测）**：`write` 工具在 `permission.evaluate` 上报的是 `edit`（真实会话 `guard_actions … edit=18`，无 `write`；官方 action 表亦无 `write`/`patch`）⇒ 映射改为 `write→edit`、`apply_patch→edit`；`apply_patch` 从 `NEVER_ALLOWED` 移除（它原本全角色 deny，只改映射会把 `edit` 收紧成 deny）。行为等价：各角色 edit 与 write 本来同效，消失的只是宿主从不评估的死规则。
- **提示词（气泡渲染）**：`## Presentation` 曾教人用普通围栏代码交付，而宿主气泡只渲染 GFM 表格、普通围栏按原文显示（mermaid 为例外）；改为"表格渲染 / 短片段 inline code / 长输出给看板或文件路径"。
- **文档（2.4.5 复核）**：`AGENTS.md` 10 处 + `docs/v2-port-notes.md` 新增 `2026-12-05` 节（59 条断言分级、8 条过期、15 条待探针配方）+ `docs/research/plugin-loader-contract.md` 注记 + `agent-data-exchange.md:112` 作废注记。要点：插件**可以**在 `setup` 注册 agent/command（`editor.update` 是 upsert，2.4.5 实测创建→`ctx.agent.get` 读回）、`.opencode/plugins/` 自动发现在 2.4.5 生效（2.0.16 的否定结论作废）、`ctx.permission.assert` 存在（弹窗行为待真实回合）、`ctx.session` 有 20+ 方法且**无 `children`**。

### Changed

- 提示词词数（本仓 `estimateTokens` 口径）：Team **8,682** · 六专家合计 29,474 · **总计 38,156**（自设上限 8,700 / 38,500）。

## [1.10.0] - 2026-12-05

### Fixed

- **完成信封改名使 `tm_join` 永远报"运行中"（宿主 2.4.4 现场缺陷）。** 2.4.4 注入的标签变成 `<background-result kind="subagent" sessionID="ses_…" state="completed" description="…">`，而历史扫描与正文解析各自只认 `task` / `subagent`，于是 `completion_envelopes:0` / `completion_settled:0` 落在一个已经结束的子会话旁边。三写法现在同时被**结算**与**取正文**两路接受，标签名单唯一真源 `HOST_COMPLETION_TAGS`（`src/task-offload.ts`），两路共用同一个 `partInjectionReading` 门；结算词表唯一真源 `historyStateOf`——`state="interrupted"` 与任何未识别状态都归 `error`，不再被读成已结算。
- **引文 / 人手粘贴 / 未识别标签不再误结算，且各自计数。** `injectionMarkOf` 三态 `host|typed|unknown`：`synthetic:false` 的 part 既不结算也不取正文，缺标记的 part 仍按位置判据接受；`quoted` / `malformed` / `typed_refused` / `unmatched_tag` 四格把"我们拒绝了"从"宿主没注入"里拆出来——认不出 ≠ 没交付。
- **`SESSION_ID_SRC` 截断修复。** 会话 id 文法放宽到允许内部下划线，`ses_child_9` 不再被截成 `ses_child` 并生成幻影子会话行；settle 与取正文走同一条文法。

### Added

- **宿主内建命名空间门禁 `src/host/v2-hostns-gate.ts` + 新配置键 `hostNamespaceGate`（默认 `on`，非红线；注册表 60 键）。** 2.4.4 实测 `automation_*` 从不进 `permission.evaluate`、`opencode_*` 的 evaluate 不一致，故门禁落在能看见两个命名空间的 `execute.before`：读动词七角色放行、写动词仅领队、未识别形状 `unshaped` 放行并计数；`generate_*` 两个 seam 均未观测，**不写规则**。计数 `hostns_seen/read/lead/refused/after_denied/after_unrefused/foreign_skipped/unknown_skipped/no_agent_skipped/threw` 上 surface + shutdown 两行。
- **`session.hook("http.request")` 只观测层 `src/host/v2-http-observe.ts`（ADR 候选 2）。** 只记名字 / 计数 / 布尔（`fired` / `eventKeys` / `hasSessionField` / `responseInitiallySet` / `shapeMismatch` / scope 三桶 / `threw`），全仓不写 `event.response`——回答或改写模型 HTTP 会踩前缀缓存、Team 隔离和重试归属三条原则。
- **交付三态与信封四格进入观测。** `delivery` = `direct|catalog|unknown`（缺失绝不渲染成 `direct`）、`probe_envelope_tags` 记录探针实际见到的标签，完成四格与 `hostns_*` 一并上 `v2-surface` / `v2-shutdown`。
- **禁止在会话内调 CLI 做临时测试（用户要求）。** 不 spawn 宿主 CLI / agent runner、不建嵌套会话、不把用户项目当试验场——嵌套会话会污染用户的会话列表与项目管理；唯一例外是文档化的零 token 沙箱 boot（`opencode-cli run --standalone --model nope/nope` + `HOME`/`USERPROFILE`/`TMP`/`TEMP`/`OPENCODE_CONFIG_DIR` 全重定向 + `TM_STORE_RECLAIM=off`），仅限验证宿主/插件本身，且必须在回复中声明。

### Changed

- **`previewMaxTokens` 默认 80 → 120（预览变宽，代价是每次卸载多付固定开销）。** 用户在 2.3.2 主机上核完 `read` 的治理链路后决定放宽预览：硬上限落在单一真源 `src/tm/config-layers.ts` 注册表（`preview.ts` 的 `?? 120` 兜底同步对齐，避免两条默认值漂移），提示词 / 工具描述 / 两份 README / 安装指南 / AGENTS.md 同步改写。`src/tm/stats.ts` 的 `PREVIEW_FALLBACK_TOKENS` 仍为 80：那是老轨迹事件（未记录 `preview_tokens`）按当时上限记账的估算兜底，跟本旋钮无关。
- **后台子代理旗标不再是前提（宿主 2.3.0 起）。** changelog 原文 "Subagents now return immediately, continue in the background…"；安装器现按宿主版本条件化——`<2.3.0`（含探测失败）仍设置 `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS`，`≥2.3.0` 不设、只打印清理命令，1.18.x 路径照旧设；prompt / 安装器文案不再把它说成"开关"。
- **Step 0 的 Goal 镜像到宿主原生目标，且只在授权之后。** ≥2 派发：用户批准计划后才 `tm_goal {action:"set"}`；0-1 派发：Step 0 末尾（有 Step 0a 时在 align 之后）；纯问答不设。`active` 时仅当 `objective` 与本轮写入 `tm_ledger` 的镜像文本逐字一致才 `replace:true`；`paused` / 未知状态 / 非自己镜像（用户的 `/goal`）不替换，报告并请示；绝不擅自 `clear`；`set` 是 fire-and-forget，只报已提交，下一轮 `status:"active"` 才算生效。
- **提示词瘦身：48,224 → 37,967 tok（−21.3%，本仓 `estimateTokens` 口径，2026-12-05）。** Team 8,695 · researcher 5,425 · tester 4,904 · reviewer 4,999 · implementer 4,836 · computerUser 4,579 · architect 4,529；lead 距自设 8,700 上限仅 5 tok，后续加句必须同文件压缩。

### Docs

- **2.4.4 文档校正。** AGENTS.md：两行不存在的文件路径改为 `src/host/v2-guard.ts` 的实际行号（`isBackgroundTruthy` `:255-266`，shell 超时钳位 `:885-980`，接线 `src/host/v2.ts:522-529`）并补 v2.3.1 "超时转后台 + 前台 `timeout:0` 等于 120 秒"的语义；`ctx.agent.default` 拆成"运行时没有 / AgentDraft 上存在但生效未证实"两句，并把 2.1.4 旧结论改成历史的一环；补 ctx 形状（26 域、`experimental` 五子域、无 `session.children`、session 记录无 `agent` 字段）、完成信封三写法、ACK 以 `parentID===caller` 为先验的裁决与残留风险、生效边界（安装副本 + `opencode service restart`；`agents/*.md` 只承载 prompt 与权限三元组）。README 双语补 `hostNamespaceGate`、`defaultAgent` 的准确说法、2.4.x 支持与 60 键计数；`docs/v2-port-notes.md` 追加 2026-12-05 的 2.4.4 实测节。

## [1.9.10] - 2026-11-12

### Removed

- **上下文裁剪（prune）功能整体移除（用户决策：缓存命中率 > 上下文缩短）。** 现场测量坐实其代价：prune 每轮改写历史中段，供应商前缀缓存从第一条被改的消息起整段失效——某真实会话 prune 活跃期平均命中 ~14%（对照期 ~96%），多烧约 4650 万输入 token；把裁剪集冻结的那一轮命中立刻回到 99.8%。曾实现滞回版（高水位触发 / 低水位目标）缓解，但用户拍板**直接删除**：宿主自身 compaction 足以兜底，而任何改写历史中段的操作都在制造本不存在的缓存重置。删除 `src/host/v2-prune.ts` 整层及全部接线、sha256 句柄去重机制、能力矩阵 Context Pruning 行、状态卡「上轮修剪」行、`tm_stats` 裁剪渲染、surface/shutdown 观测行全部 `prune_*` 字段。**配置注册表 65→59**，移除 6 键：`prune` / `pruneAtPercent` / `pruneKeepTailPercent` / `pruneOffload` / `pruneProtectPatterns` / `pruneFallbackContextTokens`。旧 `team-mode.jsonc` 残留的 prune 键按 unknown key 警告并忽略（设计行为，未加 deprecated 空操作键）。保护项完好：v2-usage 读取器（窗口占用仍用）、`pipelines.govern`（原生卸载）、compaction 存活清单、宿主自身压缩。顺带清除 prune 删除后失去唯一调用方的 `pipelines.alwaysOffload` 死选项。验证：全套件 8/8 绿 + correctness 评审五焦点通过 + 反例仪式；净删约 2100 行，无新依赖。

### Added

- **升级提示词（README 中英 TL;DR）。** 复用安装提示词的「粘给任意编码 agent」范式，指向安装指南「更新」节：优先重跑安装器（唯一带迁移）、手工升级必须重跑生成器、`opencode service restart` 生效、核对 `default_agent` 仍是 Team。

### Changed

- **安装/升级后验证改为零会话（用户决策：不许给用户留空会话）。** 安装指南 Step 4 与「安装 agent 指令 5. Verify」不再用 `opencode run`（连 `nope/nope` 探针也不行）、不再要求开新会话；必做核对改为三项——7 角色文件、配置回读（跨 json+jsonc 恰一条插件条目、`default_agent="Team"`）、启动证据（宿主日志 `loading plugin` 行或最新 run 的 `v2-boot` 轨迹行）。原 tm_stats / JIT 演示 / tm_ledger 冒烟移入「可选——活会话核对」节并标注会创建会话。install.ps1 / install.sh 自检打印同步（顺带修正过时角色列表 team→Team、补 computerUser）。安装 + 升级提示词也写入该零会话约束。`scripts/acceptance.mjs` 沙箱隔离、不污染用户会话，豁免。

### Docs

- **goal 功能 2.2.7 复核（host-goal-feature.md 新增 dated 节）。** 文档面四页（server/effect/rpc/overview）+ 只读二进制窗口扫描双重确认：`opencode.goal` 仍只注册 `get` 一个 RPC 方法，无写 RPC，写路径仍是 `/goal` 命令；事件订阅 live-only（官方引文）坐实「下一轮 status 拉取兜底」是必需。`tm_goal` 无需改码。

## [1.9.9] - 2026-11-08

### Fixed

- **`tm_fetch` 的两处"把它藏起来"（用户现场缺陷修复）。** 现场链条：`execute` 程序里
  `tm_fetch {ref, fields:"items[].path"}` → ①句柄载荷不是可解析严格 JSON 时 **`fields` 被静默忽略**、
  回退 `lines` 把整段 23KB 原文返回；②那段原文又作为 `execute` 的结果被 JIT **二次卸载**成新句柄——
  用户点了两次"取全文"，两次都只拿到预览。
  **P1**：`fields` 给了但用不上（句柄非 json / 载荷非严格 JSON）时**不再回退正文**，改回紧凑自述
  （`未生效: <原因>` + `total_lines` + 结构摘要 + 下一步），轨迹落 `fetch/fields_skipped`
  （只记 path 与 `parse_failed|non_json`，不记载荷字节）。`matched:0` 的合法 JSON 走原有小回复，语义未变。
  **P2**：`tm_fetch` **实际交给调用方的字节**（分页正文、structure 渲染、以及 `fields` 的成功投影回复）
  在共享 pipeline 上登记 sha256（64 槽 FIFO，只存哈希不存正文、不落盘）；`execute` 结果若与之**逐字节相等**
  且**本来会被卸载**，则放行原文、计 `native_fetch_passthrough`、轨迹 `passthrough_fetch`——隐藏它的是
  `execute` 层（内置浏览器 JIT 的同一层），这一条是唯一豁免：**拼接/包裹/切片即失配 → 照常治理**（保守方向），
  `shell`/`read`/浏览器快照的治理一字未松（回归钉在，20KB 快照仍 capped）。注册表随进程消失：重启后取旧句柄
  = 回到旧行为（该页会重新被治理）——注释写明，非泄漏。观察面：`tm_stats` 的启动小节会打印
  `其中 N 次是刚取回的载荷直通（不二次隐藏）`（0 不打印）。
  两轮独立验证：tester 端到端复现原症状（16.9KB 非严格 JSON + fields → 160B 自述；取回文本经 execute →
  逐字直通、`passthroughFetch=1`、无新句柄；同尺寸任意文本/拼接 → 照常卸载；`browser_snapshot` → 仍 cap），
  reviewer 两轮 approve（0C/0M，3🟡+3🔵 全修：投影回复也登记、豁免只在"本会卸载"时计数且阈值表单源、
  容量 64+淘汰语义、diff 内死码清零、stats 打印、真实实例端到端）。无新依赖。

## [1.9.8] - 2026-11-07

### Fixed

- **评审建议硬化批（`78e7d48` correctness 评审的三条非阻塞建议全收）。** ① 无名事件不再直接跳过改写：
  `scope.agentOf(sessionID)` 兜底（存储里只有 Team 七角色名会被学会，foreign 早在 `decide()` 被挡），兜底也
  拿不到才 `noAgentSkipped` 且不碰 args；误标残余面=同一会话中途换 agent（`v2-retry`/`roleOfSession` 早就吃
  同一个口径，非新引入）。② `test-v2-adapter` 的 ocBody 切片加 end-marker 守卫——`indexOf` 返回 -1 会让
  8 条"计数在闭包内"断言退化成"文件里任何地方存在"=恒真，正是本仓库禁的"不会吭声的断言"形状；另加反向钉。
  ③ 7c3(d) 的"磁盘无秘密"从只扫 `steps.jsonl` 改成**递归扫全 store**+防空扫描断言。造红两次（dist 桩 +
  坏锚点）各贴原文。7c2=6、7c3=24 断言。
- **R6 路径红线不再认 `envProtect: "off"`（PRODUCT_BUG，方向 (a) 修复）。** 既有实现里 `off` 在**四个面**把 env 文件
  路径红线整体短路（`classifyPathFields` / `inspectToolCall` / `pathGuard` / `applyV2EnvFileInputGuard`），而同一条红线在
  URL 面（`webGuard`，arity=1 无 mode）与浏览器面不短路——AGENTS.md 的「env-file paths … stay refused under every
  setting」在代码面前是假的。blame 证明短路早于 `2469ab4`（c75c26f5/392bdf5f），**该提交只是把门面齐到了同一错误行为**；
  测试者 ses_e5920e 用 242 条断言坐实双标并按"不许顺着实现固化缺陷"留下刻意红的 8e，修复后 8e 自动转绿
  （组 8 现 246 条全绿）。现在 `off` 只剩它名该管的东西：**细粒度 ask 面 + extra-deny**（偏好有同意路径，红线没有）。
  反证是成组的：只修 3/4 面时 `tsc` 先响（TS2367 类型收窄暴露死分支）、套件红在
  `off does NOT lift the env-file path red line (resolution (a))`——证明断言盯的是"四个面一致"而非单点。
  遗留期望同批翻转：`test-v2-adapter` 三条（off→deny 一族 + `pathGuard` 形状），断言消息改写为自述新契约，不留化石。
  后续文案半（`ses_e58faa`）：`pathGuard`/`applyV2EnvFileInputGuard` 两条**拒绝文案**补上范围分句
  （`envProtect 的 off 不管这条红线，它只关细粒度 ask 面`），`envProtect` 键 `doc` 同口径——设过 off 的用户
  遇到新拒绝时，文案自述原因，不像"配置被无视"；`pathGuard.length===3` 进组 20 护桩（删 `_mode` 会同时红
  tsc TS2554 与该断言，造红验证过）。
- **本批唯一的下划线形参（自述，免得读成逃生口）**：`pathGuard` 第三形参改 `_mode`——保留 arity（位置调用点与三条断言仍传 3 实参）、
  值刻意不读，代码注释与断言消息钉死。这不是 2469ab4 那条「无 `_` 改名」被打破：那是那一轮的清点；TS 官方豁免带文档在此适用。
- **口径精度一批**：`config-layers.ts` 的 `envProtect` 键文档不再宣称"off 即关掉环境防护"；`gate-predicates.ts` 的
  false 语义钉为"没有注入的 ask glob 管辖它"（放行短路在 `inspectToolCall`/`shellGuard`，不在本函数），活依据补
  `v2-guard.ts:150`/`v2.ts:748`（`bashAskPatterns` 本 revision 无生产调用方，旧注释把依据押在它身上）；
  `test-hosthooks.mjs` 删掉冒充契约的多余第 4 实参；组 42 说明加"闸门仅覆盖 `src/**/*`"限定。**明确不做（领队裁定，非作者自留）**：
  `v2-tail`/`v2-session-instructions` 两份 `isOff` 的写法统一——为风格改动正在执法的 v2 层，纯风险无验收。

### Added

- **子代理禁用后台执行——提示词 + 执法两层（领队明确豁免）。** 用户机理（原话入档）：子代理一结算正文即
  送达领队，**此后的后台唤醒既不回流已结算的子会话、也不上传给领队**——被后台化的工作没有任何接收者，
  静默丢弃外加白付的启动开销。层一：SHARED_RULES 新节 `## No background execution (hard rule)`
  （六专家全员，含"前台+显式 timeout / 拆小批同轮 / tee 日志自取"的替代路径）；顺手消掉一处**自相矛盾**——
  原 `## Command time budget` 竟主动推荐 `shell background:true`，已改写并把旧钉转成否定钉。
  层二：领队 `## Delegation` 加自知条款——**领队自己的 background 唤醒本来就回得来，不受禁令**；但专家报告里
  出现"调用被改成前台"时那是执法在生效，不是故障。层三（硬面）：`v2-guard.ts` 新导出
  `applyV2NonLeadBackgroundDeny`——非领队 Team 会话 `tool.execute.before` 里 truthy `background`
  （`true`/`1`/`"true|1|yes|on"` 串）改写为 `false`，**继续同步执行而非失败**；`subagent` 工具无条件跳过
  （与既有反向强制 `applyV2BackgroundForce` 零交集）；无名字会话不碰（`noAgentSkipped`，改写实参的层只对
  有名字的调用动手）；foreign/unknown 不碰；每次改写落 `bg_forced_foreground` 轨迹（tool+角色+会话，
  **不含 args 值**，R6 口径）并上 `v2-surface`/`v2-shutdown` 两路计数。
  测试：`test-blackboard` 组 `8e`（70 条，双向钉——专家含禁令、领队含自知且不含自禁句式）+
  `test-v2-adapter` 组 `7c2` 与 setup 全链端到端组（非领队被改 / `subagent` 反向强制回归 / 轨迹无 args /
  领队原样）。造红各一次贴原文。
  token 实测（estimateTokens，HEAD→工作树）：六专家各 +191/192（SHARED_RULES 摊全员，这是首个
  整族移动的规则类），领队 +206（仅自知条款）。

- **computer-use 零重启升级（一次重启是下限）。** 新版本装进 `<releases>/<version>/` 带版本的独立目录——Windows
  不换运行中的 exe（`os error 32` 的根因），但**新版本从来不去覆盖旧文件**，安装可在 OpenCode 运行时完成；宿主只在
  启动时读 MCP 的 `command`，所以**剩下一次重启**，文档明写零次做不到。MCP `command` 改指走
  `config-surgery.cjs`（原子写 + 严格读回见 `b8df98d`）；旧 release 目录**绝不当场强删**——挪进
  `.pending-delete/` 由下一趟回收（`-ComputerUseReclaim` / `CU-ReclaimReleases` 单独入口，两趟语义实测）。
  selftest 不绿则配置条目一字不改、回执丢弃、明说「仍是旧版本在跑」。独立验收判 7 条（0 critical / 3 major：
  sh 守卫漏最后一项、helper 非原子写、README 停在两次重启——三条全部修掉，见 Fixed）。
  **端到端未跑的腿如实记录**：真实 wheel 的 `uv tool install` 两腿（成功/失败）属代码顺序级静态判定；
  宿主重启一次后新 `command` 才生效是宿主的 MCP 连接边界，不是本机制能省的。

- **领队收到「目标」时先头脑风暴，再出 Plan，再等批准（Step 0a）。**
  用户要求（2026-11-04）：提出目标时先对齐信息再出计划。
  新节 `## Brainstorm the goal before planning (Step 0a)` 插在 `## Goal directive` **之后**、`## Triage` **之前**——位置被
  `indexOf` 断言钉死，因为它必须发生在分类之前：一条 `fix X` 走进 Triage 就变成工作单了，那时候再问就晚了。内容：
  触发条件限**目标/期望状态**（明确的一行修、一个提问、`fix X` 一律不开会）；发散**有界**（≤3 个候选读法，每条一句代价）＋
  未知项/约束/成功判据三张清单；所有问题**批量进同一条消息**；顺序 brainstorm → align → Plan → **end turn and wait**；
  它是**加在**既有 count-based 审批门之前的一步、不替换它；用户说「开工 / 自迭代 / just do it」时本回合余下部分跳过它；
  `tm_goal set` 之前也必须走一遍（目标设出去就是用户的契约，事后不能拿"我当时想清楚了"补救）。
  代价按角色实测：只涨领队 **+272** token（8 981 → 9 253），其余六个角色**增量为 0**。
  `test-blackboard` 新组 `8c` 用 **17 条自计数断言**钉住位置、适用范围、词序、"审批门未被替换"与"预授权豁免"；
  造红两次（改标题一个字符、整节删掉）都当场红在 786 行。
- **`Brevity discipline` 给 Step 0a 显式让路（修掉一处会自我阉割新规矩的矛盾）。** 原句「User-visible planning text
  stays ≤5 lines」按字面会把 Step 0a 要求的 3 条读法 + 三张清单压没——提示词自相矛盾时模型二选一，选中的多半是旧的。
  现在 ≤5 行被限定为其本来的管辖面（**路由与派工文本**），Step 0a 回合是**唯一显式豁免**且自带边界：3 条读法各 1 行、
  三张清单各 ≤3 bullets、问题并进同一条消息、**没有第二轮**；豁免不传染——Plan 仍 ≤30 行、0-1 派工通知仍 1-2 行。
  断言组 `8d`（26 条）全部跑在**节切片**上：豁免若不在 `## Brevity discipline` 之内点名 Step 0a 的节名就红，
  全文 `includes()` 能撞上别处的同名引用这一逃生口被位置断言单独钉死。造红两次：删豁免句 ⇒
  `exactly one exception is declared` 红；把上限句改成"无上限" ⇒ `the ≤5-line cap is still stated` 红——
  证明这不是用一个新矛盾换掉旧矛盾。代价：只涨领队 **+204** token（9 253 → 9 457），六个专家增量为 0。

- **防屎山规则进了三个角色的提示词（只加在动手的那三个）。** 实现者拿到一条**动手前的阶梯**：YAGNI →
  标准库 → 仓库里已有的东西（先 grep 再写）→ 已装的依赖 → 才允许新代码，外加 **rule of three**
  （没有第二个真实调用者就不许有接口/包装/工厂/注册表/配置旋钮）和一段**交付自检**（报出增删改文件数与净行数、
  删掉自己造成的未使用导出/参数/导入、不许留 `TODO`/`FIXME`/注释掉的代码、每一行都要回答"哪条验收标准要求它"）。
  评审拿到 **`## Structural rot`** 一节：五条**可 grep 判定**的信号（重复实现仓库已有的逻辑、只有一个调用者的新抽象、
  diff 里的死代码、职责漂移、为 stdlib 已覆盖的东西新加依赖），并明确**只判这次 diff 引入的**，存量腐化只是背景。
  领队把这四条写成**standing acceptance criteria**，位置在 Step 0 的 `## Goal directive` 里、`## Triage` 之前——
  所以它不能在一次派工里被重新讨论掉。
- **死代码从"评审抓"变成"编译不过"：`tsconfig.json` 打开了 `noUnusedLocals` + `noUnusedParameters`，并清掉全部 17 处存量。**
  清理**逐处分类**，不是删行了事：13 处是真死代码（未用导入、退役 `tm_read`/`tm_grep` 留下的 `ctxDir`/`workspaceDir`、
  三份 `v2-tail.ts` 的 `isOff` 复制残留——键是 `enum:["on","off"]`，求值顺序是**先归一后读**：字符串 `0/false/no` 由
  `coerceValue` 归成 off，**非字符串类型（JSON 布尔 `false`、数字 `0`）则在 `typeOk` 处整层丢弃、回落默认**（方向是
  fail-toward-on——用户写布尔假值关不掉该功能），故读到的值域只剩 `"on"|"off"`，`!== "off"` 本就完整）；
  **4 处是"值本来该被用而忘了用"**，见下条。**`2469ab4` 一轮内**禁止的糊法一条没用：全仓 `@ts-ignore` 零命中、无 `_` 改名、无 `void x`（下一轮 `65f738f` 有一个经评审批准的下划线形参，见 Fixed 段 `_mode` 行）。
  `test-v2-adapter` 新组 **42** 把闸门钉成断言（两 flag 必须为 true + `tsc --noEmit -p` 必须零 TS6133/TS6196），造红方式是真的
  加一个未使用局部变量 ⇒ `src/envprotect/hook.ts(30,7): error TS6133`，删除后回绿。
- **两条 R6 面的 (b) 类接线，声明是"零运行时变化"，交给评审复核而不是自证**：`envprotect/gate-predicates.ts` 的
  `isAskGatedEnvCommand(mode)` 加了 `mode === "off" → false`，`hook.ts` 的 `classifyPathFields(mode)` 加了
  `mode === "off" → null`。依据是 R6 的 ask 面只在 `mode !== "off"` 时注入（`patterns.ts:149-152`），off 下返回 true 会
  把判定 defer 给一个**永不出场**的对话框；两个函数都无生产调用方（v1 hook 已删），测试全传 `"strict"`。
- **两个真实缺口被挖出来，记在这里，不在本轮偷修**（修它们=改行为，要用户点头）：
  ① `envProtectExtraDeny` 在 **v2 没有任何生效面**——`shellGuard`/`pathGuard` 的签名里没有 extra，`src/host` 内
  `git grep "\bextra\b"` 零命中，解析结果只进 `TmDeps.extra` 而 pipelines 除类型声明无人读取；②
  `ResolveLayeredConfigInput.exempt` 是**空旋钮**——被接受、从不查询，红线实际只由 `spec.redLine × RED_LINE_LAYERS` 决定；
  让它生效等于"调用方可解除红线"，那是设计决定，不是清理。两处都已在源码注释点名。
- **规则一律有失败测试钉着。** `test-blackboard` 新增一组 **21 处 `assert` 调用、循环展开后 35 条实际断言**：
  阶梯五步不仅存在而且**顺序**被钉（`YAGNI` < 标准库 < 仓库已有 < 已装依赖 < 才写新代码）、rot 五项逐个点名、
  "评审豁免于单维度规则"这一条本身被断言、领队 standing criteria 的位置用 `indexOf` 卡在三节之前。断言按
  **空白折叠后**匹配，所以重新排文不会红、删掉规则才红。反例造过一次：把 `Rule of three` 改成 `Rule of two`，
  套件当场 `AssertionError: implementer: rule of three present`。

- **computer-use 审计轨有了总量闸门：`CU_AUDIT_MAX_BYTES`（默认 64 MiB，`0` = 不设上限）。** TTL 只回答"多旧"，
  从不回答"多少"——本机实测一个 run 目录就 **27,106,663 B**，而 7 天的时钟远未到点。驱逐单位是**整个 run 目录**
  （半删的 JSONL 比不删更糟），按 `(day, mtime, path)` 最旧优先；**活跃 run 按身份豁免而不是按位置**，有用例把它
  放到最旧那天仍断言存活。**拼错的 env 值回落默认而不是 0**——一次笔误不许关掉唯一的尺寸约束。`usage()` /
  `last_sweep` 把 `over_cap` / `cap_reason` / `evicted[]` / `evict_failed_runs` 全部报出来，删不掉的目录记成
  **失败**而不是"已回收"。TTL 先跑、两趟共用**一次**扫描，写路径节流（每 20 行且 ≥60 s，3 行突发不碰盘）。
- **computer-use 附图有预算、重复帧不再重发：`CU_IMAGE_BUDGET_BYTES`（默认 4 MiB，`0`/负 = 不设上限）。**
  截图是非文本部件，JIT 卸载管不到它，只能生成侧省。去重键 `left,top,w,h|display|max_width`，**只在同一 target
  上比**——跨窗口像素相同照样各自附图。取证面一字不动并有断言：PNG 路径、sha1、审计行、verdict 都不读 ledger。
  措辞硬写"未附图既不表示画面空白、也不表示屏幕没有变化"并给出下一步（读路径 / sha1 / 调大预算），因为**归因错误
  在这个包里是缺陷，不是措辞偏好**。`control_status` 报 `image_attachments` 的 9 个计数，并防御式消费
  `AuditTrail.usage()`：没有方法 / 抛异常 / 返回非对象都成 `audit usage: unavailable`——唯一权威的预算读数
  不能因为兄弟模块改了就先失败。
- **已知边界，写在这里而不是藏进实现**：一个**活跃 run 自己**超限时无可驱逐对象，本进程内收不了口（本机就是
  `27 MB / runs 1` 这一种形状），只能等下个进程回收；`over_cap=1` 挨着 `evicted_runs=0` 就是这个事实的读数。

### Removed

- **插件不再对宿主内置浏览器设任何墙（用户令 2026-11-07「删除我们对内置浏览器的一切保护」）。**
  `src/host/v2-browser-gate.ts` 整层删除（URL/地址红线、env 文件路径、泄漏回落兜底），同族的
  `src/tm/serp-loop.ts`（3 次 SERP 页浏览器抓取节流）、`v2BrowserGate` 配置键（注册表 66→65）、
  提示词里的门禁归属句、`test-v2-adapter` 的门禁牙齿组一并删除。**已接受并写明的后果**：被允许看到
  目录的 Lead/Researcher/Tester 三角色，经浏览器可达云元数据、私网、`file://`——插件不再拦截，也
  不再弹窗询问（2.x 本来就没有对话框）。**没删的**：`tm_webfetch`/`tm_search` 自己的地址红线与
  `webGuard` 执法原样保留（那是我们工具的出网面，不是内置浏览器）；`browser_*` 的角色可见性仍归权限
  矩阵 + 请求层删除；快照截断（`v2-offload` 保留寻址行）仍在。老配置若显式写过 `"v2BrowserGate"`，
  启动会警告「未知键（已忽略，未应用）」并进 `tm_stats` 清单——删掉那行即可，运行不受影响。
  三维度评审 approve；不可授权红线的拒绝语不再把 agent 指向已脱管的浏览器（`webfetch.ts` forbidden 分支同批改口）。

### Measured

- computer-use 合并后的全量：**113 passed, 1 skipped**（改动前基线 87 passed；新增 12 + 15 条用例）。两次造红：
  驱逐顺序改成最新优先 ⇒ `test_audit.py` 两条当场红；`is_repeat` 改成恒 False ⇒ `test_image_budget.py` 四条当场红。
  本机只读读数：`{"bytes": 27106663, "cap_bytes": 67108864, "ttl_days": 7, "evicted_runs": 0, "runs": 1, "over_cap": 0}`。
- **本批已发布**：2026-11-07 npm **1.9.8**（签名 tag `v1.9.8` + GitHub Release）；computer-use **0.0.7** 先行发布（tag `computeruse-v0.0.7`，资产 sha256 `53dc835e…`——构建不可重现，pin 与该枚 wheel 同一提交，禁止重构建后上传）。

- **提示词按角色定价，改前/改后同一次跑量**（`estimateTokens`，不是按字符估）：领队 +150、实现者 +428、
  评审 +370，而 architect / tester / researcher / computerUser **增量为 0**。
- `AGENTS.md` §3 里那组旧定价（2 660 / 4 726 / 6 391）记的是**定义 + 工具 schema 经请求层裁剪后**的口径，
  和这次量的**纯 role prompt** 不是同一个数，已把两处口径分开写明，不再让一个数字冒充另一个。

### Not done on purpose

- 没有新增 `internal-reviewer` 角色，也没有在代码里"注册 agent"——2.x 插件建不出 agent，且现有 reviewer 已经是那个东西。
- 没有自动 `spawnSubagent` 触发审查：插件替用户做控制流，和审批门直接冲突。
- 没有把挖出来的两个 (b) 类缺口**接线**（`envProtectExtraDeny` 在 v2 无生效面、`exempt` 是空旋钮）——修它们要新增 deny 语义或
  打开"调用方可解除红线"，两者都是改行为的设计决定，等用户点头；本轮只在源码注释与本文里点名。
- 没有做 `--image-budget` 的 CLI 旗标（`cli.py` 当时有并行持有者），注入点已就位：`ComputerUseServer(..., image_ledger=capture.ImageLedger(n))`。

## [1.9.7] - 2026-11-01

### Added

- **`tm_goal` 听得见宿主的 `changed` 事件了。** 宿主的 goal RPC 声明了 `events.changed` 并在每次写入时
  emit（2.2.5 实测：`client.events.on` 是一条真的订阅，返回 abort）。`tm_goal` 订阅它，按
  `status|rounds|objective 长度` 去重——我们自己的 `set`/`pause` 也会经由同一条事件回来，不去重就是
  "自己通知自己"；每次真实变更落一条 `goal_changed` 轨迹（**不含 objective 正文**，R6），并把**一行一次性
  提示**放进领队的下一张状态卡（渲染即消费）：`🎯 宿主刚刚把目标改成 complete（第 N 轮）… 这是宿主的判断，
  不是你的验收。`
- **`status` 打印 `boot`**：这条目标是在哪次插件启动时设的。

### Changed

- **目标结束只有两条路，`clear` 不是常走的那条。** 宿主的 reviewer 读你最后一条消息就能判 `complete`，
  所以一句自信的"做完了"才是目标真正的死因。领队提示词现在把这件事说出来；`status` 不再把宿主的
  `complete` 渲染成"已完成/验收通过"，`clear`/`pause` 的回复也带同一句提醒。
- **账本闸门：`clear` / `pause` 在账本还有未完成项时直接拒绝**，并点名是哪些 id；`resume` 从不拦。
  读不到账本时回复**明说"这道闸门没有生效"**，绝不把"没看见"当成"没有"；拒绝发生在任何宿主调用之前。

### Verified

- **写接口确认（行为测试，不是读代码）**：在客户端定义里声明 `set`/`clear`/`pause` 再真的调用，宿主原话
  是 `Unknown RPC method: opencode.goal.set`（`.clear` / `.pause` 同），而 `get` 正常。目标状态存在它自己的
  kv 命名空间里，`ctx.storage` 读回 `undefined`。**`/goal <objective> | pause | resume | clear` 仍是唯一写路径。**

## [1.9.6] - 2026-10-31

### Fixed

- **修剪把 `tool-result.result` 换成了裸字符串——那会让整轮请求失败并杀掉会话。** 宿主读的是
  `part.result.type` / `.value`；裸字符串让 `type` 变成 `undefined`，`encodeJson(undefined)` 抛
  `SchemaError: Expected a JSON-serializable value`，而它是 Effect defect，直接掀翻整轮
  （实测：4 秒后 `Failed to drain Session`，会话不再恢复）。现在只把 stub 写进原信封
  （`{type:"text", value:stub}`，`content` 类型的数组槽单独处理），`tool-call.input` 一律保持
  对象（`{}` 或 `{pruned: …}`）——字符串形状在 Anthropic 上会 400，在 OpenAI 上会被当成带引号
  的字面量而不是参数。修复来自 **@HX-Wrdzgzs**（PR #3），合入前已在本地跑过它的分支与反例对照。

## [1.9.5] - 2026-10-31

### Added

- **`window:` —— 一次调用只关于一个窗口，不是整个桌面。** 七个计算机使用工具都接受
  `window: "<标题子串>"`，只在 `call_tool` 一处实现：`screenshot` 裁剪到该窗口且**不改焦点**，
  五个变更类工具先聚焦、执行、再把用户原来的前台窗口还原。零匹配不是崩溃
  （`window-not-found` 点名子串并让你先截图看 `active_window`）；多个匹配取面积最大者。
  钉了 6 条测试，其中两条是"工具本体永远看不到这个 key"和"截图不许抢焦点"。
- **工具描述改成第一句就是契约。** 宿主在 Code Mode 目录里只显示描述的第一行（约 120 字符），
  我们原来把 `expect_title 必填` / `include_image 默认 false` / `no-observable-change 不是失败`
  都写在第二句以后——模型一个字都没看到，这才是每个 agent 都得先摸索一遍的原因。现在 7 个
  工具的首行窗口里装的就是用法，`initialize.instructions` 收成一张速查卡。

### Changed

- **新增第七个角色 `ComputerUser`，桌面控制收紧成 `Team` + 它。** 模板常驻生成（`mode: subagent`，选择器里仍然只有 Team），
  Lead 的提示词写明：**只有真的存在 computer-use MCP（我们的或任何等价的）时才派它**，没有就直说缺这个能力。
  `researcher` / `tester` 从允许列表里移除——让一个读不可信网页的角色同时握着鼠标，是本产品能凑出的最坏组合；
  被拒角色走三条已有的拦截层，且每次拦截都计数。
- **computer-use 的文档从安装手册里分出去。** 新增 `docs/computer-use.md`，承载升级规程
  （**两次重启**：摘条目 → 重启 → 装 → 写回 → 重启，因为 Windows 不让替换运行中的 exe；
  或退出 OpenCode 再装一次）、边界、审计格式与排错。`docs/installation-v2.md` 只保留
  "问一次 + 指针"，并明写**装插件时不要顺手去读那一页**——没选择加入这个功能的用户，
  不该在例行安装里读到桌面控制的操作规程。

## [1.9.4] - 2026-10-30

### Added

- **Bounded divergence in the Lead's Step 0.** When the ask has more than one plausible
  reading and none is blocking, the Lead now names up to three readings with a one-line
  consequence each, picks one and records the discarded ones — then never re-opens the
  choice once the plan is approved. Deliberately **not** a brainstorm: quantity is not a
  goal and rounds are the unit of cost.
- **The Architect lists two or three candidate designs** (or says why only one exists)
  with a one-line trade-off each, before the recommended one. Convergence is one-way.
- **Child session ids are printed whole.** A bare full `ses_…` in a reply is rendered by
  the desktop as a chip carrying that session's title, which is the only way the user can
  open the child being described; an abbreviated id is a dead reference and a fenced one
  stays literal.

### Fixed

- **The installer keeps the wheel's filename when downloading it.** `uv tool install`
  derives the distribution name, version and Python tag from the FILENAME, so the
  guid-named temp file failed with "Must have a Python tag" even though the sha256
  verified. The download now keeps the asset's own name.
- **The installer names the locked-exe cause instead of retrying a rename.** Upgrading
  while the host runs the MCP server fails with `os error 5/32`, and renaming the running
  image is not reliable either (measured: sharing violation). It now prints the exact next
  move — quit OpenCode, re-run, reopen — while still writing zero config bytes.
- **`computeruse` 0.0.3**: the server reported `0.1.0` from a hardcoded string while the
  wheel was 0.0.2 (it now reads `importlib.metadata`), and its panic hotkey never armed
  because `Ctrl+Alt+Shift+F12` was already registered (`err=1409`) — it now tries a short
  ladder and reports the combination that actually armed.

## [1.9.3] - 2026-10-30

### Added

- **可选：计算机使用 MCP（`computeruse`）—— 三层按角色收窄，失败可计数。** 宿主从
  `mcp.computeruse` 拉起一个桌面控制服务器（截屏 / 点击 / 输入 / 按键 / 滚轮 / 拖拽 / 状态），
  插件侧不做控制，只做收窄与观测。**2026-10-30 真机实测后重写：** 请求层删
  `event.tools` 在 2.2.1 上**删不到任何东西**——MCP 工具只出现在 `execute` 的 Code Mode
  目录里，被 deny 的 `architect` 照样调用成功。所以现在是三层：① **`permission.evaluate`
  （主防线）**：实测宿主以 `action=computeruse_control_status` 触发这条钩子，被拒角色返回
  `effect:"deny"`，拒绝语点名角色；② **内层 `execute` 事件**：宿主把程序里的 MCP 调用单独
  报成 `tool=computeruse_control_status` 且 input 为空，这层只判角色、不读参数；③ **外层
  程序文本**：读 `input.code`（实测 wire format）再回落 `program`，拼写表
  `computer[\s._-]?use`（点/下划线/连字符/空格全认）。请求层的 `event.tools` 删除**保留但
  不再是防线**，注释写明它是遗留。**诚实边界写进拒绝语**：③ 是文本级门禁不是沙箱，
  `"computer"+"use"` 拼名能绕过去；绕过去会**当场**写一行 `computeruse_bypass` 轨迹
  （角色 + 工具名）并进 `computeruse_deny_leak`——"没被拦住"不等于"被允许"。计数器：
  `computeruse_tools`（运行时量到的真名）/ `computeruse_deny_leak` / `computeruse_absent`，
  外加第五态 `declared-off-surface`（配置了、也连上了，但不在 `event.tools` 里——**不是**
  "服务器没注册"，措辞上必须分开）。安装指导书（`docs/installation-v2.md`）新增可选小节：
  **先检测、已配置就不问**；否则**只问一次**（两条硬边界：UAC 提权窗口不可达、打进终端的
  文本绕过 R2/R6）；同意 → `-ComputerUse` / `--computer-use` 再验证再重启；拒绝 →
  `team-mode.computeruse-declined` 标记（不能启动任何东西；共用配置助手也拒绝没有 `command`
  的 MCP 空壳）；并给出四步撤销。README 双语同步这一节的边界，包括 `researcher` 读网页 +
  控屏是本功能里最高注入风险组合。

### Fixed

- **The agent picker shows Team only.** The five specialists are `mode: "subagent"` and every
  `/team-*` command now runs as the Lead (`agent: "Team"`) with a dispatch preamble, so a
  command still reaches the named specialist without putting five extra entries in the picker.
  This changes the reason the specialists were `mode: "all"` (working around a command that
  selected a subagent-only role); the commands now select Team and dispatch, which keeps both
  the command and the picker correct.

## [1.9.2] - 2026-10-29

### Added

- **`tm_goal`：宿主自带 goal 功能（`opencode.goal`）的桥。** 宿主 2.2.x 自带一个
  `opencode.goal` 插件，只注册 `get({sessionID})`（返回目标或 `null`）；目标状态存在
  **它自己的** storage 命名空间（DB `kv` 键 `plugin:<utf16hex("opencode.goal")>:session:<sid>`），
  `ctx.storage` 读不到别的插件命名空间（实测），所以 RPC 是插件唯一的读缝。**没有写 RPC**——
  写只能走宿主自己的 `/goal` 命令（`session.command({sessionID, name:"goal", text})`），
  而那条命令会跑完一整轮 goal 流程，因此工具**不 await**（fire-and-forget），答复写明
  「已提交，不是已生效」，并让调用方下一轮用 `tm_goal { action:"status" }` 复核。
  读对所有六个角色开放（子会话向上找父会话的目标，最多 5 层、带环保护；某个父会话**读失败**
  会单列成「没能读到，不能算作"没有目标"」，不冒充空父会话）；写只有领队能发
  （`onlyAgent` 第二把锁），`set` 在已有目标且状态不是 `complete` 时必须 `replace:true`
  （未知状态同样拒绝——fail closed），objective 恰好是 `pause`/`resume`/`clear` 三个词之一时
  直接拒绝——**带引号的同样拒绝**：宿主会先按 `OL()` 剥掉一组成对引号（`"`/`'`/`“”`/`‘’`）
  再判子命令，所以 `"clear"` 在宿主那里就是 clear（比较用宿主口径的 `hostGoalParseTarget`，
  下发的仍是用户原文，不加也不删引号），只有引号的目标按空文本拒绝；超过宿主**实测**的 4000
  字符上限
  （宿主常量 `var xy=4000`，报错句 `A goal objective is limited to … characters`）时
  **在任何调用之前**就拒绝，`pause/resume/clear` 读不到目标时干脆不发命令。三种「没有」互不
  冒充：接缝缺失（`phase=client`）、`get` 抛错（`phase=execute`）、真的 `null`；被 reject 的
  `session.command` 会走 `onCommandRejected` 记一条轨迹行（不落 objective 正文）。已验证宿主
  版本：**2.2.1**。钉住：`test-v2-adapter` 组 4b（19 个用例，含「命令永不 settle 也不阻塞
  调用方」这条 fire-and-forget 反向验证、父会话读失败不许说成没有目标、未知状态必须
  `replace:true`、三个子命令词不发命令）+ `test-blackboard`（领队 prompt 的
  `## Host goal — tm_goal` 段、专家 prompt 的只读一行）。`action` 描述符改成不带引号的
  `status|set|pause|resume|clear`，adapter 才会派生真正的 enum（`tm_ledger.action` 同一个
  缺陷一并修好）。注册面 8 → 9 个受治理工具，六个角色都显式 allow（写由工具内部按角色把门）。

### Changed

- **README.md / README.zh-CN.md: restructured for the 1.9.x line.** The bilingual pair
  now shares one section order (hero → agent install → why → quick start → team →
  what's new → how it works → tools → governance → configuration → troubleshooting →
  uninstall), names the nine governed tools including `tm_goal`, and states the
  2.x-only install path. No feature claim was added that the code does not implement.

### Fixed

- **The config generator's file identity now compares 64-bit inodes exactly (BigInt).**
  `statSync(..., { bigint: true })` plus an exact BigInt compare replace a `Number(ino)`
  check that could treat two distinct NTFS files above 2^53 as one (measured 5 collisions
  among 400 files), which could rename a stale role file over the target and made
  `test-v2-adapter` flake. The suite now pins the counter-example (`2^53` vs `2^53+1`) and
  the real stat path's BigInt types.
- **`tm_goal`'s rejected-command trajectory row is covered at the index layer.** The test
  asserts the row exists, names the seam and the host error, and does NOT contain the
  objective text (R6).

## [1.9.1] - 2026-10-27

### Added

- **`pruneFallbackContextTokens`（默认 `200000`，`0` = 关闭）：目录缺当前模型时的修剪回退窗口。**
  真机现场（2.2.0 + 1.9.0，模型 `lxns-hikari/deepseek-ai/DeepSeek-V4.1-Flash-1017` 不在
  `ctx.model.list()` 里）：`modelLimitOf` 返回 null ⇒ 整轮 `no_limit` ⇒ 该会话**完全不修剪**，
  上下文只能等宿主压缩。现在读不到目录窗口时用该键顶上，每个这样的请求计一次
  `prune_limit_fallback`（`v2-surface` 与 `v2-shutdown` 两行都带），轨迹 `prune` 行加
  `limit_source: "catalog" | "fallback" | "none"`；`0` 时行为与改动前逐字节一致（`no_limit`）。
  回退只喂**修剪阈值**，`[Team 窗口占用]` 条目仍要求真实 `limit.context`——替代分母绝不冒充测量值。
  注册表 65 → 66 条。钉住：`test-v2-adapter` 组 28（200k 回退 + ≈150k 用量 = 75% ⇒ 触发且
  `limit_source="fallback"`；同一场景 `fallback=0` ⇒ `no_limit`、一条不剪）。反向验证：移除
  fallback 分支 ⇒ 该用例红，还原后绿。
- **`v2-cache` 缓存读数与窗口解耦。** 新增 `lastCacheUsageOf(messages)`（只读最新 usage 块，
  缺失记 0、无 usage 块返回 null）与 `cacheRateOf`（与 `cacheStatsOf` 同一分母口径），
  `v2-cache` 轨迹行不再挂在窗口读数上——目录里没有当前模型时窗口正常「不可得」
  （`[Team 窗口占用]` 不显示），但缓存行照写，`tm_stats` 的「缓存命中」段不再误报
  「没有 v2-cache 行」。没有 usage 块仍是零行（不是 0%）。钉住：`test-v2-adapter` 组 36b
  （目录缺模型 + usage(cache 9000/2000/1000) ⇒ 一行 `rate=0.75`、窗口条目 0 条；无 usage 轮零行）。
  反向验证：把发射条件改回依赖窗口 ⇒ 该用例红，还原后绿。

## [1.9.0] - 2026-10-27

### Added

- **`sessionInstructions`（默认 `on`）：易变上下文改写进宿主的 keyed session instructions（2.2.0+）。**
  新层 `src/host/v2-session-instructions.ts` 注册一个 `session.hook("context")`，把四个生产者（状态卡 /
  窗口占用 / 重试指令 / 拆分建议）已经写进同一 sink 的内容 drain 成宿主的四个 key
  （`team-state` / `team-window` / `team-retry` / `team-advice`），只在**内容 sha256 变了**时
  `put`——官方 changelog 的承诺正是 `dynamicTail` 在 2.1.x 上拿不到的三件事：不破 prompt cache、
  跨压缩/回退存活、不额外起一轮。内容消失的段 `remove`，账本清空后旧卡不会挂成陈旧指令。
  三个失败面都落成数字而不是静默：宿主没有该缝（2.1.x 的 `ctx.session.instructions` 是
  undefined）→ 该层不注册、人格把实际值降级为 `fallback-system`（`instructions_absent`），生产者
  走今天的 `system` 路径；`put` 抛错 → 该 key 当轮回退 `event.system.push`（不丢内容）、计
  `instructions_failed`、不记 hash 所以下一轮重试，成功的一轮会摘掉兜底副本；`remove` 抛错只计数。
  按事件对象身份防重放（宿主在进程内重放同一个 context 事件，drained sink 否则会被读成「内容消失」
  而 remove 掉刚写的条目）；每个会话本进程首个请求 `list()` 一次，上一进程持久化的旧条目会被覆盖
  或摘除，而不是悄悄留着。`dynamicTail` 保持原样（默认 off，两者同开时 keyed 指令先 drain）。
  观测：`v2-surface` 与 `v2-shutdown` 两行都带 `instructions`（`on`/`off`/`fallback-system`）+
  `instructions_put` / `instructions_removed` / `instructions_failed` / `instructions_absent`。
  注册表 64 → 65 条。钉住：`test-v2-adapter` 组 40（put 一次且 system 无卡、同状态不重复 put、
  账本清空即 remove、无缝回退 system 并报 fallback-system、put 抛错当轮 system 保底且钩子不抛、
  `off` 一次 put 都不调用），反向验证做过（去掉 hash 门控 → 组 40「同一状态的第二次请求」红；
  去掉降级 → 组 40「实际值降级为 fallback-system」红，还原后复跑绿）。

## [1.8.9] - 2026-10-25

### Fixed

- **`tm_join` 读桥接记录时必须穿过 `raw` 包装（1.8.8 现场回归，2026-10-25）。** 真实 v2 桥接的
  `session.get` 返回 `{ id, parentID, raw: <宿主记录> }`，而 `readHostSessionState` 只读外层的
  `time`/`outcome`——于是 `time.idle` 永远不可见，重启后认领的 27 个**已结算**历史子代理被全部报成
  「运行中（时长未知）」（1.8.7 当时走的是另一条读取路径，所以看起来是对的）。现在两种形状都在同一处
  归一化（外层有 `raw` 就用 `raw`），测试 fake 也改为按生产形状回答（`{ raw: { time…, outcome } }`），
  这条漂移以后会被钉住。真机验证口径：`session_get_resolved` 上升且 `adopt_history.settled` 不为 0。

## [1.8.8] - 2026-10-25

### Fixed

- **`tm_join` 不再把整段会话的历史子代理铺进主表：只列「还可能在跑」的，已结算的只报一行计数。**
  1.8.7 装机后本会话实测：从父历史认领了 26 个已结算子代理，全铺在表里，且每行写「已完成 0s」——
  0s 是拿我们的发现时刻当起点算出来的假时长，用户要的是「看得见还在跑的」。现在历史认领按
  `session.get` 结果分流：**有 `time.idle`** → 结算（`outcome` 取宿主的），不进主表，只累计为派发汇总下的一行
  `另有 N 条已结算的历史子代理（正文可用 ids 取回）`（N=0 不显示）；**无 `time.idle`** → 进主表且标运行中，时长用宿主的
  `time.created` 到现在，拿不到 `created` 就写「运行中（时长未知）」。任何行缺 `startedAt` 又推不出宿主记录时一律
  「时长未知」，不再出现 `已完成 0s` / `运行中 0s`。**显式 `ids` 不受分流影响**：点名一个已结算的历史子代理，照常返回它的
  行与正文（含宿主注入信封兜底）。轨迹 `adopt_history` 增加 `settled` / `running` 两个计数。
- **历史信封不再冒充宿主的判决——`session.get` 说了算（同一改动，反向实测反例）。** 1.8.7 把历史里的
  `state="error"` 信封直接当结论：`tm_join` 报 0 运行中 / 3 失败，而宿主 UI 上仍有 2 个子代理在跑——正是本工具最不该犯的
  那种夸大。现在**每个**历史候选都先问宿主：`time.idle` 才结算（`outcome` 用宿主的 succeeded/error/interrupted），
  回答里没有 `time.idle` 就是运行中，信封的 `state` 一律不算数。只有连按 id 读会话都失败时，信封才做兜底，且行上标
  「按历史信封推断」，不借宿主的口气。钉住：`test-tm-tools` §10-G（G1 已结算只计数 + `ids` 取回；G2 completed 信封但宿主
  无 idle → 仍是运行中且不给正文；G2b state 读取失败 → 信封兜底并标推断；G3c 1.8.7 反例：error 信封 + 宿主在跑 → 运行中、
  全文不出现 `失败：`；G3d 3 个 ack 中 2 已结算 → 主表只剩 1 行 + 「另有 2 条」+ 无 `0s` + 点名可取回），反向验证做过
  （关掉分流 → G1 红 → 还原）。

## [1.8.7] - 2026-10-25

### Changed

- **`tm_ledger` 容量 200 → 1000，且越过上限改为自动归档，不再撞墙式拒绝。** 真机反馈：一个长项目的 lead 在满 200 条后
  被宿主拒绝新增，只能把决策记进项目记忆、后面不再往里塞，用户的评价正是「太小了这个容量」。现在
  `LEDGER_MAX_ITEMS_DEFAULT` 与配置键 `ledgerMaxItems` 的默认都是 **1000**（min 10 / max 100000 不变）。
  并且 `add` 越过上限时先把 `status === "done"` 的条目**最旧优先**移进归档键
  `team-mode/ledger-archive/<sessionID>`：合并已有归档、同 id 幂等、`Ledger.seq` 高水位保证归档里的 `#1`
  不会被重新铸出来；回复里报「已归档 N 条已完成条目（归档共 M 条）」。归档**先写**、清单后写——归档写不进去就
  整体不动，不会出现「已完成条目凭空消失却回一句已写入」。真的没有 done 可归时仍然拒绝，但文案升级为点名
  `ledgerMaxItems`、当前条数与归档条数，并给出两个出口（调大 `ledgerMaxItems` / 先把做完的标成 done）。
  `list` 头部只报「归档：M 条已完成（team-mode/ledger-archive）」，归档正文不铺回清单。钉住：`test-v2-adapter` 3b
  （10 条 done + 第 11 条 → 「已归档 9 条」且真的落到归档键、`list` 报 9 条；第二次溢出归档累加且 id 不重复；
  无 done 时拒绝且文案含 `ledgerMaxItems=12`、两处计数、两个出口；默认值 1000 + min/max 不变；
  归档清空后新条目编号继续、不会与归档撞 id），反向验证做过（关闭归档 → 用例①红 → 还原）。

### Fixed

- **`tm_join` 在服务重启后重新认识子代理：宿主没有 `session.children` 时，从父会话历史里认领（2.1.4 + 1.8.6 实测导出）。**
  原文：插件进程重启后进程内 registry 清空，而 2.1.4 没有 `session.children`，`tm_join` 对仍在跑的子代理答「没有待收集
  的派发」——用户在界面上看得见它们在跑，lead 却据此重复派发。现在 `tm_join` 每次调用读一次**调用方自己的会话历史**
  （v2 上是 `ctx.session.context`，进程内），从中提取两种宿主自己的证据：后台派发的 ack
  `The subagent is working in the background (sessionID: ses_…)`（= 存在且在跑）与完成信封
  `<subagent sessionID="…" state="completed" …>正文</subagent>`（= 已结束，信封正文即报告）。候选**先向宿主核对归属**
  （`session.get` 的 `parentID === 调用方`）才登记为 `via:"host-injection"` 的行；`completed` 行以
  `settleSource:"injection"` 结算，其余仍向宿主问 `time.idle` / `outcome`（唯一带 outcome 的一手来源）。
  `adoption.why` 现在区分三种状态：有 children API 且看过、没有 children 但历史认领到、两边都没有；计数落在
  `adopt_history` 轨迹行（候选数 / 新增数 / 跳过数），已登记的 id 不会被重复认领（幂等）。钉住：`test-tm-tools` §10-G
  （ack → 认领并由 `session.get` 结算为 `已结算(succeeded)`；完成信封 → 正文=信封正文且标 `正文来源=宿主注入信封`；
  同一 id 预登记 → `adopt_history` 报 2/1/1 且不再问宿主），反向验证做过（`childrenFromParentHistory` 返回空 → §10 红 → 还原）。
- **`tm_join` 现在报告宿主后台 shell：`后台 shell：N 个（sh_… 运行中 / sh_… 已完成）`。**
  同一次实测：用户明确说「你的子代理和 shell 正在跑」，而 `tm_join` 对后台 shell 完全不可见。现在它扫父会话历史里的
  `<shell id="sh_…" state="running|completed|failed|error" command="…">`（引号内允许 `>`，否则带重定向的命令会把标签
  截断在 `state` 之前），并在每个回复的末尾——包括「没有待收集的派发」那一轮——追加一节；运行中的明确写
  「还在跑 —— 别重复派同类活」。只报告、不 kill：shell 的生命周期归宿主。钉住：`test-tm-tools` §10-G（空轮也要报；
  running → 还在跑；completed → 已完成且无警告），反向验证做过（`renderBackgroundShells` 恒返回 null → §10 红 → 还原）。

## [1.8.6] - 2026-10-25

### Fixed

- **两条拒绝理由不再互相冒充：`tm_fetch` 的 token 失败不再顺带宣布「载荷已被 TTL 清扫」。** 真机
  2.1.4 实测：`tm_fetch { ref:"tm://runs/nope/steps/s0001/result", access_token:"x" }` 同一句里既说
  「句柄校验失败（token 校验失败）」又说「载荷文件已被 TTL 清扫」——后半句是没人量过的第二种原因
  （根因：`result.ts` 的一条 `HANDLE_INVALID_MESSAGE` 被 token 分支与载荷缺失分支共用）。现在拆成
  `HANDLE_TOKEN_INVALID_MESSAGE`（「句柄签名无效或不属于本存储——确认 ref 与 access_token 来自同一次
  卸载」）与 `HANDLE_PAYLOAD_MISSING_MESSAGE`（保留 TTL 语义），两个分支各说各的原因，谁都不再借另一条；
  `HANDLE_INVALID_MESSAGE` 作为旧别名只留给 `tm/index.ts` 的再导出（值仍是 TTL 文案）。钉住：
  `test-tm-tools`（假 ref 含「签名无效」且不含「TTL 清扫」；有效 token + 无载荷反之），反向验证做过
  （把两条文案合并回去 → 用例红 → 还原）。
- **`tm_join` 不再把「宿主没有 `session.children`」说成「session API 缺失」（真机 2.1.4 实测导出）。**
  原文：`ids` 点名一个不存在的会话时，答复写成「这个宿主客户端没有给出 session.children（可辨认的
  session API 缺失）…我试过的 ctx.session 形状：sessionID→path→flat（宿主最后一次的错误：Missing key
  at ["sessionID"]）」，而实测 `ctx.session.get({sessionID})` 完全可用——把「列不出会话树」与「按 id 读
  不了会话」合成一句，再把最后一个形状的解码错误当成总结论，会让 lead 得出「宿主没有会话 API」的错误
  结论。现在两件事分开陈述：某形状可用时只写「`ctx.session.get` 可用（形状 …）：宿主没有
  `session.children`，按 id 读单条会话可以，列举会话树不行」，只有**每个**形状都失败时才列
  shapes + 宿主最后一次的错误，且措辞是「按 id 读子会话也失败」；`ids` 未匹配时明确说这些 id
  「在本机不存在或无权限」，`adoption.why` 里那句「可辨认的 session API 缺失」也改成「缺的只是列举
  会话树这一条缝」。钉住：`test-tm-tools`（注入 `sessionReaderReport`：可用分支含「session.get 可用」
  与「没有 session.children」、不含 `Missing key` / `session API 缺失`；全失败分支保留
  `sessionID→path→flat` + `Missing key` 且措辞为「按 id 读子会话也失败」），反向验证做过。
- **提示词补上「结算 ≠ 停止」：`tm_join` 报的是宿主会话状态，不是 OS 进程事实（用户 2026-10-25 实测导出）。**
  导出原文：lead 写「所有子代理已全部取消/结算，**现在没有任何进程在跑**。我等你指示。」，而 `tm_join`
  只说了「全部已结算」——那是宿主的会话记录，不代表进程停了；用户质疑后 lead 才去查，并自己承认
  「宿主说'已结算'不等于进程真的停了」。lead 提示词现在有独立一节 `## Settled is not stopped`：
  没有 `stopped` 取消判定、也没有自己做的 OS 核验，就只能写「已结算（未核验进程）」并把核验（或没核验）
  放进 EVIDENCE；「没有运行中的子代理可停」是 idle 判定，不是先前子代理做过或停过的证据；被中断的子代理是
  `interrupted` 而不是 `completed`，引用工具原话；用户质疑结论时先查再答，不复述旧结论。`shared.ts` 的
  `## Evidence rule` 旁给全部五个专科同一规则的简版（3 条）。钉住：`test-blackboard.mjs`（lead 小节 +
  `未核验进程` + `CHECK FIRST` + 每个专科的共享锚点），四条用户可见口径已收进 `VERBATIM_TOOL_STRINGS`。

- **五个专科角色的 `mode` 改为 `all`：`/team-architect` 等命令现在真的能切过去。** v2 文档
  （`/v2/docs/agents`，读于 2026-10-25）写明 `mode: "subagent"` = **只在子会话中运行**，而命令的
  `agent:` 键是**切换当前会话的 agent**——五个专科此前全部是 `subagent`，`/team-plan` 之类的命令切过去
  等于选了一个在主会话里跑不起来的角色。lead 保持 `primary`（它只在主会话用）。T3（只有 lead 能派发）
  不依赖 mode，仍由每个专科的 `subagent: deny` 权限三元组保住——权限矩阵这次一个字没动。
  钉住：`test-blackboard`（角色 mode）、`test-v2-adapter`（生成器投影出的 `mode: "all"`）。

- **不再调用 `agent.default("Team")`：2.1.x 的插件 ctx 没有这个方法，默认角色由安装器写
  `default_agent` 决定。** 2.1.4 只读探针实测 `typeof ctx.agent.default === "undefined"`，`agent`
  域只有 `get / list / transform / reload`；旧代码的调用必然落进自己的 `catch`，而 boot 行报的
  `called-unverified` 是谁都没量过的状态。现在 boot 的 `agents_default` 如实反映唯一真实机制：读全局
  `opencode.jsonc` 的 `default_agent`，写 `installer:Team` / `installer:other` / `missing` /
  `no-config` / `unreadable`（`defaultAgent:false` 时为 `opt-out`，且 `default_agent_check` 同样报
  `opt-out`，不再把「没查」写成 `no-config`）；note 说明「插件 ctx 无 `agent.default`，默认只能由安装器
  写 `default_agent` 决定」并给出重跑安装器的出口。`defaultAgent:false` 语义保留：跳过检查与报告，不再
  暗示插件能提升默认。`v2-types.ts` 删掉 `V2AgentEditor.default` 声明——把调用加回去会先被 `tsc` 拒绝。
  钉住：`test-default-agent`（0 次调用计数 / 四种 installer 口径 / 没有 `default` 方法时不抛且 boot 行
  仍写出 / opt-out）与 `test-v2-adapter` 的同口径用例；反向验证做过（把调用加回 → 断言红 → 还原）。

- **配置层补上宿主的 system（托管设置）层，优先级最高。** 官方 v2 文档（`opencode.ai/v2/docs/config`）除了全局与项目层，还有 `/etc/opencode`、`%ProgramData%\opencode` 这一层，并写明 *Managed settings have the highest precedence*；此前只读全局 + 项目，一旦系统层存在，红线键的作用域判断就不完整，系统层的值也完全不生效。现在层序是 **全局 < 项目 < 系统**（`system` 最后合并）：Windows 取 `%ProgramData%\opencode`（`ProgramData` 缺失则整层缺席，不猜路径），POSIX 取 `/etc/opencode`，解析失败按既有规则**整层跳过并报告**；`perKeySource` 增加 `system`，`tm_stats` 的分层配置小节直接显示新层与其文件有无。**红线键改为只在全局或系统层生效**（`RED_LINE_LAYERS`），项目层（含 `.opencode/`）设置照旧被忽略并按来源层报告——系统层是管理员下发的、不可提交共享，项目文件则相反。`ConfigFileRoots.systemDir` 是可注入的，测试因此不碰真实机器路径（`test-config-layers.mjs` 组 19–22）。

## [1.8.5] - 2026-10-23

### Fixed

- **`tm_join` 的三个语义坑（用户另一个项目实测 2026-10-23）。** ① `steer` 投递给已结算的子代理会**唤醒**它（宿主原句 "Steering wakes session execution"），lead 用它发「停止」反而与新派发并发——现在非 running 的目标默认拒绝，出口是 `cancel:true` 或显式 `wake:true`。② `cancel:true` 曾只信登记状态，登记为 idle 就答「没有运行中的子代理可停」而**不调宿主**——现在显式点名的 id 一律先问宿主中断缝，按 stopped/idle/unknown/no-seam/threw 五态如实回答。③ 子会话 context 读不到正文（`child_body_missing`）时，改读**父会话**历史里的 `<subagent sessionID="…">正文</subagent>` 信封兜底，标注 `正文来源=宿主注入信封`，id 不匹配仍按缺失处理。

## [1.8.4] - 2026-10-22

### Fixed

- **动态尾层默认关闭（`dynamicTail` 默认 `off`）。** 宿主 2.1.x 会把追加的 `role:"user"`
  消息持久化进会话历史，并作为「最后一条用户消息」回放（实测 2026-10-22，`synthetic:true`
  也拦不住），因此该层默认不注册；功能保留（`dynamicTail: "on"` 手动开启，`off` 与改动前
  逐字节一致），`test-v2-adapter` 组 39 钉住注册表默认值。

## [1.8.3] - 2026-10-22

### Added

- **缓存命中率（P2，纯增量）。** `UsagePercentReading` 多带 `cache: { read, write, input, present }`
  （取自与 `used` **同一个** 最新 usage 块，缺失记 0，无 usage 时整个读数仍是 null），
  并新增纯函数 `cacheStatsOf(reading) → { read, write, input, hitRate }`：
  `hitRate = read / (read + write + input)`，`0..1`。**provider 没报 `cache` 字段、或三值全 0，
  一律 null，不是 0%**（缺字段不是 0 命中），真报了 `read: 0` 且有 input 才是 0。
  窗口条目的那一次读数处顺带写一行轨迹 `v2-cache`
  （`{tool:"host", step_id:"v2-cache", event:"cache", hit, read, write, input, rate}`，
  只有数值，无正文/路径）；读不到 usage → 一行都不写。`tm_stats` 新增「### 缓存命中」小节：
  首行是口径 caveat（各 provider 对 cache.read/write 的定义不同——自动前缀缓存 vs 显式断点，
  跨 provider 不可比，只用于同一会话/同一 provider 的前后对比），随后是命中率（1 位小数）、
  原始三值与样本行数；`rate` 为 null 的行只计入「另有 N 行 provider 未报 cache」，不进分母；
  一个样本都没有时明说「没有 v2-cache 行（不是 0% 命中）」。`v2-cache` 行不进「启动与人格」小节。
  `test-v2-adapter` 组 36b 钉住四种分母口径、每请求一行的数量（无 usage = 零行）与小节渲染。

- **易变上下文搬到请求尾部（P2，`dynamicTail`，默认 `on`）。** 状态卡 / 窗口占用 / 重试指令 /
  拆分建议这四个**每轮都可能变**的注入不再写 `event.system`，而是进进程内 sink
  （`createDynamicSink` 的 `set / peek / take`），由**最后一个** `session.hook("context")`
  渲染成请求末尾的**一条**消息（`{id:"team-dynamic", role:"user", content:[{type:"text"}]}`，
  首行 `[Team 动态上下文]`，各段前一行 `### <段名>`，顺序固定 state → window → retry → advice）。
  system 因此只携带稳定内容（角色提示、工具面、黑板注记、压缩清单），provider 的**前缀缓存**
  才可能命中——一份 ≤300 token 的卡片曾让几万 token 的前缀每轮作废。宿主跨请求复用消息数组时，
  追加前先剥掉旧尾部（只认我们的 marker/id，别的消息逐字节不动），因此不会一轮一条地累积；
  **sink 为空时一个字节都不动**（这也是重放安全：宿主在进程内重放 hook，第二次 sink 已空，
  此时再剥就会删掉刚追加的那条）。注册顺序 session → state → retry → prune → tail（最后）：
  尾层晚于 prune（它追加的消息不会在同一请求里被当作可修剪候选），也晚于所有生产者（四个段都已就位）。
  两行观测带 `dynamic_tail` / `dynamic_tail_msgs` / `dynamic_tail_bytes`（另有 stripped / empty /
  foreign_skipped / no_messages / threw 五个分项），每次真实注入写一行 `v2-tail` 轨迹
  （`{event:"tail", bytes, sections}`，无正文）。配置注册表 63 → 64 条。
  `test-v2-adapter` 组 39 钉住 system 逐字节稳定、尾部恰一条、旧尾部剥离重建、off 对照，
  以及重试指令的 on（尾部）/ off（system）两条路径。

- **system 前缀稳定性是 P0，不是优化。** `dynamicTail: "off"` 必须与改动前**逐字节一致**：
  四个生产者（`v2-session.ts` 的拆分建议、`v2-state.ts` 的状态卡与窗口条目、`v2-retry.ts` 的
  重试指令）都保留原来的 `event.system` 分支，只有拿到 sink 时才走尾部；尾层在 `off` 时
  **根本不注册**（套件按 `session.context` handler 数量差 1 钉住）。反向验证各做过一次并还原：
  去掉剥离逻辑 ⇒「把含尾部消息的 messages 再喂一次」变红；把 `off` 分支改走 sink ⇒ off 对照变红。

- **截断交接（Truncation，用户 2026-10-22 决定）。** lead 提示词新增 `## Truncation` 节
  （位于 `## Delegation` 与 `## Approval gate` 之间）：用户喊停是范围变更，不是放弃在途工作的
  许可——不再派新活、**不取消正在写文件的子代理**（`tm_join {cancel:true}` 只留给跑飞的孩子）、
  默认按急停处理（先落盘、跳过验证、只留行数自检）、按固定四段交接
  `已落盘 / 未开始 / 验证 / 提交与发布`，且不得有第五段。5 个 specialist 经 `REPLY_CONTRACT`
  追加 `## Truncation handoff`（同一套格式）。`test-blackboard` 钉住节标题、专属修饰词、
  四段标签、五角色覆盖与「无第五段」反向断言，并把 11 个标签汉字加入唯一白名单
  `VERBATIM_TOOL_STRINGS`（白名单仍是**封闭集**，不是给 agent 自撰中文的授权）。
- **窗口占用条目（独立 system 条目，随状态卡层一起注册）。** lead 的请求上多一条
  `[Team 窗口占用]`：`窗口：<bucket>% · 模型 <providerID>/<id>`，百分比取**最近 5% 的整数倍**
  （42% → 40%），分母来自 `ctx.model.list()` 的 `limit.context`、用量来自消息自带的 usage——
  两者任一读不到就整条不显示（已存在则摘掉），绝不渲染一个编造的 0%。它是**独立条目**：
  状态卡的渲染与 hash 门控一个字节都没改。计数：`windowInjected` / `windowUnchanged` /
  `windowCleared` / `windowAbsent`，两行观测带 `state_window_*` 四个字段。
- **修剪桩保留证据地址（B）。** 无句柄、无子代理 id 的桩（echo 与离载桩）会从正文里抽地址
  追加一行 `地址：<a> · <b> · <c>`：看板/文件路径（扩展名限 md|json|jsonl|txt|log|ts|tsx|js|py|yml|yaml）、
  `file:line`、URL；按文档顺序去重、最多 3 条，且只留地址本身（不回写正文片段）。一条都抽不到
  时该行不出现，桩与改动前逐字节一致。
- **修剪保护正则 (`pruneProtectPatterns`, 默认 `""` = 关闭)。** 逗号分隔的正则列表，命中任一条
  的消息永不修剪；无效正则被忽略（不连累邻居、不抛错）。报告带 `protectPatterns`（编译成功条数）
  与 `protectMatched`（本轮因此被保护的消息数），两行观测带 `prune_protect_patterns` /
  `prune_protect_matched`；空串时行为与改动前逐字节一致。配置注册表 62 → 63 条。
- **Lossless context pruning (`pruneOffload`, default `on`).** A message selected
  for pruning no longer loses its body: the text is offloaded through the shared
  pipeline (`alwaysOffload`, so the threshold cannot talk it out of it) and the
  stub carries a full `tm_fetch { ref, access_token, expire_at }`. Retrieval is
  verified end to end in `test-v2-adapter` (payload file byte-identical to the
  original, then fetched back through the registered `tm_fetch`). Re-pruning the
  same body on a later request reuses the handle (content-level dedupe,
  sha256 → handle, 500-entry FIFO) instead of writing a second payload. A failed
  offload degrades to the old echo stub with one `prune_offload_failed` row;
  bodies stored for a plan that never landed are counted as `orphans`; a
  post-prune size over budget is counted as `overBudget` rather than silently
  re-pruned. `prune_offload_failed` and the offload counts ride both observation
  rows (`prune_offloaded` / `prune_reused` / `prune_offload_failed`); a cached
  handle whose `expire_at` has passed is discarded and the body is written again
  rather than reusing a pointer into a swept payload.
- **任务状态卡 (`stateCard`, default `on`).** The lead's assembled request
  carries ONE ≤300-token system entry: ledger counts plus open items, the running
  children that belong to THIS session (an empty session id renders no children
  row at all), a shortened board root, and last round's offloaded-message count
  (`prune.report.offloaded`, so a round that offloaded nothing never claims
  otherwise). The gate compares the card byte-for-byte (the `hash:` line stays as
  a visible marker), `pruneSeen` advances only after a card actually lands, and a
  state that becomes empty REMOVES the previously injected card instead of leaving
  it on the request (`state_card_cleared`, so an over-stated "still running" card
  cannot outlive the work). `off` does not register the layer at all.

## [1.8.2] - 2026-10-21

### Fixed

- **Alibaba's `Allocated quota exceeded … error-code#token-limit` is reclassified from HARD
  quota to a transient (soft) quota — user correction 2026-10-21.** It is a per-minute TPM
  throttle: the window rolls over and the same session gets bounced and recovers repeatedly
  (observed: six bounces), so treating it as "waiting cannot fix this" denied the ladder and
  the ③ re-drive exactly when they would have worked.  It now rides the 5s/10s/20s/40s/60s
  chain and the synthetic re-drive, with a structured `retryAfterMs` as the wait floor.
  HARD is now the BILLING family only: `insufficient balance` / 余额不足 / 欠费 / `arrears` /
  `insufficient_quota` / billing-plan texts — no wait revives an unpaid account.  The
  misfire stays bounded the other way too: a genuinely dead allocation misread as soft
  exhausts its chain at `retryMaxRetries` into the stop directive, and the throttle breaker
  counts it.

## [1.8.1] - 2026-10-21

### Added

- **③ Plugin-driven re-drive — the ladder is now real, not just advice.** The v2 plugin
  ctx's session domain was probed (zero-token sandbox, 2.1.2): `synthetic` is callable
  (`synthetic({})` → `Missing key at ["sessionID"]`, a bogus id → `Session.NotFoundError`)
  and the host documents it as "Durably admit synthetic session input and schedule
  execution unless resume is false". So when a rung's wait is over and nobody moved —
  the host scheduled no retry, the session assembled no request — the layer admits a
  synthetic continuation for that session itself (`resume: true`, text labelled
  `[Team 自动重试 N]`). One re-drive per rung, capped by `retryMaxRetries` per chain,
  NEVER for a session the scope has not seen, cancelled the moment the host retries or
  the session continues on its own. Hard quota re-drives only when the provider stated
  a retry time. Trajectory: `plugin_retry_scheduled|admitted|cancelled|failed`; counter
  `retry_plugin_retries` rides the surface/shutdown rows. The old module-header claim
  "there is no seam" was about INTERCEPTING the model's retry — still true — but the
  re-drive seam exists, and the header now says so (v2-types probe comment +
  docs/v2-port-notes.md).

## [1.8.0] - 2026-10-21

### Changed

- **The retry governor is now a per-request, per-role architecture (user redesign, 2026-10-21).**
  Each failing request owns its retry chain: `retryMaxRetries` retries (default **5**) waiting
  **5s/10s/20s/40s/60s**, cumulative WITHIN that request — never across a session's lifetime.
  Chains are isolated per session, directives are delivered only to the session that earned
  them, and a chain ends on `session.idle`, `retryChainGapMs` (default 10 min) of quiet, or
  budget exhaustion (a later error starts a fresh chain; a child's own `session.idle` is not
  forwarded on 2.0.x, so a child's chain normally ends by gap/exhaustion). **Sub-agents and the
  main agent get different guidance:** a child whose budget is spent is told to hand the work
  back, and the LEAD is told to run that step itself; the main agent is told to stop and report
  with options. Injected text names the retry index (approved wording). No dispatch denial is
  derived from child exhaustion (user decision). Hard quota (no wait, second-strike breaker)
  and host 2.1.2's structured `retryAfterMs` keep their intent. New keys: `retryMaxRetries`
  (5), `retryChainGapMs` (600000).
- Tests: `test-v2-adapter` group 30 pins the 5-rung ladder, per-session isolation,
  post-exhaustion + idle chain resets, per-session directive delivery, and the child→lead
  handoff; `test-config-layers` pins the two new keys' defaults.
- **Host-native retries are honored (same day, after a live binary read).** The host schedules
  its OWN provider retries and publishes `session.retry.scheduled`
  (`{assistantMessageID, attempt, at, error}`); the desktop renders 「尝试 N - 在 X 秒内重试」
  from it. The governor now taps that event: while the host is retrying, our ladder directive
  STANDS DOWN (two countdowns fighting is worse than none) and the chain's attempt count follows
  the host's; our guidance speaks only for the cases the host does NOT retry (hard quota, a
  spent budget). The ladder text now uses the same 「尝试 N - 在 X 秒内重试」 shape.
- **Review fixes on the architecture (0 Critical / 2 Major / 6 Minor, all applied):** the
  turn-end tap covers every host spelling (`session.idle` / `session.execution.succeeded` /
  `.interrupted` — 2.0.28 renamed them, the error tap already knew); `observeIdle` no longer
  clears the breaker's `streak`/`hardStreak` (a next-turn hard quota must still trip the
  second-strike breaker); the lead-notice arming no longer overwrites a pending ladder
  directive; `pending` is pruned on chain eviction and skipped while `retry:"off"`; a Team
  specialist not yet in the child registry is classified as SUB (`roleOfSession`, exported and
  pinned) instead of main; the event taps receive the RAW event so top-level fields survive;
  the five new counters (`child_exhausted` / `main_exhausted` / `chains_reset` /
  `lead_notices` / `host_retries`) ride the boot and surface rows; the chain-reset counter no
  longer double-counts or counts empty idles.

## [1.7.10] - 2026-10-21

### Fixed

- **The quota directive and the cooldown refusal now route the work to the MAIN agent (user
  report: sub-agents were bounced by upstream quota 6 times in one session while the lead's own
  requests survived — the governor helps with host errors, not upstream quota).** 1.7.9 already
  blocked new dispatches after two consecutive hard-quota errors; the refusal now says the
  consequence out loud — sub-agent requests will keep getting bounced, run the step yourself as
  the main agent, or end the cooldown / raise the quota — and the hard-quota directive carries
  the same guidance. The refusal also stops claiming 「连续 N 次」 for a hard-quota trip that
  fires on the second error (count-independent wording).
- **Eleven lines of `src/host/v2-retry.ts` carried literal U+FFFD replacement characters** (a
  historical script-written corruption): the injected quota/throttle directive sentences and
  the cooldown refusal were being sent to models with replacement characters inside them, and
  the suite stayed green because its assertions only pinned clean substrings. All 11 lines
  repaired (comment lines and user-visible strings); a scan confirms zero U+FFFD left in
  `src/` + `scripts/` + the test/docs surface.

## [1.7.9] - 2026-10-21

### Fixed

- **A HARD quota no longer gets the wait-and-retry ladder (user-reported: a child session
  died on `Allocated quota exceeded, please increase your quota limit … error-code#token-limit`).**
  1.7.8's governor named a 5s/10s/20s wait for EVERY classified error — for an allocation that
  must be raised or reset, that is a promise no wait can keep. `classifyProviderError` now
  carries a `hardQuota` sub-class (allocated-exceeded / increase-your-limit / token-limit /
  余额不足; a bare 「quota exceeded」 stays soft — it may already carry a reset). The hard
  directive names NO wait: it says stop re-asking this provider, wait for the reset or raise
  the quota / switch model. The breaker trips on the **second** consecutive hard-quota error
  instead of `retryBreakAfter`, so a dead provider stops receiving new sub-agent dispatches in
  seconds, not minutes. Rate/transient/soft-quota keep the 5/10/20 ladder byte-exact.
- **Host 2.1.2's structured `retryAfterMs` is consumed (#57146).** A numeric `retryAfterMs` on
  the `session.error` payload (top level, `error`, or one nesting level — read defensively,
  same walk style as `errorTextOf`) is honored as the wait floor over the ladder rung, and the
  `classified` trajectory row names which source answered (`retry_after_source:
  structured|text|none`) — an absent field is `none`, never a guessed hint.

### Changed

- **Docs and installers stop recommending two commands that are broken on host 2.1.2:**
  `opencode reload` crashes the service-attach path (`TypeError: o is not a function` in
  `ServerProcess.start`/`Worktree.refresh`, reproduces with an empty config and zero plugins;
  `--standalone` reload works) and `opencode plugin update` reports "Plugin is not configured"
  for a configured plugin. Filed upstream as anomalyco/opencode#57719; `install.ps1`,
  `install.sh`, `gen-v2-config.mjs`, `AGENTS.md` and `docs/installation-v2.md` now say
  **restart the app / re-run the installer**. Evidence: `docs/v2-port-notes.md`, 2026-10-21.

## [1.7.8] - 2026-10-21

### Added

- **The fixed retry ladder: a failed request is re-asked for the 1st/2nd/3rd time after exactly
  5s/10s/20s (user request, 2026-10-21).** One ladder, both request-failure surfaces:
  **① the provider-error governor** (`v2-retry.ts`) — `retryJitter` default `0.3 → 0`, so
  consecutive errors #1/#2/#3 inject directives naming exactly 5/10/20 whole seconds (#4/#5 keep
  doubling to `retryMaxMs`; the `retryBreakAfter` breaker is unchanged). The honest boundary
  stands: a plugin has no seam to re-issue the model's request, so the governor states the exact
  wait and the model performs it. **② the HTTP layer** (`fetchWebText`, shared by tm_webfetch and
  every tm_search engine leg) — a real retry loop: a network throw, a per-attempt timeout, a 429
  or a 5xx is re-asked up to 3 times, waiting `httpRetryDelayMs` (base `retryBaseMs` doubling,
  clamped to `retryMaxMs`, no jitter). A POLICY refusal is never re-asked: allowlist, address red
  lines, env-file URLs, non-429 4xx (403/418 keep their browser directive), and an unparseable
  redirect `Location` are fatal verdicts that walk zero retries. `retry: "off"` disables both
  surfaces. Claim discipline: the reply labels what actually happened — `第N次重试后成功 ·
  已等待…` / `重试3次 · 5s/10s/20s · 仍失败` — on every render path that used the network, including
  tm_search's auto-fanout legs and explicit-engine route (a leg that waited 35s no longer looks
  like an instant hit); each retry writes one `http_retry` trajectory row; a cache hit returns
  before any network and can never carry a retry label. **Costs said out loud:** the 20s timeout
  is now per attempt (`抓取超时（每次请求 20s）`), so one call can spend ~115 s (4 attempts + 35 s of
  waits) and a multi-hop redirect chain up to ~165 s, since the attempt budget is per hop while
  the label counts the whole call.

### Fixed

- **`coerceValue`'s integer heuristic truncated sub-unit knobs.** With `retryJitter` defaulting
  to `0`, the "default is an integer ⇒ truncate" rule silently flattened a user's `0.42` to `0`
  (caught by `test-config-layers` going red, not by review). A knob whose registry `max < 1` is
  now coerced as a fraction — `retryJitter` is the only such key today; integer keys are
  untouched. Users who had set a fractional jitter keep it (it now actually applies).
- **`retryAfterNote` no longer contradicts the ladder it just walked** — past a completed retry
  run the advice becomes 「服务端建议等 N 秒；本工具已按 5s/10s/20s 重试过 M 次仍被限流，换别的来源」
  instead of teaching 别对同一 URL 原地重试 while the same reply reports having done exactly that.
- **`resolveHttpRetry` clamps `maxRetries` to 3 and the note renderers drop zero-delay entries**
  — an injected policy of `maxRetries: 9` could previously render a fabricated 「1s」 wait for the
  rungs `httpRetryDelayMs` does not exist (latent: all production call sites pass 3).

### Notes

- Pre-release gate on host **2.1.2** (desktop, channel=latest): the full 8-suite `npm test` green
  and `scripts/acceptance.mjs` 8 pass / 0 fail against a sandbox copy (full env redirection, zero
  tokens). Host 2.1.x findings — the 2.1.0 `#57260` contract renames (`tool.native`,
  compaction `native`/`keepID`, event-name changes) and 2.1.2's structured `retryAfterMs` on
  session errors (the governor still reads the text; consuming the field is a follow-up) — are
  recorded in `docs/v2-port-notes.md`, 2026-10-21.

## [1.7.7] - 2026-10-20

### Added

- **The sub-agent concurrency ceiling is back, under a new key and with a count that a burst
  cannot slip past (2026-10-20).** 1.7.4 removed the cap outright; it returns as
  **`subagentConcurrency`** (number, **default 8**, `0` = unlimited) rather than under the old
  `maxConcurrentSubagents` name. The old mechanism read the count at `permission.evaluate`,
  while a child is registered only after its call completes — so a burst in ONE message saw
  "0 running" on every evaluation and passed whole (measured in a live session: 24 parallel
  dispatches all admitted, then the next single dispatch refused). The ceiling now counts
  **registered running children + in-flight dispatches** — a slot is taken when the gate
  admits and released when the child registers, when the call ends without a child, or after a
  60 s TTL so a lost call cannot hold it forever. Counters (`subagent_cap_limit / _denied /
  _pending_max / _ttl_released / _released`) ride the boot and surface rows and `tm_stats`.
  **Behaviour change for anyone who set the old key:** `maxConcurrentSubagents` is not in the
  registry, so it is reported as an unknown key (warned, never applied).

## [1.7.6] - 2026-10-18

### Fixed

- **A descriptor's type union was read as its first member, so `tm_ledger`'s `id` rejected
  strings (2026-10-18).** `descriptorToProperty` (`src/host/v2-tool.ts`) classifies a
  descriptor's type head into a JSON Schema type, and its `number` branch sat **before** the
  enum branch — so `id: number|string` (the ledger's own descriptor, which promises 编号
  **or** a fragment) matched `^(number|int|integer)` and became `type:"number"`. A model
  passing `id:"#21"` was rejected by the host's schema validation and reported it as *"the
  ledger call failed: id must be a number"* — the schema contradicting the tool's own
  promise. A type union (every member a type keyword: `number|int|integer|string|boolean|
  array|object`) is now recognised **before** the scalar branches and emitted as
  `type:["number","string"]`; the host's own JSON-Schema→validator conversion turns that into
  a union of the two (read out of the 2.0.32 binary, corroborated by the host's
  `opencode.tool.input.repair` and by the provider sanitizer emitting `type:["string","null"]`
  itself). Value unions (`lines|structure`, `project|global|session`, the engine roster) still
  produce `enum`, and the ledger's runtime needed no change — `findItem` already accepted
  `string | number` and stripped a leading `#`. The regression test pins both directions: the
  ledger's `id` accepts a string, and the value unions keep their `enum`.

## [1.7.5] - 2026-10-18

### Removed

- **The plugin no longer writes `temperature` into the model request (2026-10-18).** The v2
  request layer used to fill `0.2` whenever the assembled request carried none — a determinism
  lever for the reply skeleton and the routing table. **Some providers reject the `temperature`
  field outright**, and because we added it to requests the host had left without one, we
  turned a working request into a failing one: for those models the plugin *was* the outage.
  Gone together: the request-layer write, the `temperature` plugin option and its
  `request_temperature` boot field, the capability row that reported it, the `温度 …` line in
  `tm_stats`, the six `temperature: 0.2` entries in `src/agents.ts` (the generator never emitted
  the field into `agents/*.md`, so they were a claim with no mechanism), `temperature?: number`
  on `AgentConfig`, and the v1-only `agentTemperature` key. **Consequences:** temperature is now
  whatever the host or the model default is, so format discipline rests on the prompts and the
  routing table alone; and a `team-mode.jsonc` that *uncomments* `agentTemperature` is now
  reported as an unknown key (warned, never applied) — the auto-created inert template keeps it
  as a comment line, so an existing install sees no change until someone edits that line. The request-layer regression test is inverted to match —
  it now asserts we write no `temperature`, and that one already on the request is never
  touched. Evidence and the general lesson: `docs/v2-port-notes.md`, 2026-10-18.

## [1.7.4] - 2026-10-17

### Documentation

- **The host's plugin-loading contract is recorded where it is diagnosed, not only as a
  symptom (2026-10-09).** `AGENTS.md` now carries the three load traps with the fixes that were
  measured on a live host, not inferred: (1) a `devDependencies` entry in the user's
  `~/package.json` shadows the host's own install — the cure is removing it (a HOME
  `package-lock.json` makes `npm install` a no-op, so an in-range upgrade needs `npm update`);
  (2) the accepted default-export key names are `setup` / `effect`, and a `{id, server}` default
  is refused outright; (3) the host's install cache is the cold-start cost (309s → 7s warm here),
  and its `No matching version found` message is not evidence that a version is missing. A
  truncated `npm view versions` list is likewise not evidence — read `dist-tags`.

### Removed

- **The concurrent-subagent cap is gone (2026-10-15).** The `maxConcurrentSubagents`
  key (default 3) and the `permission.evaluate` branch that denied a `subagent`
  dispatch once the caller's own running children reached it are removed, together with
  `concurrencyGuard`, the `GuardReport.concurrency*` counters and the
  `v2-concurrency` trajectory line. The lead now dispatches as many background
  children as it wants; `tm_join` remains the collect side. A `team-mode.jsonc`
  that still sets `maxConcurrentSubagents` is reported as an unknown key (warned,
  not applied).

### Fixed

- **The 2.0.28 host renamed the events the settle feed listens for, and the prompt never said
  the `tm_*` tools are catalog-only (2026-10-13).** Measured on a live 2.0.28 host:
  `tools_in_request="catalog-only"` — the eight `tm_*` tools are reachable only from inside
  `execute`, and a top-level call answers `No tool named "<name>" is currently available`; and
  `event_received=6567 / event_forwarded=0` — the whitelist named `session.idle` /
  `session.error`, which 2.0.28 no longer emits (it publishes `session.execution.succeeded` /
  `.failed` / `.interrupted`). Four fixes: `SHARED_RULES` states the catalog-only rule for
  every `tm_*` tool and the lead's LEDGER rule names `tm_ledger`'s `execute` path;
  `v2-events.ts` whitelists the measured 2.0.28 spellings and routes
  `session.execution.failed` to the retry tap; `dispatch.ts`'s `observeEvent` maps the new
  spellings onto the existing settle/error branches (a forwarded name with no branch was a
  silent no-op, so the settle leg stayed broken while `event_forwarded` climbed); and the
  lead's LEDGER section uses the tool's own vocabulary (`open` / `doing` / `done` /
  `blocked`) instead of the retired `todowrite` names. The stale `nine` / `thirteen` counts
  in `AGENTS.md` and `test-v2-adapter.mjs` are corrected to `eight` / `twelve`.

## [1.7.3] - 2026-10-07

### Changed

- **`team-mode.jsonc` is the only configuration source; the `TM_*` configuration environment
  variables are gone (2026-10-07).** The plugin resolves exactly two layers — global
  (`~/.config/opencode/team-mode.jsonc`, honouring `OPENCODE_CONFIG_DIR`) then project
  (`<repo>/team-mode.jsonc` or `<repo>/.opencode/team-mode.jsonc`, the `.opencode` one wins) —
  with no env layer and no `TM_CONFIG_ENV_ONLY` escape hatch. `src/tm/config-layers.ts`'s
  `CONFIG_KEYS` registry is the single source of truth (59 keys, each `{key, type, default,
  doc, redLine?, redLineReason?, min?, max?, enum?}`; the old `env` field is gone), and the
  registry IS the known-key set: a key absent from it is reported as unknown, warned and never
  applied.
- **The global file is auto-created at boot.** When it is absent, the plugin writes an INERT
  template — every registry key as a comment (`// "key": <default>,`) under its one-line doc,
  so the file sets nothing until the user uncomments a line. Idempotent, atomic, never
  overwrites an existing file; the plugin option `autoCreate` (default true) and the internal
  `TM_CONFIG_AUTOCREATE=off` turn it off, and the boot row records `config_autocreate`
  (`created` / `present` / `off` / `failed`).
- **The red-line keys are global-only.** `envProtect`, `r6FineAsk`, `privateSpace`,
  `webfetchAllowedDomains` and `bashReadonlyAllowed` are settable ONLY in the global file; a
  project file's value is ignored and reported (`config_redline_ignored`). `browserAskEval`
  is no longer a registry key.
- **`envProtect` defaults to `"strict"`** (was `"on"`; behaviour-identical —
  `resolveEnvProtectMode` maps both to strict). Canonical values: `strict` / `standard` /
  `off`.
- **Three throughput rules now govern the lead prompt (2026-10-07).** A measured session
  showed the plugin's own runtime cost is millisecond-scale (boot ~1.7s, per-request hooks
  ~7ms on a 527-message request) while the ORCHESTRATION dominated — 7 dispatches and one
  92-minute implementer run. So: (1) one dispatch owns ONE independently verifiable
  deliverable, and more than ~3 acceptance criteria means split; (2) the architect is
  dispatched only when the design is genuinely unknown — with the root cause already verified
  the lead skips it (keep it when the fix moves a contract or the strategy is undecided), and
  tester + reviewer may now run in the SAME round (serialize only when a fix invalidates
  both); (3) the lead's own recon batching — ≥3 native probes go out as parallel calls in one
  message, ≥3 governed `tm_*` probes collapse into one `execute` program.

### Removed

- **Every `TM_*` configuration environment variable.** The three survivors are internal/test
  switches, not configuration: `TM_STORE_RECLAIM` (overrides the `storeReclaim` key),
  `TM_V2_PROBE` (name-level JSONL dump) and `TM_CONFIG_AUTOCREATE` (the auto-create off
  switch). `tm_stats` renders the layered-config section: per-key source, red-line ignores,
  unknown keys, skipped layers, and the auto-create state.

## [1.7.2] - 2026-10-07

### Fixed

- **The lead role's FILE NAME is the agent ID, and a stale spelling is a functional defect.**
  A machine that still carried the pre-1.7 `team.md` registered the lead as `team` — while the
  installer itself writes `default_agent: "Team"`, and the documented behaviour for a default
  that names an agent the host cannot find is a silent fall back to `build`. Measured on 2.0.24
  (2026-10-07) on the machine this was found on: `--agent Team` answered
  `Agent not found: "Team"`, `--agent team` resolved, and `GET /api/agent` listed
  `{"id":"team","name":"team"}`. Windows and APFS keep the EXISTING spelling when a write opens
  that file through another one, which is why every install since 1.7.0 wrote `Team.md` and left
  `team.md` on disk — re-running the generator did not repair it. The reclaim pass now RENAMES a
  case-only entry it has PROVEN is the same file as a target to the canonical spelling (two
  steps on win32, because a case-only rename is a no-op there), prints `已修正大小写 … → …`, and
  puts the file back under the name it found if the second step fails rather than leaving it
  under the temporary name. A stale `team.md` on an affected machine is repaired by re-running
  the generator; the regression is pinned by `test-v2-adapter` `22 and `23d, whose
  counter-example (the rename disabled) goes red on Windows. See
  `docs/installation-v2.md`'s troubleshooting table for the 1.7.1-and-older hand fix.

## [1.7.1] - 2026-10-07

### Removed

- **The plugin no longer compacts a session on its own.** 1.7.0 shipped an early-compaction
  trigger that submitted `ctx.session.compact({sessionID})` once a Team session crossed 75% of
  the model's window. It is removed in full by user decision: the host owns when a conversation
  is summarized, and a plugin that summarizes a live session by itself takes a context-losing
  action the user did not ask for. `src/host/v2-compaction.ts` is deleted, together with the
  three knobs that drove it (`TM_COMPACT_TRIGGER`, `TM_COMPACT_AT_PERCENT`,
  `TM_COMPACT_MIN_MS`), the `ctx.session.compact` capability row, and the `v2-compact`
  trajectory line. A `team-mode.jsonc` that still names those knobs reports them as unknown
  keys at boot and applies nothing — the registry entries are gone, not silently dead.
- **The usage readers survived the cut, in their own module.** `src/host/v2-usage.ts` keeps
  `readUsedTokens` / `readModelKey` / `lastUsageOf` / `percentOf` — the host's own accounting
  formula and the `limit.context` denominator — because `src/host/v2-prune.ts` still computes
  its OWN percent from them: one definition of "how full is this window", not two that drift.
  The evidence that shaped the readers is kept in that module's header (the 2.0.23 request
  payload carries no usage, the numbers ride `session.usage.updated`, and "found nothing" is
  `null` rather than `0`), so the next reader does not have to re-derive it.

### Unchanged

- **The host's own compaction is supported, not intercepted.** `TM_COMPACTION_CONTEXT` (the
  must-survive list pushed on `session.hook("compaction")`) and `TM_COMPACTION_AUTOCONTINUE`
  are untouched: they only ever run when the HOST decides to compact. `tm_stats` still prints
  `compaction_lines`, the `ctx.session.compact` host seam stays DECLARED in `src/host/v2-types.ts`
  with a note that nothing calls it, and for a user who never had 1.7.0's trigger in play the
  timing is exactly what it was before that release.
- **Context Pruning (`TM_PRUNE`, default 70%) is a different mechanism and is NOT part of this
  change.** It replaces settled message BODIES with self-explaining pointers inside an outgoing
  request; it never asks the host to summarize anything.

## [1.7.0] - 2026-10-06

### Added

- **Team now compacts at 75% of the context window — as plugin logic, not a machine's
  config.** The host's `compaction` block (authoritative: `opencode.ai/config.json`
  `$defs.Config.properties.compaction`) exposes only `auto`, `prune`, `tail_turns`,
  `preserve_recent_tokens` and `reserved` — no percentage — and a 2.x plugin ctx has no
  `config` domain at all (measured with a zero-token probe on 2.0.23: the domains are
  `app location options agent aisdk command event experimental generate model provider
  integration mcp permission plugin reference rpc skill storage tool vcs websearch
  worktree session shell`). What 2.x does give is `ctx.session.compact({sessionID})`, so
  `src/host/v2-compaction.ts` admits a compaction once the window crosses the threshold.
- **Where the number comes from was measured, and the first answer was wrong.** The first
  version read usage off `session.hook("context")`'s messages; a live 2.0.23 turn disproved
  that — on the second request of a session, with three messages including an assistant one,
  the payload still carried no usage (`measured source=no_usage messages=3`, run
  `r-20261005-235343-114738`). The host publishes usage on the **event feed** instead
  (binary: `jq = rt({type:"session.usage.updated", schema:{…cost, tokens}})`, and our own
  trajectory counts that event 440 times in one desktop session), so the event is the
  primary source and the message read survives only as a fallback. The denominator is
  `limit.context` from `ctx.model.list()`, keyed by the providerID+modelID the session
  record carries. No number anywhere → counted `no_usage`/`no_limit`, never guessed.
  An event carries no agent, so the layer acts only on sessions the request layer already
  proved are ours — a stranger's usage event is counted and dropped.
- **Live-verified end to end on 2.0.23**: two turns of an explicit probe session at
  `TM_COMPACT_AT_PERCENT=5` produced `admit percent=10 used=104008 limit=1000000
  source=event` → `confirmed` (run `r-20261005-235940-0d1651`), then `admit percent=26
  used=259923` → `confirmed` (run `r-20261005-235957-0a1f3c`). The line says `confirmed`
  because the host accepted the admission; `fired` alone would only have been our intent.
  One admission per usage number per session with a 60 s floor, because a ratio that does
  not drop must not become a compaction loop. Knobs: `TM_COMPACT_TRIGGER=off` hands the
  timing back to the host, `TM_COMPACT_AT_PERCENT` (default 75, clamped to 5–95),
  `TM_COMPACT_MIN_MS` (default 60 000, capped at 600 000). Every outcome is counted
  (`checked/usageSeen/fired/confirmed/below/deduped/noUsage/noLimit/conflicts/threw/
  foreignSkipped`) on the boot and shutdown rows AND on its own `v2-compact` trajectory
  line — the counters alone ride rows a CLI run never produces (`v2-shutdown` needs
  dispose, `v2-surface` is throttled), so without the per-event line the feature is
  invisible in exactly the runs people use to check it. The capability row for
  `ctx.session.compact` is `ok` only after the host actually accepted an admission —
  `fired` without `confirmed` stays `declared`.

- **The lead can STEER a running child.** `tm_join` gained `steer` (+ optional
  `delivery: "steer"|"queue"`, default `steer`), `unread` and `unsend`, so the lead is no
  longer limited to waiting or killing: it can put guidance into a child's inbox and let the
  host deliver it at the next step boundary. Parentage is a hard gate — `session.get` must
  answer `parentID === caller` before anything is sent, and a foreign session is refused with
  its owner named. Three outcomes stay distinct: `steered` (the host accepted it and returned
  a `^msg_` inbox id) is the only one that may print `已受理`, and that sentence says
  "accepted, delivered at a step boundary", never "the child has read it"; `not-steered`
  carries the host's own refusal; `no-seam` says the host does not give the plugin that method.
  The steered text never enters the trajectory (id, counts and char length only — R6). v1 is
  untouched: the gate is the `v2SteerSeam` contract marker, not "does a method of that name
  exist", because v1's `session.prompt` has a different shape and no `delivery`.
- **Live-verified on OpenCode 2.0.22 the same day**: `steer` returned
  `已受理 · seam=session.prompt · inbox=msg_107b833f5001…` against a child observed at
  `运行中 17s`, and the same run then cancelled that child with `已由宿主中断`.
  `unread` reported `no-seam` — `session.inbox.list` is an HTTP route in the OpenAPI, but the
  plugin ctx does not expose it on this host (both the nested `session.inbox.list` and the flat
  `session["inbox.list"]` spellings were tried and recorded). A documented route is not a
  delivered seam, and the tool now says which one it found.
- **A Code Mode adoption hint.** The efficiency mandate says one wide call beats three narrow ones, but
  nothing in the runtime noticed a model walking the native ladder one call at a time.
  `src/host/v2-probe-chain.ts` rides `tool.hook("execute.after")` and, once a run of native
  `read`/`grep`/`glob`/`shell` calls passes the threshold, appends **one line** to the next result
  naming `execute` (Code Mode) and what it would save. It is a hint, not a gate: the original body
  is preserved verbatim (asserted), nothing is rejected, args are untouched, it is Team-scoped, and
  it swallows its own failures into a counted verdict. Knobs `TM_PROBE_CHAIN_AFTER` (default 3,
  `0` disables) and `TM_PROBE_CHAIN=off`; counters `probe_chain_seen/advised/reset/
  foreign_skipped/threw` ride the surface and shutdown rows with their own trajectory line.
- **Context pruning: settled weight leaves the request, evidence does not.** `src/host/v2-prune.ts`
  rides `session.hook("context")` and replaces a **settled** message body with a self-explaining
  pointer — a `tm_fetch` handle for an offloaded tool result, a `tm_join` id for a settled child
  report, a plain note for a command echo. The threshold is derived from `limit.context`
  (`TM_PRUNE_AT_PERCENT`, default 70) with a verbatim tail (`TM_PRUNE_KEEP_TAIL_PERCENT`,
  default 40), never a hard-coded token count; with no limit it prunes nothing and counts
  `no_limit`. Nothing that carries evidence is touched: the reply skeleton, GOAL/ACCEPTANCE,
  provenance, system messages, the board note, a still-running child and an uncollected child id
  are protected whole, and a handle message keeps its `ref`/`access_token`/`expire_at` verbatim in
  the stub. `TM_PRUNE=off` disables it; counters `prune_checked/pruned_messages/pruned_tokens/
  no_limit/foreign_skipped/threw` ride the boot, surface and shutdown rows with a `v2-prune`
  trajectory line. Team-scoped, never throws, idempotent by sentinel, and the untouched messages
  are asserted byte-exact.
- **A hard cap on concurrent sub-agents.** Nothing bounded how many children a lead could have
  running — the quota deaths in one session were the symptom. `permission.evaluate` **does** fire
  for the `subagent` action (measured: 16 times in one session), so the cap is a gate rather than
  a hint: at `TM_MAX_CONCURRENT_SUBAGENTS` (default 3, `0` disables) the next dispatch is denied
  with a message naming the running ids and both ways out (`tm_join` to collect,
  `tm_join {cancel:true}` to stop). The count comes from the plugin's own children registry
  through a per-caller query, not a second registry; the guard only ever gets stricter, is
  Team-scoped, and fails **open** on its own errors — the honest direction for a throughput gate.
  Counters `concurrency_seen/denied/running_max/threw` ride the surface and shutdown rows with a
  `v2-concurrency` trajectory line.
- **Staggered retry after a quota or rate-limit error.** A quota error used to be answered by the
  model re-issuing immediately, which is how a rate limit becomes a wall. `src/host/v2-retry.ts`
  classifies the error from the event feed (`session.error`, by **name and text only** — quota /
  rate / transient / unknown, with `Retry-After` parsed when present), computes a backoff with
  jitter, and injects **one** directive naming the **exact seconds** to wait; after
  `TM_RETRY_BREAK_AFTER` consecutive errors it enters a cooldown during which a new `subagent`
  dispatch is denied. **Honest boundary:** there is no seam to intercept the model's own retry, so
  this identifies, states the wait, and refuses new work — it does not wait for the model. Knobs
  `TM_RETRY=off`, `TM_RETRY_BASE_MS` (5000), `TM_RETRY_MAX_MS` (60000), `TM_RETRY_JITTER` (0.3),
  `TM_RETRY_BREAK_AFTER` (5), `TM_RETRY_COOLDOWN_MS` (60000); counters `retry_*` ride the
  surface and shutdown rows with a `v2-retry` trajectory line.
- **A split-the-task discipline, and a hint when a brief is too big.** The lead prompt gains a
  `## Task splitting` section: one dispatch owns **one** deliverable with its own acceptance check,
  a brief carrying more than three acceptance criteria is a signal to split, and every piece must be
  **independently verifiable** — a slice a reviewer can accept or reject without waiting on a
  sibling, because cutting one deliverable into pieces that only make sense together is chopping, not
  splitting. The mechanical half reads the brief on `tool.hook("execute.before")` (the context
  hook only sees the parent's history) and injects **one** line into the next request naming the
  measured size, the threshold and that property. Advice, never a gate; lead-only. Knobs
  `TM_SPLIT_ADVICE=off`, `TM_SPLIT_BRIEF_TOKENS` (4000), `TM_SPLIT_MAX_CRITERIA` (3); counters
  `split_seen/advised` ride the surface and shutdown rows with a `v2-split` trajectory line.

### Changed

- **The lead role is `Team`.** The desktop picker renders `Agent.Info.name`, and for a
  config-file role that name is the id verbatim (`default:(n)=>({id:n, name:nv.make(n)})`);
  `Config.Agent` has no `name` key, and `ctx.agent.list()` shows only the 7 built-ins
  (`agent.get({agentID:"team"})` → `Agent not found: team`), so a plugin can neither set a
  display name nor see the roles it asks about. The id was the only lever. Identity is now
  normalised in one place (`src/identity.ts`) and six former exact-equality checks go through
  it — scope `isOurs`/`learn`/`decide`, the permission-triple generator, the request layer's
  removal plan and note targets, `tm_join`'s lead lock, `tm_ledger`'s lead-only gate, the boot's
  `wantedIds` filter — so `team`, `Team` and `TEAM` are all the lead and an existing install or
  an in-flight session is not broken by the rename. The installers write `default_agent: "Team"`
  and migrate the old value (exercised: `default_agent rewritten (was team)` / `read back: Team`).
  The `agents_default` trajectory field keeps its lower-case value — it is a measurement, not a label.
- **The declared plugin id is `@te-river/opencode-team-mode`**, which is what `Plugin.Info`
  shows in the host's plugin list. The storage prefix `team-mode/ledger/`, the audit service name
  `team-mode-env-protect`, the `[team-mode]` log prefix and the `vendor/team-mode` path are
  deliberately unchanged: renaming the ledger prefix would orphan every ledger already written,
  and a new assertion pins that split.
- **The prompts now describe the batching 2.x can actually do.** They taught the opposite (that
  native `read`/`grep`/`shell` are callable inside `execute`) — reproduced on 2.0.23:
  `tools["read"]` → `Unknown tool 'read'`, `tools["shell"]` → `Unknown tool 'shell'`, while
  `typeof` still reports `function`. Independent native probes now go out as parallel tool calls
  in one round, and `execute` is described as one program over the tools its catalog lists. The
  evidence red lines were kept: never re-run a step to watch it pass again, one compound `shell`
  is for cheap probes only, slow steps each get their own call, efficiency never buys itself out
  of the evidence rule.
- **`V2_TEXT` pruned from 54 entries to 27** — every key whose source sentence the prompt rewrite
  removed was deleted (a key that stops matching throws at build time, by design), and the
  surviving forks are only wording that genuinely differs on 2.x.

### Removed

- **All OpenCode 1.18.x support** (the 1.7.0 line, user decision). `src/host/v1.ts`, the
  `{id, server, setup}` barrel, the `config` hook that injected agents and commands, and every
  tool only that host registered: `tm_ptc_run` with its nine-module PTC subsystem, `tm_pty`, and
  the `tm_read` / `tm_grep` / `tm_bash` pipelines. `src/agents.ts` no longer grants them and the
  role prompts may not name them — `test-blackboard` bans
  `tm_ptc_run|tm_pty|tm_read|tm_grep|tm_bash|todowrite` from every role prompt, every command
  template AND the generated markdown on disk, matched case-insensitively over collapsed
  whitespace, with the banned set derived from `V1_ONLY_TOOLS` rather than a second hand-written
  list. `todowrite` left the permission matrix: 2.x has no such built-in, and the ledger is
  `tm_ledger`.
- **Modules that outlived the cut** (no src consumer left): `src/tool-coerce.ts` (2.x
  `applyV2BackgroundForce` already covers `background:"True"`, so it was a duplicate, not a lost
  protection), `src/approval-gate.ts` (a 2.x plugin cannot raise the host dialog, so an
  unanswered-ask timer had nothing to time out on), `src/host-hooks.ts` (only `COMPACTION_CONTEXT`
  survived, now defined where 2.x uses it) and `src/tm/bash-timeout.ts` (behaviour ported, see
  Fixed). `src/capabilities.ts` was **not** deleted — `renderCapabilityMatrix` is called from
  `src/tm/stats.ts`, and the first pass of this cleanup had it wrongly on the delete list.
- **Consequence of the gate removal**: `TM_ASK_TIMEOUT_MIN` / `TM_ASK_TIMEOUT_FLOOR_MIN` are now
  orphaned knobs and `perm-ask.ts`'s `setAskWaitMs` has no caller. Recorded rather than quietly
  left in place.
- **The self-built browser is gone; the browser is the host's own** (user decision 2026-10-06,
  `d668817`, breaking). `src/tm/browser.ts` (playwright/cdp engines, profile isolation, pid
  ledger, `browsers.jsonl` orphan reaper, subresource gate, `allow_host`, the per-caller lease
  table), `src/tm/serp-loop.ts` and `test-browser.mjs` were deleted, together with every
  `TM_BROWSER_*` knob and `tm_join`'s browser-lease tripwire — a lease warning with no leases
  left can never fire. What stays is the enforcement for the native path:
  `src/host/v2-browser-gate.ts` polices the host's `browser_*` catalog at `execute.before`
  (URL and address red lines, env-file paths, a leak-detected fallback that replaces the page with
  the refusal), and `test-v2-adapter` still pins the native snapshot's addressability and the
  gate's teeth. The prompts name `browser_navigate` / `browser_snapshot` and keep the rule that
  a host with no browser catalog is a **reported gap**, never a simulated capability. Known cost,
  accepted: on CLI / standalone there is now no browser at all. The suite count returns from 9 to
  8 with `test-browser.mjs` gone.

### Fixed

- **Context pruning was inert on 2.0.24** (found by the live verification, fixed in `0fb56e6`).
  `textSlots` accepted only parts with `type: "text"`, while a tool result arrives as
  `{role:"tool", content:[{type:"tool-result", result}]}` — the body is in `result`, there is no
  `text` — and reasoning as `{type:"reasoning", text}`. So `used` counted only user/assistant prose,
  stayed below the threshold forever, and 45 large file reads pruned nothing. Parts are now
  recognised **by shape**, an object `result` is walked for its text instead of being stringified
  into `[object Object]`, and an unrecognised part is **not** counted into `used` (under-count rather
  than over-count and prune evidence) but **is** counted as `unknownParts` — so the next shape change
  is a number rather than a silent stop.
- **The prune shape list was completed from observation, not memory** (`85c540b`). The live
  re-verification showed `unknownParts` climbing 32 → 132, i.e. `used` was systematically low and
  the layer pruned less than it should. A probe plugin on `session.hook("context")` over three
  real turns (plus a read-only scan of the host binary's `LLM.Content` union) produced the actual
  inventory: `text` / `reasoning` (`text`), `tool-call` (`input`), `tool-result` (`result`),
  `media` (`media`, a pure reference). `tool-call` is now recognised — it was the bulk of those
  132 — and `media` is listed as known-but-textless, so it is neither counted into `used` nor
  noise in `unknownParts`. `compaction` and `effort` exist in the binary but were never observed,
  so they stay unknown rather than being added on a guess.
- **The shell timeout clamp is back** (issue #6). v1 enforced it in a composed
  `tool.execute.before` hook, so the v1 cut silently dropped it: a model that passes a timeout at
  all passes `120000+` for a `Get-ChildItem`, and three serialised probes cost minutes of dead
  air. `applyV2ShellTimeoutClamp` rides `tool.hook("execute.before")` and keeps every part of the
  original discipline — it clamps only a number the model volunteered, never invents one, applies
  the probe ceiling only to a command `classifyReadonlyCommand` accepts, leaves the command text
  alone, is Team-scoped, and swallows its own failures into a counted verdict. Counted as
  `shell_timeout_seen/clamped/foreign_skipped/threw` and written as its own `timeout-clamp`
  trajectory line, because a clamp nobody can see reads as the tool killing a probe for no reason.
- **Loopback is served** by the governed web tools (`127/8`, `::1`, `.localhost` became their own
  egress level). On 2.x a plugin cannot raise a dialog, so "needs approval" was really "always
  refused" and a local dev server was unreachable through every governed tool. RFC1918 / ULA /
  CGNAT / IPv6 link-local still require `TM_PRIVATE_SPACE=allow` — those reach other machines —
  and metadata / link-local / reserved stay non-consentable.
- **The generator reclaims role files it wrote and no longer emits**, which the `team` → `Team`
  rename made load-bearing: on a case-sensitive filesystem the stale `agents/team.md` survives
  beside `Team.md` and the host loads two Team roles, while on Windows the two names are one file
  and the bug is invisible. File identity is decided by `statSync` `dev`+`ino` (measured on this
  machine: the two spellings return the same inode, while `realpathSync` echoes the spelling it was
  handed and therefore disagrees with itself); an undecidable identity means **keep and report**,
  and after any deletion the keep set is re-checked — a vanished target aborts the run with a
  non-zero exit, because a destroyed role file must never look like a successful install. Only
  files carrying the generator's own MARKER are eligible; a hand-written file is kept and reported.
- **Importing the generator no longer executes it.** A test that imported it wrote twelve files
  into the real `~/.config/opencode`; `main()` is now guarded by `argv[1]`, verified by comparing
  the installed role files' mtimes before and after a full `npm test` run.

### Security

- **v2 had no env-FILE path face at all.** `permission.evaluate` classified only the address
  (webfetch/websearch) and the shell command line, so a Team role could `read` a `.env` outright
  while AGENTS.md said R6 covers "reading the environment **or an env file**". The gap predates
  the v1 cut — `createEnvProtectHook` was v1-only and 2.x never called it — but the claim was
  still false. `pathGuard` now denies `read / write / edit / glob / grep` whose resource is an
  env-file path, with no consent path offered (2.x gives a plugin no dialog, and "please approve"
  would mean waiting for a window that never opens). Verified against the compiled module, not
  only assertions: `.env`, `.env.local`, `.env.production`, `src/.env`, `.bashrc`, `.zshrc`,
  `.profile`, a `*.env` grep include and a `**/.env` glob all deny, while `src/.env.example`,
  `README.md`, `package.json`, a bare `TODO` pattern, `process.env` and `src/env.ts` are
  untouched — a false denial here would itself have been the regression.

### Not verified on a live host

- **The retry governor's `session.error` subscription.** The layer is installed and its
  classification / backoff / cooldown are unit-tested, but no real quota or rate-limit error could
  be produced on demand (38 concurrent turns all returned `ok`), so whether the host actually routes
  `session.error` to a plugin subscriber on 2.0.24 is **unverified**. Everything else in this
  release was exercised on a live 2.0.24 host, including the four context-budget features.

## [1.6.2] - 2026-10-04

> **What this release does and does not claim.** The stop seam is wired to the host's documented
> `session.interrupt`, verified end to end against the fake ctx (a cancel call really reaches the
> host carrying the CHILD's session id, and all five verdicts render) — and, since 2026-10-04,
> **confirmed once on a live OpenCode 2.0.22**: a standalone run's capability matrix reports
> `session.interrupt … ok` with `stop_tried=1 confirmed=1 refused=0 unknown=0`, so "the host
> confirms `interrupted:true`" is now our measurement, not the API page's promise.
> Closed on 2026-10-04, minutes after the release, in the restarted desktop process: a child
> dispatched to run `Start-Sleep -Seconds 240` was observed `运行中 26s`, and
> `tm_join { cancel: true }` then returned `已由宿主中断（interrupted=true）` — the `stopped`
> verdict, taken against a child demonstrably inside an active execution. The earlier ambiguity
> (counters recording one attempt while that run's narration attributed the confirmation to a
> prior cancel) is resolved: the seam does stop a live child, and the verdict line keeps
> `已由宿主中断` / `空闲未中断` / `未确认` distinct exactly as designed.

### Fixed

- **A background child could not be stopped by the lead on OpenCode 2.x (#33).**
  `tm_join { cancel: true }` was written against v1's `client.session.abort`, and the v2 session
  bridge never wrapped the equivalent seam, so every cancel on 2.x answered
  `宿主无 abort 接口，未取消` — a tool reply that was true about our bridge and useless to the
  user, who had no way to stop a runaway child from Team. No new tool was needed: the host gives
  plugins `ctx.session.interrupt` (`POST /api/session/{id}/interrupt`), and `tm_join` already
  takes `ids`, so `{ ids: ["ses_…"], cancel: true }` stops ONE named child and a bare
  `cancel: true` stops every still-running one. `src/host/v2-session-client.ts` bridges it,
  calling the method with the flat `{sessionID}` shape every other `te`-wrapped ctx method uses.
  Two deliberate calls there: `{path:{id}}` is NOT retried on this method (a wrong key on a read
  fails safe; on a stop it interrupts the wrong session), and `resume=true` is never sent,
  because "continue with pending steering input" is the opposite of what a caller who asked to
  cancel wants.
- **The test runner and the browser suite were mis-reporting themselves (`af7bcf0`, B1–B5).**
  `survivorsAfter` counted a REUSED Windows pid as a surviving browser child — it now filters
  descendants by executable identity, the gate the product reaper already applies. The
  network-error assertion rejected gate errors, contradicting its own message. The end-line regex
  did not recognize `browser: OK`, so a real `AssertionError` was reported as a silent early exit
  — exactly the shape the "an assertion that cannot announce itself" rule exists to catch. The
  real-launch leg now retries once, bounded, and prints the untruncated launching path. The group
  count is derived from the printed headers instead of a hand-written number.
- **Every role was told to call a tool the 2.x host does not deliver that way (`7c1f666`, A5+A8).**
  On v2 every `tm_*` tool reaches a model only through the Code Mode catalog, so a role that
  followed the prompt literally got `No tool named "tm_board_write" is currently available` and
  hand-wrote the board file — bypassing never-overwrite, the `NN`/`-rN` revision family, and the
  role name taken from the host's `ctx.agent` rather than an argument. The contract now states the
  `execute` → `tools.tm_board_write({…})` shape as a host-neutral conditional, so the v1 sentence
  stays the primary instruction and neither personality is told a lie about the other. And the
  roles' file-tool sentence was wrong twice over: architect and researcher lack a WRITE-CAPABLE
  file tool, not all tools (measured on 2.0.20, `architect` still carries 4) — unified across
  `shared.ts`, `lead.ts` and `note.ts`. A new `test-blackboard.mjs` group 8 pins both, its
  counter-example verified RED before removal.
- **The pt07 benchmark could exit 0 having judged nothing (`c5b9eec`, C1–C6).** `judge.mjs` read
  `t.judge.checkId` while the runner stored the spec in `t.judgeSpec`, so `--results` printed
  `unknown checkId: undefined` for all 8 tasks and still succeeded — and `--write` would have
  overwritten the stored 8/8 pass with `fail`. Now `resolveSpec()` takes either spelling and a
  missing spec throws (CLI exit 2); a per-file fixture fingerprint recorded at run start makes a
  workspace the agent itself rewrote STALE (exit 3, not judged) instead of producing a fabricated
  verdict, with `--allow-fixture-drift` judging while labelling the output non-reproducible; the
  runner resets the fixture before a run and refuses on residue under `--no-reset`; an unusable
  tool face (`/experimental/tool/ids` answers HTTP 200 with the SPA's `index.html` on 2.x) aborts
  before the first model call (exit 4) and writes a PARTIAL result rather than storing that HTML
  as a tool face, with `--allow-no-toolface` recording `toolFaceUnavailable` per task; the
  isolated `auth.json` copy compares size+mtime and re-copies (metadata only — the file is never
  read or printed); `--help` exists and malformed flags exit 2 before any spawn. The README's
  14-name tool snapshot is marked 1.18.29-only, and the fixture aggregate is now defined there
  because the previously quoted hash had no stated formula.
- **The child body was read at a seam that did not know 2.0.20's message shape (`e9c7b32`, A1).**
  `ctx.session.context` answers `{id, role, metadata, content:[{type:"text",text}]}` items there,
  not 2.0.18's flat `{id,time:{created},text,type}`; `normaliseContextMessages` let anything
  carrying `content` through as already-normal, so `lastAssistantMessage` found neither `parts[]`
  nor a top-level `text`, `tm_join` logged `child_body_missing` and never printed `正文来源=`.
  Normalisation is now BY SHAPE, not by host version: `content[]` is renamed to `parts[]` over the
  same array, `role` and `type` are both read as the discriminator, only the message kinds the
  OpenAPI contract lists (`Session.Message.Assistant`) are accepted, and an unrecognised item
  keeps an EMPTY role rather than guessing — a wrong guess turns the lead's own brief into a
  delivery. The three outcomes stay distinguishable (`child_body` / `child_body_missing` carrying
  `contextShapeEvidence`, key names and counts only / a named failing seam), `time.completed` is
  still never invented, and a v1 row is byte-identical. `test-v2-adapter.mjs` group 14 drives the
  real 2.0.20 item through `tm_join`; group 12 re-checks the 2.0.18 path.
- **Two claims the plugin made about itself were false in opposite directions (`54a6303`, A2+A3).**
  The boot line asserted `配置里缺角色：<six ids>` from `ctx.agent.transform` — a snapshot blind by
  construction, taken before the config directory merges; measured on 2.0.20 all six role files
  exist, `--agent team` resolves, child sessions start, and `agents_editor_ids` still reads
  "build plan". `agentVisibilityLine()` now renders three states from one definition (已装而看不见 /
  本进程无法区分, naming the deciding observation / 真没装), fed only by observations the plugin
  already makes — no new host seam — and the boot row's `agents_missing` is gone: a real absence
  reads `agents_editor_rounds:0`, and a legacy row is labelled as what that field measured. And
  the in-process observation counters, documented as surviving ONLY in `v2-shutdown`, died with
  the process on the CLI path: three runs wrote ZERO such rows because dispose never fires there.
  They ride the throttled `v2-surface` row too, late-bound so the probe's attach-time flush
  cannot throw into the swallowed `onSummary` and lose the first row, and `counters_at` separates
  `shutdown` (终值) / `surface` (快照进行值) / `attach` (未接上, carrying a `counters_note` that says
  a missing field is 「没有地方去读」, NOT 0 次). `test-v2-adapter.mjs` group 6 asserts the
  three-state line and that `配置里缺角色` cannot come back; `test-hosthooks.mjs` pins both counter
  provenances.

### Added

- **The stop keeps five verdicts instead of one success word.** Per goal #6: `stopped` (the host
  answered `interrupted:true` — the only confirmed stop), `idle` (the host's documented NO-OP
  answer: the call succeeded and nothing was running, so our row was stale — never printed as
  已停止 and never as a failure), `unknown` (the call worked, no boolean came back, so we say we
  don't know), `no-seam`, and `threw` (carrying the host's own reason). Each is named per child
  in the reply, counted in the trajectory (`cancel` + `cancel_summary`), printed in the shutdown
  row (`stop_tried/confirmed/refused/unknown/keys`), and read back from `tm_stats`, whose boot
  row shows the counters and admits when nothing has used them yet. The reply's summary line
  tells the lead that only one of the five is a host-confirmed stop, so "已取消" cannot be
  reconstructed by paraphrase. An idle child keeps `state:"idle"` and carries its verdict line;
  anything else lands as `error` with the same text in `r.error`.
- **A capability row for the stop.** `ctx.session.interrupt` is `declared` at boot — the host
  documents it, we have not seen it confirm anything yet — and becomes `ok` only after a real
  `interrupted:true`. `src/host/v2.ts` ships the counters in both the throttled mid-run snapshot
  and the teardown row, so a feature that silently stopped working is a row, not a rumour.
- **v1 stays frozen, and the ordering is now pinned by a test.** On an abort-capable client the
  `abort` branch runs FIRST and byte-exact (`aborted on request`); `test-v2-adapter.mjs` group 14
  asserts `interruptReached === 0` there, because that ordering IS the frozen-personality guard,
  and a group that only checks "cancel works on v2" would pass whether or not v1 ever regressed.

### Changed

- **Release-record drift, stated plainly (repo hygiene, not a product defect).** Since `193609b`
  labelled the v2 round **1.6.1**, 49 further commits have landed under that same version number
  — 9 of them after the annotated tag `v1.6.1` (`0bccede`) — and this file had **no `[Unreleased]`
  section at all** until `cdce318` created the one above. So the repo's own rule ("git-only /
  unreleased changes go under `[Unreleased]`") had nowhere to be kept, and the published 1.6.1
  label covered work that was never published. Nothing here bumps a version, re-tags, or
  re-publishes; the next label is the user's call. AGENTS.md's Development rules now record that
  the v2 personality actually shipped as 1.6.1 rather than the planned 1.7.0.
- **The documentation was re-synced to what today's runs actually measured** (`AGENTS.md`,
  `docs/installation-v2.md`): the "`v2-shutdown` is the only place the counters survive" claim,
  the removed `agents_missing` boot field and its three-state replacement, the 2.0.18-only child
  message shape, `V2_TEXT`'s real location (`scripts/gen-v2-config.mjs`, not
  `v2-permissions.ts`), the per-role tool matrix (the old list was the union over six roles),
  the sandboxed real-model-turn boundary (a redirected `HOME` cannot authenticate the provider),
  the HOME-shadow pin's silent-second-install face, and the false "the installers have no 2.x
  branch yet" line in the 2.x install guide.

## [1.6.1] - 2026-09-26

> **What this release does and does not claim about OpenCode 2.x.** Verified live on real
> 2.0.16/2.0.18 hosts (sandboxed config dir, the user's own credentials supplying the provider,
> nothing written to their real config): the v2 personality boots with all nine governed tools,
> `ctx.storage` round-trips, the request/guard/browser-gate hooks and the event feed arm, and
> model turns actually called `tm_search`/`tm_ledger`/`tm_stats` and got real results back, with
> a private-space refusal reaching the model verbatim and naming both operator exits.
> Verified live on 2026-09-26, in rounds against 2.0.18 with a real model: the whole
> background-child chain — the host's `subagent` ack is paired to the dispatch (`unpaired:0`,
> the role kept), the child is listed as `（宿主 subagent 派发）`, and it settles from the host's
> own completion envelope (`idle_injection … ms=53102`, `completion_settled=1`). Also verified
> from the user's own exported desktop session: the native browser works through `execute`
> (`tools.browser.tabs.open` puts a real tab in the Review pane), and its result shape differs
> from `tm_browser` in five recorded ways.
> NOT verified live, and therefore not claimed: that a settled child's report reaches `tm_join`
> through `ctx.session.context` on a real host (the seam, its item shape and the normalisation
> are measured — the end-to-end round was still in flight when this shipped); the desktop side
> panel's rendering of the `browser_*` catalog; whether `/team-*` runs as the role it selects.
> Those three are the items that turn "v2-capable" into "v2-adapted", and they belong to 1.7.0.
> **One claim this section used to make was wrong and is retracted:** it said the installer's v2
> branch could not be tested before a release, because `opencode plugin add` installs only a
> PUBLISHED package. The host reads the `plugins` key and loads a local DIRECTORY
> (`<dir>/index.js`), so the install path was exercised end to end with no publish. Two
> installer defects came out of running it (see Fixed).

### Added

- **`tm_join` now sees the children the host's own `subagent` tool created (v2).** On 2.x
  every dispatch goes through that tool, and nothing entered the collect side's registry, so
  `tm_join` answered 没有待收集的派发 about work the user could watch running on screen, a
  bounded `waitMs` could never end, and the settle events the 1.7.x event feed forwards were
  dropped because the dispatcher ignores a session id it has never heard of.
  `src/host/v2-subagent.ts` pairs the two seams the user's own exported session shows
  (`docs/research/host-subagent-injection.md`): `execute.before` carries
  `{agent, background, description}`, and the ack in `execute.after` carries
  `result.metadata.sessionID` + `status:"running"` — with the ack sentence as a second
  source, since no field shape survives a host upgrade unchanged. A synchronous child is not
  registered either — but not for the reason first written down here: 2.0.18's own code shows
  `metadata:{sessionID,status}` is ALWAYS set, so what makes it un-collectable is
  `status:"completed"` (the result is the reply), and that is now a separate counter rather
  than a conflation with "no id". Two honesty
  rules ship with it: the child's BODY is the host's injected message, which v2 never hands a
  plugin before persisting, so such a row says where the text actually arrives instead of
  printing a reply nobody read; and settle provenance is printed — the child's own
  `session.idle` is a measurement, "its parent went idle so the host has collected it" is
  labelled 推定. `tm_stats` now prints acks-seen → children-registered and says out loud that
  `seen > 0` with `registered = 0` is the gap still open. Scoped to Team sessions, never
  throws into a hook, and the audit line records ids and role only (the description is
  model-authored text, so R6 keeps it out of the trajectory).
- **`docs/research/plugin-loader-contract.md`** — the host's plugin import path read out of
  the binary: `config.plugins` (plural) is the only key anything reads, the host installs the
  package itself at startup, a directory target resolves only as `<dir>/index.js` and is
  skipped with no message otherwise, `opencode plugin add` refuses a path and dedupes only on
  an identical string, and the two global config files are merged (so two entries load the
  plugin twice).
- **`docs/v2-port-notes.md`** — the v2 delta's evidence, history and falsified claims moved
  out of AGENTS.md byte-exact (590 → 366 lines in the file every session pays for), leaving
  the rule form of each finding in place with pointers here.
- **AGENTS.md gained the two things a new session kept re-deriving**: a glossary of the
  repo's own shorthand (round, offload vs cap vs handle, arrival vs write, symptom layer,
  gate vs red line, lease, tripwire, direct vs catalog, the R/P/T prefixes with their
  mappings checked against the source) and a **live verification recipes** section — the CLI
  path, the zero-cost boot probe, the four-variable sandbox set and which code path each one
  covers, name-level forensics, how to window a 206 MB binary, the runner's buffering
  gotchas, and the standing rule that a rendering claim needs human eyes.

### Fixed

- **A child's report was reachable the whole time, and we were throwing it away.** Decision 4's
  last gap read as a host limit (`tm_join` can claim a host `subagent` child but cannot read
  its body — 正文不经本工具). Before paying the HTTP API's price (the Basic-auth password in
  `service.json`), the plugin ctx was probed with **zero model tokens** (`--standalone
  --model nope/nope`): the ctx carries a full `session` domain (`hook create get switchAgent
  switchModel prompt generate command synthetic interrupt update move wait context`), plus
  `permission.list/get/reply` and `experimental.terminal.read`, all taking a flat
  `{sessionID}`. `ctx.session.context({sessionID})` answers with an ARRAY of flat
  `{id, time:{created}, text, type}` items (measured against a real background child). The
  bridge was already calling it and handing the array to `lastAssistantMessage`, which
  tolerates an unknown shape by returning no text — so the seam ANSWERED, the body was
  dropped, and the refusal blamed the host. Flat items are now normalised at the seam (a
  `time.completed` is never invented, because that field *is* the settle verdict), the reply
  credits `正文来源=ctx.session.context`, and `child_body` / `child_body_missing` ride the
  trajectory with the seam name and nothing else. `service.json` is not opened by this plugin.
- **The native-browser Code Mode leg was unreachable.** `v2-browser-gate.ts`'s two hooks opened
  with `if (!tool.startsWith("browser_")) return`, so the `execute` branch beneath it — the one
  that refuses a metadata address inside a Code Mode program, replaces a leaked result with the
  refusal, and sends the native reading note — could never execute. The user's own desktop task
  log shows why that mattered: the whole task drove the browser as `tools.browser.tabs.open` /
  `browser.snapshot` / `browser.evaluate` **inside `execute`**, so no `browser_*` tool name
  existed to match. Both hooks now test `execute` OR `browser_*` OR `browser.*` first.
- **Two groups of assertions had not run since they were written.** An unclosed `catch {` in the
  temp-dir sweep of `test-v2-adapter.mjs` swallowed everything after it — the report-cap group
  and the Code Mode gate group became the catch BODY, which never executes because
  `rmSync(force:true)` does not throw. The suite stayed green across the commits that claimed
  those pins, and reviving the region produced two real defects: the report cap's
  “saves >50% tokens” assertion is arithmetically impossible on a 1 600-token budget
  (replaced with the bound it actually promises), and the note matched only the underscore
  spelling. Every revived block now announces itself with a header and an OK line — an
  assertion that cannot be seen running is an assertion that is not running.
- **The completion-watch docs named the seams that FAILED.** `AGENTS.md` and
  `docs/research/host-subagent-injection.md` still described `session.prompt` /
  `session.model.request` as the design, from the round-6 hypothesis; the measured answer is
  `session.hook("context")` (`session.prompt` fired 0, `model.request` fired 6 carrying no
  message list), verified by `completion_settled=1` beside `idle_injection … ms=53102`.

### Changed

- **The 2.x installers now write the key the host actually reads.** Both branches were
  rewritten against the contract above: one `plugins` entry in `opencode.jsonc` (the file
  previous installs used, per the user's rule) plus a reclaim of our own entry from
  `opencode.json`, no `.json → .jsonc` migration (that copy-forward IS the double-load), no
  `plugin add` probe, no cache purge, no npm re-resolve. Both front-ends call one
  `scripts/lib/config-surgery.cjs`, so `install.sh` and `install.ps1` can no longer hold two
  different definitions of "installed", and `TEAMMODE_LOCAL_DIR=<dir>` is the documented
  development mode (it verifies `index.js` + `dist/index.js` + the generator before writing a
  path the host would otherwise skip silently). Verified end to end on a live 2.0.18 with
  `HOME`/`USERPROFILE`/`TMP` redirected: exactly one `loading plugin` for Team, zero load
  failures, `v2-boot tools_registered:9`, a foreign plugin entry left intact in each file, and
  the legacy `.json` still strict-parseable afterwards. `docs/installation-v2.md` Step 1 is
  rewritten from the same evidence in both languages, with a procedure for an agent doing the
  install on someone's behalf — including the rule that no install may be reported without the
  arrival check, because both of this host's failure modes are silent.
- **The package now ships a root `index.js`, because that is the entrypoint the v2 host
  actually loads.** Measured on 2.0.16 with `--print-logs`: a plugin DIRECTORY is
  resolved as `<dir>/index.js` (`msg="loading plugin" … entrypoint=file:///…/team-mode/index.js`),
  and a directory declaring only `package.json#exports` is skipped **without any error
  at all**. That is why the official `plugins` config field appeared not to work —
  `plugins: ["./vendor/team-mode"]` against the packed tarball now boots the plugin and
  registers its nine governed tools, while the same entry against the previous layout
  loaded nothing and said nothing. So the answer to "why not just set the `plugins`
  field?" was to fix the package rather than work around the host, and the installer's
  local-install path can now use the documented form.
- **A report no longer gets treated like a log.** Measured live: a `tm_stats` answer
  called from inside Code Mode came back as the `execute` result at 2 917 tokens and
  the generic offload turned it into an 80-token preview — so the lead spent its round
  paging the table back in row by row, and what the user finally saw was prose *about*
  numbers instead of the numbers (which is also the real story behind "your output
  doesn't render"). `capKeepingTables()` now recognises a payload that carries a
  Markdown table and keeps the tables plus their headings, dropping the prose between
  them (`TM_NATIVE_REPORT_MAX_TOKENS` default 1 600, tables may overtake to × 4 — a
  table with a hole in it is not a table), with the full text still on the handle.
  `reportCapped` is a third outcome next to `offloaded` and `capped`, printed by
  `tm_stats`, because the three answer different questions about what entered the
  context. A payload with no table still takes the old path — pinned, so this branch
  cannot quietly become a reason to keep prose.
- **`options.codemode:false` does not deliver tools directly on 2.0.16, and the
  default no longer claims it does.** A live desktop session answered the A–F forensic
  prompt with the fact: every `tm_*` arrived inside the host's Code Mode catalog ("They
  cannot be called directly…"), and the model's own callable list was the nine native
  tools — while our boot line cheerfully reported `tools_codemode: direct`, i.e. what
  we SENT read as what the host DID. `TM_V2_CODEMODE` is now opt-in (`direct`), the
  default sends nothing, and the shutdown record adds `tools_in_request`, derived from
  whether a `tm_*` name ever appeared in an assembled request's own tool map.
  `tm_stats` prints both halves side by side (`发出=… · 请求内实际可见=…`) so the flag can
  never impersonate the outcome again.
- **`tm_stats` used to drop the two lines users ask for.** The boot section showed the
  newest few `tool:"host"` records, but the probe writes a `v2-surface` line whenever
  the host surface changes — so in a long session the boot record (the ONLY carrier of
  the Team-scope counts and the native-browser-gate line) was crowded out. A live
  session searched our own output for 作用域 and 原生 browser\_* and found neither. The
  boot and shutdown records now reserve their slots.

- **A live 2.0.16 run found a gap we had been describing as closed: on v2, `tm_join`
  cannot collect a host `subagent` child.** The lead dispatched a background
  `architect`, the child completed, the host injected its reply — and `tm_join`
  answered "no pending dispatch matched", because (1) we no longer create child
  sessions ourselves, so the in-process registry never sees the dispatch, (2) the
  adoption fallback reads `client.session.children`, and the v2 plugin context has no
  client at all, (3) claiming an explicitly named id verifies parentage through
  `client.session.get` for the same reason. The event feed now subscribes, so the
  missing piece is one bridge: `ctx.session.get` as the parentage check inside
  `dispatch.ts`, with the feed as the source of candidate session ids. Until that
  lands, the honest statement is the one the child's completion gives: the reply
  reaches the lead through the host's own injection, not through our collect path.
- **`tm_join` can no longer let a failed claim read as an empty tree, and the lead may
  no longer quote the host's notice as its own collection.** From the live desktop
  session: the bridge to `ctx.session.get` failed for a named child id, and the answer
  printed the same sentence as a tree we had actually queried. It now appends the
  shapes it attempted plus the host's last error. Two prompt rules with assertions
  cover the rest: quote what `tm_join` returned (an injected `PROBE-OK` is not that
  evidence), and the renderer claim is the measured one — the bubble DOES render GFM
  tables while a code fence never does, so raw `|` means the agent fenced the table; `tm_stats` says the same on its
  own tail, because its tables are exactly the thing the user is supposed to read.
- **A live desktop run also proved three claims we had only held offline**: the
  wildcard search fix (10 results, "未返回结果的引擎：无"), the ledger really landing
  in `ctx.storage`, and the private-space refusal naming both exits — verified by the
  agent itself against `request.json` that no request was sent. Two claims did NOT
  hold: the native `browser_snapshot` reached the model uncapped (4 012 tokens, so
  either that host's browser result never arrives at `execute.after`, or it arrives in
  a shape we do not recognise and we are silently not governing it), and
  `tm_browser`'s page is not in the side panel while native tabs are — as forensics
  predicted. `browser_preview` does render into the panel.
- **Doc and business-context edits must go through the write/edit tool — a generated
  throwaway patch script is forbidden by prompt rule now** (user requirement
  2026-09-26). The rule earned itself: while patching markdown through ad-hoc scripts
  this session, a literal backslash-n inside a script's string became a real newline
  and corrupted the file twice, and a script that died on an assert left a document
  half-patched with nothing to point at. The edit tool refusing because the text does
  not match is the safety net that approach throws away — and a script reports success
  on a file it mangled. Written into SHARED_RULES (all five specialists) and the lead
  prompt, pinned by a test-blackboard assertion on both, recorded as prompt-design
  principle 11 in AGENTS.md.
- **README and business context now state the v2 browsing shape (option A) as product
  claims, not implementation notes**: the side panel belongs to the host's own browser
  service, so the network roles (lead / researcher / tester) go to `browser_*` on the
  desktop with `tm_browser` as the CLI/standalone door; the gate rides
  `tool.execute.before` because `permission.evaluate` does not fire for `browser_*`; a
  refused call the host ran anyway has its PAGE replaced by the refusal, and `tm_stats`
  prints refused and leaked as two numbers rather than one claim; snapshots are capped
  (every `[ref=…]` line kept — measured 261 of 261 refs for 1 044 of 11 326 tokens)
  instead of offloaded; and `TM_PRIVATE_SPACE` is documented with why v2 defaults to
  `deny`. Both language pairs of the README and both env tables updated.

- **The browser gate covers Code Mode, and `tm_ledger` finally has a rule of its own.**
  `tools.browser.tabs.open(...)` inside an `execute` program reaches the same browser
  through a door that may never surface as its own `execute.before`, so the gate now
  reads the URLs named in the program text and refuses the ones the address red line
  answers for without consent — reporting the HOST only, never the program, because a
  query string in user code can carry a token. Pinned with the counter-example that
  matters: a program that embeds a credential in its metadata URL must have that
  credential absent from the refusal.
  Separately: `tm_ledger` exists only on v2, so it is in no v1 permission map, which
  meant no rule ever named it and its reachability rested on the host's default for an
  unruled action. The translator now projects `allow` for the lead and `deny` for the
  five specialists (`agentName` on `TranslateOptions`, used by both `v2.ts` and the
  config generator), so the runtime `onlyAgent` gate has a rule the user can read in
  `agents/*.md` — and a rebooted config shows it in the frontmatter.
- **The v2 prompts now send interactive browsing to the host's tools (option A,
  decided 2026-09-25).** Seven exact-string entries join the `V2_TEXT` fork table, so a
  v2 role reads "use the host's `browser_*` tools — `browser_tabs_open` →
  `browser_snapshot` → `browser_screenshot` — and `tm_browser` only when no desktop
  browser is connected" where v1 reads the tm_browser sentence; the tester's UI-verification
  heading is forked the same way. Six of the twelve generated role files changed.
  `assertForkApplied()` is the reason this is safe to do by string: a key that stops
  matching the v1 prompt fails the build instead of shipping a v2 model a rule about a
  tool we no longer want it to reach for first.
- **Native `browser_*` now rides OUR gate, and its snapshots stay addressable**
  (option A, decided 2026-09-25: browsing goes to the host's own tools because that
  is the only browser the desktop's side panel shows — `docs/research/browser-pane.md`).
  Handing browsing to the host used to mean handing it an ungoverned channel:
  `permission.evaluate` is not observed firing for `browser_*`, so the domain list, the
  address red line and the R6 env-file rule had a bypass the length of a tool name.
  `src/host/v2-browser-gate.ts` closes it at `tool.execute.before` with two layers,
  because the before-hook's power to ABORT is a host promise nobody made us: refuse at
  the door, and if an answer for that refused call still arrives, replace the page
  content with the same refusal so it never enters the context, the run store or the
  trajectory. Layer 2 is also the measurement — `leaked` is the count of refusals the
  host walked past, and it is printed instead of a claim that the gate held. The verbs
  that read the server's own disk (`browser_preview {path}`) ride the env-file red line;
  non-Team sessions are left exactly as configured (#22), and skipping them is counted.
- **The JIT rule for a snapshot is "cap it", not "offload it".** A native
  `browser_snapshot` is an addressing table — `browser_click {tabID, ref}` reads its
  argument out of it — so the generic offload (80-token preview + handle) would have
  saved tokens and cost the click, or worse bought a click against a ref that is no
  longer on screen. `capKeepingAddressing()` keeps every line that carries an
  addressing token and spends the remainder of the budget on static text: measured on a
  synthetic 261-ref page, a head cut at the 1 200-token budget keeps 118 refs, the
  addressing-aware cut keeps all 261 for 2 528 tokens where the raw payload is
  ~3 000 — refs buy their own space up to `budget × 4`, and past that ceiling the reply
  states how many addressing lines were dropped rather than letting the model guess
  which ones it cannot see. `tm_stats` distinguishes capped from offloaded, because
  they are different claims about what entered the context.
- **v2 dropped the domain allowlist, and every refusal it kept learned to name an
  exit.** A 2.x plugin cannot raise the host's dialog, so an allowlist was no longer a
  gate with a procedure attached — it was a wall whose error text told the agent to
  "wait for user approval" that can never arrive, including a sentence of ours that
  pointed at tm_browser for local UI verification through that same wall. So:
  `TM_WEBFETCH_ALLOWED_DOMAINS` defaults to `"*"` here (v1 keeps its 22 seeds and its
  working dialog), naming ONE host in a narrowed list passes exactly that host, and
  private space refuses with a message that prints both operator exits
  (`TM_PRIVATE_SPACE=allow`, or that hostname in the list) instead of promising a
  click. What did not move: cloud-metadata / link-local / reserved ranges stay
  refused under every setting — that is an address class, not a whitelist, and opening
  it by default would put the user's router into the trajectory on the model's mistake.
  `deny` is a real third state, an unparseable value falls back to v1's `ask`, and the
  pass verdict carries `via:"private-allowed"` / `"explicit-host"` so a report can
  never call either an allowlist hit.
- **`tm_search` was dead on every v2 host, and it answered "没有结果" while doing
  so.** The v2 personality defaults `TM_WEBFETCH_ALLOWED_DOMAINS` to `"*"` (a 2.x
  plugin cannot raise the dialog an off-allowlist host used to route to), but the
  wildcard branch lived only inside `checkWebUrl` — `hostAllowed()` answered `false`
  for it.  `tm_search` asks that predicate directly, before each leg, so all four
  legs of its own fan-out were dropped without a request leaving the process, and
  three queries in a row came back as "auto(cjk: bing+moegirl+stackoverflow+hn)
  没有返回可提取的结果".  One predicate now decides for every consumer (and
  `checkWebUrl`'s private copy is gone), which is the shape the browser already used;
  the address red line is untouched — `"*"` still cannot open
  `169.254.169.254`, pinned by a new assertion.  And when a *narrowed* list does drop
  every leg, the refusal now says 一条都没请求出去 plus the operator's remedy: "the
  engines found nothing" and "our gate never asked them" are different facts, and the
  old sentence collapsed them into a retry the agent could not win.
- **v2 can finally see a sub-agent settle (#8).** v1 was handed a host `event` hook and
  pumped every `session.idle` / `session.error` / `session.status` into the dispatch
  registry; the v2 personality subscribed to nothing, so a child that finished two
  seconds after its dispatch stayed "running" for the whole `waitMs` budget and
  `tm_join` reported a state it had never observed — goal #6's failure shape, and a bug
  rather than a limitation now that `ctx.event.subscribe()` is measured to be a
  zero-dependency async iterable on 2.0.16. `src/host/v2-events.ts` opens that seam and
  forwards only whitelisted type names: event spellings changed wholesale between host
  generations, so an unrecognised type is counted by NAME and never forwarded on a guess,
  and its payload never reaches the trajectory (the privacy red line covers the feed as
  much as the guard). `stop()` closes the SAME iterator the pull loop holds, the
  capability row now reads off these counters instead of the domain's existence
  (subscribed-but-nothing-arrived is `not-seen`, not green), and a host that will not
  stream says 事件流没接通（原因）at boot instead of leaving a `tm_join` that looks healthy.
- **`tm_*` are delivered as real tools by default on v2, after paying for the text
  first.** The decision was "slim the description, then go direct", and both halves
  happened: `tm_browser`'s description went from a narrative of every lesson to the
  things the model cannot recover from a result (729 tokens; its parameter table is a
  separate 1 337 of per-parameter truth), and `tm_pty` is no longer registered on v2 at
  all — with no `client.pty` in the plugin context the tool could only ever answer that
  its own seam is missing, which is a promise the surface should not make. What
  `options.codemode:false` now costs per request, measured through our own token口径
  after the request-layer trim: build-class specialists 2 660 tokens, tester 4 726,
  researcher 6 391, the lead 7 366. `TM_V2_CODEMODE=off` buys the tokens back and the
  boot note says which world is running, because in catalog mode the host keeps
  ≤120 characters of each first description line and most of our governance text is
  simply never delivered. The v1 prompt text that named `tm_pty` is forked to plain
  "one slow step per `shell` call" — and deliberately does NOT claim native background
  shell works, because #28 has not measured that round-trip yet.
- **The prompts no longer prescribe Chinese wording (user rule).** What the agent
  writes follows the language of the request; that was already the rule in
  `## Reply language`, but three prompt templates contradicted it by handing the
  model Chinese sentences to emit (`Only the first may become "浏览器已关闭" …`,
  `the other two are "窗口可能还在，请用户确认"`, `never write "该网站没有内容"`), and
  the `效率至上` heading gloss invited the same mirroring. All of it is now English
  prose — and what stays Chinese is Chinese on purpose: the tool's own verdict
  strings (`已确认关闭 / 进程未核验 / 警告：关闭未完全成功 / 无人应答 / 已合并 / N 个
  可寻址节点 / 域名不在白名单`) quoted verbatim, because those bytes ARE the evidence
  and a translated verdict is a claim nobody can grep for.  `test-blackboard` now
  scans every injected prompt and command template for Han characters against a
  CLOSED allowlist, so a new prescribed-Chinese sentence fails the suite and names
  itself rather than quietly becoming the product's behavior.
- **On v2, everything the plugin changes is now scoped to Team mode** (user
  requirement).  Every v2 hook fires for every session on the host, so the per-role tool
  trim, the 0.2 temperature, the board note, the compaction survival list, the native
  result offload, the R6/address permission strictening and the forced
  `background: true` each ask one shared question first — is this one of our six roles?
  `build`, `plan` and any agent the user installed are now left exactly as a fresh
  OpenCode would leave them.  A session also counts as ours once one of our tools serves
  it, since the host does not promise `agent` on every event; when it cannot be resolved
  the call is treated as NOT ours (isolation beats coverage) and counted, and
  `tm_stats` prints `作用域：我们 N · 他人 N · 未判定 N` plus what the last number means
  out loud — "没资格治理".  The boundary is stated in the boot notes rather than papered
  over: outside Team the red lines we inject do not apply either, so that floor is now
  explicitly the host's or the user's own config's job.
- **JIT coverage in Team mode is now every tool that role can call — and it is a
  number.** The governed name list grew from eight to thirteen (`websearch`, `edit`,
  `write`, `patch`, `question` joined the file/shell/web set), and the host's browser
  catalog is matched by the `browser_` **prefix** rather than by name — 45 tools today,
  and a list that has to be re-enumerated every release is a list that silently misses
  the 46th.  What made widening safe is that the decision to rewrite was never really
  about the name: an unrecognised result shape is still left byte-exact.  And the
  accounting now separates `本会话族共 N 次调用` from `治理面内 M 次` and `不在治理面 K 次`,
  printed by `tm_stats`, so "most tool calls are governed" is checkable — and can say
  what it missed instead of implying it caught everything.
- **On v2 the network policy is: no domain gate, address red line only.** The user's
  instruction is that nothing may be blocked on the network except sensitive and
  internal addresses.  On v1 the 22-host seed list was tolerable because a plugin
  could raise the host's per-request dialog; on v2 it cannot raise one, so an
  allowlist became a list of pages nobody can approve.  v2 now resolves its tool
  config from a copy of the environment with `TM_WEBFETCH_ALLOWED_DOMAINS` defaulting
  to `"*"` — an explicit user value still wins, and `createTmTools` gained an `env`
  option so that v1 keeps its shipped default inside the same process.  What still
  holds underneath, and is not configurable: link-local / metadata / reserved ranges
  are denied with no consent path, and private space (loopback, RFC1918, CGNAT,
  `.localhost`) is refused through our tools since there is no dialog to ask with.
  Verified against the built runtime: `https://example.com` — in no seed list —
  returns its page, while `169.254.169.254`, `192.168.1.1` and `localhost:3000` are
  refused before any request.  A v2 refusal may no longer promise "只能逐次经用户批准"
  without also saying the host cannot open that dialog.
- **`execute` (Code Mode) is now governed for output size, which is what JIT over
  the native browser means here.**  The Team's direct surface on v2 is six tools
  (`edit execute question shell subagent write`), so every `tools.browser.*`
  snapshot, tab list and evaluate result reaches the context window ONLY as the
  aggregate return of one Code Mode program.  Measured live: a 15,000-token program
  return arrived as `offloaded:true / preview_tokens:58` plus a `tm_fetch` handle.

- **`tm_read` / `tm_grep` / `tm_bash` are retired on v2, and the native file ladder
  takes their place with its governance intact.** The order AGENTS.md demanded was
  kept: `execute.after` offload and the `permission.evaluate` red lines landed
  FIRST, so deleting the aliases did not open a window with neither.  The half that
  would have been missed is the DENIES: v1's matrix refuses native `read`/`grep`/
  `glob` to every role (they were the shadow of the governed aliases) and
  `v2-session.ts` deletes anything the config denies — so projecting those rules
  onto a host where the aliases are unregistered would have left a role with no way
  to open a file at all.  `V2_LADDER_ACTIONS` now exempts them in both the triple
  translation and the removal plan, and group 3 of the v2 suite pins all three
  facts together (aliases absent, native ladder kept, `execute.after` attached).
  Nothing was lost on the red-line side either: v1's P2 path scope is the host's own
  `external_directory` permission action on v2, observed answering `effect:"ask"`
  with a real `permission.asked` behind it — a dialog where our code used to throw.
  The same commit drops permission triples for any v1-only action (so a boot can no
  longer write an `allow tm_read` rule the host cannot honor, and `mergeTriples`
  collects a stale one from an earlier boot), deletes the fs client shim that only
  those two tools used, and forks the v2 prompts through `V2_TEXT`: every sentence
  that named the trio, or called the shell tool `bash`, is rewritten or the build
  throws.  v1 keeps all three tools and its prompts unchanged.
- **On v2 the per-command R6 classifier is in charge; the blanket `shell → ask` is
  the fallback.** It was kept as the default only because no live host had been
  seen to call `permission.evaluate` for `shell`, and the probe now records exactly
  that (`{action:"shell", resourceCount:1}` for a real `git status --short`). A
  config that asks about every command would mask the hook the evidence was
  gathered for. Coarse remains reachable — `TM_R6_FINE_ASK=off`, or any host that
  does not expose `permission.hook` — and the boot note now says **which** of the
  two causes applies, since one message covering two causes is how a fallback gets
  mistaken for a setting.
- **`tm_ptc_run` is v1-only: v2 does not register it.** The host's own
  `execute` (Code Mode) already runs "one program, N tool calls, zero
  round-trips, only the aggregate entering the context", and a live v2 session
  both used it that way (`Promise.all` over `tm_webfetch` + three `tm_search`)
  and showed our governed results still come back as
  `offloaded:true / tokens:41511 / preview_tokens:79 / tm://…` handles. Shipping
  a second batch runner would hand the model two tools for one job, so v2
  registers twelve governed tools while v1 — which has no Code Mode — keeps the
  thirteenth. The module stays in the tree for the frozen v1 personality.
  `V1_ONLY_TOOLS` is now the single source: the v2 runtime skips those names when
  registering, and the generated `agents/*.md` drops their permission triples,
  because an `allow` for an action the host never heard of claims a capability
  that does not exist.
- **The v2 prompts no longer name a tool v2 cannot call.** Eight sentences across
  the lead and the shared rules told every role to collapse ≥3 probes into one
  `tm_ptc_run`; on v2 that is a mandate pointing at a missing tool, which costs
  exactly the round it exists to save. `scripts/gen-v2-config.mjs` now carries a
  `V2_TEXT` table of exact source strings rewritten to name `execute` (Code Mode)
  instead, and **it throws if a key stops matching**, so editing a prompt without
  updating the table fails the generator rather than silently shipping the stale
  sentence. This is the first use of the personality fork the
  `tm_read`/`tm_grep`/`tm_bash` retirement will need.

### Added

- **`docs/installation-v2.md` — OpenCode 2.x gets its own installation page** (#4).  The
  v1 guide is not a shorter version of the same job: on 2.x a plugin cannot create an
  agent, so the six roles and the six `/team-*` commands have to be GENERATED into
  `~/.config/opencode/agents/` and `commands/`, `default_agent` must be set after those
  files exist (a default naming a missing agent makes the host fall back to `build` with
  no complaint), and several v1 mechanisms simply do not exist — no plugin dialog, no
  `todowrite` (hence `tm_ledger`), no `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS` to
  enable.  Both READMEs now point an installing agent at `opencode --version` first, and
  the v1 page opens by saying it is the 1.18.x path.  To make the documented command true
  for an INSTALLED copy, `scripts/gen-v2-config.mjs` is now in npm's `files` (verified by
  running the generator out of a copied-out package tree).  The 2.x branch in the
  installers landed in the same release line (see the installer bullet), with its
  not-yet-run-on-a-live-host status stated instead of smoothed over.
- **The installers have an OpenCode 2.x branch** (#10, #11).  `install.sh` /
  `install.ps1` detect the host major version and, on 2.x, run the three things only an
  installer can do: write the plugin entry, generate the six roles and six `/team-*`
  commands **from the installed package**, and write `default_agent: "team"` LAST,
  reading it back from disk with JSONC comments masked so a commented-out key cannot read
  as active.  If any role file is missing the default is refused, because a default
  naming a missing agent makes the host fall back to `build` silently.  v1's cache-purge
  and npm-re-resolve machinery is skipped on 2.x (it would delete a directory that host
  never loads from), and the `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS` block is
  **forked, not deleted**: the v1 path is line-for-line what it was (both files are pure
  insertions — 392 and 425 added lines, zero removed), and the v2 path prints that the
  flag is not needed together with its undo command.  The version probe also asks the
  desktop app — `resources/opencode-cli.version`, then the bundled
  `opencode-cli.exe --version` — because a desktop install puts no `opencode` on `PATH`,
  so a PATH-only probe answers "not found" on a machine running 2.0.16 (verified on one).
  What is NOT claimed: this branch has not been run end-to-end on a live 2.x host — both
  scripts parse clean and the probe is checked against the installed version file, which
  is not the same statement — so `docs/installation-v2.md` says that out loud and keeps
  the manual steps as the verified path.
- **`tm_ledger` — the LEDGER rule finally has a place to live on v2** (#16).  The
  lead's prompt mandates the list before the work (every new ask becomes an item,
  an interruption is an insertion, `blocked` is a state and not an exit, a
  compaction resumes by re-reading the list), and v2 gives a plugin no
  `todowrite` to do that with — so the mandate was prose and `tm_join`'s goal
  tripwire had nothing to check.  The list now lives in the host's own
  `ctx.storage` (the domain the boot self-check proves by writing a marker and
  reading it back), keyed per session, with `add` / `doing` / `done` / `blocked` /
  `list`.  Four decisions worth naming: a repeat of the same ask is ONE item and
  says so; an `id` that matches two items is refused with both candidates printed
  rather than guessed; only the lead may use it (a specialist answers in STATUS —
  and because the v2 request layer knows a non-lead may not `tm_join`, the tool is
  not even offered to it); and a reply about the list says whether the write
  REACHED storage — a store that throws is reported as a failure, never as
  已记录, because goal #6 is exactly this class of lie.  `tm_join`'s goal tripwire
  now reads the same store, so a settled round on v2 gets a real
  `⚠ 目标未达成 …` naming the blocked item instead of `goal_unchecked reason=no_seam`;
  an empty ledger is its own answer (`ledger_empty`), never a silent pass.  v1
  registers nothing: the tool appears only when a host hands in a store, and the
  v1 personality is frozen with its own `todowrite`.
- **JIT context governance now covers the host's OWN tools.** The offload promise
  — an oversized tool result never reaches the context window; it lands in the run
  store and the model gets an ≤80-token preview plus a handle — held only inside
  `tm_*`, which is what made `tm_read`/`tm_grep`/`tm_bash` load-bearing rather than
  merely better. Governance therefore moved to the seam that does not care what the
  model picked: `tool.hook("execute.after")` sees every finished result, so
  `src/host/v2-offload.ts` reuses the SAME thresholds, preview builder, store and
  HMAC handles as the tm_* path and replaces an oversized text part with preview +
  `tm_fetch` handle. Verified on a live host: a native `shell` reading a 50 KB file
  produced `native:shell offloaded:true tokens:12902 preview_tokens:78
  ref:tm://runs/…/steps/s0001/result`, and the boot snapshot carried
  `native_offloaded:1 / native_tokens_saved:12824`.
  Deliberate limits, all tested: the governed tool list is CLOSED
  (`read grep glob shell bash webfetch`) because agent/patch/execute have result
  shapes nobody has observed and rewriting a shape you guessed at is content
  destruction; an unrecognized shape is left alone rather than interpreted;
  `metadata` and non-text parts (a screenshot) pass through untouched — dropping an
  image to save tokens is a bad trade; a governance throw degrades to the host's
  verbatim result; and `TM_NATIVE_OFFLOAD=off` restores the host's behavior, with
  the boot note saying whether the switch or a missing seam is why nothing is
  governed.
- **`src/host/v2-probe.ts` asks the running host what it actually exposes.** Every
  v2 decision up to now was made against a *description* of the host — and the
  type package this repo installs is 1.18.25 while the host that runs is 2.0.16,
  so reading node_modules could not answer "does `permission.evaluate` fire for
  `shell`?", "what are the native browser tools named?", or "does an oversized
  native `read` result reach `execute.after` at all?". The probe registers the
  same four hooks the guards do, mutates nothing, and records only NAMES: tool
  ids, agent ids, action ids, an input's key names, the count of resources plus
  whether any parses as a URL. It never writes a resource value, command line,
  path or env face — the R6 privacy 口径 applies to a diagnostic too, and a probe
  file that leaked the user's commands would be a worse bug than the one it
  answers. `TM_V2_PROBE=<file>` adds a JSONL dump; without it the name sets still
  fill and a throttled snapshot rides the trajectory as `v2-surface`. Two lessons
  are encoded in its shape because both were hit while writing it: a snapshot has
  to be taken **while the process is alive** (the first version only wrote from
  `dispose`, and a run that gets interrupted never reaches teardown — one live run
  left a boot line and nothing else), and the probe has to report **whether it was
  listening at all** (`probe_target`), otherwise "the host has no browser tools"
  and "nobody handed me an env var" are the same answer.
- **On v2 every sub-agent dispatch runs in the background.** A foreground
  `subagent` call blocks the lead for the child's entire run, which is the one
  thing the throughput mandate cannot survive, and on v2 background needs no
  environment flag at all. So `applyV2BackgroundForce` sits on the mutable
  `execute.before` input and sets `background: true` — overriding an explicit
  `false` and the `"True"` string form alike — and leaves an input that is not an
  object alone rather than inventing one. v1 keeps its opt-in flag because there
  the host genuinely rejects `task {background:true}` without
  `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS`.
- **The egress red line now covers the host's own web tool.** Native `webfetch`
  on v2 has no notion of `169.254.169.254` — the cloud metadata endpoint whose
  response is temporary credentials — and it is available to agents we do not
  configure, so the red line that `checkWebUrl` enforces inside `tm_webfetch`
  was bypassable simply by not using our tool. `src/host/v2-guard.ts` asks the
  address question at `permission.hook("evaluate")`, independent of R6:
  metadata / link-local / reserved is **denied with no consent path offered** (a
  credential leak is never consentable), IPv4-mapped and DNS64 carriers are
  unwrapped before the policy reads them, loopback and RFC1918 fall to the
  host's own `ask`, and a URL pointing at an env file is denied. The hook only
  ever makes a decision **stricter** — a user rule that already denied is not
  softened back to ask.
- **R6's per-command classifier is installed but not trusted yet.** v2's closest
  equivalent to v1's pattern-object escalation was "ask on every shell command",
  honest but coarse. The classifier now rides the same `evaluate` hook and counts
  what it sees, yet the coarse config-level escalation **stays on** until a live
  host proves `evaluate` is actually called for `shell` — a guard that fails open
  because we assumed an unproven hook is the opposite of this product.
  `TM_R6_FINE_ASK=on` hands shell to the classifier; with the hook absent the
  coarse path wins regardless.
- **The six `/team-*` commands work on v2, as config files.**
  `ctx.command.transform.add` was measured NOT to reach the UI on 2.0.16, so the
  commands take the same route the roles now take:
  `~/.config/opencode/commands/<name>.md`, frontmatter `description` / `agent`,
  body = the template. v2 expands `$ARGUMENTS` and `$1..$n` exactly as v1 did, so
  the templates port verbatim — and the generator (`scripts/gen-v2-config.mjs`,
  renamed from `gen-v2-agents.mjs` now that it emits both) reads them out of
  `dist/commands.js`, so nobody can edit one file and silently leave the other
  behind. Pinned by `test-v2-adapter` group 8: twelve files, the lead's
  `mode: primary` and the specialists' `subagent` deny triples, a body that is
  the real prompt rather than a paraphrase, no `template` key in frontmatter
  (the docs forbid it), a re-run that writes nothing, and a hand-written
  `team.md` refused rather than clobbered. **One thing this cannot verify from
  here**: v1 runs `/team-plan` as `agent: architect`, while v2 documents
  `mode: subagent` as "runs only in a child session" — if the live host refuses
  that, the fix is `mode: "all"` in `src/agents.ts`, since T3 is held by the
  `subagent: deny` rule and not by `mode`.
- **On v2 the whitelist now decides what the model is OFFERED, not just what it
  may call.** A permission `deny` on 1.18.x stopped the call but left the tool's
  description and schema in every request, so a role paid tokens for capabilities
  it was forbidden to use — measured offline against dist/ at 9 528 tokens across the
  thirteen governed tools alone, before the host's own catalog. v2 can `delete
  event.tools.<name>` inside `session.hook("context")`, so `src/host/v2-session.ts`
  now removes every denied tool from the assembled request: native
  `read`/`grep`/`glob`/`list`/`edit`/`write`/`shell`/`webfetch`/`websearch`, the
  denied `tm_*` doors, and — where `tm_browser` is denied — the host's entire
  `browser_*` catalog as well. Only a literal `deny` removes; an `{"*":"ask"}`
  entry means "callable, gated" and stays offered, or the dialog would have
  nothing to gate.
- **Two v1 behaviors that had no v2 home got one.** `temperature` 0.2 rides the
  request (it is a documented legacy agent field on v2 and the runner "preserves
  these values but does not yet send them"), and the resolved blackboard root
  goes into the lead's system parts per request — a v2 agent is a config FILE, so
  it cannot carry a per-workspace path the way v1's config hook could. Neither
  overwrites what is already there: a temperature the request already carries (a
  user's model variant) outranks our default, and the note and the compaction
  survival list land once even though the host reloads plugins in-process and the
  hook runs before every single model call.
- **v2 starts the blackboard TTL sweeper it previously lacked.** The workspace
  note the lead receives promises "the plugin sweeps task directories idle for
  more than N days (at startup and hourly)". On v2 nothing called
  `startBlackboardMaintenance`, so that promise was false — and a cleanup claim
  with no mechanism behind it is the same overstated "done" this product exists
  to refuse. It now runs, unref'd and idempotent as on v1.
- **Team is the default agent on v2 only through the installer's config key — the
  plugin cannot do it, and now says so.** An earlier draft of this entry claimed
  `editor.default("team")` promoted Team on every boot and called it live-verified.
  A controlled experiment falsified that: with `default_agent` set to `build` in
  `opencode.jsonc`, a standalone boot ran the promotion without error and the key
  stayed `build`, while `editor.get("team")` returned nothing both before and after.
  The reason showed up in the same probe — `ctx.agent.transform` receives the agent
  set from BEFORE the config directory merges, so the editor holds only the seven
  built-ins, and any look-up of our roles is a look-up at a snapshot.  `agent.reload()`
  to force a second pass changed nothing the callback could see.  Two consequences,
  both handled: the promotion is attempted regardless (reading a missing `get()` as
  "the role does not exist" had been silently suppressing it in the ordinary case),
  and an unverified promotion is reported as unverified with the pointer that does
  work — the installer writes `default_agent: "team"`.  The boot record carries
  `called-unverified` instead of a confident `team`.  One boundary unchanged by any of
  this: `default_agent` does not rewrite the agent already stored on an existing
  session, so an old conversation still opens as Build.
- **`scripts/gen-v2-config.mjs` projects the six roles into v2 agent files.** A
  v2 plugin cannot create an agent — `AgentEditor` exposes only
  `list/get/default/update/remove` — so the roles have to reach the host the same
  way the built-in Build and Plan agents do: `~/.config/opencode/agents/<name>.md`
  (or the `agents` config key). The generator reads `dist/agents.js` rather than
  copying any prompt text, so the markdown body is the same string the v1
  personality injects, `REPLY_CONTRACT` and `SHARED_RULES` included, and the
  permission triples come from `triplesFromAgentPermission` — the same
  translation the runtime applies, which is what keeps the two from drifting.
  Running it against this repo's roles is also what proved the T3 invariant
  survives the projection: `team` gets `subagent: allow`, all five specialists
  get `deny`. Files it did not generate are refused unless `--force`, and
  `--print` previews without writing.
- **`tm_stats` now answers "which half of the plugin is running, and what did it
  see".** The v2 boot record was written to the trajectory and never read back,
  so "the plugin loaded" stayed a claim the user could not check from inside a
  session — and the question the v2 line actually needs answered (does
  `permission.evaluate` fire for `shell`? that is what gates retiring the coarse
  `shell → ask` escalation) is only observable as a *count*, which exists in the
  process and vanishes with it. v2 now writes a `v2-shutdown` line carrying the
  guard's per-action tally, the shell-classifier hit count, how many `subagent`
  calls were forced to the background, and how many tools were removed from
  requests, and `renderStats` prints the newest four boot/shutdown lines under
  `启动与人格` — including what the personality said was *missing* (`agents_missing`,
  `tools_missing`) rather than only what it said was present.

### Fixed

- **Three installer defects that only running them could find.** (a) `ours()` matched only
  the npm spelling, so a directory entry named after the working tree
  (`Opencode-TeamMode`, no hyphen between team and mode) read as somebody else's — and the
  next run would have ADDED it beside the existing entry, producing the very double load the
  function exists to prevent. Now case- and hyphen-tolerant, verified by re-running the
  surgery over a live config and getting "already lists" with one Team entry. (b)
  `Copy-Item <src>\* <dst>` with a destination that does not exist yet makes PowerShell 5.1
  bind the last item to a file name and throw mid-copy, leaving a half-copied package; the
  destination is created first and each child is copied. (c) The config-surgery helper was
  written to a bare `mktemp` name, which has no extension — Node then decides the module
  format from a `package.json` above it, and a `Temp/package.json` with `"type":"module"`
  (present on this machine) made it throw `ERR_UNKNOWN_FILE_EXTENSION` and the install died
  before writing anything. It is a shipped `.cjs` now.
- **`ctx.storage` is global and immortal — the LEDGER now knows both.**
  A live probe disproved two things this module had assumed: the domain is shared
  across sessions, agents and projects (only the plugin id namespaces it), and nothing
  in it ever expires. The session id was already part of the key, so no cross-session
  read is possible by accident, but a list that only grows is a leak with a friendly
  name: `tm_ledger { action:"add" }` now refuses past `TM_LEDGER_MAX_ITEMS` (200)
  with the reason, and writes nothing on the way out — truncating the oldest items
  would leave the lead believing its early asks were still accounted for.
- **A capability row that said "needs an Effect runtime" was wrong.** The published
  shape of `ctx.event.subscribe()` was read as unusable without a dependency this
  package does not have, so the row was written as a limitation and the settle-channel
  decision inherited it. A live 2.0.16 probe subscribed with zero dependencies and
  streamed the whole server's events, so the row now says what is actually true — it is
  reachable, and the catch is scope, not dependencies: every other session's events
  arrive too, so anything built on it filters by session first.
- **Our governed tools never reached the model as tools.** Reading the 2.0.16
  binary for something else turned up the switch: tool visibility is decided by
  `options.codemode`, and a tool whose value is not `false` is offered ONLY through
  the Code Mode catalog, where the host keeps ≤120 characters of the description's
  first line. `bindV2Tool` never sent `options`, so every `tm_*` was catalog-only —
  callable from inside `execute`, and with almost none of the governance text we
  wrote for it (the offload contract, the handle rules, the close verdicts, the
  "don't retry removed tools" boundary) ever arriving. That is the real explanation
  for a live session that registered thirteen tools and then showed the lead six
  tools and zero `tm_*`. `TM_V2_CODEMODE=direct` sends the flag, and the cost is
  measured rather than argued — per role, after the request-layer trim: build-class
  specialists 2 660 tokens, tester 5 448, researcher 7 113, the lead 8 515 (of which
  `tm_browser` alone is 2 788). The default is unchanged until that trade is decided;
  what changed is that the boot note now says, in both directions, which world this
  process is delivering.
- **A role denied `tm_browser` could still browse on v2.** The host's 45 `browser_*`
  tools share one permission action named `browser` and never appear in the direct
  tool surface, so deleting `browser_*` from `event.tools` removed a catalog the
  assembled request did not contain — while the role kept reaching every one of them
  from inside `execute`. The whitelist now also projects
  `{action:"browser", resource:"*", effect:"deny"}` for exactly those roles: the only
  lever that speaks the host's name for them, since what was broken here was goal 5's
  network-role restriction, not a nicety.
- **A `ctx.storage` self-check that never ran is `declared`, not `not-seen`** — and
  one that threw or read back something different is `missing`, not `not-seen`
  either.  `not-seen` means "registered, the host hasn't called it", so wearing it
  for a failed probe hides exactly the fact the LEDGER (#16) depends on, and
  wearing it for an untried domain understates a seam that is there.  The row now
  reads `round-trip → ok`, `absent / threw / read-back-mismatch → missing`,
  nothing-yet → `declared` when the domain exists.
- **The v2 no-dialog refusal no longer points at a domain allowlist that v2 does
  not run.**  With `TM_WEBFETCH_ALLOWED_DOMAINS` defaulting to `"*"`, telling the
  agent to "改用白名单内的源" sent it looking for a gate that was never the reason,
  and stayed silent about the one red line that has no consent path at all (the
  metadata / private-range address policy).
- **The lead's delegation mandate names `subagent` on v2, not `task`.** Same defect
  shape as the `tm_ptc_run` fork: a rule pointing at a tool the role cannot call
  costs exactly the round it exists to save.  The name is from measurement, not
  inference — a live dispatch reached `execute.before {tool:"subagent"}` and
  `permission.evaluate {action:"subagent"}`.  Two more v1-isms went with it: the
  instruction to pick "a plain synchronous `task`" (on v2 the plugin forces
  `background: true` on every dispatch, so that is not a choice the model has) and
  the sentence telling the lead that background needs
  `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true` (it does not exist here, and a
  lead that goes looking for it wastes a turn checking a switch that was never
  needed).  `V2_TEXT` throws if a key stops matching, so editing the lead prompt
  without updating the table fails the generator rather than shipping the stale
  sentence.

- **`tm_join` now says when the goal check COULD NOT RUN.**  The tripwire read the
  host todo list only `if (settled && typeof api?.todo === "function" && parent)`,
  so on a host without that seam — v2's client shim has no `session` domain at all —
  a settled round carried no goal statement whatsoever, and silence reads as
  "checked and clean" precisely at the moment a lead is deciding to wrap up. Two
  more details of the same class: the escape hatch told the lead to call
  `todowrite`, a tool v2 does not expose (the third instance of a mandate pointing
  at a missing tool, after `tm_ptc_run` and `task`), and a throwing endpoint was
  swallowed indistinguishably from an absent one. There are now three sayable
  outcomes — checked-and-open names the items, checked-and-clean says nothing, and
  unchecked states which of the two failed (`goal_unchecked` with
  `reason: no_seam | endpoint_failed`) and refuses to let `所有子代理已结算` stand in
  for `目标已达成`.

- **The sub-agent envelope is now recognised in the shape THIS host emits, and the
  counter that hid that is fixed.**  Read out of the host's own result mapping
  (read-only; the binary was never touched), v2 wraps a child's reply as
  `<subagent sessionID="…" state="completed">…</subagent>` — and, for the background
  completion, with a `description="…"` attribute and a dynamic `state`.  The v1
  string `<task id=` occurs **zero times** in 2.0.16, so `parseTaskEnvelope` could
  never fire there: every metric said `task_envelopes: 0`, which read as "no child
  reply was big enough" and actually meant "the matcher is for another host".  That
  is the fail-loud rule turned on our own telemetry, and it was the reason a real
  gap was argued as closed.  `parseHostEnvelope` now recognises both spellings, the
  offload of a `subagent` result **reproduces the wrapper and swaps only the body**
  (the sessionID inside it is the pointer the lead needs, and the host/UI key on
  that element), and a `state="error"` child is deliberately left alone — hiding why
  a child failed to save tokens is the wrong trade.  `native_envelopes` (recognised)
  is reported beside `native_offloaded` (rewritten) so the two can never be confused.
- **A probe hook body can no longer break the request it observes, and says so when
  it throws.**  One of these callbacks referenced a `const` declared further down the
  module, so it hit its temporal dead zone while the host was mid-hook: the shape
  recorder reported nothing, and the missing data was being read as a fact about the
  host rather than a crash in the observer.  Every callback is now wrapped — the
  throw is swallowed and recorded as `session.context:callback-threw`, which is also
  what the message-shape recording needed to be trusted.  Related: the envelope scan
  walked `JSON.stringify(parts)`, whose escaped quotes mean an envelope never
  matches its own parser — it reads each part's `text` now, which is how the real v2
  message shape (`{info, parts[]}`) finally showed up.

- **The v2 surface probe now records the `ctx` domains and the shape of the message
  list**, because two open decisions were being argued from assumptions.  What it
  measured on a live 2.0.16 host:
  - the context carries **21 domains including `event`, `session`, `mcp`, `rpc`,
    `storage` and `websearch`** — so rebuilding `tm_join`/Plan B on v2 has a real
    door, and "the host gives us nothing" is not the reason it is unwritten;
  - a `subagent` dispatch reaches all three seams (`execute.before` with
    `{agent,background,description,prompt}`, `permission.evaluate action=subagent`,
    `execute.after` with `{content,metadata,output}`), so a synchronous child's
    reply is governable exactly like a native `shell` result — `subagent` joins the
    closed governed list;
  - nested `tm_*` calls made **inside** a Code Mode program each produce their own
    `execute.before`/`execute.after` pair (`execute.after tm_read {content}`), so
    one hook governs both worlds rather than only the aggregate;
  - but `session.hook("context")` showed 0–1 messages and **no
    `<task id=… state="completed">` envelope in any observed run**, so v1's
    `chat.message` offload has NO anchor on v2.  Since v2 forces every dispatch to
    `background`, the child's report arrives through a channel this plugin has not
    yet been shown to see — which is recorded as a gap rather than papered over with
    a rewrite against a guessed message shape (the same reason
    `host-hooks.ts` refuses `experimental.chat.messages.transform`).

- **`tm_join` no longer reports "there is nothing to adopt" on a host it could not
  query.**  Three outcomes collapsed into one sentence: the host surface is absent
  (v2's client shim exposes only `file.read`/`find.text`, so there is no
  `session.children`), the call failed, and "we asked and the tree had nothing".
  The empty-round answer asserted the third — `宿主会话树里也没有可认领的子会话` — in all
  three cases, which is a claim about the host's session tree that nobody measured.
  A lead that believes it stops waiting for a report that exists, i.e. the exact
  silent loss the adoption path was written to prevent.  `adoptFromHost` now returns
  `{adopted, looked, why}` and the sentence is chosen from it: an unqueried tree says
  so and names the missing seam, a failed query carries the host's own error text,
  and a genuinely empty tree keeps the old confirmed wording.  The reason text names
  the missing SEAM rather than "v2", since the same absence occurs on a v1-shaped
  client without `session.messages`.

- **The store-shard reclaim pass could not fire for the users who needed it.**
  Sharding moved each non-git workspace's store to `<tmpdir>/opencode-team/w-<hash>`
  and added a boot prune for siblings idle past the TTL — but the call passed
  `sharedBase`, which inside a repository is `<repo>/.git/opencode-team` (a directory
  that can never contain a shard), *and* skipped the pass unless the current
  workspace was non-git.  Two independent reasons for the same outcome: someone who
  works mostly inside repositories booted the plugin in a git workspace every time
  and so never swept the bucket their throwaway sessions had been filling — 2,067
  orphaned directories on the machine this was found on.  The prune now names the
  tmpdir bucket explicitly (the way the legacy-bucket reclaim already correctly did)
  and takes `keep: null` to mean "this workspace has no live shard", so the TTL — not
  the current workspace's identity — is what spares a session in another window.
  Proven end to end: a boot in a sandboxed git workspace removes a 40-day-old shard
  and keeps a fresh sibling.
- **The test runner no longer grows the developer's Temp bucket.** Overriding
  `TM_BLACKBOARD_DIR`/`TM_TRAJECTORY_DIR` redirected only those two trees, so every
  throwaway workspace a suite created still left a permanent `w-*` shard in the real
  bucket — and `TM_STORE_RECLAIM=off`, added precisely to keep tests out of that
  bucket, is also what stopped anything cleaning it up.  Children now get the run's
  sandbox AS their `TMPDIR`/`TEMP`/`TMP`, so run stores, shards, browser profiles and
  memory mirrors all live inside the directory the runner deletes at exit.  Measured:
  2,067 → 2,067 shards across a full run (was ~+16), and serial wall time fell from
  ~130 s to ~49 s — the bucket was being scanned at boot, so the leak was slowing
  every session, not just occupying directories.
- **The prompts stopped promising Markdown the host does not render.** The
  presentation sections told every role that replies support footnotes and KaTeX
  `$…$` / `$$…$$`, and that mermaid is NOT drawn. Measured against the host's
  renderer, all three claims are wrong: `$`-math and `[^1]` footnotes arrive as
  **literal text**, while `mermaid` draws (11 diagram types pass). The first two
  are the worse kind of stale claim — an agent that trusts the prompt ships a
  reply whose structure the user reads as backslash noise, and nothing in the
  session says the tool lied rather than the model. `## Presentation`
  (shared rules) and `## Output shape` (lead) now carry the **negative** half of
  the measurement: `==highlight==`, footnotes, a lone `---` rule and `<hr>`,
  definition lists, `~x~`/`^x^`, `$`-delimited math (inline math takes
  backslash-parenthesis), an image wrapped in a link, `:short_code:` emoji and an
  unescaped `|` in a table cell are each named with the shape to use instead, and
  mermaid is offered as a real artifact while the screenshot stays the answer to
  "what does this page actually look like". The rule behind the list is stated in
  the lead's words: a shape you did not confirm renders is a defect you shipped.
  `README.md` / `README.zh-CN.md` carried the same false claim ("the host does not
  draw mermaid") in the feature table and now describe the measured set instead.
- **An engine that stops listening is now refused, not just described.**
  `dupe-guard` has reported `collapse` (same result set, different question)
  since 1.5.x, and a live session showed the advisory form does not work: the
  counter climbed 2 → 3 → 4 → 5 → 6 while the model kept rephrasing at bing,
  ending at ≈50 `tm_search` calls and 424K input tokens for a three-term lookup.
  Past `DUPE_BLOCK_AFTER` (3 collapses in a row) the engine is refused outright —
  in the explicit path before any fetch, and in the `auto` route by dropping that
  leg so the remaining engines still vote. The streak resets when the result set
  changes, so one bad stretch cannot mute an engine for the life of the process.
  The only escalation a model cannot skip is not making the call.
- **`tm_browser` is no longer a searchable-by-loop escape hatch.** The same
  session opened roughly thirty search-results pages through the browser instead
  of calling `tm_search` once — each costing a round trip plus a snapshot budget,
  and each returning a worse list than the fused one the governed front would
  have produced. `src/tm/serp-loop.ts` recognizes a SERP URL by its engine host
  and `/search` path shape, and after `SERP_NAV_LIMIT` (3) visits to the same
  engine with the same query refuses the navigation and names `tm_search` as the
  next move. The first few still pass on purpose: bing's HTML is sometimes an
  anti-bot shell, and then a real browser genuinely is the only way through.
- **The v2 argument table for `tm_join` / `tm_pty` / `tm_stats` now says what
  its parameters are.** Those three build their `args` without zod, so the shape
  reaches the v2 adapter as `{ key: { descriptor: "name: type (guidance)" } }`.
  Handed to `z.object()` it threw
  `undefined is not an object (evaluating 'schema._zod.def')`, the adapter caught
  the throw and returned `{additionalProperties: true}` — so the model saw three
  tools with **no parameter guidance at all**, which is the round-trip cost the
  descriptor exists to prevent. The adapter now recognizes the descriptor shape
  and derives a JSON Schema from it. Deriving it the obvious way was still
  wrong: the type was read off the first token of the whole line, which is the
  parameter NAME plus its colon (`ids:`, `action:`, `runs:`), so every enum,
  array and number flattened to `string` and the schema looked populated while
  teaching nothing. The type is read from what follows `name:` and the guidance
  text is kept verbatim as the description. `inputSchemaFor` also reports
  `source`, and the boot log names the tools whose table was **derived from a
  descriptor** rather than translated by zod — `exact` is true for both, but
  they are not the same claim.

## [1.6.0] - 2026-09-25

> The architectural change 1.5.13 held `1.6.0` back for: the plugin-side
> dispatcher is gone, and delegation belongs to the host. Everything merged on
> `main` since 1.5.15 ships in this release.

### Added

- **A wait has to be said out loud.** From the outside, a lead parked in
  `tm_join` and a lead that finished look identical — the tool call is one line
  the user cannot open. So the lead must now state, before any blocking
  collection and again whenever it ends a turn with children open, who is still
  working and that the task is not delivered. `tm_join`'s unsettled header
  carries the same instruction at the moment of
  decision (a prompt rule thousands of tokens earlier is not the same thing),
  and the compaction must-survive list now records uncollected children as a
  **not-finished state**, so a summary mid-wait cannot leave the lead believing
  it had delivered.
- **The installers now enable the host's visible sub-agent for you.**
  `task { background: true }` is the only sub-agent OpenCode can show (its card
  links to the live child session, it does not block, and the host wakes the
  parent on completion), and it rides an experimental host flag a plugin cannot
  set: `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS`. `install.ps1` writes it at
  user scope (`-NoBackgroundSubagents`, or
  `TEAMMODE_SKIP_BACKGROUND_SUBAGENTS=1`, opts out; the revert command is
  printed), `install.sh` uses `launchctl setenv` / `systemctl --user
  set-environment` where they exist and otherwise prints the `export` line.
  Without it nothing breaks — `task` simply blocks the lead, and `tm_join`
  still collects whatever children exist.
- **Built-in tool arguments the host rejects now get repaired**
  (`src/tool-coerce.ts`). Live evidence: a lead following our own advice burned
  two `task` calls — `"background": "True"`, then `"background": "true"` —
  before it sent a real boolean, because the host's schema is `Schema.Boolean`
  and models serialize booleans as text. Same mutable-args surface as the bash
  timeout clamp: one known boolean per known tool, only the strings true/false
  convert, anything else left byte-exact, an omitted flag never invented — and
  the repair is counted in `tm_stats`, because a silent fix would hide how often
  the host would have failed the call.
- **`tm_stats` counts every background-task envelope it sees**, not only the ones
  it rewrote. A counter that moves only on a rewrite cannot distinguish "the
  channel is alive and nothing was big enough" from "a host upgrade stopped
  routing injections through `chat.message`" — and the second is the one that
  would otherwise go unnoticed.


- **The host's own visible sub-agent, inside our token budget.** OpenCode's
  built-in `task { background: true }` is the only delegation the interface can
  SHOW — its card links to the live child session, it does not block the lead,
  and the host wakes the parent when the child finishes. It is gated behind
  `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true` (operator-set; a plugin
  cannot reach the host's own flags). The catch is that the wake injects the
  child's FULL reply into the parent session. `TM_TASK_OFFLOAD` (default on)
  takes the other half of the deal: `src/task-offload.ts` rewrites an oversized
  injection into a preview plus a `tm_join { ids: [...] }` pointer, under three
  locks that must all hold — the part is `synthetic` (a message you typed never
  is), the text matches the host's own `<task id=… state="completed">` envelope
  exactly, and the body is over the text offload threshold. Nothing is copied to
  disk; `off` restores the host's verbatim text; every rewrite is counted, and
  `tm_stats` prints the count with an explicit warning when it is 0 — because a
  host that stops routing through `chat.message` would otherwise look exactly
  like a quiet day.
- **`tm_join` can collect a host `task` child by explicit id** (parentage read
  back from the host, never assumed). That is how the lead gets the whole reply
  after we replaced it with a pointer; automatic adoption from the session tree
  still requires our ` ·tm` marker, so a `task` child is never claimed on
  speculation.
- **Delegation now has a routing rule, not a preference.** The lead picks
  `task { background: true }` when several independent children run at once AND
  it will keep working meanwhile, and a plain synchronous `task` when its very
  next step needs that answer in hand — "background for anything else" was how a
  lead ended up parking on a single child it could not act on until it landed.
  The same split now decides which `task` footer the host shows the model
  (`tool.definition` reads `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS` the way
  the host does, so the hint cannot advertise a shape the host would reject).
- **tm_browser can hold several tabs.** `new_page { url? }` opens a tab and
  makes it current; `close_page { index? }` closes one and moves you to a
  survivor; `list_pages` numbers them and `select_page` switches. The new tab
  clears the SAME allowlist gate and official dialog as any navigation, so a
  second tab cannot become a way around consent, and closing the LAST tab says
  the browser is still running instead of implying the session ended. Both are
- **One browser per agent, addressed by an id.** Three agents carry
  `tm_browser` (lead and researcher for the web, tester for UI verification) and
  host `task` children run in the SAME plugin process — so they shared one
  window, one "current tab" and one uid registry. `SnapshotIndex.annotate`
  clears and renumbers from `e1` on every snapshot, which means A's
  `take_snapshot` invalidated every uid B was holding, and B's next
  `click { uid }` landed on a different element while still reporting 已点击.
  Nothing in the reply could show it, because it was the same browser and the
  same page. Each caller now holds a LEASE: `open` returns an id (`b1`) and that
  window — its own uid numbering, its own current tab, its own dialog-approved
  hosts — belongs to that caller's session. Every reply is prefixed with the id
  it ran on, so the model is never without it. The id is required as soon as it
  could mean more than one thing (a single live browser that is yours may be
  omitted), and an id is a NAME, not a capability token: another agent's is
  refused with the owner named, because `b1` is guessable and guessing is
  exactly what must not work. `close { id: "all" }` closes every browser the
  CALLER owns and never anybody else's; the idle reaper is per lease, so one
  agent going quiet neither keeps another's window alive nor closes it mid-flow;
  a dead instance drops only its own lease; `dispose` closes all of them.
  Dialog-approved hosts moved from one process-wide set to per-caller — consent
  the user gave one agent is not a pass for another (pinned: the same document
  request continues for the approver and aborts for everyone else). A host that
  passes no sessionID keeps the old single-shared-browser behaviour, because
  then there is only one caller to confuse.
- **The blackboard finally has a write side: `tm_board_write`.** The board is
  where an oversized deliverable is supposed to go, and reaching it required a
  file tool — which `architect` and `researcher` do not have: no `write`, no
  `edit`, and no `bash` even to create the session folder the documented layout
  needs. So every "write the design doc to the board" dispatch from those two
  roles ended the same way, `BLACKBOARD WRITE FAILED` followed by the whole
  document pasted inline — the reply shape this team exists to enforce was
  un-followable for exactly the roles that produce the longest artifacts. The
  tool places ONE new Markdown file under the board root, chooses
  `NN-<role>-<topic>[-rN].md` itself, and NEVER overwrites: a revision is a new
  round-suffixed file, because the board's history is the audit trail the lead
  reads back. The role in that name comes from the host's `ctx`, not from what
  the caller claims, and the reply is a path plus a byte count — the content
  does not ride back through the context window, which is the point. It is
  scoped rather than polite: segments sanitized, target realpath-verified
  against the root (a symlinked task dir is refused before a byte moves), the
  name always ends in `.md` so no `.env`/rc file can be produced,
  `TM_BOARD_MAX_CHARS` refuses instead of truncating, and `TM_BOARD_MAX_FILES`
  caps a session folder with a refusal that names the TTL sweeper as the only
  reclaim path. All six roles carry it.
- **`tm_webfetch` now asks for Markdown before HTML** on the page-GET path, and
  the reply says which one arrived. Measured on the user's own connection, three
  samples per host: `learn.microsoft.com` answers the markdown-preferring header
  with `text/markdown` at **11 449 B where the browser-shaped request gets
  60 778 B of HTML** — a 5.3× cut on a seeded documentation host, for free.
  MDN, docs.python.org, `cn.bing.com`'s SERP, csdn and zhihu return the same
  document either way, so the preference costs nothing where it is ignored, and
  the header's browser-shaped tail (`image/avif`, `image/webp`) is left
  byte-identical because that shape is part of the fingerprint the UA disguise
  buys. `tm_search`'s engine legs keep the old default verbatim — the 2026-09-14
  anti-bot benchmark calibrated that exact string, and a SERP is not a document.
  One page keeps ONE cache entry (the sharing is pinned); the reader routes on
  the stored content-type instead of assuming the format it asked for.
- **`tm_search` states the date it ran on, and no prompt may hard-code one.**
  ZCode re-renders its search description (`get description()`) for exactly this
  reason: a long-lived desktop process that baked "the current month is
  September 2026" into a string at startup keeps serving that sentence into
  November, and a stale anchor is worse than none — the model trusts it.  We
  cannot copy the surface (the plugin has no evidence the host re-reads a tool
  description after registration, which `capabilities.ts` would grade
  `unverified`), so the date rides the one thing we render per call: the hit-list
  header — on BOTH renderers, the per-engine one and the `auto` fused one, which
  builds its own line (that split is the drift this repo keeps getting caught
  by).  ~20 tokens per search.  A new `test-blackboard.mjs` guard fails the
  suite if any injected agent prompt or command template ever contains an
  absolute date.
- **A blocked script host now has a way out that is not an env edit.**
  `tm_browser { action: "allow_host", host }` takes ONE bare domain (a wildcard, a
  URL, a path or a port is refused as an argument error before any dialog), puts it
  in front of the host's official confirmation dialog as that exact string, and
  files the grant under the calling session's browser for the length of the session
  — nothing is written to any config, one agent's approval is still not another's
  pass, and a host already on the static allowlist is answered 不用批准 rather than
  turned into a dialog the user can learn nothing from. Re-navigating afterwards is
  part of the reply, because the gate decides per request. Before this, the only
  remedy for a page our own gate had blanked was "ask the user to edit an env var
  and restart" — which no agent can do mid-task, so it reported the site as empty.
- **Two rules now sit in every role's prompt: 效率至上, and your language is the
  user's.** The efficiency mandate (`## Efficiency first` in the lead, the same
  duty inside `SHARED_RULES`) prices work in ROUNDS rather than in diligence: one
  wide call beats three narrow ones, independent calls batch into the same round,
  ≥3 probes collapse into a single `tm_ptc_run`, and a step is never re-run just
  to watch it pass again — with its boundary written next to it, because an
  efficiency rule that outranks the evidence rule is exactly how an unverified
  "done" becomes the cheap option.  The language rule came out of a measurement,
  not a hunch: the prompts are English (13 Chinese lines in `src/prompts/`, every
  one of them QUOTING a tool string), while 555 Chinese literal lines in `src/tm/`
  flow into the context on every tool call — so an agent mirrors the tool and an
  English request came back in Chinese.  The reply is now written in the language
  of the user's own message, and a Chinese string is quoted VERBATIM only where it
  IS the evidence (a close verdict, a refusal line, 无人应答), because a translated
  verdict is a claim nobody can re-check.  Localising those 555 strings was
  weighed and left as its own item: it would rewrite ~414 test assertions that pin
  the exact sentences users see, and the prompt rule costs none of them.
- **A forgotten browser window is now reported, not hoped away.** The complaint
  was that agents forget to `close`, and the existing answers were all
  faith-based: a line in the tool description (which a long-lived host never
  re-reads — the same finding that moved the date onto the search header), and a
  180 s idle reaper that fixes it *after* the user has been staring at the
  window. Three layers now, cheapest first:
  1. `open` states the duty in its own reply, with the real number
     (`用完必须 action:"close"…空闲 180s 我会替你关掉`), and says 没有空闲回收
     instead of promising a cleanup when `TM_BROWSER_IDLE_MS=0`;
  2. the reply contract gained a section for *things the user can still see* —
     a role that opened a window must carry the tool's own verdict in EVIDENCE
     (已确认关闭 / 进程未核验 / 警告) or name why it is left open, because the
     skeleton is the one moment the agent is forced to ask itself whether it is
     finished;
  3. `tm_join` reads the browser's live lease table (new `leases()` seam, one
     shared instance so there is no second source of truth) and appends
     `⚠ N 个浏览器还开着（子代理已结算，但它没 close）` with the id, the owning
     role and how long it has sat — the same tripwire shape as the goal check,
     because a settled child holding a window is a fact, not a suspicion.
  The lead's enforcement list gained the matching duty: bounce such a reply once
  instead of relaying "已关闭" the tool never said.

### Changed

- **`TM_JOIN_MAX_WAIT_MS` default 300 000 → 60 000, and chained waits are cut
  short.** A live session parked twice in a row for five minutes each — 19 of
  its 26 minutes spent inside `tm_join` with zero output — while the tool's own
  closing line ("可再次 tm_join") invited the next park. Waiting is not
  parallelism: your turn is blocked either way. A second wait after nothing
  settled now costs 10 s and is answered with the three things worth doing
  instead, and the lead's total blocked time became a measured row in tm_stats.
- **The goal tripwire no longer traps a lead that has finished.** It fires when
  the host's todo list still has open items, which is right — but a lead that
  just collected every child and has not re-marked its list got "不要把这轮当成收尾"
  for a stale list. The line now says to update `todowrite` first if the items
  really are done.


### Removed

- **`tm_dispatch` is gone; every agent is denied it and the tool is not
  registered.** It existed because the host's `task` blocks the lead, and it
  bought real overlap — but the children it created were sessions the user could
  neither open from a card nor stop from the interface. A lead-side
  `tm_join { cancel: true }` is not the same thing as the user being able to
  pull the plug, and invisible, unstoppable sessions are not a trade this team
  will make on the user's machine. So: `create`/`promptAsync` calls deleted, the
  consent dialog (`TM_DISPATCH_ASK`), the depth ceiling (`TM_SUBAGENT_DEPTH`),
  the serial switch (`TM_PARALLEL_DISPATCH`) and the concurrency cap
  (`TM_DISPATCH_MAX`) went with it — all four were guards around a door that
  should not have been there. The host's `task` (plus `background: true`) is now
  the only delegation channel: governed by the host's own permission set, shown
  as a card that links to the live child, and killable by the user.
  `tm_join` stays and gains the read-back path, because collecting a child the
  host created is the half that was never the problem — including children
  dispatched by an older version, which are still adopted, settled and cancelled
  exactly as before. The lead's prompt states the removal out loud, so a model
  that remembers the old tool from a previous session finds the door closed in
  writing rather than by trial.


### Fixed

- **`docs/installation.md` said the cache was authoritative but not where inside
  it.** The scoped cache directory is a *wrapper* whose `package.json` only
  declares the dependency; the executed code is the nested
  `…@latest/node_modules/@te-river/opencode-team-mode/dist`. Documented, with
  `tm_stats` as the definitive "which build is running" probe (registry
  `npm view` and a `package.json` read both prove less than they look).


Three defects from one real session (a Go repo, 2026-09-21), each reproduced
before it was changed — and two of the session's five complaints turned out to
be the tools answering correctly, which is recorded here because "the tool is
broken" and "the answer is not what I expected" must not be conflated.
- **A confirmation dialog nobody answers now ends.** `tm_webfetch` of an
  off-allowlist URL calls `ctx.ask` and waits — with no deadline of its own.
  The approval gate's `TM_ASK_TIMEOUT_MIN` auto-reject only covers it when R6 is
  on AND the client can reply; where it is not armed, the tool hung until the
  user interrupted the turn, and the card read `Tool execution aborted` with
  nothing to explain it. `askUserForTarget` now races its own timer
  (`TM_ASK_TIMEOUT_MIN` + 15 s, so the gate stays authoritative when it can
  fire) and returns a fourth verdict, `timed-out`, whose message says 无人应答
  rather than 用户未批准 — a refusal means stop, a timeout means go and look at
  the screen. All seven ask sites (webfetch, search, browser navigation,
  `evaluate_script` consent, `tm_pty`, the PTC web bridge) share the one note.
- **`evaluate_script` was silently discarding the model's function.** Every
  browser tool documents `function: "() => …"`, but `evaluate()` treats a
  STRING as an expression: a function source evaluates to a function object,
  which cannot be serialized, so the call resolved to `undefined` and we
  rendered `执行结果：null` — the model spent six rounds wondering whether the
  page had the links, when our call had thrown them away. A function-shaped
  source is now INVOKED (`(() => …)()`; an expression the model already
  invoked is not double-wrapped, and `awaitPromise` carries async results out),
  and the reply names the value's TYPE so `undefined` / `null` / `""` / `array(0)`
  are four different sentences. On the legacy CDP engine a page-side throw now
  surfaces as 页面内抛出异常 instead of `null`.
- **An empty result is now an answer.** `tm_bash` returned the empty string for
  a command that printed nothing — indistinguishable from "the tool never ran" —
  and `tm_grep` returned nothing at all for 0 matches, so the agent's next move
  was to distrust the tool. Both self-report now: bash says
  `stdout 为空 = 0 行输出 · cwd=…` and points at `tm_read` for file content
  (PowerShell 5.1 decodes a CJK UTF-8 file by the machine's ANSI codepage, so
  the same file is 187 lines to `wc`/`tm_grep` and 168 to `Get-Content` —
  measured, and the reason a line-range read silently came back empty); grep
  says `（0 命中）pattern=… · 范围=…` and states that 0 in that directory does not
  prove absence, with the widening moves. Non-empty results are returned
  byte-exact — the note never rides along.
- **tm_stats' window is now THIS workspace's window.** Outside a git repo the
  store falls back to the OS temp dir — and that fallback was ONE global
  bucket, so every non-git workspace shared a trajectory ledger with every
  other one, including the plugin's own test runs. A user's read-only
  self-check printed "窗口 10 个 run · 墙钟 81370s" of traffic that belonged to
  neither their session nor their project, which makes the one number that
  justifies Team unreadable. The run/trajectory/blackboard trees are now
  sharded per workspace (`opencode-team/w-<hash>`). The key is a hash, not a
  slug: `projectSlug` strips non-ASCII, so `D:\扒取数据` and `D:\文档` both
  collapse to `d` and would share a shard — the same collision still exists
  for the memory tier's project slug and is called out rather than papered
  over. `memories/` deliberately did NOT move: its project tier is already
  slug-keyed, and relocating it would strand memories the user already wrote.
  Shards are reclaimed at boot: `pruneStaleStoreShards()` removes a sibling
  `w-*` that has produced nothing inside the TTL and never touches the live
  one — without it the fix itself leaks a directory per throwaway workspace,
  which is exactly what 64 of them in the user's Temp after one dev session
  were made of.
- **An upgrade no longer leaves 503 MB behind.** Sharding the store moved the
  run/trajectory trees, which silently orphaned the pre-shard `blackboard/`
  (runs + webcache) and `trajectory/` at the temp-dir fallback — no code reads
  them and no sweeper points at them, so they would have sat there forever.
  `reclaimLegacyStoreBuckets()` drains them at boot under the same TTL rule as
  the live store: expired is deletable, fresh survives (a session that started
  before the upgrade may still be writing), and the shell goes only once
  nothing lives under it. `memories/` and the team blackboard are still live at
  that base and are explicitly out of scope. Both sweeps sit behind
  `TM_STORE_RECLAIM` (default on), which the test runner now sets to `off` —
  before that knob existed, running the suite reclaimed 503 MB of the
  developer's real Temp mid-test, which is correct product behaviour and
  entirely wrong as a test side effect.
- **tm_join now counts as a call.** The token table reads calls off
  `event:"call"`, and tm_join only ever wrote its governed result — so the row
  read "0 调用 / 2 结果", which looks like a broken counter rather than a tool
  that ran. It now logs one call at entry, after the lead lock, so a
  governance-refused call is still not counted.



- **A dead browser is no longer retried forever.** A live session hit
  `page.goto: Target page, context or browser has been closed` three times
  in a row on `action:"open"`, while `close` and `evaluate_script` each
  insisted there was no session at all — the cached instance was never
  dropped, so the agent had no way out except repeating itself. An action
  that reports a closed browser now clears the session, logs `session_dead`,
  and says so: the next `open` really launches a new instance, and the
  reply names the two ways out (close the competing browser window, or
  `TM_BROWSER_ENGINE=cdp-legacy`) plus the instruction not to try a third
  time. An ordinary navigation timeout is still reported as itself — the
  label is not applied to every failure.
- **`evaluate_script` no longer asks about an empty host.** On a
  `chrome-error://` tab the consent pattern became `evaluate_script:` with
  nothing after the colon, and the refusal read 未获批准（目标站点 ）— a
  dialog no user can judge. A hostless current page is now refused outright
  with the reason and the way out, and no dialog is opened for it.
- **The timeout note now reads as a measurement.** It said
  "确认窗 75s 内无人应答", which is the configured cap, and the agent
  reasonably doubted whether it had waited at all — then spent a round on
  `Get-Date`. It now says 等满了 N 秒（本机 ask 的等待上限）, which answers
  the question the model was actually asking.
- **`close` no longer lies about the browser being gone.** It verified
  `pages === 0 && !isConnected()` and printed 已确认关闭 — while an msedge
  process tree was measurably still running under OpenCode.exe. A dropped CDP
  connection is not an exited process. The first fix read the pid from
  `browser.process()`, and the real-host test written for it proved that
  accessor **does not exist** on playwright-core 1.63's `Browser` (it belongs to
  `ElectronApplication` and `BrowserServer`): `typeof browser.process` measured
  `undefined`, so the pid had been `0` on every real session, the orphan ledger
  had never recorded a launch, and 已确认关闭 had never checked a process at all.
  A mock that faked the accessor is what let that ship as fixed. The pid now
  comes from the OS — the browser is a child of this process and runs the
  executable we resolved — and which route answered (`playwright` /
  `child-scan` / `none`) is written to the trajectory, because a silent `0` is
  what hid this for a release. With no pid there is now a THIRD verdict,
  `进程未核验`, which says nothing was checked instead of borrowing the verified
  sentence; the researcher/tester prompt names all three, since a model that
  only knows two turns "unverified" into "浏览器已关闭".
- **Orphan browsers are reclaimed.** A plugin process that dies leaves its
  browser running (nine msedge processes under a scoped temp profile, parent
  pid long gone, on the machine this was found on). Each launch now records
  `{pid, ownerPid, exe}` in a per-workspace ledger and the next boot terminates
  only entries whose owner is dead while the browser lives — so a second
  OpenCode window's tabs are never ours to kill. Nothing scans the system by
  process name or profile prefix; `TM_BROWSER_REAP=off` turns it off. The kill
  is a TREE kill: `process.kill(pid)` signals the root only, and the real-host
  test measured exactly that — the browser went down and all nine children
  stayed up, which is the leftover the reaper exists to remove. win32 runs
  `taskkill /PID n /T /F`, POSIX enumerates descendants and signals
  deepest-first. Because this force-kills a whole tree and an OS pid is a
  recyclable number, the recorded `exe` is checked against what that pid
  actually is before anything is signalled, and a line written before the `exe`
  column existed is still reclaimed — an upgrade must not strand the browsers a
  user already orphaned.
- **A mistyped browser verb offered a menu that had not heard of the new verbs.**
  The unknown-action list was a hand-written copy of the action table, so it
  never gained `new_page`/`close_page` — and that refusal line is the only place
  an agent that forgot a verb can find it. It is derived from the same table the
  gate reads now (pinned: all 23 registered verbs, exactly once each).
- **`click` no longer reports a success the page did not have.** It answered
  `已点击 uid "e33"` on the strength of "playwright delivered a mouse event",
  which is not the same fact as "the page did something". Measured on a Next.js
  documentation site: the same locator, clicked through playwright directly,
  expands the disclosure; through `tm_browser` it is a no-op at
  `document.readyState === "interactive"` (300 ms and 1500 ms after `open`) and
  works at `"complete"` (4 s, once the framework's own globals exist). Every
  actionability check playwright makes — visible, stable, enabled, receives
  events — passes on a button whose bundle has not run yet, so the event lands
  on a node with no handler and the tool used to say it clicked. `click` now
  reads the target's observable state in ONE round-trip before and after
  (`aria-expanded`/`-checked`/`-selected`/`-pressed`, `disabled`, `value`, the
  URL, a DOM node count, `readyState`) and reports the delta:
  `已点击 … · aria-expanded: false → true`, `… · 已跳转 → <url>`, `… · DOM 节点
  1200 → 1290`. Nothing changed earns ONE bounded retry after the page settles —
  safe precisely because nothing changed, so a toggle is never flipped twice,
  and never retried when the click opened a dialog, which is proof it landed.
  Still nothing: the reply says 页面没有任何可观测变化 with the `readyState`
  that explains it, and names the next move (`wait_for` the text you meant to
  click, or re-snapshot) instead of leaving the agent to reason from a state
  change that never happened. Every outcome is audited as
  `click_verified {effective, retried, probed, ready}`. A detached element is
  not treated as a failure either — a navigating click is recognised from the
  URL independently of the probe.
- **Closing the last tab no longer costs you the browser (found by a live
  1.6.0 test session, and it was our own regression).** `close_page` left
  `state.page` pointing at the tab it had just closed while the reply promised
  "浏览器仍在运行"; the next action then threw playwright's
  `Target page, context or browser has been closed`, the dead-instance recovery
  read that as a dead BROWSER and dropped the lease — so `close` reported
  "no browser open" about a window still on the user's screen, and the only
  thing left to reclaim it was the boot orphan reaper. Two separate fixes: an
  empty window now answers with its own sentence ("0 个标签页，窗口和进程都还在，
  用 new_page 开一个") that never mentions a closed browser, and the recovery
  distinguishes a closed TAB from a dead BROWSER by asking the browser object
  (`alive()`), dropping the lease only for the latter. The audit says which:
  `page_dead_browser_alive` vs `session_dead`.
- **`wait_for { text }` no longer throws playwright's internals at the agent.**
  A visible label like a sidebar category matches several nodes, and strict mode
  answered with the full report (`resolved to 2 elements`, the `aka getByRole`
  hints, a Call log) — measured live, on the very recovery step our own click
  message had just recommended, so the way out was blocked. It now waits for the
  FIRST match and says so (`这个文本命中 3 个元素，等的是第一个——要更准就用 uid`).
- **"Nothing changed" now names the right reason.** The first version of the
  click verdict blamed load timing unconditionally, and a page at
  `readyState=complete` with 15 blocked subresources was told to `wait_for` —
  which then threw, per the entry above. The no-change reply now splits three
  ways: blocked subresources are named with their hosts and the real remedy
  (allowlist the host / approve it in the dialog, then re-open), a fully loaded
  page that ignores the click is reported as that element not responding (and
  told so plainly, `这不是加载时机问题`), and only a page that really is still
  loading gets the `wait_for` advice.
- **A snapshot failure no longer blames playwright when nothing is wrong with
  it.** Every `take_snapshot` failure appended "locator.ariaSnapshot needs
  playwright-core ≥1.49 …" regardless of the underlying error, so a closed page
  sent an agent to audit its dependencies. The version sentence now appears only
  when the accessor itself is missing (`not a function`); anything else is
  reported as what it is.
- **One failed OS query no longer forfeits a browser forever.** The parallel
  test runner caught this: `test-browser`'s real leg sometimes failed "the orphan
  ledger recorded the pid this session launched".  It is not a visibility race (a
  probe measured the first scan itself taking ~2.8 s, by which point any launched
  browser is long enumerable) — it is `childProcRows` folding EVERY PowerShell/CIM
  failure (non-zero exit, the 6 s timeout killing it, a JSON parse miss) into an
  empty list, asked exactly once at launch.  pid 0 then skips the ledger entry, so
  the next boot cannot reclaim that browser and `close` can never verify the
  process: a transient query became a permanent condition.  Reproducing it through
  the test seam also exposed something worse — an exception escaping the lookup
  failed `open` outright, reporting a successfully launched browser as a tool
  error.  `resolveLaunchPid` now retries a bounded three times, swallows every
  throw into the retry counter, and never lets the pid question cost the session;
  when it still cannot answer, `via: "none"` stays in the trajectory and `close`
  keeps refusing 已确认关闭.

- **`tasklist` and `ps` joined the tm_bash read-only allowlist.** A live session
  was told to check for leftover browser processes after a close, and this allowlist
  refused the command — which made 已确认关闭 unverifiable by the one party who
  cared. Listing is now allowed; `taskkill` still is not (pinned both ways), and
  the refusal hint names the commands that ARE allowed.
- **`baike.baidu.com` rendered as a blank page and the tool said nothing about
  why.** The `same-site` subresource policy passes a page's own scripts by
  registrable site, and Baidu serves its bundle — including the antispam challenge
  script — from `bdimg.com`, which shares no brand suffix with `baidu.com`, so no
  amount of same-site logic could infer it. Measured on one machine with one
  executable: `baike.baidu.com/` came back with **0 addressable nodes behind the
  gate and 260 with `bdimg.com` allowed** (274 with everything allowed), i.e. the
  blank was ours, and an agent reading "0 个可寻址节点" reported 该网站没有内容.
  Three changes: `bdimg.com` joins the seeded hosts (a site's own CDN on an
  unrelated brand domain has to be seeded — the new `allow_host` verb covers what a
  seed cannot anticipate); a page that comes back with nothing addressable WHILE
  script hosts were blocked now says out loud that the blankness is our gate, names
  the host and gives both remedies; and a thin page that is really a
  human-verification wall (百度安全验证 / Cloudflare's Just a moment / access
  denied) is reported as a wall, because the move there is another source or the
  user's own hands — never another retry. Baidu's item pages defeat a fourth thing
  we do not own: with every resource allowed they still serve 安全验证 to an
  automated client, which is their anti-bot policy rather than our defect (plain
  playwright measures 0 characters there too).

- **A refused redirect named only the host it stopped at.** An allowlisted
  shortener that bounces off-site produced `主机 "x" 不在白名单` with no mention of
  the URL the agent had actually asked for — which reads as "that site will not
  fetch", and sent agents back to retry the entry URL they had just watched
  fail. `fetchWebText` now tracks every hop and appends
  `跳转链: a → b（停在第 N 跳）` to the refusals, the 403/418 directive and the
  generic HTTP-error line. A 429/503 also carries the server's own
  `Retry-After` when (and only when) it is delta-seconds, so "come back later"
  is never reported as "nothing here"; an HTTP-date is deliberately not
  laundered into a countdown, because this toolset has no way to honor one.
- **`"*"` used to open the instance-metadata endpoint.** The domain allowlist
  answered "is this host on the list", and with `TM_WEBFETCH_ALLOWED_DOMAINS="*"`
  (a documented setting) it answered yes for every string — including
  `http://169.254.169.254/latest/meta-data/…`, whose response is a set of
  temporary cloud credentials that would then have ride into the model context,
  the run store and the trajectory. Loopback and RFC1918 were silently open on
  the same path. `src/tm/egress.ts` is the missing question — *what does this IP
  literal actually point at* — asked before the allowlist, so no configuration
  answers for it: non-routable ranges (link-local/metadata, `0.0.0.0/8`,
  multicast, reserved, benchmarking, `100::/64`, `2001:2::/48`, ORCHIDv2/AMT,
  `ff00::/12`, `::`) are a hard red line that never reaches a dialog, while
  private space (loopback, RFC1918, ULA, `fe80::/10`, CGNAT, `.localhost`) stays
  reachable but only by the user's own approval, every time — a local dev API is
  a legitimate target and `*` is not allowed to decide on the user's behalf. The
  IPv4-mapped and DNS64/NAT64 carrier forms are unwrapped before the policy runs
  (`::ffff:169.254.169.254` and `64:ff9b::a9fe:a9fe` are the same target as
  `169.254.169.254`), because a policy that reads only the outer notation is a
  policy that can be bypassed by changing it. Zero dependency, and it applies on
  every redirect hop since `fetchWebText` re-checks per hop.

- **The blackboard rule named the wrong roles as the ones that could not
  write.** It said "(architect / reviewer)" and omitted `researcher` — the role
  that actually hit the failure — while `reviewer`'s only theoretical route
  (`bash` with a redirect) was refused by the read-only gate anyway. A rule about
  who can write is only as good as the permission matrix behind it, so the
  rewritten rule names `tm_board_write` as the channel every role has and states
  the three that own no file tool at all.

- **A site permission bubble could wedge a browser nobody was watching.**
  Edge/Chrome raise their OWN modal for device-level permissions ("…想要 访问此
  设备上的其他应用和服务", 阻止/允许) when a page's script asks. That dialog is not
  our `ctx.ask` channel, so nothing in this plugin can bound it: `perm-ask`'s
  bounded wait and the approval gate's `TM_ASK_TIMEOUT_MIN` auto-reject both
  supervise OUR requests, and a native bubble has no timeout at all. Measured on
  a real Edge Beta against `npmjs.com/package/zod`: without any handling
  `page.goto` never reached `domcontentloaded` inside **45 s** (the tab kept
  spinning behind the bubble); with `--deny-permission-prompts` the same page
  reported `readyState=complete` in **10.7 s** with its body rendered. Since the
  documented deployment style is "leave it running on a server", one
  unanswered bubble meant one permanently wedged browser lease and one burned
  task. Both engines now pass the switch (pinned, because "one engine got the
  fix" is this repo's most-repeated defect), and the direction is deliberate:
  the plugin auto-**denies** and never auto-allows a site permission — no
  `permissions:` in the context options, no `grantPermissions` anywhere — since
  letting a site reach device services on the plugin's say-so is exactly the
  self-allowing the rest of the codebase refuses. A page that genuinely needs a
  permission now fails visibly at the feature instead of invisibly at the modal,
  which is the honest trade.

- **The reply now says WHICH path let a page in.** From the 1.6.0 host
  re-verification export: `developer.mozilla.org` is not in the 22 seeded hosts,
  no config overrode the allowlist, and the gate code was correct
  (`checkWebUrl` → `ok:false, askable:true`) — yet lead and researcher both
  opened it with no dialog, because the user had once clicked 始终允许 and the
  host answers from its saved rule. Two things were wrong with that. Per-agent
  consent (#58) is not consulted by a project-wide rule, so one click in one
  session is a pass for all of them; and nothing in the reply distinguished the
  three cases, so the researcher reported "免弹窗直接成功" and inferred "该 URL
  在白名单内" — a correct observation exported as a wrong conclusion, written
  into its deliverable. `askUserForTargetDetailed` now reports how fast the host
  answered, and an approval that arrived faster than a human can click is
  labelled as what it is (saved rule, project-wide, how to revoke it); a slow one
  is labelled as the user's own verdict. Trajectory gains `silent_grant` vs
  `dialog_approved`, and the researcher prompt forbids the inference explicitly.
- **`fresh: true` stopped throwing away the page it had just fetched**
  (`tm_webfetch`). It skipped the whole cache object, so it neither read NOR
  wrote: two calls to the same URL, 7 408 bytes each, and the second one still
  said nothing about a cache — measured in the same export. `fresh` means "do not
  hand me a past observation", which the fresh fetch satisfies for itself while
  leaving the fresh body to the next caller; the read is now skipped alone
  (`noCacheRead`) and the write stands, still under the existing rule that only a
  statically-allowed hop may ever touch the cache.
- **`close` no longer sends the user to hunt a window that cannot exist.** When
  the pid was verified gone but a tab reference lingered, the warning branch
  printed "窗口很可能仍在前台，请用户手动关闭（pid 33560）" in the same sentence as
  "进程 33560 早已不在". It now splits three ways: pid confirmed exited (no window
  to find, and the leftover count is OUR stale route reference), pid alive (close
  the window yourself), pid never obtained (nothing was verified — say so and
  leave the judgement to the user). Same discipline as #25's rule that an
  unverified close may not borrow the verified sentence, in the other direction.
- **The lease tripwire had a blind spot, and the live recheck walked straight
  into it.** Item 8 of the 12-item checklist: the lead opened a browser, kept it
  on purpose, dispatched a researcher, and collected the round — `tm_join`
  reported the settled children and the open todos, and said nothing about the
  window the user was looking at. The filter was `owner ∈ settled children`, so
  the caller's OWN lease could never be named, which is the single most common
  case: the lead is the role that opens a browser and finishes talking. It now
  splits two groups with different wording — a settled child still holding a
  window is a violation to bounce, the caller's own window is a reminder to close
  or explain (keeping one across rounds is legitimate, so it is not accused).
- **…and the tripwire then missed the second case, on a different branch.** The
  re-check of the fix above ran the same scenario and again reported nothing —
  this time because the lead had used a SYNCHRONOUS `task`. The host collects
  that one inline, so the child never enters this plugin's registry, `tm_join`
  took its "nothing to collect" early return, and the lease check lived in the
  header assembly BELOW it. Two defects in one line: the warning was attached to
  some answers and not others, and the answer it did give asserted something we
  had not measured — "那说明派发生本身没成功" told the lead its dispatch had
  failed, while a completed child reply with a full deliverable was sitting in
  the transcript. The lease line is now computed once, before any return, and
  rides every one this tool gives; the empty-round answer names the real reason
  instead (a sync `task` is never registered here — only `task {background:
  true}`, or an explicit `ids`, needs this tool to collect).
- **`findstr` joined the tm_bash read-only allowlist.** The verification checklist
  asked for `tasklist | findstr /i msedge`, tm_bash refused `findstr`, and the
  agent spent a second call on `Select-String` to do one read-only lookup — the
  same class as #62: a self-check the user can run by hand should not cost a
  round-trip.

- **A browser profile is now named as the session has one, not as the
  environment says.** Reported from a live session ("the agent's browser doesn't
  have my cookies"), and checking it turned up two separate falsehoods:
  1. the tool description claimed *"the real profile is never touched"* while
     nothing enforced it — `TM_BROWSER_USER_DATA_DIR` went straight into
     `launchPersistentContext`. Pointing it at the browser's own data dir is not
     neutral: with the browser open the new process hands its URL to the running
     instance and exits (the confusing "本机已有同品牌浏览器在跑" failure), and
     with it closed the agent browses **as you**, with every cookie and session,
     while the orphan reaper force-kills (`taskkill /T /F`) any browser whose
     owner died — a real route to corrupting a profile. `classifyProfileDir` now
     refuses that shape (Edge/Chrome/Chromium `User Data`, `google-chrome`,
     Firefox `Profiles`) BEFORE any engine starts and says what to do instead: a
     dedicated empty directory, logged into once by hand.
  2. `cdp-legacy` never read the variable at all — its profile was always a
     throwaway `mkdtemp` — while the `open` reply re-read the environment and
     announced 持久登录配置. So a degraded session promised its logins would
     survive and they could not. Both engines now resolve the profile through the
     same function, the session carries `persistentProfile` and the reply reads
     it from there (the same fix `headless` already had, for the same reason),
     and legacy close deletes ONLY a directory it created itself — a
     user-named persistent dir is never removed.

### Known gap (found while fixing the above, deliberately NOT changed)

- `projectSlug()` — the tier that names a tm_memory `project` directory —
  lowercases and strips every non-ASCII character, so `D:\扒取数据` and
  `D:\文档` both resolve to `d`, and two CJK-named workspaces can share one
  project memory folder. The new store shard avoids this by hashing the path;
  the memory tier still has it. It is left alone because fixing it changes
  where existing memories are read from — that is a migration the user should
  decide on, not a side effect of a bug fix.
- **tm_stats' parallelism table survived the removal by measuring what is still
  observable.** "派发 / 完成" became "子代理结算 / 失败 / 取消（派活走宿主 task）"
  plus a claim count, and the overlap number is now derived from each child's
  own (settle − duration) window instead of a dispatch line that no longer
  exists — a dead row is worse than a narrower one, because the throughput
  claim is the only reason this team exists.

## [1.5.15] - 2026-09-20

### Added
- **Goal directive — the user's own ask decides when the run may end.** The
  lead must now open with `GOAL:` in the user's terms plus checkable
  `ACCEPTANCE:` criteria, and keep working while any criterion lacks EVIDENCE;
  the only legitimate stops are named (blocked on the user with the exact
  criterion, or a criterion proven unachievable, with the attempts that show
  it).  Reframing a partial result as the deliverable is called out as the
  failure mode it is, the goal may be neither shrunk nor grown unilaterally,
  and user-stated boundaries still outrank it.  The same list is what
  specialists carry in their reply contract (`not done: <part> — <why>`).
- **tm_join enforces it with the host's own state, not a shadow copy.**
  `GET /session/{id}/todo` is read-only in the plugin surface (there is no
  write body — writing stays the built-in `todowrite` tool's job), so when a
  round settles with items still open, tm_join appends
  `⚠ 目标未达成：宿主 todolist 还有 N 项未完成 …` at exactly the moment a lead
  tends to wrap up.  The goal line also joins the compaction must-survive list,
  so a summarized transcript cannot quietly redefine it.
- **tm_dispatch now carries the governance the built-in `task` tool applies.**
  Forensics on the desktop binary showed `task` doing four things the public
  session API does not do for you: it asks the user (`ctx.ask({permission:
  "task", patterns:[subagent_type]})`), enforces `subagent_depth` by walking
  the parentID chain, creates the child session WITH an agent and a derived
  permission set, and inherits the model.  A plugin-side dispatcher that
  skipped them is a way around the user's own rules, so tm_dispatch now
  re-imposes what it can: `TM_DISPATCH_ASK=on` (one official-dialog consent
  per dispatch, refused when there is no ask bridge — tm_pty's rule),
  `TM_SUBAGENT_DEPTH=1` (same 口径 as the host), and the model inherited from
  the parent transcript into `prompt_async`'s `model` field.  What the public
  surface cannot do: `POST /session` accepts only `{parentID,title}`, so the
  child's derived permission set stays the host's own business — the T3
  lead-only deny in `agents.ts` is what keeps nesting closed here.
- **Ledger discipline in the prompts.** Every new ask — a mid-task
  interruption, an "analyze this too", a screenshot, a one-line aside —
  becomes a list item BEFORE the work starts; an interruption is an insertion,
  not a replacement; `blocked` is a state, not an exit; and after a resume or
  compaction the lead re-reads the list and continues the unfinished items
  instead of reporting the last thing it did.  Specialists get the same habit
  in their reply contract (`not done: <part> — <why>`), since they have no
  todo tool of their own.
- **tm_webfetch `{ fresh: true }`** bypasses the URL cache — the escape hatch
  for "I need this page as it is NOW", which a TTL cache otherwise removes.
- **`npm test` runs the suites in parallel** (`scripts/run-tests.mjs`): tsc
  still runs first (the suites import `dist/`, so a stale build produces
  phantom failures), then the seven `test-*.mjs` suites run concurrently with
  per-suite buffered output and an aggregated exit code — measured 151 s wall
  against 401 s serial. The two suites that launch a REAL browser never
  overlap. `npm run test:serial` keeps the old one-at-a-time behaviour, and
  positional filters (`node scripts/run-tests.mjs browser`) run a subset.
  Dev-side only: `scripts/` is not part of the published package.
- **`TM_PARALLEL_DISPATCH` (default `on`)** — the sub-agent parallelism switch.
  `off` makes a second dispatch while any child of the session is still running
  a refusal that names the live children and points at `tm_join`, enforced in
  the dispatcher (before the consent dialog, the same ordering as `TM_PTY_MAX`)
  and stated in the tool description, so the lead never discovers the mode by
  hitting it.  For a machine or a provider quota that cannot carry N sessions.
- **`tm_stats { recent: N }`** — a call-by-call recap appended to the stats
  table: tool, step, tokens, and for every offloaded result its `tm_fetch`
  handle plus the payload file path on disk, newest first.  This exists because
  the desktop renders a plugin tool call as a one-line card with no body (its
  tool-renderer registry holds only the built-in names and a plugin cannot add
  to it), so the paths are the only details a human can actually open.
- **A dispatched child announces itself.** The child session is now titled in
  the host's own subagent shape — `<description> (@<agent> subagent ·tm)` — so
  it reads as a sub-agent in the session tree instead of a mystery row
  (` ·tm` is what still keeps a `task`-spawned child out of restart recovery,
  and pre-1.5.15 `tm:<agent>:<label>` titles keep parsing), and one toast per
  dispatch names the live child and where to watch it.

### Changed
- **The tool priority ladder now puts the user's own tools first**: user
  MCP/plugin tools → TeamMode `tm_*` → the model's own reasoning (was
  tm_* → MCP → own).  The web channel keeps `tm_search`/`tm_webfetch`/
  `tm_browser` first and says why in the same breath: that path is the only one
  carrying the domain allowlist, the per-request dialog and the R6 red lines,
  and an MCP fetcher of the same page silently skips all three plus the offload.
- **`tm_dispatch`'s `label` argument is renamed `description`** — the key the
  desktop actually reads as a tool card's subtitle (and the built-in `task`
  tool's own name for it), so a dispatch shows as "Called tm_dispatch ·
  修登录页" instead of a raw argument chip.

### Added
### Fixed
- **A host error never renders as `[object Object]` again.** `session.error`
  payloads are nested (`{name, data:{message, ref}}`), and the old rendering
  stringified the object — so a lead told three failed researchers "they died"
  with no reason, and the one diagnostic in the flow was destroyed by our own
  formatting.  `describeHostError` digs `message`/`data`/`error`/`ref` and
  falls back to a shape dump; the same treatment now covers the collect path
  (a child whose last assistant message carries an `error` reports it).
- **`tm_join { ids }` accepts what models actually send.** The live host
  delivered `ids` as a JSON-array STRING (`'["ses_x"]'`), `Array.isArray` said
  no, and the filter silently degraded into "report every child" — the lead
  asked for one and got four.  `parseIdList` handles arrays, JSON strings and
  comma lists.
- **The "no readable reply" line stopped pointing at the wrong tool.** It told
  the agent to inspect a child SESSION with `tm_read`, which reads files.  It
  now says the session is not a file and names the real fallback.

### Changed
- `pipelines` records `preview_tokens` on an offload event, so tm_stats can
  report the saving net of what actually entered the context.
- `test-tm-tools` keeps the URL cache OFF through `clearTmEnv()` — several
  blocks call it, and a wire-inspection assertion that hits a cached leg
  fails depending on what a previous process left in the shared tmpdir store.

## [1.5.14] - 2026-09-19

### Added
### Fixed
- **tm_dispatch crashed on the live host: `Cannot read properties of undefined
  (reading 'client')`.** Every `client.session.*` endpoint was captured as a
  bare function reference (`const createApi = api.create` … `createApi({...})`),
  which drops the SDK's receiver binding — so every async dispatch died before
  a child session existed and the lead had to fall back to the blocking `task`
  tool.  All six call sites (create / promptAsync / messages / status / abort /
  children) are now property-access calls, the rule `approval-gate.ts` already
  documents for permission replies and `pty.ts` already follows.  The test
  fake's session namespace now REQUIRES `this`, so the bug class fails the
  suite instead of shipping (found in a user-reported Desktop session).
- **bing's international layout was mis-classified as a dead engine.** The
  2026-09-14 benchmark removed `bing-int` as "100% empty"; the real cause was
  ours — that layout wraps every result in
  `https://www.bing.com/ck/a?...&u=a1<base64>` and `extractSearchHits` dropped
  every wrapped anchor.  The wrapper is now decoded (`decodeEngineWrapperUrl`,
  bing-only, falls back to the old skip when undecodable), re-probed live at
  10 real hits, and `bing-int` is selectable again.  It stays OUT of the `auto`
  routes on purpose: two layouts of one index would double bing's vote, which
  is the weight 1.5.13 deliberately removed.

### Added
- **tm_stats — the plugin reads its own trajectory back.** Until now
  `steps.jsonl` was write-only, so "Team is faster" was unfalsifiable.  It
  reports tokens kept out of the context window by offloading (net of the
  preview that DID arrive), seconds saved by dispatch overlap (sum of each
  child's own duration minus the wall window they occupied), PTC internals,
  and the governance counts (blocked subresources, refused tm_pty starts,
  clamped bash timeouts, cache hits, redactions) — plus the capability matrix
  below, in one call.  Read-only over files this plugin wrote.  Allowed for
  all six agents.
- **Host-capability probe (`src/capabilities.ts`) — an OpenCode upgrade now
  fails loud.** The plugin leans on surfaces with no stability promise
  (`ctx.ask`, `permission.asked`, `session.create/promptAsync/children`,
  `client.pty`, `tui.showToast`, the hook set, `attachments`).  Each feature
  already degraded silently when one disappeared; the probe classifies every
  seam as 已验证 / 存在未用 / 待观察 / 缺失 / 需人眼, logs one trajectory line at
  boot, and raises exactly one toast when a REQUIRED seam is gone.
  `attachments` is permanently 需人眼 — we emit the shape and cannot observe
  whether the desktop paints it.
- **tm_join recovers a dispatch across a restart.** The child registry was an
  in-process Map, so a plugin restart answered "没有待收集的派发" while a
  finished report sat in the host — the exact silent loss tm_dispatch exists
  to prevent.  tm_join now falls back to `client.session.children`, adopts only
  sessions whose title matches the `tm:<agent>:<label>` shape we write (a
  `task`-spawned child is never claimed), settles adopted rows from
  `AssistantMessage.time.completed`, and marks the line 接管.
- **URL-level TTL cache for the web channel** (`TM_WEB_CACHE_TTL_SEC`, default
  300 s, `0` = off): one store shared by tm_webfetch, tm_search's engine legs
  and the PTC bridge, keyed by URL, entries named by hash so a token-bearing
  query string never lands on disk.  Governance is the point: an entry is read
  and written ONLY for a hop the STATIC allowlist admitted, so a hit can never
  resurrect a removed host or replace per-request dialog consent (pinned by
  test); a served page says 缓存命中.
- **`evaluate_script` now has its own consent and result redaction**
  (`TM_BROWSER_ASK_EVAL`, default on).  It is the one browser verb the network
  gate cannot cover — the allowlist limits where we navigate, not what a
  loaded page hands back, and with a persistent profile that page may be
  signed in.  One official-dialog consent per browser session, refused when
  there is no ask bridge (tm_pty's rule), and the result is scanned for
  JWT/bearer/cookie/api-key/token shapes before it can reach the context, the
  run store or the trajectory — masking is not switchable and the reply says
  what was masked.
- **The search engine that ignores you now says so** (`src/tm/dupe-guard.ts`).
  In a real Desktop session the lead burned 66 tool calls / 25 steps / 2.8 M
  input tokens on a three-term lookup because bing answered two DIFFERENT
  quoted queries with a byte-identical list about the single character 舞, and
  nothing in the reply admitted the collapse.  tm_search now fingerprints each
  result set: identical set under a different query → 引擎忽略了你的限定词,
  zero query-token overlap across every hit → 结果与查询无关（不要把无结果当结论）,
  and at the third collapse the directive sends the work to `tm_dispatch`
  instead of another serial retry.

### Changed
- `access_token` is now OPTIONAL on tm_fetch (and the PTC handle reads): it is
  a run constant, not a per-handle secret, and a real session was re-typing the
  same 64 hex characters into every call.  Omitting it resolves against the
  current run; the run-match and HMAC checks are unchanged, so a handle from
  another run is still refused.
- `pipelines` records `preview_tokens` on an offload event, so tm_stats can
  report the saving net of what actually entered the context.

## [1.5.13] - 2026-09-19

> Patch train by choice: this release carries new tools, but `1.6.0` is held
> back for the next architectural change.

### Added
- **tm_dispatch / tm_join — real lead/sub-agent parallelism.** The host's
  built-in `task` tool blocks the calling session until the child finishes,
  so a batch of three dispatches cost the sum of the three and every full
  reply landed in the lead's context.  The two new governed tools ride the
  official plugin client (`client.session.create` with `parentID` +
  `promptAsync`, which returns immediately): the lead fires a self-contained
  brief, keeps working the same round, and collects with `tm_join`
  (status snapshot, bounded `waitMs`, `cancel:true` to abort a runaway
  child).  Collected replies go through the SAME offload pipeline as every
  other tm_* tool, so a fat sub-agent report arrives as a handle +
  ≤80-token preview.  Lead-only: the five specialists carry an explicit
  `deny` (the `tm_*` wildcard would otherwise re-open the nesting T3
  closed), and the tool re-checks `ctx.agent` at runtime.  A host without
  the async session API degrades with an explicit "use `task`" directive.
- **tm_browser can show the model the page.** `take_screenshot { image:true }`
  now attaches a quality-70 JPEG of the view to the tool result via the
  official `attachments` contract (`{type:"file", mime, url}`), while the
  PNG stays in the run store as the evidence artifact.  Opt-in by design —
  pixels are the one thing this plugin's token economy cannot give away —
  and capped by `TM_BROWSER_IMAGE_MAX_BYTES` (default 400 000).
- **New knobs:** `TM_BROWSER_SUBRESOURCE` (`same-site` default | `passive` |
  `off`), `TM_BROWSER_IDLE_MS` (default 180 000; 0 disables the reaper),
  `TM_BROWSER_IMAGE_MAX_BYTES`, `TM_SEARCH_WEIGHTS="bing=0.3,…"`,
  `TM_SEARCH_MAX_HITS`, `TM_SEARCH_DISABLED_ENGINES`,
  `TM_SEARCH_RELEVANCE_FLOOR`, `TM_BASH_TIMEOUT_PROBE_MS` (default 60 000),
  `TM_BASH_TIMEOUT_MAX_MS` (default 0 = off).
- **Host-hook leverage beyond the tool surface** (`src/host-hooks.ts`), all additive, individually switchable and unable to throw into the host: `tool.definition` appends our call-site discipline to the built-in `bash`/`task` descriptions (`TM_TOOL_HINTS=on`, idempotent, the host text is never replaced); `chat.params` can apply a per-role sampling table (`TM_AGENT_TEMPERATURE`, default `off` — "all agents at 0.2" stays the invariant until the user opts in, or passes `reviewer=0.05;team=0.4`); `experimental.session.compacting` pushes the must-survive list (reply skeleton, offload handles, uncollected tm_dispatch child ids, provenance, board paths) into `output.context` and NEVER touches `output.prompt` (`TM_COMPACTION_CONTEXT=on`); `experimental.compaction.autocontinue` stays hands-off unless `TM_COMPACTION_AUTOCONTINUE=off`; `shell.env` injects `NO_COLOR`/`TERM=dumb` plus an explicitly allowlisted `TM_SHELL_ENV=K=V;K2=V2`, never clobbering a value the host set — so it cannot become a parent-env side channel. `experimental.chat.messages.transform` is deliberately NOT wired: rewriting the outgoing message array means guessing the live shape of tool results at that layer, and a wrong guess silently deletes the EVIDENCE it depends on.
- **tm_pty — non-blocking command execution on the host’s own terminal sessions** (issue #6’s other half): `client.pty.create/get/list/remove`, actions `start|status|list|kill`, so three independent test suites stop being one blocked 120 s bash call. It captures NO output (the REST surface has no stdin/transcript endpoint; terminal I/O is a websocket this plugin does not speak) — the command tees its own log and the agent reads that file. Governance is the point: every start passes the R6 classifier and the R2 danger-face globs (rm/del, git push/commit, npm install/publish are REFUSED, not asked) and then the OFFICIAL dialog with the exact command line as the pattern; no ask bridge ⇒ refuse, rejected ⇒ refuse, the plugin never self-allows. Lead-only (`tm_pty` = {`*`:`ask`} for the team, denied for the five), `TM_PTY_MAX=4` concurrent cap enforced before any dialog, and a session id we did not start is never ours to kill.
- **Presentation discipline in the prompts** (the audit found what the desktop actually renders): GFM tables for per-file/per-case/per-finding results, fenced code for transcripts, KaTeX for math, `tm_browser take_screenshot { image:true }` or a real artifact path for anything visual — and an explicit rule that mermaid is NOT drawn by this host (only syntax-highlighted), so a diagram block can never be passed off as a picture.

### Added
### Fixed
- **tm_browser rendered pages WITHOUT images, CSS or JS.** The network gate
  ran `checkWebUrl` over *every* request, and the 21-host content allowlist
  contains no CDN at all, so each `<img>`/font/stylesheet was silently
  `route.abort()`ed (both engines).  Subresources now follow
  `TM_BROWSER_SUBRESOURCE`: passive types (image/media/font/stylesheet)
  load, an executable type (script/xhr/fetch/document) loads when it
  belongs to a site the session actually navigated to, and anything else is
  still gated — with the R6/scheme red lines hard under every policy.  When
  the gate does trim a page, the next snapshot says so
  ("N 个子资源请求被拦截" + hosts), so an agent reports the gate instead of
  concluding "this site has no pictures".
- **Headless could no longer be triggered by the model.** `headless` was a
  model-facing arg and `Boolean("false")` is `true`, so one sloppy call
  pinned the whole plugin process to a headless browser — which every
  anti-bot gate in the run then rejected.  The parameter is gone (mode is
  `TM_BROWSER_HEADLESS` only), the sticky reused session now reports the
  mode the running instance is ACTUALLY in, and `open` names the engine +
  executable it launched.
- **A browser window could stay open while the agent claimed it closed.**
  `close` swallowed engine errors and returned "已关闭" unconditionally;
  `dispose` was fire-and-forget behind a synchronous hook chain; and there
  was no cleanup path at all besides the agent remembering.  `close` now
  verifies (pages released, browser disconnected, child exited) and answers
  either "已确认关闭" or "警告：关闭未完全成功" with what is left; `dispose`
  awaits; and an untouched session reaps itself after `TM_BROWSER_IDLE_MS`
  with a toast so the user learns why a window went away.
- **The default browser was detected, then ignored — and only stable Edge
  was findable.** Discovery read the `http` UserChoice from HKCU only, so a
  machine-wide Edge Beta install (HKLM\SOFTWARE\Classes, association on
  `https`) resolved to null and fell through to the stable candidate list;
  then `channel:"msedge"` made playwright resolve the STABLE install and
  discard the path we discovered anyway.  Both are fixed (http+https,
  HKCU+HKLM, ProgId→channel dirs, and `executablePath` is now the primary
  launch with the channel only as a fallback for a stable-shaped install):
  an Edge Beta default now opens `Microsoft\Edge Beta\Application\msedge.exe`
  (verified on the reporting Windows 11 host).
- **Search quality: `auto` was a bing mirror.** The `cjk` and `general`
  routes went to bing ALONE (no consensus leg, no fusion), and with bing at
  weight 0.4 vs 0.2 the arithmetic guaranteed bing's WORST hit (0.4/70 =
  0.0057) outranked every other engine's BEST (0.2/61 = 0.0033) — bing owned
  ranks 1-10 regardless of relevance.  Every route now has ≥2 legs, bing
  dropped to the default weight, and each hit's contribution is scaled by
  real query-token overlap (floor `TM_SEARCH_RELEVANCE_FLOOR`, default 0.35)
  with ties broken by agreement, not route order.  Bing is still in the
  table (it remains the only live CN HTML SERP) — it now has to earn rank.
- **SERP chrome and lost snippets.** bing's own pages (`/images`, `/dict`,
  `/news`, …) and sponsored slots are filtered out of the hit list, and the
  caption window now ends at the next organic result instead of at a nested
  `<a>` inside the caption — which had been cutting CN snippets off before
  the text started, leaving agents with 10 bare titles.
- **Bash timeouts: the 120 s the user waited for.** The host's shell tool
  defaults to `bashDefaultTimeoutMs ?? 2 * 60 * 1e3`, and models routinely
  passed 120 000+ for `Get-ChildItem` — three serialised probes in one
  PowerShell script then cost six minutes of dead air.  The plugin now
  clamps `args.timeout` through the official `tool.execute.before` hook for
  commands the P3 read-only allowlist already accepts (`TM_BASH_TIMEOUT_PROBE_MS`,
  60 s by default), leaves a real build alone, and offers
  `TM_BASH_TIMEOUT_MAX_MS` for a global ceiling.  It never INVENTS a timeout
  the model did not supply, and never widens what may run.
- **Prompt anchors that were actively harmful:** the researcher was told
  tm_search is "ONE call" with dead engines (bing-int / sogou / so / baidu)
  and no `auto`; `shared.ts` told agents to fold probes into one
  `a; b; c` serial command (now cheap-probe-only, slow independent steps get
  their own call); the built-in `bash` guidance contradicted the architect /
  researcher tool matrix.

### Changed
- **Lead prompts rewritten for the async model:** concurrency (you and the
  team run at the same time, `task` is the serial path), self-contained
  dispatch briefs with an expected thoroughness level, division of labour
  (bulk search / aggregation / long logs go to the child, routing and the
  final merge stay with you), a "collect before you close" rule, a
  **Command time budget** section shared by every specialist, and
  todo-list rules that license out-of-order execution, several
  `in_progress` items, file-ownership partitioning before parallel work, and
  "reuse before you build" (check the dependency set before designing a new
  module).  The evidence rule now demands a failure in the first lines
  rather than a narrative that hides it.
- **Installer cache purge now recurses**, so the scoped copy
  `@te-river/opencode-team-mode@latest` nested under `packages/@te-river/` is
  deleted too (the old top-level-only glob missed it) — re-running the
  installer is now a reliable update on both platforms; the purge also
  re-enumerates after deleting and warns instead of printing a false-green
  ✔ when a removal fails (locked by a running OpenCode). `docs/installation.md`
  and both READMEs carry the corrected manual recipe (POSIX
  `find … -prune -exec rm -rf {} +` — the previous `xargs -r` form is GNU-only
  and broke on macOS; Test-Path-guarded PowerShell snippet) plus the
  "verify the running version" step.

## [1.5.12] - 2026-09-16

### Added
- **tm_memory three tiers + self-maintenance (T1)**: a SESSION tier
  (in-process, keyed by session, TTL-swept via `TM_MEMORY_SESSION_TTL_MIN`
  default 240 min, ephemeral unless `TM_MEMORY_SESSION_PERSIST=1` mirrors to
  `memories/sessions/<sid>/`); near-duplicate merge on add (dedupKey in the
  same tier+category or title∪keywords Jaccard ≥ 0.6 folds into the existing
  entry -- content wins, keywords union, old slug moves to `supersedes:`,
  "已合并" answer, no second file); per-scope entry cap
  `TM_MEMORY_MAX_ENTRIES` (200) -- add fails on purpose over it, pointing at
  compact/forget; `[stale Nd]` tagging past `TM_MEMORY_STALE_DAYS` (30,
  `0` off); new `compact` action -- dry-run by DEFAULT, `apply:true`
  performs it after copying every original into a timestamped
  `.compact-backup/` tree (rollback path).
- **tm_search becomes a multi-engine front (T4)**: `stackoverflow`
  (api.stackexchange.com 2.3 keyless JSON; 300/day/IP quota tracked
  per-process -- `auto` swaps in bing on exhaustion) and `hn` (hn.algolia.com
  story JSON) engines; new `auto` DEFAULT engine
  (`TM_SEARCH_DEFAULT_ENGINE`): query classification (error-code /
  dev-ecosystem / cjk / general), parallel fan-out, host+path dedup,
  weighted-RRF fusion (stackoverflow/bing 0.4, others 0.2) into a top-10
  list tagged with source engine(s); `protectCjkPhrase` guards multi-word
  CJK queries on bing against markup-shuffle splitting; github engine folds
  whitelisted `org:/user:/stars:/language:` qualifiers; SO/HN/npm/github
  renders now carry per-hit snippets. `api.stackexchange.com` +
  `hn.algolia.com` join the seeded domain allowlist (21 -> 23 hosts, only
  while the default seed is in play).
- **tm_fetch `fields` projection**: `fields: "<dot-path>"` serves JSON
  handles through a deliberately small jq subset (`items[].name`,
  `[].stargazers_count`) -- the raw body never pages into context.
- **Content-class offload thresholds (T4)**: prose (text/log) ->
  `TM_OFFLOAD_THRESHOLD_TEXT` (4000), json/csv/code/binary ->
  `TM_OFFLOAD_THRESHOLD_DATA` (2000); an unknown/absent class falls back to
  the global `TM_OFFLOAD_THRESHOLD` (2000) -- unset env knobs are fully
  backward-compatible.
- **tm_browser gains the playwright engine (T5)**: dynamic-imported
  `playwright-core`, chrome-devtools-mcp-aligned 16 verbs (navigate_page,
  take_snapshot, click, fill, hover, drag, press_key, select_page,
  upload_file, wait_for, evaluate_script, list_console_messages,
  list_network_requests, list_pages, take_screenshot, handle_dialog) + the 5
  compat verbs; snapshot-first -- `take_snapshot` injects `[uid=eN]` tokens
  into the ariaSnapshot YAML and follow-up actions address nodes by uid
  instead of guessed locators; snapshots hard-capped by
  `TM_BROWSER_SNAPSHOT_MAX_TOKENS` (1200); `TM_BROWSER_ENGINE` pins
  `playwright|cdp-legacy`; any import failure or Node < 20 auto-degrades the
  instance to the unchanged zero-dep cdp-legacy transport (core verbs);
  persistent login ONLY via explicit `TM_BROWSER_USER_DATA_DIR`.
- **tm_ptc_run web bridge (T6)**: `tm.search` / `tm.webfetch` facades inside
  PTC programs (`TM_PTC_WEB_BRIDGE=on|off`), with per-call ctx rebind so the
  host evaluates every bridge call against the CALLING agent's ruleset --
  non-web roles are auto-denied, no new gating mechanism; GET idempotency
  makes the client/execute/store phases retryable.
- **Approval-gate reply-failure taxonomy (T2)**: `classifyReplyFailure`
  splits a failed dialog reply -- host 404/NotFound = the dialog was
  already closed (`already-closed` verdict, NO degraded flip), 400 /
  BadRequest = our reply shape is wrong (`rejected-shape-bug`, flips),
  transport/5xx/empty body = degraded as before; a closed-request tombstone
  map lets a user reply landing AFTER the auto-reject audit as
  `late-<verdict>` (observability only -- the reject stands, nothing is
  re-run, the plugin still never self-allows); the auto-reject floor becomes
  a knob `TM_ASK_TIMEOUT_FLOOR_MIN` (default 1) and the default ask timeout
  drops from 10 min to **1 min** -- the benign `already-closed` reply
  classification makes short timeouts safe (a reply racing the timer hits a
  closed request = host 404, no degrade flip; the observed ~120 s is the
  host->plugin event-bus delivery lag, not click-resolution latency). A
  real-host probe is still recommended to confirm the closed-request 404
  stays identifiable.
- **Lead `## Dispatch concurrency` prompt section (T3)**: independent
  dispatches batch into ONE round (parallel implementers with per-file
  ownership + verbatim contracts, 3-dimension reviews, split test suites);
  serial only where scopes overlap; anti-patterns named (gate-splitting,
  two implementers on one file). Pinned by test-blackboard.
- PTC sandbox hardening: `staticPscan` strips template/string/comment
  literals before scanning (a grep string naming `require`/`process` no
  longer kills the whole program); the worker sandbox object is
  null-prototype (the constructor -> outer `Function` leak is closed).
- New suites `test-memory.mjs` (three tiers / merge / caps / compaction /
  stale) and `test-browser.mjs` (engine selection + auto-degrade + the
  16-verb mapping against a MOCK playwright module; the real smoke SKIPS
  while the optional dep is absent); the `npm test` chain runs both.

### Changed
- tm_memory search now enforces project > global precedence: same-title global entries are shadowed by project entries, project entries get a +2 near-tie weight; tool description and agent prompts document the project/global layer split.
- tm_ptc_run intent: the PTC batching rule is now a plan-time trigger ("plan lists ≥3 probes → FIRST move is ONE tm_ptc_run"); researcher prompt gains a PTC-first recon section.
- **Architect and reviewer lost `task` (T3 task-reclaim)**: `task` /
  `todowrite` / `question` are LEAD-only grants now -- only the Team Lead
  dispatches, no sub-agent spawns a sub-agent (the whitelist deny is
  zero-bypass, live-verified).
- **`playwright-core` moved from `dependencies` to `optionalDependencies`**:
  the lockfile was out of sync (CI `npm ci` failed), and with
  `engines: node>=18` vs playwright's own `node>=20`, Node 18/19 hosts died
  on `npm install --engine-strict` before the auto-degrade could even run --
  plus a hard dep taxed every install with ~9 MB. Now npm skips the optional
  on old/unreachable hosts and the tested cdp-legacy fallback drives the
  browser regardless. No browser binaries are ever downloaded: playwright
  launches the user's own discovered Chromium-family browser by path, so
  `npx playwright install` stays a publisher-side action and never enters
  the user flow.

### Removed
- Dead CN HTML SERPs `sogou` / `so` (360) / `baidu` / `bing-int` are gone
  from the tm_search engine table (2026-09-14 live benchmark: anti-bot
  shells / 100% empty results) -- not even manually selectable; their
  webfetch seed DOMAINS stay on the allowlist for page fetches.
- The in-repo `test/` exam build and the `ptc-test.js` scratch harness were
  cleaned out of the repository; the governed `test-*.mjs` suites at the
  root are the only test surface.

## [1.5.11] - 2026-09-13

### Added
### Fixed
- **tm_browser drives the user's DEFAULT browser**: discovery order was
  TM_BROWSER_PATH -> Edge-first probe list; it now resolves the system
  default browser first (Windows `UserChoice` registry / Linux
  `xdg-settings` + .desktop Exec) and uses it WHEN Chromium-family -- CDP's
  pipe protocol is Chromium-proprietary, so a Firefox default falls back to
  the probe list.  Parsers exported + pinned in test-tm-tools 6o
- **403 after the header disguise is now a DIRECTIVE**: real sessions showed
  baike.baidu.com / zhihu.com returning 403 even with the 1.5.10 Chrome UA --
  the gate is JS-challenge / TLS-fingerprint based, so the error now tells
  the agent exactly what to do: call tm_browser (action:"open" ->
  action:"read") for that URL
- **Search hit lists filter known noise**: engine-internal wrappers
  (`so.com/link?`, `ai.so.com` -- 360 wraps every hit and surfaces its own
  AI tab as a "result") join the tracker blacklist; a hit-domain blacklist
  (default `maimai.cn` -- the professional-networking site 脉脉 that bing
  returned 10/10 for every maimai DX query; extend via TM_HIT_BLACKLIST env)
  drops same-name-different-site collisions before they reach the agent
  (pinned in test-tm-tools 6m-s)

## [1.5.10] - 2026-09-13

### Added
### Fixed
- **All web channels send real-browser headers**: tm_webfetch / tm_search
  (via the shared fetch) now send a mainstream Chrome UA + Accept +
  Accept-Language (zh-CN) — a real session collected 403s from
  baike.baidu.com and zhihu.com against the old robot-shaped
  "compatible; TeamMode" UA; tm_browser pins the same Chrome UA via
  --user-agent (defeating the HeadlessChrome token under --headless=new)
  and --accept-lang.  HTTP 403/418 now returns a switch-engine /
  tm_browser hint instead of a bare status line
- **PTC trigger now counts built-in bash chains**: a real version-check run
  fired 3 sequential built-in bash probes (Test-Path ×2 + npm view) without
  batching — the old trigger text said "≥3 tm_read/tm_grep/tm_bash calls",
  which a literal-minded model dodges by using built-in bash.  The rule now
  reads "≥3 read/search/shell probes ... OR built-in bash alike" and
  prescribes the right batch per case: ONE tm_ptc_run program when the
  probes fit the governed tools, else ONE compound built-in bash command
  (a; b; c) — never N round-trips for one question (pinned in
  test-blackboard)
- **Test-Path joins the tm_bash readonly allowlist**: existence probes are
  read-only and were the exact command class the unbatched session ran;
  adding them lets tm_bash / tm_ptc_run carry such probes (embedded $env:
  expansion still trips R6 by design — the tm_* channel never reads env)

## [1.5.9] - 2026-09-13

### Added
### Fixed
- **Seed allowlist grows to 21 hosts** (13 -> 21): adds zhihu.com, juejin.cn,
  csdn.net, cnblogs.com, gitee.com (CN sources) and stackoverflow.com,
  npmjs.org (covers registry. + site), pypi.org, learn.microsoft.com
  (international dev sources) — everything a coding agent researches daily,
  reachable from mainland networks without API keys; hosts unreachable from
  CN (wikipedia / reddit / x / youtube) stay OUT (timeouts otherwise) and
  ride the official dialog when the user's network reaches them
- **Seed allowlist uses PARENT domains for baidu + moegirl**: a real session
  showed agents bouncing off `baike.baidu.com` (only `www.baidu.com` was
  seeded) and `mzh.moegirl.org.cn` (only `mobile.` was seeded — moegirl's
  main site is now the mzh subdomain, a SIBLING that subdomain matching can
  never cover).  Seeds are now `baidu.com` and `moegirl.org.cn`, covering
  every sibling (baike./tieba./www./mzh./mobile.) — host count unchanged at
  thirteen
- **tm_webfetch description hardens the tm_search priority**: leads with an
  explicit anti-pattern line ("do NOT hand-build search-engine URLs here —
  that is tm_search's job") after a session where the model hand-rolled
  bing/baidu URLs through tm_webfetch

### Added
### Fixed
- **Installers + agent guide target `opencode.jsonc` first**: the .jsonc is
  the canonical name and OVERRIDES opencode.json when both exist — patching
  the .json risked our entry being shadowed.  install.sh / install.ps1 now
  always patch the .jsonc, migrating an existing opencode.json's content
  into a new .jsonc first (original left untouched); the agent-install
  guide's Step 1 documents the same policy

### Added
- **github.com + gist.githubusercontent.com join the seed allowlist** (now
  thirteen hosts): repo pages / issues / gists fetch dialog-free; the
  github.com/<owner>/<repo>/raw/<branch>/<path> redirect chain passes the
  per-hop re-check (the raw host is seeded)

## [1.5.8] - 2026-09-13

### Added
- **Out-of-allowlist web targets now ASK, not reject**: tm_webfetch /
  tm_search / tm_browser hand an unlisted URL to OpenCode's OFFICIAL
  confirmation dialog via the plugin tool ctx's `ask` bridge (verified
  against the 1.18.30 desktop binary: PermissionV2.ask evaluates the
  agent's ruleset with findLast, so the web channels' new `{"*": "ask"}`
  rules beat the tm_* wildcard allow and the dialog always pops; approval
  lets the call proceed, rejection returns a structured permission error,
  and the plugin still never self-allows).  R6 red lines (env-file URLs,
  non-http(s) schemes) stay hard-rejected with no dialog — never
  consentable.  Approved hosts pass the browser's CDP network layer for
  the session (runtime approvedHosts set)
- **Toast notification on every confirmation dialog**: the approval gate
  now fires `tui.showToast` (warning, 15 s, title "OpenCode TeamMode")
  for EVERY permission.asked it observes — bash R2/R6 asks and the new
  tm_* web dialogs alike — naming the pending pattern and the auto-reject
  timeout, deduped by request id (pinned in test-envprotect §7)

### Added
### Fixed
- **The agent-install flow could not fetch its own installation guide**: the
  READMEs point agents at
  `raw.githubusercontent.com/.../docs/installation.md`, but that host was
  NOT on the seeded tm_webfetch allowlist — a real session showed the team
  agent rejected by its own tool, then bounced off bash fallbacks
  (Invoke-WebRequest 502 from mainland networks).  Seeds now include
  `raw.githubusercontent.com` AND `ghproxy.net` (the mainland mirror the
  installers already use — eleven hosts total); the install prompt and the
  guide itself document the mirror retry, and the packaged copy of the guide
  under the plugin cache dir is noted for post-install reading

## [1.5.7] - 2026-09-13

### Added
- **tm_search — governed multi-engine web search (new tool)**: one call,
  one query, clean results.  9 engines, all reachable from mainland China
  without API keys: bing (cn.bing.com, default), bing-int (international
  results via ensearch=1), sogou, so (360), baidu (flakiest — failures name
  alternatives), bilibili, moegirl (MediaWiki search API, structured), plus structured JSON from the npm registry search
  (name@version + description) and the GitHub repo search API (stars +
  description).  HTML SERPs are collapsed into numbered title+URL hit lists
  (click-tracker and engine-chrome anchors excluded, entity decoding,
  per-URL dedupe) — the agent never sees raw SERP noise.  Same governance
  as tm_webfetch (allowlist, per-hop redirect re-check, threshold offload)
  over the shared pipelines instance.  Granted to the two network roles
  (lead + researcher) like the other web channels
- **Search-result extraction in tm_webfetch too**: fetching a search-engine
  result page auto-extracts the hit list instead of dumping stripped page
  chrome (`extractSearchHits` / `renderSearchHits`, exported for reuse)
- **Parallel-safety guarantee (pinned by tests)**: the step counter advances
  in one synchronous expression on the single-threaded event loop, so the
  host may Promise.all batches of tm_search / tm_webfetch / tm_fetch calls —
  distinct step ids, per-step payload files, zero cross-contamination
  (test-tm-tools §6p: 4 concurrent searches + 2 concurrent offloads + 6
  concurrent fetch page-ins)
- **docs/installation.md** — agent-consumable install/update/uninstall guide
  (bilingual); the READMEs' "let your agent install it" path points here

### Changed
- **tm_browser granted to the tester (browser-only)**: the tester verifies
  user-visible frontend changes through the governed tm_browser (local dev
  servers / preview routes) instead of ending with `UI NOT VERIFIED` when a
  browser exists; open web fetching (tm_webfetch / tm_search) stays with
  the lead + researcher.  The tester prompt gains a dedicated "UI
  verification (tm_browser)" section; the honest-gap fallback remains
- **Installers are idempotent — re-running them IS the update**:
  scripts/install.sh + install.ps1 now purge the stale plugin cache and
  re-resolve npm-installed copies in the config dir after patching the
  config, so "install" and "update" are the same one-liner (docs/
  installation.md documents three update paths incl. an agent prompt)
- **Search seed allowlist grows to nine CN-reachable hosts**:
  + `www.bing.com` (international), `www.sogou.com`, `www.so.com`,
  `api.github.com` (alongside the existing moegirl / bilibili / cn.bing /
  baidu / npm registry); tm_webfetch + tm_search + tm_browser share it
- README.md + README.zh-CN.md rewritten for humans: TL;DR lazy path, the
  six-agent roster up top, three-track install (let-your-agent / one-line
  script / manual), a search chapter, FAQ, uninstall, and a punchier tone
  throughout — technical chapters preserved (bilingual parity kept)
- Researcher/lead prompts: tm_search is the open-ended-lookup front, the
  seed list documents all nine hosts + the npm/github search endpoints;
  shared web-boundary rule and tool ladder mention tm_search
- tm_bash readonly allowlist gains the PowerShell pipeline formatters
  (Select-Object / Where-Object / Sort-Object / Group-Object)
- **tm_ptc_run adoption**: the tool description now leads with the trigger
  (use INSTEAD of chaining ≥3 tm_read/tm_grep/tm_bash calls) and ships a
  one-line example program; the aggregation summary carries an educator
  line when a program with ok bridged calls returns no data (the #1
  adoption killer — silent result loss); SHARED_RULES states the ≥3
  threshold + return-data rule; the lead's research phase batches recon
  in one tm_ptc_run program
- TmRuntime now exposes the main pipelines instance (tests + tool builders)

## [1.5.6] - 2026-09-13

### Added
- **`tm_browser` — governed interactive browser (Plan C, headful)**: drives
  the user's own Chromium-family browser (Edge probed first on Windows) via
  the CDP **pipe** protocol (`--remote-debugging-pipe`, JSON+NUL framing
  over fds 3/4 — zero deps, no WebSocket).  Actions: open / navigate /
  read (page text, threshold-governed) / screenshot (PNG to the run store,
  only the path enters context) / close.  Hardening ported from the Qoder
  mechanism analysis: isolated temp user-data-dir, domain allowlist
  enforced at the NETWORK layer per request (CDP `Fetch.requestPaused` →
  `BlockedByClient`), hard per-command timeouts, `dispose()` kills the
  child.  Environment-adaptive: headful by default, auto-headless on
  display-less Linux, `TM_BROWSER_PATH` / `TM_BROWSER_HEADLESS` overrides;
  no browser found → structured error with fallback guidance to
  tm_webfetch / user MCP tools.  Network role tool (team + researcher only;
  assert in test-tm-tools §6o, test-default-agent §6)
- **Lead-only `todowrite` + `question` grants**: the lead's prompt
  MANDATES a todo list ("your state memory is the todo list") and batched
  blocking questions — those built-ins were deny-listed, making the
  mandates unfulfillable.  Now granted to the team lead; specialists keep
  the deny (they answer through the lead via `STATUS: blocked`, never
  interrupt the user directly)
- **Project memory (`tm_memory`) — all agents**: durable project facts live
  as Markdown files with YAML-ish frontmatter (title / usage_scenario /
  keywords) under `<repo>/.git/opencode-team/memories/<project-slug>/<category>/`
  (Qoder-inspired design, re-implemented from mechanism analysis; tmpdir
  fallback outside a git repo).  Actions: `add` (4000-char cap, seeded
  category taxonomy from Qoder's seven categories) / `search`
  (deterministic keyword scoring: title ×5 > keywords ×4 > usage_scenario
  ×3 > body ×1, top 5) / `list` (grouped) / `forget` (by title).  Pull-
  model injection: agents are prompted to search before assuming project
  conventions and to save hard-won facts; the lead relays relevant
  memories into dispatches (asserted in test-tm-tools §6n,
  test-blackboard, test-default-agent §6)
- **Two-channel web access (network roles: Team Lead + Researcher ONLY)**:
  - **High priority — user MCP/plugin tools**: browser automation, search
    and fetch tools from user-configured MCP servers pass through the
    whitelist untouched; the agents' prompts now instruct them to scan
    their tool surface and PREFER those tools for web lookups.
  - **Fallback — new `tm_webfetch` tool** (governed): domain-allowlisted
    fetch seeded with `mobile.moegirl.org.cn` / `search.bilibili.com` /
    `cn.bing.com` / `www.baidu.com`; `TM_WEBFETCH_ALLOWED_DOMAINS` extends
    the list (`"*"` opens every host).  Red lines: http(s)-only, redirects
    followed MANUALLY and re-checked against the allowlist per hop, remote
    env-file URLs refused (R6 red line), 2 MB body cap, 20 s timeout, HTML
    stripped to text.  Output rides the SAME governance as the other tm_*
    tools (threshold offload + content-aware preview + tm_fetch handle) —
    a web page can never flood the context.  Permission map: explicit
    `allow` for team + researcher only; architect / implementer / reviewer /
    tester carry an explicit `deny` (overrides the `tm_*` wildcard) — web
    questions are reported as gaps, never simulated.  Built-in
    webfetch/websearch stay removed (asserted in test-tm-tools §6m,
    test-default-agent §6, test-blackboard)

### Added
### Fixed
- **win32 fs.rmSync silently no-ops on non-ASCII paths** (observed Node
  24.12: CJK-named files survive `fs.rmSync` with no throw, while
  `fs.unlinkSync` works): new `fs-safe.ts` `rmForceSafe` does rmSync then
  an existence check with a manual depth-first unlink fallback; all
  destructive call sites (blackboard sweeper, run-store TTL sweep,
  tm_memory forget) route through it — a silent no-op deletion could have
  left stale boards/payloads on disk forever (regression-pinned in
  test-tm-tools §6n)
- **PTC step-id namespace collision**: the PTC pipeline instance's step
  counter started at s0001 again — offloaded PTC bridge payloads could
  collide with same-numbered main-pipeline steps inside the shared run
  store (refs ignore seq, so tm_fetch's last-append-wins could return the
  WRONG payload).  PTC now runs under a `ptc-` stepPrefix
  (`ptc-s0001.k01`), giving it a private step-id namespace
- **PTC shell bridge (P0)**: the v1.5.4 Bun-global `$` fallback now reaches the
  PTC pipeline instance too — previously only the main tm_bash path resolved
  `globalThis.$`/`Bun.$`, so on desktops where the loader does not pass `input.$`
  through, every `tm_ptc_run` program using `tm.bash()` died with
  "宿主 shell 桥（$）不可用" (regression-pinned in test-tm-tools §6k)
- **Env "always" blanket excludes env-FILE reads**: a session-wide env approval
  (picking "always" on an env dialog) never covers `CATEGORY_ENV_FILE_PATH` —
  `.env` / shell-rc reads keep hard-throwing even in an env-approved session,
  because env files never open a dialog of their own and no "always" verdict
  can have consented to them (asserted in test-envprotect §7h-2)
- **Mixed-agent stale deferral window closed**: the approval gate gains
  `revokeExecSession(sessionID)`; index.ts now REVOKES a session's exec
  registration whenever a user prompt routes to a non-injected agent
  (message.updated / chat.message).  Verified against the desktop binary: the
  host passes `{tool, sessionID, callID}` with NO agent to
  `tool.execute.before`, so the per-turn agent signal can only ride
  message.updated (UserMessage.agent is a required string).  A later
  exec-role prompt or a real env-classified dialog re-registers (asserted in
  test-envprotect §7f/§7i)

### Changed
- **Tool-first prompt rule**: every agent (lead + all five specialists) is
  instructed to actively scan its tool surface and route lookups through
  the governed tools with a planned concrete call BEFORE answering from
  memory — files/docs via tm_read, code search via tm_grep, enumeration /
  quick probes via tm_bash, multi-file batch recon via tm_ptc_run, command
  behavior via built-in bash where granted.  Colloquial / abbreviated /
  aliased terms are expanded to canonical forms and searched in both
  spellings before concluding "not found"; capabilities that are not on
  the tool surface are reported as gaps, never simulated.  Pinned in
  test-blackboard.mjs
- **Repo hygiene prompt rule**: every agent (lead + all five specialists) is
  now instructed to DELETE scratch/temporary files it created before
  reporting done, and to keep throwaway work in the OS temp dir so nothing
  lands in the user's repo (deliverables — code/tests/docs — are not temp
  files).  Pinned in test-blackboard.mjs
- **Store dirs leave the working tree (P2)**: the tm payload/trajectory stores
  default to `<repo>/.git/opencode-team/blackboard|trajectory` (tmpdir
  fallback outside a git repo; worktree `.git`-file handled) instead of
  `.blackboard/` / `.trajectory/` in the project root — user projects never
  had those gitignore entries.  Explicit `TM_BLACKBOARD_DIR` /
  `TM_TRAJECTORY_DIR` keeps the old absolute/project-relative semantics
- **CJK-aware token口径 (P2)**: `estimateTokens` counts CJK-range code points
  (≥U+2E80) as ≈1 token each, everything else chars/4 — the pure chars/4
  basis under-counted CJK up to 4× and let CJK-heavy payloads ride inline
  past the threshold.  `capTokens` truncates by the same per-char cost basis
  (shared `tokenCostOf`), so the 80-token preview cap stays honest for CJK
- **tm_ptc_run args** use the same ZodRawShape treatment as the four tools
  when the host ships zod (descriptor fallback unchanged); `program` /
  `label` / `budgets` now reach the LLM parameter spec properly
- **PTC engine hygiene**: `selectEngine`'s auto branch no longer pretends
  construction can fail (the real worker→inline degrade re-runs the whole
  program in `runPtc` — documented in the tool description and READMEs);
  the worker program body now compiles in strict mode (parity with the
  inline engines)
- **InlineVmEngine actually kills busy loops now**: measured on Node
  24/win32, `vm.compileFunction`'s `timeout` does NOT interrupt a busy loop
  when the compiled function is invoked — the old engine could freeze the
  host's main thread forever on a `while(true){}` program.  The engine now
  wraps the program in an async IIFE under `vm.runInNewContext` with a
  script timeout, which verifiably kills pre-await synchronous busy-loops
  ("Script execution timed out"); the post-await residual (blocks the host
  event loop, nothing can reclaim the main thread) is now documented
  precisely — prefer worker/auto (asserted in test-tm-tools §9j)

### Tests
- §9j: REAL engine coverage — WorkerEngine RPC round-trip, program-throw
  propagation, wall-clock terminate, `env:{}` isolation, strict-body pin;
  InlineVmEngine compile-timeout busy-loop kill (injectable
  `compileTimeoutMs`, default unchanged 30 s)
- `npm test` now includes test-default-agent.mjs (was "Test (full)" only)
- Docs synced with the v1.5.4 all-six-agent `tm_ptc_run` grant (README ×2,
  AGENTS.md, stale M1-era source comments in ptc.ts / tm/index.ts /
  agents.ts / test-tm-tools.mjs); README agent table fixed to match actual
  behavior (Reviewer: ONE reviewer default, 3 parallel only high-risk;
  Researcher: local-repo only, no web tools); AGENTS.md gained a Design
  goals (business context) section

### Refactor (no behavior change)
- **PTC subsystem split**: the 1092-line `tm/ptc.ts` became 9 single-
  responsibility modules under `tm/ptc/` (contract = the frozen `PtcEngine`
  seam + RPC surface, budgets, pscan, engines, gate, driver, summary,
  tool, index facade).  All historical export names preserved
- **tools.ts hub dissolved**: 868 lines → thin assembly + `pipelines.ts` /
  `result.ts` / `client-unwrap.ts` / `shell-bridge.ts` / `args-schema.ts`
  (the PTC arg schema moved out of tools.ts where it did not belong)
- **envprotect.ts split**: 872 lines → facade + `envprotect/` (patterns,
  bash-classify, path-classify, gate-predicates, hook)
- **agents.ts split**: 801 lines → structure-only module + `prompts/`
  (lead / specialists / shared) — prompt strings moved verbatim, pinned by
  test-blackboard.mjs
- **Duplication removed**: one shared statement segmenter (`shell-text.ts`)
  instead of two drifted copies; one shared allowlist env parser
- All four test suites green after every step; no API, permission, env
  knob, or default changed

## [1.5.5] - 2026-09-12

### Changed
- SHARED_RULES: added "PTC batch orchestration" guideline — agents now prefer tm_ptc_run for multi-step read/search/command sequences
- tm_read / tm_grep descriptions: explicitly state paths are relative to project root (not agent working directory)

## [1.5.4] - 2026-09-12

### Changed
- **tm_ptc_run granted to all six agents** (team included): the M3 permission design originally denied it to the team lead; changed to allow per user request
- **R6 env protection defaults to OFF** via new `envProtect` plugin option (boolean, default false) — opt in: `["@te-river/opencode-team-mode@latest", {"envProtect": true}]`
- **Shell bridge fallback**: tm_bash resolves `$` from Bun globals (`globalThis.$`, `globalThis.Bun.$`) when `input.$` is not passed by the desktop loader (Windows desktop fix)

## [1.5.3] - 2026-09-10

### Added
### Fixed
- SHARED_RULES: agents now use built-in bash for R6 protected reads (approval dialog triggers)

## [1.5.2] - 2026-09-10

### Added
- **Session-wide env approval ("always" on env ask)**: when the user picks
  "always" on an env-related permission dialog, the plugin now records that
  session as "env-approved" — all subsequent env reads in that session pass
  silently (no dialog, no throw).  R2 danger commands are NOT affected
  (they still require per-call approval).  The host's own "always"
  generalizes too broadly (e.g. `Get-ChildItem env:PATH` → `Get-ChildItem
  *`), so the plugin interprets "always" on env asks as a precise
  session-scoped blanket instead of relying on the host's pattern.
- **Unified approval gate (R6 env face + R2 danger face → the official
  OpenCode confirmation dialog)**: instead of the model's env-var reads and
  dangerous operations being silently hard-thrown in isolation, they now
  route through the host's native permission popup with a hard timeout.
  Three layers, contract pinned against the REAL host (1.18.29, live E2E via
  `opencode serve` + SSE event capture):
  - **Layer 1 (host-native dialog)** — the four execution roles' bash
    permission is escalated from a bare `allow` to a pattern object whose
    default stays `allow` (`"*": "allow"`; the T2.1 grant is preserved).
    The R6 env-command shapes a wildcard can express (`printenv*`, `env*`,
    `set`, `export -p`/`declare -p`/`typeset -p`, the PowerShell `env:`
    drive, `$env:`) and the R2 danger shapes (delete / `git push`/`commit` —
    bare no-arg shapes included / `curl`/`wget`/`Invoke-*Request` /
    `npm install`/`publish`/`pip install`/`winget`/`choco` /
    `taskkill`/`Stop-Process`/`kill`/`shutdown`/`format` /
    `chmod`/`takeown`/`icacls`) are declared `ask`.  The host evaluates
    compound commands per `;`/`&&`-style segment and approves the whole line
    through ONE dialog.  Shapes the grammar cannot express (embedded
    `${VAR}`/`$ALLCAPS`, `$(printenv)`, subshell/escaped/`time` heads,
    `VAR=… env`, split `declare -xp`, env-file paths, pathed dump heads
    like `/usr/bin/env`, and `cmd /c …` launcher heads) KEEP the code-level
    hard throw, as does the whole `tm_*` governed channel.
  - **Layer 2 (`src/approval-gate.ts`, one shared timer)** — watches the
    live host's `permission.asked` events (props carry NO `type` field;
    the tool name rides in `permission`, command segments in `patterns[]`,
    `metadata.command`, and the host's `always[]` generalization proposal —
    the legacy `permission.updated` spelling is also accepted); an
    unanswered governed request is auto-**rejected** via the SDK after
    `TM_ASK_TIMEOUT_MIN` (default 10).  The plugin NEVER self-allows — it
    only ever rejects.  `permission.replied` (which some builds deliver with
    ONLY `{ sessionID }`) cancels the WHOLE pending set of that session —
    an already-approved command can never get a second reject on a dead id.
    Not armed when `TM_ENV_PROTECT=off` or when the client has no
    permission-reply path — and while the gate cannot arm, the config hook
    omits the R6 env ask face entirely (no dead popups).
  - **Session-scoped deferral** — env reads are only passed through to the
    dialog in sessions REGISTERED as carrying the injected ask set: an
    exec-role user prompt (`message.updated` / `chat.message`) or an
    R6-env-classified `asked` event registers the session.  Stock
    build/plan sessions never register and keep the hard throw — closing
    the global-bypass hole the earlier `isArmed()` deferral had.  The
    deferral match is BYTE-EXACT against the injected config globs (no
    case/trim leniency), so a deferred command is guaranteed to pop the
    dialog under any host grammar at least as greedy as ours.
  - **Layer 3 (fallback)** — a failed auto-reject marks the gate degraded,
    so the R6 hook stops deferring and hard-throws env reads again; the
    event is audited `degraded`.  SDK failure detection covers the v1
    `throwOnError:false` `{ error }` envelope (a dead-id 4xx now really
    flips the gate), not just transport rejections.  Probe finding: the v1
    `input.client` exposes `postSessionIdPermissionsPermissionId` (reply)
    but has **no `permission.list` and no create-permission endpoint**
    (those are v2-only), so `tm_bash` rejections stay a hard block +
    guidance text pointing at the bash dialog rather than being upgraded to
    a popup.
  - Config: `TM_ASK_TIMEOUT_MIN` (minutes, default 10).  Audit stays
    privacy-safe (tool + coarse category + verdict only — never
    command/path/var text; out-of-vocabulary reply words are audited
    `degraded`, never silently `rejected`; a reply that carries no verdict
    cancels without inventing one).  ⚠️ Host caveat: choosing **"always"**
    in a dialog records a much BROADER generalization than the command
    (observed: approving `Get-ChildItem env:PATH` with "always" records
    `Get-ChildItem *` — every later `Get-ChildItem` run passes with no
    dialog).  Prefer **"once"**.  Tests: `test-envprotect.mjs` §7
    (real-host event shapes included), `test-default-agent.mjs` §6,
    `test-blackboard.mjs`.  The permission protocol was verified live on a
    1.18.29 `opencode serve` host via SSE capture; Desktop dialog rendering
    remains the one leg to eyeball in a real Desktop session.
- **`tm_ptc_run` M1 contract + aggregation skeleton (git-only, not yet
  published; NOT exposed to any agent until the M3 whitelist wiring)**: the
  foundation for program-mode batch orchestration — a model writes one async
  program that makes N governed `tm_*` calls in a single turn (no LLM round-
  trips during the run; only an aggregation summary returns to context).  This
  milestone lands the frozen contract only:
  - args schema — `program` (≤ `TM_PTC_MAX_PROGRAM_CHARS`, default 4000),
    `label` (≤ 80), and tighten-only `budgets` (`max_calls` / `max_errors` /
    `timeout_ms`) clamped against the `TM_PTC_*` ceilings (`TM_PTC_MAX_CALLS`
    20·1–200, `TM_PTC_MAX_ERRORS` 3·1–50, `TM_PTC_TIMEOUT_MS` 60000·5s–10min);
  - the `PtcEngine` seam + RPC message surface frozen for M2's worker engine,
    with `InlineSequentialEngine` (the direct bridge over the now-exported
    `buildPipelines`, `ctx` passed through untouched) as M1's only engine;
  - StepGate failure governance: error / call / time budgets stop the whole run
    without losing produced output, ≤1 retry on idempotent phases
    (client/execute/store) only, full error text persisted to composite step
    dirs `steps/sXXXX.kNN/`, structured `line` passthrough (T1.4 shape);
  - the five-state status enum (`ok | stopped-error-budget |
    stopped-call-budget | timeout | engine-error`) and the char-pinned
    aggregation summary (design §2 headers verbatim);
  - trajectory shapes (parent `call`/`finish` + child `call`/`result`/`error`
    with the `ptc` parent tag and composite step ids that pass the existing
    `REF_PATTERN` / `STEP_FILE`).
  Governance is reused, never forked: every bridged call runs the full `tm_*`
  pipeline (P2/P3/R6/threshold-offload/TTL), so PTC is not a bypass layer.  The
  program-source static pre-scan is written but deliberately NOT enabled (M2's
  sandbox needs it).  Design:
  `.git/opencode-team/20260907-192627/ptc-run/02-architect-ptc-run-design.md`.
  Tests: `test-tm-tools.mjs` §9.  P1 probe (`node:worker_threads` in the host):
  proven fully-available under Node 24; the live 1.18.x host leg (Bun 1.3.14)
  could not be measured in an offline sandbox — M2 keeps `TM_PTC_ENGINE=auto`
  (worker→inline degrade) and must re-probe on a networked / Desktop host.
- **`tm_ptc_run` M2 engine (git-only, not yet published)**: the sandbox
  layer that actually runs PTC programs.  Three engines behind the same
  `PtcEngine` seam (`PtcEngine.run(program, bridge, signal)`):
  - **WorkerEngine** (primary): runs the program in a dedicated
    `worker_threads.Worker` with `env:{}` (process.env emptied),
    `resourceLimits`, and `terminate()` for hard wall-clock timeout kills.
    Bootstrap source is a build-time string constant (zero runtime file IO,
    zero new deps, passes tsc).  MessagePort RPC carries the M1-frozen
    `PtcRpcRequest/Response/Abort` surface; the driver-side StepGate and
    gate-wrapped bridge are unchanged.  Probe (P1, %TEMP%): ALL-GREEN on
    Node 24/win32 — eval bootstrap, postMessage bidirectional, terminate
    (9 ms), resourceLimits, env:{} all verified.
  - **InlineVmEngine** (fallback): runs the program inside `node:vm` via
    `vm.compileFunction` with a 30-second compile timeout that kills
    synchronous busy-loops.  Await-gap residual (design §3) is documented
    and accepted for the fallback; the primary worker engine does not share
    this limitation (`worker.terminate()` is wall-clock).
  - **InlineSequentialEngine** (M1 legacy, test-only): kept for backward
    compatibility with M1 tests that pass an explicit engine override.
  - `TM_PTC_ENGINE=auto|worker|inline`: auto tries WorkerEngine first; on
    any engine-error (construction or runtime) → degrades to InlineVmEngine
    and marks `degraded-engine` in the summary; `worker` forces the worker
    (engine-error on failure); `inline` forces the vm engine.
  - **Static pre-scan** (`staticPscan`) is now wired as the FIRST gate
    in both `runPtc` and `buildPtcRunTool.execute` — programs containing
    `require|import|process|globalThis|Deno|Bun|fs|net|child_process` are
    rejected before any engine runs (status=engine-error, phase=args, no
    budget burned).  Auxiliary guard, not a security boundary (design §3).
  - `buildPtcRunTool` now accepts `nextStepId: () => string` (generates a
    fresh parent step ID per call) instead of the fixed `parentStepId`
    string — multiple PTC calls no longer collide on the same step dir.
- **`tm_ptc_run` M3 role access (git-only, not yet published)**: the tool
  is now registered in the `tool` segment (five-tool set: tm_read, tm_grep,
  tm_bash, tm_fetch, tm_ptc_run).  Whitelist matrix per design §3/§10:
  - **implementer / tester / architect / reviewer / researcher**: `allow`
    (explicit key overrides the `tm_*` wildcard).
  - **team**: `deny` (the lead orchestrates, it does not run batch programs
    itself; the explicit `deny` overrides the `tm_*` wildcard).
  - Tests: `test-default-agent.mjs` §6 (explicit > wildcard priority),
    `test-tm-tools.mjs` §9i (registered in tool segment, five-tool set).
  - `createTmTools` builds `tm_ptc_run` alongside the four governed tools
    using a separate `buildPipelines` instance (governance reused verbatim;
    store handles any step-id overlap via tool-name-prefixed files).

### Changed
- **Agent tool whitelists (Phase 2 / T2.1, G2 ruling "方案甲")**: all six
  agents now carry an explicit tool whitelist in their permission block,
  using the T0.4③-verified probe shape (a "deny" permission removes the
  built-in from the model's tool surface entirely — zero bypass, zero
  hallucinated calls).  Every whitelist = the four governed `tm_*` tools
  plus per-agent grants: team `task`+`write`; architect / reviewer `task`;
  implementer / tester `edit`+`write`; researcher tm_* only (4 tools — an
  intentional cut below the 5-7 band: pure local research).  glob/list are
  excluded per G2 (file enumeration goes through `tm_bash`); webfetch /
  websearch are excluded network-wide (P5), which also removes
  researcher's dangling `websearch: allow` (T0.3).  The R6 env-protection
  hook aliases onto `tm_*` unchanged, so the anti-backdoor chain is not
  weakened.  Assertions in `test-default-agent.mjs` (§6) and
  `test-blackboard.mjs`.

## [1.5.1] - 2026-09-08

### Changed
- The npm package now also ships `README.zh-CN.md` (the `files` field had
  omitted it; the bilingual README pair is repo convention).

### Added
- **JIT layer-2 tools (T1.2 + T1.3 + T1.4)**: the plugin now statically
  registers four governed tools next to the built-ins (verified loader shape:
  `server()` hooks gain a `tool` segment; agents whitelist untouched — Phase 2):
  - `tm_read` / `tm_grep` / `tm_bash` — governed passthroughs of the built-in
    read / ripgrep-index / bash capabilities with threshold offload: results
    up to `TM_OFFLOAD_THRESHOLD` tokens (default 2000, chars/4 estimate; the
    estimate == threshold boundary ALSO offloads) return inline, larger
    payloads are written to a run store and answered with a handle
    `{offloaded, ref, access_token, expire_at, tokens, preview}` whose
    content-aware preview (JSON keys / CSV header+rows / log stats with
    ERROR×N counts and path:line clues / code signature list / binary
    not-previewable) is hard-capped at `TM_PREVIEW_MAX_TOKENS` (default 80
    tokens) and always embeds retrieval clues plus a fetch-first hint;
  - `tm_fetch` — paged retrieval of offloaded payloads (`ref` +
    `access_token` + `offset`/`limit` capped at `TM_FETCH_MAX_LINES` (default
    2000), or `mode:"structure"` for a ~100-token TOC / key-tree /
    error-line map).  Handles are run-scoped: `access_token` =
    HMAC-SHA256(process-start random key, run_id), `expire_at` aligned with
    `TM_BLACKBOARD_TTL` (default 7 days); foreign-run, tampered or expired
    handles are rejected with "payload cleared or run mismatch — rerun the
    original tool";
  - R1 permission pipeline: P2 path scope for reads (project root + run
    store + trajectory dirs, `..`-escape proof) and a P3 command-level
    read-only allowlist for `tm_bash` (ls/cat/head/tail/grep/rg/find/awk/
    sort/uniq/wc/cut/dir/Get-Content/Get-ChildItem/Select-String/
    Measure-Object, extendable via `TM_BASH_READONLY_ALLOWED`) with
    write/hang-escape hardening (output redirection, `find -delete/-exec`,
    `tail -f`, `awk system()`, `rg --pre` all rejected);
  - **R6 anti-backdoor reuse (HUMAN-approved design)**: tm_read / tm_grep /
    tm_bash run the SAME envprotect matchers inside their own pipelines
    (env-file paths, env dumps), and the R6 `tool.execute.before` hook now
    aliases `tm_*` onto `read`/`grep`/`bash` — two layers, one source; R6
    mode `off` disables both.  The built-in bash interception is unchanged;
  - structured errors (`{error: {tool, phase, message, line?}}`) with
    best-effort line extraction and ANSI/empty-line noise stripping, plus a
    degradation rule: an offload (store) failure returns truncated content
    with a warning instead of failing the task;
  - run store `TM_BLACKBOARD_DIR` (default `.blackboard/`):
    `runs/{run_id}/steps/{step_id}/{seq:03d}-{tool}.md` + `index.jsonl`
    appends; trajectory `TM_TRAJECTORY_DIR` (default `.trajectory/`):
    `runs/{run_id}/steps.jsonl` strictly append-only (`usage.jsonl` path
    reserved for T2.2); startup-only TTL sweep reclaims run dirs past
    `TM_BLACKBOARD_TTL`.  Assertions in the new `test-tm-tools.mjs` (now
    part of `npm test`).
- **R6 environment-variable read protection (privacy red line)**: Team mode
  now installs a code-level `tool.execute.before` hook that intercepts the
  model's env-var read paths regardless of prompt compliance (blocking
  verified live on opencode 1.18.29):
  - bash/PowerShell env commands: standalone `env`, `printenv`, bare `set`
    (sh context only — PowerShell `Set-*` cmdlets never matched),
    `declare -p`, and `env:` drive access (`Get-ChildItem`/`gci`/`dir`/
    `Get-Item`/`gi`/`Get-Content`/`gc`/`cat`/`type`);
  - `$env:` expansion (PowerShell), plus — in strict mode — `${VAR}` and
    `$ALLCAPS_VAR` expansion;
  - env-file paths (`.env`, `.env.*`, `*.env`, `.bashrc`, `.bash_profile`,
    `.profile`, `.zshrc`, `.zprofile`, `.zshenv`) across path-class args of
    read/grep/glob/list (`filePath`/`path`/`pattern`/`include`), and env
    file references inside bash commands.
  Blocked calls fail with a fixed structured message pointing the model at
  HUMAN, tagged with the pattern category (`bash-env-command`,
  `bash-env-expansion`, `env-file-path`, `extra-deny`). Every interception
  is audit-logged via `client.app.log()` (level `warn`, service
  `team-mode-env-protect`) recording ONLY the tool name and category —
  never command text, paths, or values, so the audit trail cannot become a
  secret aggregation point.
  Configuration: `TM_ENV_PROTECT` = `strict` (default; unknown values fail
  closed) / `standard` (explicit env commands + env files, no `$VAR`
  expansion blocking) / `off` (hook installed, everything passes); user
  extra deny-regexes via `TM_ENV_PROTECT_EXTRA_DENY` (semicolon-separated,
  effective in every non-off mode). Assertions in the new
  `test-envprotect.mjs` (now part of `npm test`).

### Added
### Fixed
- **Installer scripts hardened** (`scripts/install.sh` /
  `scripts/install.ps1`; shared embedded-Node core is now string- and
  comment-aware): the old bracket-counting + naive `needsComma` splice could
  corrupt configs in two reachable cases — an empty plugin array
  (`"plugin": []` gained a leading comma → invalid JSON) and a trailing
  `//` comment inside the array (the comma landed after the comment →
  missing separator). Nested tuple entries, trailing commas and block
  comments now scan correctly; re-runs are idempotent; a config without a
  plugin array fails clean (exit 1, file untouched). The scripts also fall
  back to `opencode.json` when only that file exists (previously they would
  create a stray `opencode.jsonc` next to it). Verified by a sandbox
  harness: 8/8 fixture cases, sh/ps cores byte-identical.

## [1.5.0]

- Install-script fix release: embedded Node.js config patching, plugin
  appended at array end (no functional plugin changes).

## [1.4.9] — 2026-09-06

### Added
### Fixed
- **Install scripts pin actual version**: `install.sh` and `install.ps1` now
  resolve the real latest version from the npm registry (`npm view`) and
  write `@te-river/opencode-team-mode@1.4.9` into `opencode.json(c)` instead
  of `@latest` — users can now see their installed version in the OpenCode
  Desktop plugin page.

## [1.4.8] — 2026-09-06

### Added
- **Project AGENTS.md**: the repo now ships its own AGENTS.md covering
  structure, commands, code conventions, prompt design principles, and
  development rules — so future agent sessions on this project get
  project-specific guidance out of the box.
- **Docs sync (CHANGELOG + AGENTS.md)**: delivered changes append a
  CHANGELOG.md entry when the file exists, and update AGENTS.md in place
  when a change alters what it records (build/test commands, conventions,
  project structure, agent instructions); either file is offered for
  creation when missing, and both are skipped when the user opted out.

### Changed
- **Approval gate threshold lowered from ≥3 to ≥2 planned sub-agent
  dispatches**: a two-dispatch pipeline now also presents a plan and waits
  for approval; only single-dispatch / direct-edit work runs without the
  gate. Anti-splitting (<2-dispatch sub-tasks) and mid-run upgrade (2nd
  dispatch) rules renumbered to match.
- **README/AGENTS.md reading deduplicated against the host**: opencode
  injects AGENTS.md/CLAUDE.md into context, so the lead reads the README
  itself (the host does not inject it) but uses the already-injected
  AGENTS.md/CLAUDE.md copy, opening the file only when genuinely absent;
  specialists never re-open these docs — conventions arrive distilled in
  their dispatches.

## [1.4.7] — 2026-09-04

The "subtraction" release: deterministic routing replaces free-form
scheduling deliberation, a structured reply skeleton replaces the mandatory
file blackboard, a count-based approval gate puts the user back in the loop,
verification returns to static checks, and review depth adapts to risk.
Tuned from a production run log that showed 80% of the effort going to
management and synchronization instead of problem-solving.

### Added — Team Lead
- **Deterministic routing table**: the lead picks a fixed pipeline row by
  task shape (question / docs-only / product change / multi-module feature /
  unknown external tech). Pipelines have FIXED minimums — a product change
  routed below 3 dispatches is a routing bug; splitting one request into
  sub-3-dispatch pieces to dodge the gate is a protocol violation.
- **Approval gate (count-based)**: ≥3 planned dispatches → research, present
  a ≤30-line plan, END TURN, and wait for user approval before executing
  anything. 0-2 dispatches run with a 1-2 line notice. Mid-run growth to a
  third dispatch pauses for approval. Pre-authorized sessions skip the gate.
- **Uncertainty policy**: blocking questions are batched into ONE message
  and asked immediately (never drip-fed, never guessed); non-blocking ones
  become plan assumptions.
- **No-ceremony fast path**: a root cause the lead has already verified
  (file:line evidence) goes straight to the implementer as a fix spec —
  no investigation dispatches to re-derive known answers.
- **Brevity discipline**: route selection is a table lookup; user-visible
  planning text stays ≤5 lines.
- **Reply-skeleton enforcement**: specialist replies must start with
  `STATUS: / CHANGES: / FINDINGS: / EVIDENCE: / HANDOFF:`; a missing
  skeleton is a PROTOCOL_VIOLATION → one re-dispatch with the skeleton
  inline → then downgrade and report.
- **Anti-drift tightening**: direct lead edits are now limited to
  non-product text (≤10 lines); product behavior changes are always
  dispatched.

### Changed
- **Blackboard demoted to hybrid**: the reply skeleton is the primary
  transport (≤50 lines inline, zero file I/O); board files exist only for
  oversized deliverables; `MANIFEST.md` is gone (the lead's todo list is its
  state memory); the `Reads:`/`Write to:` per-dispatch manifest requirement
  is dropped. The TTL sweeper (unchanged code) remains the sole cleanup path.
- **Adaptive review replaces fixed Ultra Review**: default is ONE reviewer
  dispatch (correctness); three parallel dimensions (completeness /
  correctness / impact) only for high-risk profiles — auth/security surface,
  cross-module data contracts, public APIs across ≥3 files.
- **Tester verifies statically**: build + typecheck + static analysis +
  API/unit tests. The UI verification mode is removed; improvised browser
  automation (headless screenshots, DOM stubs) is explicitly banned;
  user-visible frontend changes end with `UI NOT VERIFIED: <what needs
  manual checking>` unless the project already ships real browser-test
  tooling.
- **Anti-transcription rule (kept, relocated)**: specialists never hand full
  deliverables back for the lead to transcribe; the `BLACKBOARD WRITE
  FAILED` fallback is now owned by the lead.
- All six agents run at `temperature: 0.2` for format discipline.
- `/team-run` template mirrors the new workflow (routing, approval gate,
  skeleton relay, adaptive review, static verification, changelog step).
- `test-blackboard.mjs` prompt assertions updated to pin the v1.4.7
  contract (TTL sweeper tests unchanged).

## [1.4.6] — 2026-09-03

Orchestration upgrade: hard pipeline gates, three-dimensional parallel
review, evidence standards, and blackboard contract discipline — tuned to
keep the lead coordinating instead of drifting into hand execution.

### Added — Team Lead
- **Pipeline gates (hard ordering)**: research gates planning; design gates
  code; code gates verify; verify gates review; UI verification gates done
  on user-visible frontend changes; all gates the final report; batch
  independent dispatches in one round; scale/skip phases with a one-line
  rationale.
- **Ultra Review**: every non-trivial change gets EXACTLY 3 parallel
  reviewer dispatches, one dimension each (completeness / correctness /
  impact, mutually ignored), merged by the lead into one severity-grouped
  report before the feedback loop. Trivial changes may skip with a stated
  reason.
- **Evidence standard**: "done / fixed / passed" claims without verifiable
  evidence (command output, logs, diffs, screenshots) are rejected — for
  sub-agents and the lead alike.
- **Discovery gate**: external CLI/API/runtime usage must be verified
  (`--help`, docs, versions) before any implementation dispatch that
  touches it.
- **Verbatim contracts**: when parallel implementers interoperate, the
  exact data contract is written once and pasted verbatim into every
  affected dispatch (mismatches are the #1 source of integration bugs).
- **README-first**: the lead reads the project's README (plus
  AGENTS.md/CLAUDE.md) before anything else and restates binding
  conventions in dispatches.
- **CHANGELOG maintenance**: delivered changes append an entry to the
  project's CHANGELOG.md (Keep-a-Changelog style) when one exists; the
  lead offers to create one when it doesn't.
- **Research perspectives**: 2+ researchers on the same codebase get
  distinct lenses (simplicity & maintainability / minimal-change risk /
  performance & runtime correctness) with file:line evidence required.

### Changed
- **Reviewer** is now a single-dimension reviewer: each dispatch reviews
  exactly one dimension (completeness / correctness / impact) with a
  per-dimension checklist; standalone use without a dimension defaults to
  correctness and says so. Severity scale, verdict lines, blackboard
  protocol and single-dimension re-review retained.
- **Tester** gained a UI verification mode: user-visible frontend changes
  are verified against the real page/flow with screenshot + console
  evidence; when no browser tooling exists the report ends with
  `UI NOT VERIFIED: <what needs manual checking>` instead of pretending.
- All specialists gained a shared **Evidence rule** (no narrative-only
  completions) and a **Project conventions** rule (README/AGENTS.md
  conventions in Reads outrank defaults).
- `/team-run` template mirrors the new workflow (README-first, gates,
  Ultra Review, changelog step); `/team-review` template selects the
  dimension with a correctness default.

### Added
### Fixed
- **Implementer fix-mode contradiction resolved:** the fix-mode instruction
  said "append to the same file" while the blackboard guarantee forbids
  appending to existing artifacts (frozen writes). Fix mode now writes a
  NEW round-suffixed file (`02-implementer-auth-r2.md`), consistent with
  the ownership model; the lead's MANIFEST.md is explicitly documented as
  the one artifact updated in place.

## [1.4.5] — 2026-08-28
- Team-as-default restored as shipped behavior: opt-OUT again
  (`defaultAgent: false` releases the slot); picker order is team, build,
  plan by default; mutual exclusion with "Team below Plan" documented both
  ways; test matrices rewritten for the `!== false` gate.

## [1.4.4] — 2026-08-27
- Shipped the working-label-1.5.0 train under the next patch slot:
  opt-in default-agent promotion (`{"defaultAgent": true}`), TTL sweeper as
  the sole board reclamation path, session-partitioned boards
  (`root/<session-key>/<task-slug>/`) with two-level sweep, team-lead
  anti-drift guardrails.

## [1.4.3] — 2026-08-2x
- Blackboard ownership model: per-agent topic files, frozen writes with
  round-suffixed revisions, ~100-line split guideline; lead-issued
  `Reads:`/`Write to:` dispatch manifest; `MANIFEST.md` Current-state
  header; triage Step-0 (question ≠ work order, propose-and-wait);
  user-stated boundaries outrank all rules.

## [1.4.1] — 2026-08-1x
- Renamed orchestrator agent `team-lead` → `team` (matches build/plan
  naming style); prompts, command binding, docs, installers, tests updated.

## [1.4.0] — 2026-08-1x
- Fixed loader contract to the ACTUAL v1 shape used by OpenCode Desktop
  1.18.x (verified by dissecting the shipped binary).

## [1.3.0] — 2026-08-1x
- Fixed Desktop 1.18.x loading (three compounding bugs in the plugin
  manifest/loader path).

## [1.2.1] — 2026-08-1x
- Specialists can write the blackboard themselves — removed the
  verbatim-transcription escape hatch.

## [1.2.0] — 2026-08-1x
- Shared blackboard coordination (file ownership, manifests) + prompt
  hardening.

## [1.0.x–1.1.x] — 2026-08
- Initial plugin: 6 agents (team / architect / implementer / reviewer /
  tester / researcher) + 6 slash commands, v2 plugin API migration,
  Chinese README, scoped package rename.

### Added
### Fixed
- **Preview could HANG on huge single-line payloads (O(n²) regex)**: the
  path:line ref collector ran a global regex whose `(?:X+[\/])*` group
  backtracks char-by-char at every scan position — measured 100K chars ≈
  23 s, 200K ≈ 127 s, a 2.5 MB minified-JS/JSON page = effectively forever
  (caught by the new tm_webfetch no-body regression test).  collectPathLineRefs
  is now a bounded LINEAR scan (colon-anchored indexOf + local validation,
  240-char path window, 5000-colon probe budget) — 2.5 MB preview now takes
  ~11 ms
- **PTC: no retry past the deadline** — a retryable-phase failure arriving
  at the wall-clock boundary no longer buys extra time (pinned in test-tm-tools §9e); the retry still rides the same call-budget unit
- **tm_memory forget: slug-collision guard** — deletion now validates the
  file's frontmatter title before removing it, so two different titles that
  slug-identically ("API Rate Limits" / "API rate-limits") can no longer
  delete each other (pinned in test-tm-tools §6n)
- **tm_webfetch: the text()-only fallback response path now honors the 2 MB
  cap** (post-read truncation when the host response has no streaming body)
- **tm_search arg errors use phase=args** (missing query / unknown engine
  were mis-filed as permission)
- **tm_bash works on the Desktop sidecar (P0)**: the shell bridge assumed
  the host $ (Bun shell) — but the 1.18.30 desktop runs the plugin in a
  worker on Electron's Node where neither input.$ nor Bun globals exist,
  so every tm_bash / PTC tm.bash call died with 「宿主 shell 桥（$）不可用」
  (caught in a real session transcript).  runShellCommand now falls back
  to spawning the platform shell directly (PowerShell on win32 / bash
  elsewhere) AFTER the $ shapes fail — P3/R6 governance still classifies
  the command first, and a thrown shell error still rethrows (preserving
  line extraction)
- **README: plugin updates are manual** — documented the true semantics
  (OpenCode caches plugins by spec string and never re-resolves @latest;
  upstream issues #25293 / #10546 / #21609) and the update recipe
- **Global memories now actually global**: the tm_memory `global` scope
  wrote into the CURRENT repo's .git store — per-project despite the
  label.  Global memories now live at `~/.opencode-team/memories/global`
  (TM_MEMORY_GLOBAL_DIR override, isolated from any repo) and follow the
  user across projects; the `project` scope is unchanged (asserted in
  test-tm-tools §6n)
