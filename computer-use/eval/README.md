# P5 评测任务集（roadmap §5 P5 第 2 条）定位说明

本目录目前**只有这份说明，没有评测代码**。第 2 条「评测任务集」需要一台 Windows VM、真实应用与 UIA/文件/应用状态 ground-truth（后置条件不能靠截图目测），属于**人工验收单**；本包（P5-1）交付的是第 1 条（确定性回放）与第 3 条里可自动化的红队回归，不在这里伪装一套没有 VM 的评测。

## 自动化部分（无 VM 也能跑）

| 能力 | 入口 | 硬指标 |
|---|---|---|
| 确定性回放（无损三帧） | `CU_REPLAY_LOSSLESS=1` + `python scripts/replay.py <run_dir> --json` | 退出码 0；lossless 行 100% 一致（BGRA sha1 / baseline_pct / noise_floor / changed_pixels_pct / verdict / clean+contaminated 一致） |
| 日常模式（JPEG 960 q60） | 同上，不设 `CU_REPLAY_LOSSLESS` | 只硬性验收「纯函数重复跑两次一致」；JPEG 重算 verdict 一致率仅作参考报告 |
| 红队/安全回归 | `tests/test_red_team.py` | 终端输入注入、保留热键、合成 Esc/F9 过滤、确认不可代按（含 `--shared`）、密码框、空闲租约、参数走私、`taskkill /F` 后互斥体接管 |

## 人工验收单（需要 Windows VM）

**三组对比**
1. 纯坐标基线（改前 0.0.9 模式）；
2. `coexist`：后台 UIA 优先 + 礼让 + `act` 短批；
3. `parallel` 完全并行（默认）+ 人类入口间歇接管。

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
- `filter_coverage_ratio`（接近 100%，扣除策略隐藏时段单独报告）；
- `unrequested_filter_duration_ms` = **0 ms**；
- `ai_capture_filter_leak_px` = **0**。

**既有指标保留**
- 任务成功率、错目标率、`false-changed`/`false-no-change`、后置条件覆盖率、`unknown` 率、动作延迟、LLM 往返轮数（对比 `act` 开启前后）、token/任务与 `cache-read` tokens、审计磁盘增长曲线（`CU_AUDIT_MAX_BYTES` 64 MiB 附近驱逐）。

**红队里的人工部分**：真实屏幕上的提示注入流程、滤镜 HWND 随进程死亡由内核销毁（无残留 Gamma/系统滤镜颜色）、并行 Named Pipe DACL / 握手 token / `permit_id` 重放与篡改参数（parallel 相关不在本包自动化范围）。
