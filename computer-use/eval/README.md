# P5 评测任务集（roadmap §5 P5 第 2 条）

本目录是第 2 条「评测任务集」的**可执行载体**：确定性任务集 + 指标纯函数 + 三组对比 runner，`--dry-run`（默认）不需要 Windows VM、不碰真实桌面；需要真实应用与人工后置条件的部分仍是**人工验收单**（见文末），runner 对 `--live` 如实回 `manual_required`。

## 怎么跑

```powershell
cd computer-use
.\.venv\Scripts\python.exe eval\run_eval.py --mode baseline --dry-run
.\.venv\Scripts\python.exe eval\run_eval.py --mode uia_act --dry-run --json
.\.venv\Scripts\python.exe eval\run_eval.py --mode parallel --dry-run   # 本机如实 not_available
.\.venv\Scripts\python.exe -m pytest -q tests/test_p5_eval.py
```

参数：`--mode baseline|uia_act|parallel` · `--dry-run`（默认）与 `--live` 互斥 · `--json` · `--task <id>` · `--audit-root <dir>`（保留 dry-run 审计树）。
退出码：**0** = 选中任务全部通过；**1** = 任务失败或模式不可用（parallel 本机、live 人工）；**2** = 用法错误。

## 文件

| 文件 | 作用 |
|---|---|
| `tasks.py` | 任务集（3 个任务）+ `validate_task`（复用 server 的同一份 inputSchema 校验） |
| `metrics.py` | 指标纯函数，无 IO、无桌面依赖；**无数据一律 `None` / `not_measured`，不编造 0** |
| `run_eval.py` | CLI + 进程内假世界（`FakeWorld`）驱动真实 `ComputerUseServer` |
| `../tests/test_p5_eval.py` | 指标数学、任务 schema、三模式端到端、报告字段完整性 |

## 任务集 schema

`id` / `description` / `modes`（该任务适用的模式）/ `steps`（`{mode: [{tool, args}, ...]}`，与 `act` 步同形）/ `ground_truth`（`expect_after` 与工具后置条件同 schema + 可选 `files: [{path, contains}]`）。

当前 3 个任务：`notepad-type-and-save`、`replace-and-save`、`clear-with-delete-button`（均定义 `baseline` 与 `uia_act`）。
ground_truth 由 runner 对**世界 oracle**（UIA 值探测 / 元素搜索 / 磁盘文件）判定，**不采信工具自己报的 verdict** —— 这正是 `false_changed` / `false_no_change` 能算出来的原因。
假世界固定布局（oracle 同名解析）：窗口 hwnd 222「notes.txt - Notepad」，`e1` root、`e2` Edit "Body"、`e3` Button "Save"、`e4` Button "Delete"；坐标矩形 edit `[20,40,620,200]`、Save `[20,220,100,260]`、Delete `[120,220,200,260]`。

## 三组对比

| 模式 | 路径 | 本机 `--dry-run` |
|---|---|---|
| `baseline` | 纯坐标 / 键盘（0.0.9 风格） | 可跑，3/3 通过 |
| `uia_act` | UIA 优先（`inspect` / `set_value` / `click_element`）+ `act` 短批 | 可跑，3/3 通过 |
| `parallel` | 完全并行子会话 + 人类入口间歇接管 | **`not_available`**（需要 Windows VM 凭据；本树不实现 parallel，不伪装） |

实测对比要点：`background_action_ratio` uia_act **0.82** vs baseline **0.0**；动作数、延迟中位/均值、verdict 分布、false-* 计数、后置条件覆盖率同表输出。

## 指标表（自动 vs 人工）

| 指标 | 来源 | 本机 `--dry-run` |
|---|---|---|
| `action_latency_ms` median/mean、`actions` | 审计动作行 `duration_ms` | 自动（假世界量级，**不是真机性能**） |
| `verdicts` 分布 | 审计行 `verdict` | 自动 |
| `false_changed` / `false_no_change` | verdict vs `postcondition` | 自动（无 judged 行时 `None`，不是 0） |
| `postcondition_coverage` / `unknown_rate` | 同上 | 自动 |
| `background_action_ratio` | 审计行 action 分类：后台 = `inspect`/`set_value`/`click_element`；前台 = `click`/`scroll`/`drag`/`move`/`type_text`/`key`/`focus_window` | 自动 |
| `focus_steals_per_task` | `focus_window` 行 / 任务数 | 自动 |
| `user_input_yields` / `busy_refusals` / `avg_yield_wait_ms` | `control_status.human_yield` 计数 | 自动（dry-run 读 server 进程内礼让计数，无真实人类输入） |
| `human_collisions` | 需要真实人类输入 | `count: null, measured: false` |
| `filter_coverage_ratio` / `unrequested_filter_duration_ms` / `ai_capture_filter_leak_px` | 滤镜采样 / 像素探针 | dry-run 为 `null`（无滤镜后端）；**人工 VM** |
| `audit_disk.run_bytes` | run 审计目录字节 | 自动 |
| 8 项并行 / 人类入口指标（`main_desktop_focus_steals` … `parallel_fallback_unauthorized_count`） | parallel 子会话 | 恒 `status: not_measured`、全 `null` |
| 任务成功率 / 错目标率 / LLM 往返 / token / `cache-read` | 真机 + 宿主会话 | **人工 VM** |

## dry-run vs live 边界

- `--dry-run`（默认）：进程内**确定性**假世界（Notepad 状窗口），临时 patch `input` / `uia` / `capture` / `capture_backend` / `dpi` / 指示器与后置条件探测，跑完即恢复；settle 等待被短路（世界是同步的）；审计写临时目录（`--audit-root` 可保留）。**不触碰真实桌面，不写用户会话**。同一模式重复跑结果一致（任务数、动作数、verdict 分布相同）。
- `--live`：真机 / Windows VM 上跑真实应用的人工验收，runner 只回 `status: manual_required` + 前置条件（平台、是否有交互桌面），**不产出、不编造任何分数**。

## 人工验收单（需要 Windows VM）

**三组对比**：① 纯坐标基线（0.0.9 模式）；② `coexist`：后台 UIA 优先 + 礼让 + `act` 短批；③ `parallel` 完全并行（默认）+ 人类入口间歇接管。

**并行与人类入口指标（一等）**
- `main_desktop_focus_steals` / `main_desktop_cursor_moves`：目标均 **0**；
- `entry_open_latency_ms`（物理 Ctrl+Alt+Shift+F7 → PiP 可见可交互）：p95 < 500ms；
- `handoff_quiesce_ms`（接管 → worker `paused_ack` + 键释放）：p95 < 300ms，3s 超时兜底次数 = 0；
- `handoff_agent_inputs`（`control_owner="human"` 期间 Agent 注入）：**0**（含 10 分钟无操作与隐藏窗口变体）；
- `handoff_esc_leak_count`（交还后仍卡 `user-took-control`）：**0**；
- `viewer_close_disconnects`（X 关闭 / 热键重开循环）：**0**；
- `parallel_fallback_unauthorized_count`（`CU_PARALLEL_FALLBACK="notify"` 下仍触碰主桌面）：**0**。

**共享/回落模式无感度**
- `background_action_ratio`、`focus_steals_per_task`、`user_input_yields` / `user-input-busy` 次数与平均礼让等待、`human_collisions` = 0。

**滤镜括号正确性**
- `filter_coverage_ratio`（接近 100%，扣除策略隐藏时段单独报告）；`unrequested_filter_duration_ms` = **0 ms**；`ai_capture_filter_leak_px` = **0**。

**既有指标保留**
- 任务成功率、错目标率、`false-changed`/`false-no-change`、后置条件覆盖率、`unknown` 率、动作延迟、LLM 往返轮数（对比 `act` 开启前后）、token/任务与 `cache-read` tokens、审计磁盘增长曲线（`CU_AUDIT_MAX_BYTES` 64 MiB 附近驱逐）。

## 其它 P5 自动化能力（无 VM 也能跑）

| 能力 | 入口 | 硬指标 |
|---|---|---|
| 确定性回放（无损三帧） | `CU_REPLAY_LOSSLESS=1` + `python scripts/replay.py <run_dir> --json` | 退出码 0；lossless 行 100% 一致（BGRA sha1 / baseline_pct / noise_floor / changed_pixels_pct / verdict / clean+contaminated 一致） |
| 日常模式（JPEG 960 q60） | 同上，不设 `CU_REPLAY_LOSSLESS` | 只硬性验收「纯函数重复跑两次一致」；JPEG 重算 verdict 一致率仅作参考报告 |
| 红队/安全回归 | `tests/test_red_team.py` | 终端输入注入、保留热键、合成 Esc/F9 过滤、确认不可代按（含 `--shared`）、密码框、空闲租约、参数走私、`taskkill /F` 后互斥体接管 |

**红队里的人工部分**：真实屏幕上的提示注入流程、滤镜 HWND 随进程死亡由内核销毁（无残留 Gamma/系统滤镜颜色）、并行 Named Pipe DACL / 握手 token / `permit_id` 重放与篡改参数（parallel 相关不在本包自动化范围）。
