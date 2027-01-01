# OpenCode TeamMode

**[English](./README.md)** | **[中文](./README.zh-CN.md)**

[![npm version](https://img.shields.io/npm/v/@te-river/opencode-team-mode.svg)](https://www.npmjs.com/package/@te-river/opencode-team-mode)
[![npm downloads](https://img.shields.io/npm/dm/@te-river/opencode-team-mode.svg)](https://www.npmjs.com/package/@te-river/opencode-team-mode)
[![license](https://img.shields.io/npm/l/@te-river/opencode-team-mode.svg)](./LICENSE)

> 🤝 **你的 OpenCode 刚刚招了一个团队。** 主脑（Lead）、架构师、实现者、评审、测试、研究员，外加一个**只在装了桌面控制 MCP 时才出动**的 ComputerUser，以及负责发散思考、先开题再收敛的 **Brainstorm**——八个角色，配上受治理的工具、结构化交接和「先出计划、等你批准」的门禁。一个插件，没有文件要拷。

> 💡 **建议在中大型项目里用。** 审批门禁、上下文卸载、工具白名单这层治理，在代码库有真实体量时是资产；在两三个文件的小脚本和一次性问答上，它主要是开销。把团队用在该用的地方。

---

## 📑 目录

- [太长不看](#太长不看)
- [为什么是 TeamMode？](#-为什么是-teammode)
- [快速开始](#-快速开始)
- [团队阵容](#-团队阵容)
- [1.9.8 新增](#-198-新增)
- [团队怎么运作](#-团队怎么运作)
- [工具](#-工具)
- [可选：计算机使用（真实桌面）](#-可选计算机使用真实桌面)
- [治理与安全](#-治理与安全)
- [配置](#️-配置)
- [故障排查](#-故障排查)
- [卸载](#️-卸载)
- [许可](#-许可)

---

## 太长不看

**最短路径，不用 agent。** `<pkg>` = 已安装的那份 `~/.config/opencode/node_modules/@te-river/opencode-team-mode`（Windows `%USERPROFILE%\.config\opencode\node_modules\…`）；键名是 **`plugins`**，宿主启动时自己装包——不用先 `npm install`。

```bash
opencode plugin add "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs   # 8 角色 + 6 命令
opencode service restart               # 不要用 `opencode reload`（#57719）；再写 "default_agent": "Team"（见下面第二步）
```

更新就是同样三条命令，把 `plugin add` 换成 `plugin update`；只有 CHANGELOG 说提示词或权限三元组有变时，才重跑生成器：

```bash
opencode plugin update "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs   # 仅当提示词 / 三元组有变
opencode service restart
```

验证不创建会话（绝不跑 `opencode run`）：`opencode plugin list --builtin`（本地已安装的副本）、`opencode plugin check "@te-river/opencode-team-mode@latest"`（配置解析到哪一版——用配置原串，不是裸包名）、boot 日志里的 `loading plugin … entrypoint=` 行与 `v2-boot` 行（`tools_registered: 9`）、以及重跑生成器会回收旧版本生成的 `skills/team-*` 目录（带我们 marker 的才会删，用户自己的技能保留）。`plugin update` 打印的 `No plugin updates available` / `Transport: timed out` **不算失败**——判据是 `--builtin` 列表加缓存目录。

> **懒人路径：** 把下面这段话粘给任意编码 agent，让它替你装：
>
> ```text
> 安装 OpenCode 插件 @te-river/opencode-team-mode：本包**只支持 OpenCode 2.x**——1.18.x 人格已在 1.7.0 线里整体移除。
> 按 https://raw.githubusercontent.com/Te-River/Opencode-TeamMode/main/docs/installation-v2.md 操作
> （2.x 的插件其实能在 setup 里注册 agent，但本包仍以生成的角色/命令文件为准——权限矩阵只有写在文件里才是显式的，而 runtime 注册能否活过配置目录合并尚未验证——所以那份指南里的生成步骤不能省）。然后跑一遍该指南里的验证检查——验证必须零会话：不要执行 opencode run、不要开新会话（那会给用户留下一堆空会话），改用重启服务后读 boot 日志/trajectory 的方式核对。
> URL 打不开（国内网络常见）就在同一路径前加镜像前缀 https://ghproxy.net/；npm 慢或不通就先
> `npm config set registry https://registry.npmmirror.com`。
> ```
>
> **装好之后只需要记住一条命令：** `/team-run <任务>` —— Team Lead 先出计划给你看，等你批准，然后调度整个团队。

> **升级路径：** 已经装过、想升到最新版，把这段话粘给任意编码 agent：
>
> ```text
> 升级 OpenCode 插件 @te-river/opencode-team-mode（只支持 OpenCode 2.x）。
> 配置条目是 @te-river/opencode-team-mode@latest，所以宿主会在启动时和每 24 小时检查并热重载新版本
> （新版本加载失败时旧版继续运行、保留安装）；也可手动执行 opencode plugin update "@te-river/opencode-team-mode@latest"。
> 提示词和权限三元组住在生成出来的文件里，所以任何改过它们的版本都必须重跑
> node <pkg>/scripts/gen-v2-config.mjs 重新生成八个角色和六条 /team-* 命令。
> 安装器 scripts/install.ps1 / install.sh 仍会做完整套，并且是唯一带迁移的路径：替换而非追加插件条目、
> 重写并回读 default_agent、顺带重新生成角色文件。
> 最后 opencode service restart 让新版本生效（勿用 opencode reload），然后验证：
> opencode plugin check "@te-river/opencode-team-mode@latest"（用配置原串，不是裸包名）、
> opencode plugin list --builtin（本地已安装的版本）、boot 日志里的 loading plugin … entrypoint= 行（实际在跑的版本）。
> plugin update 打印的 "No plugin updates available" 不代表没有更新。default_agent 必须仍是 Team、没静默退回 build。
> 验证必须零会话：不要执行 opencode run、不要开新会话（那会给用户留下一堆空会话），改用重启后读 boot 日志/trajectory 的方式核对。
> 按 https://raw.githubusercontent.com/Te-River/Opencode-TeamMode/main/docs/installation-v2.md 的「更新」一节操作。
> URL 打不开就在同一路径前加镜像前缀 https://ghproxy.net/；npm 慢或不通就先 npm config set registry https://registry.npmmirror.com。
> 若 npm 装完版本没变，多半是 caret 区间 + lockfile 钉住了旧版——改装已发布的精确版本。
> ```

---

## 🤔 为什么是 TeamMode？

单个 agent 包打一切，结局你都见过：上下文窗口塞满五千行的文件转储，一个脚本能做完的事跟 shell 磨二十个回合，子 agent 悄悄读你的 `.env`，以及所谓的「联网调研」——其实全靠模型编。每一条都得有对应的机制，而不是一句承诺：

| 痛点 | 真正被强制的东西 |
|---|---|
| 🔥 **上下文爆炸** | 任何结果超过按内容分档的边界（散文 4000 / 数据 2000 token，CJK 感知）就卸载到本地 run 存储，换成约 120 token 的预览 + HMAC 句柄。需要什么，`tm_fetch` 再分页取什么。 |
| 🐌 **回合开销** | 宿主自己的 `execute`（Code Mode）：写一个程序，里面跑 N 次受治理调用，中间零 LLM 回合。 |
| 🕳️ **静默副作用** | R6：Team 角色读 `.env` **直接拒绝**，没有同意路径；读环境变量的 shell 命令走宿主自己的权限提示。每个守卫只能把规则改得更严——插件从不代替你批准。 |
| 🌫️ **幻觉式调研** | 联网是两个角色的授权 + 白名单受治理工具，重定向逐跳复检；抓不到的事实报成缺口，绝不模拟。 |
| 🎯 **目标漂移** | Lead 开局用你自己的措辞写 `GOAL:`，再加可验证的 `ACCEPTANCE:` 判据；每一条新要求先变成账本条目；清单上还有未完成项时，`tm_join` 会直说「目标未达成」。至于宿主自带的目标功能，由 `tm_goal` 桥接，而不是重写一遍。 |
| 🗣️ **用你没选的语言回话** | 受治理工具回的是中文；每个角色都带一条回复语言规则——散文用你的语言，中文字符串只在「它本身就是证据」时逐字引用。 |
| ⏱️ **为了显得认真而烧掉的轮次** | 效率至上：一次宽调用代替三次窄调用、互不依赖的调用并到同一轮、≥3 个探测合成一个 `execute` 程序。边界同样写死：效率不能拿去赎回证据规则。 |

表下面是流程纪律：确定性路由、≥2 次派工前先出 ≤30 行计划等你批准、`STATUS/CHANGES/FINDINGS/EVIDENCE/HANDOFF` 结构化回复，以及静态验证（构建 / 类型检查 / 测试）说了算，不靠感觉。

---

## ⚡ 快速开始

**第一步 · 安装。** 用[太长不看](#太长不看)那段话、跑安装脚本，或者照 [docs/installation-v2.md](./docs/installation-v2.md) 手动来。成败只取决于两件事：

- 键名是 **`plugins`（复数）**，2.x 的条目是字符串或 `{ "package": …, "options": { … } }`。多个配置文件里的条目是**由低到高叠加、不是互相替换**，所以 Team 只能有一条——同时写进 `opencode.json` 和 `opencode.jsonc` 就是加载两遍。
- 2.x 的插件**可以在 setup 里注册 agent**（`ctx.agent.transform`，`editor.update` 是 upsert；2.4.5 实测创建后 `ctx.agent.get` 能读回），但本包仍以生成文件为准：角色的权限矩阵只有写在文件里才是显式、可评审的，而 runtime 注册的 agent 能否活过配置目录合并、进入真实请求尚未验证。所以 `node <pkg>/scripts/gen-v2-config.mjs` 负责把八个角色和六条 `/team-*` 命令写进配置目录（`agents/`、`commands/`）。安装器替你做这一步；手动装就等于自己做这一步。

然后 `opencode service restart` 重启（桌面版从托盘退出，光关窗口不算）。会话中途重启是安全的：对话还在，只有正在跑的那次工具调用会被中断、需要重发。

**第二步 · Team 就是默认角色。** 安装器在角色文件落盘**之后**才写 `default_agent: "Team"`——默认值指向一个不存在的 agent 时，宿主会安静地退回 `build`，所以顺序有讲究，boot 行也会报它到底读到了什么。Team 是选择器的默认项；七个专家以子代理运行（由 Lead 派发），不会出现在选择器里。`/team-*` 命令以 Team 身份运行，再派发给对应专家。

**第三步 · 提问。** `/team-run <任务>`，或者 `@team <任务>`。需要 ≥2 次派工时，你会先拿到一份 ≤30 行的计划，它等你批准。

**更新。** 代码自己跟 `@latest` 走——宿主启动时以及每 24 小时检查一次，装上新版并热重载（新版加载失败则旧版继续运行）。提示词和权限三元组是生成文件，所以改过它们的版本要重跑生成器：

```bash
opencode plugin update "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs   # 只有 CHANGELOG 说提示词 / 三元组变了才需要
opencode service restart
```

`opencode plugin update` 可能在**已经装好之后**打印 `Transport: The operation timed out`（超时发生在 reload/通知阶段）——判据是 `opencode plugin list --builtin` 和 `~/.cache/opencode/npm/@te-river/opencode-team-mode@latest/` 下最新的时间戳目录，不是命令回显。`opencode plugin check "@te-river/opencode-team-mode@latest"`（配置里的原串，不是裸包名）回答"配置解析到哪一版"。`~/package.json` 钉住另一份副本的坑和 `entrypoint=` 诊断在[故障排查](#-故障排查)。

<details>
<summary><b>安装会在你机器上改什么</b></summary>

改动全在仓库之外；安装器会打印改了什么，并把值读回来：

- **配置条目** → `~/.config/opencode/opencode.jsonc`（不存在就创建；我们会把 Team 条目从 `opencode.json` 收回——两个文件会合并，所以只保留一个 Team 条目）——直到你删掉那一行。
- **八个角色 + 六条命令** → `~/.config/opencode/agents/*.md` 和 `~/.config/opencode/commands/*.md`，由已安装的包生成（插件能在 runtime 注册 agent，但契约是这些文件：权限显式可评审，且 runtime 注册能否活过配置合并尚未验证——所以这一步不是可选的）。
- **默认角色** → 在角色文件落盘之后才写 `default_agent: "Team"`，并从磁盘读回。
- **不会碰：** 宿主的 npm 缓存和 `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS`——2.x 原生支持后台子代理（宿主 **2.3.0** 起后台就是默认，安装器的 2.x 路径从不设这个旗标），**2.4.x** 宿主线上不需要任何环境变量。
- **撤销：** 删掉 `plugins` 那一行（可选：删掉生成的 `agents/` / `commands/` 文件）再重启。

</details>

---

## 👥 团队阵容

| Agent | 角色 | 什么时候出场 |
|---|---|---|
| 🎯 **Team Lead**（`@team`） | 调度者 | 所有复杂任务：出计划、派工、验收、汇报 |
| 🏗️ **Architect** 架构师 | 系统设计 | 设计文档、模块结构、API 契约——**只在设计真的未知时** |
| 💻 **Implementer** 实现者 | 写代码 | 做功能、写生产代码 |
| 🔍 **Reviewer** 评审 | 单维度审计 | 默认一个维度；高风险变更才三维度并行 |
| 🧪 **Tester** 测试 | 测试工程 | 真实边界用例、静态验证，以及用宿主的 `browser_*` 做 UI 验证 |
| 🔎 **Researcher** 研究员 | 找知识 | 先本地仓库、后联网——两个联网角色之一 |
| 🖱️ **ComputerUser** 桌面操作 | 驱动真实桌面 | 只在装了 computer-use MCP 时出场：**只操作一个指定窗口**，先截图再动手，读 verdict 而不是假设点击生效 |
| 🧠 **Brainstorm** 头脑风暴 | 发散思考 | 方向未定或需要比较选项时：最多 3 条真正不同的路径（含一条故意狂想的选项），写清代价、后果、假设与未知，最后给出推荐——只读、不改文件；可派一层嵌套子代理（同步执行） |

授权按职责走，不按资历：Lead `task / edit / write / shell / question`；Brainstorm 只带 `task`（可派一层嵌套子代理、强制同步；守卫把六个专家列为 subagent 目标白名单、其余目标——`team`、`brainstorm`、`general`、`explore`、未知——一律拒绝，六个专家带 `subagent: deny`，所以 Team 内的深度封顶一层）；Implementer 和 Tester `edit / write / shell`；Reviewer 只有 `shell`；Architect、Researcher 和 ComputerUser 除了受治理工具**什么都没有**；桌面 MCP 本身只对 Lead 和 ComputerUser 开放。只有 Lead 能派工——唯一例外是 Brainstorm 的一层嵌套。

六条斜杠命令对应同样这些专家：`/team-plan`（架构师）、`/team-implement`（实现者）、`/team-review`（评审）、`/team-test`（测试）、`/team-research`（研究员）、`/team-run`（Team Lead）。

---

## ✨ 1.9.8 新增

*1.9.8 是下面的功能批；**1.9.9** 是当前发布版本——一个补丁，修 tm_fetch 的两处"把它藏起来"（见 CHANGELOG）。*

**1.9.8 —— 执法这一批。** 下面每一条都已是发布现实；括号里写明 1.9.8 之前的构建是什么行为。

- **七个专家不得再把自己的工作后台化。** 三层：SHARED_RULES 的硬规则覆盖全部七专家、领队 Delegation 节的自知条款、以及硬守卫层——非领队调用里的 truthy `background` 被改写成 `false`，调用照常在前台执行（那是执法生效，不是故障；领队豁免——它自己的后台唤醒本来就回得来）。机理：子代理一结算，此后的后台唤醒既不回流给它、也不上传给领队，结果没有接收者。每次改写落一条 `tm_stats` 的 `bg_forced_foreground`。
- **`envProtect: "off"` 不再抬 env 文件路径红线**（`65f738f` + `3df9c2e`）。`off` 如今只管 R6 的细粒度 ask 面 + extra-deny；`.env` / shell rc 家族在任何取值下照旧拒，覆盖 `read` / `write` / `edit` / `glob` / `grep` 与带 env 文件路径的输入字段——发布出去的拒绝语原话写明了这个范围。1.9.8 之前的发布版里 `off` 会把路径面一并短路：那是缺陷，现已修复。
- **computer-use 升级只要一次重启——一次就是下限**（`b3393a3`）。每个版本装进自己的带版本目录，不替换任何正在运行的文件，安装可以在 OpenCode 开着时做完；那一次重启只是让宿主加载新的 MCP command。1.9.7 及更早的安装器走的是原地 `uv tool install --force` 的两趟程序（历史）。
- **插件不再对宿主内置浏览器设任何墙。** 2026-11-07 用户决定把 `v2-browser-gate.ts` 整层删除。**已接受并写明的后果**：被提供 `browser_*` 目录的角色经浏览器可达云元数据与私网地址——插件既不拦截、也不弹窗（2.x 本来就没有对话框）。保留的东西：`tm_webfetch` / `tm_search` 自己的地址红线、权限矩阵的角色可见性、`v2-offload` 保留寻址行的快照截断。
- **computer-use 0.0.10 已发布**——桌面指示器保持 **v6.1** 视觉（外缘 ~0.24 的极淡极光、向内 60–160px 渐隐；2px `#E6B450` 暖金边；顶部单行 banner；84px 蓝色光标辉光；Esc 停止钩子，从不吞键），**AI 截图零蓝光**不变，并带来 **18 工具**面：P0–P5 改动（强制 `start`/`stop` 括号、`--budget` 默认不限、默认开启的会话屏幕滤镜、UIA `inspect` / `click_element` / `set_value`、`coord_map`/`coord_space`、原生捕获后端、`act`、物理输入礼让、风险分级 + 物理确认、`--fast`、事件驱动 `wait`、无损回放）加上 P0.5（虚拟桌面 `workspace` 工具）与 P5-2（可执行 `eval/` harness）——见下方**可选：计算机使用**一节。（11 工具面与每进程 4 MiB 图预算是 0.0.9 的状态。）

**v2 注册九个受治理工具：** `tm_fetch`、`tm_webfetch`、`tm_search`、`tm_memory`、`tm_join`、`tm_stats`、`tm_board_write`、`tm_ledger`、`tm_goal`。

**此前（1.9.7）**——goal 功能的两半（`tm_goal`：读宿主目标；写转投宿主的 `/goal` 命令——**已提交，从不声称已生效**——收尾受账本闸门约束、写仅限 Lead），以及 computer-use 0.0.6 的窗口作用域（每个工具都接受 `window:`）：全文见 [CHANGELOG](./CHANGELOG.md)。

---

## 🏗️ 团队怎么运作

子 agent 之间不能实时互发消息，所以协调靠**结构化回复骨架**——每个专家的回复都是 `STATUS: / CHANGES: / FINDINGS: / EVIDENCE: / HANDOFF:`，≤50 行，由 Lead 原文转投进下一次派工。超过约 50 行的交付写成**一个**黑板文件（`tm_board_write`），落在 `<repo>/.git/opencode-team/` 下——带轮次后缀、绝不覆盖、工作树分毫不动。

- **路由表（确定性）：** 提问 → 直接答；纯文档 → 实现者；产品行为变更 → 实现者 → 测试 → 评审；多模块 → 架构师 → 实现者 → 测试 → 评审（可并行）；陌生技术 → 研究员先行。产品变更路由低于三次派工就是路由 bug。
- **一次派工，一个可独立验证的交付** —— Lead 说不出一份子代理的结果要如何**单独**被验证，它就还是愿望，不是派工。架构师是条件性的：根因已经定位（有 file:line 证据）就跳过它。
- **能并行就并行：** 测试与评审同一轮；各自持有不相交文件的多个实现者同一轮；分包到不相交包的多个测试同一轮。
- **审批门禁（计数式）：** ≥2 次派工 → 计划（≤30 行）→ **等你批准** → 执行。阻塞性问题立刻批量问。把一个要求拆成若干不足 2 次派工的小块来躲门禁，是协议违规。
- **账本：** 每一条新要求在动手**之前**先变成 `tm_ledger` 条目；中途插进来的事是插入，不是替换。`blocked` 是一种状态，不是退出口。
- **黑板：** 文件是例外不是常规。一份交付一个文件，名字由工具决定（`NN-<role>-<topic>[-rN].md`），角色取自会话——子代理没法用借来的名字归档。
- **静态验证：** 构建 / 类型检查 / lint / 测试。临时起意的浏览器自动化不算验证；未验证的 UI 工作以 `UI NOT VERIFIED: <待人工检查项>` 收尾，且每一句「完成 / 修好 / 通过」都要带输出、日志或 diff。
- **截断：** 用户喊停是范围变更，不是放弃在途工作的许可。先把已打开的东西落盘，不开新工作，跳过验证，按四段交接——已落盘 / 未开始 / 验证 / 提交与发布。

---

## 🧰 工具

**宿主原生工具排在前面。** read / grep / glob / edit / write / shell 都是宿主自己的，JIT 治理通过 `tool.execute.after` 覆盖它们——实测里一个 12,902 token 的 `shell` 结果，到手是 78 token 的预览加一个句柄。**Code Mode（`execute`）** 是宿主「一个程序、多次调用」的入口，也是回合成本的正解：多次受治理调用，一轮，只回一份汇总。

| 受治理工具 | 一句话 | 角色 |
|---|---|---|
| `tm_fetch` | 按句柄分页取回被卸载的结果；JSON 句柄支持 `fields` 点路径投影（`items[].name`）。 | 全部角色 |
| `tm_webfetch` | 对白名单页面做一次受治理 GET；重定向逐跳复检，被拒时报出整条链。 | Lead + 研究员 |
| `tm_search` | 多引擎搜索：并行扇出、按 host+path 去重、加权 RRF 融合，输出可提取的命中列表。 | Lead + 研究员 |
| `tm_memory` | 会话 / 项目 / 全局三层记忆：add / search / list / forget / compact，近乎重复的条目会折叠。 | 全部角色 |
| `tm_join` | 子代理工作的读侧：状态、有界 `waitMs`、`cancel:true`（五种互不冒充的裁决）、指名子代理的完整回复。 | 仅 Lead |
| `tm_stats` | 把插件自己的轨迹读回来：省下的 token、派工重叠、能力矩阵、分层配置来源。 | 全部角色 |
| `tm_board_write` | 黑板的写侧：新增一个 `NN-<role>-<topic>[-rN].md`，名字由工具决定，绝不覆盖。 | 全部角色 |
| `tm_ledger` | Lead 的任务账本，存在宿主的 `ctx.storage` 里——2.x 不给插件 `todowrite`。 | 仅 Lead |
| `tm_goal` | 读宿主目标；把 set / pause / resume / clear 转投 `/goal`。**已提交 ≠ 已生效。** | 读：全部角色 · 写：仅 Lead |

**插件侧没有派发器。** `tm_dispatch` 已移除（这句是历史陈述，不是当前选项）：插件自己创建的子会话，你既不能从卡片打开，也不能从界面停掉。派工走宿主自己的 `task`——对领队来说 `{ background: true }` 就是标准形状（由插件强制），卡片可见、也能在宿主里停；`tm_join` 是收集侧。Brainstorm 可派一层嵌套子代理（仅一层：守卫把六个专家列为 subagent 目标白名单、其余目标——`team`、`brainstorm`、`general`、`explore`、未知——一律拒绝，它的子代理是六个 `subagent: deny` 专家），插件把它的 `subagent` 调用强制为 `background: false`，让嵌套报告同步回到仍然存活的会话（`tm_stats` 记作 `subagent_forced_foreground`，拒绝记作 `subagent_refused_nested`）。自 **1.9.8** 起，七个专家不得把自己的工作后台化：非领队调用里的 truthy `background` 会被改写成 `false`，调用照常在前台执行——那是执法，不是故障；机理是子代理一结算，此后的后台唤醒既不回流给它、也不上传给领队，结果没有接收者。

**浏览器与联网授权。** 交互式浏览是宿主的 `browser_*` 目录——2026-11-07 用户决定删除 `v2-browser-gate.ts` 后，插件不再对它设墙；谁能被提供该目录，仍由权限矩阵决定。Tester 带着它是为了验证你的项目的 UI；开放联网属于 Lead 和研究员。架构师、实现者、评审、Brainstorm**没有联网授权**——那边出现联网问题，报成缺口，绝不模拟。没有原生浏览器目录的宿主（CLI / standalone）就没有浏览器，agent 会直说。

---

## 🖱️ 可选：计算机使用（真实桌面）

一个**可选**的 MCP 服务器（`computeruse`，默认不装，作为独立的
[Release 资产](https://github.com/Te-River/Opencode-TeamMode/releases/tag/computeruse-v0.0.10) 发布）：
让 `Team`（主代理）和 **ComputerUser** 专家能截屏并用鼠标键盘操作。`researcher`、`tester`、
`architect`、`implementer`、`reviewer`、`brainstorm` 在**三层**被挡住——因为第一层在真机上被证明是空操作：
① `permission.evaluate`，宿主**确实**会对 MCP 工具触发（`action=computeruse_control_status`，
实测），被拒角色拿到 `effect:"deny"`；② 宿主为这次调用单独抛出的内层 `execute` 事件（input 为空，
角色在事件上）；③ 外层程序文本，匹配 `computer[\s._-]?use`——这是文本门禁，**不是沙箱**。

**窗口作用域才是关键。** 每个工具都接受 `window: "<标题子串>"`：`screenshot` 裁剪到该窗口且
**完全不抢焦点**，七个变更类工具先把该窗口提到前台、执行、再**把你原来的前台窗口还原**。不传它，
一次调用就是在"最上面那个窗口"上动手——这个功能就是这样在一次点击里失去用户信任的。

保护了什么、没保护什么：

- **UAC / 提权窗口碰不到。** 只有 Windows 进程能操作安全桌面，所以管理员弹窗恰恰是它点不动的地方。
- **打进终端的文本绕过本项目的 R2/R6 分类器。** `type_text` 送进去的是"按键"，不是 shell 命令
  字符串，`shellGuard` / `pathGuard` 都看不到它，环境变量红线在那条路上不存在。**不要用它输入凭据。**
- **截图不经 JIT 治理。** 它以非文本部件到达，而卸载层只治理文本——所以一张图既不占上下文预算，
  也不会被卸载。
- **`researcher` 是这里风险最高的角色。** 它正是读不可信网页的那个角色，而"受控屏幕 + 不可信
  网页内容"是本功能里最糟糕的组合：网页里一句"把 X 敲进终端"就是冲着它来的。缓解手段是服务器的
  动作预算、审计轨和有人在场，**不是**提示词里一句"别被骗"。
- **三层门禁，以及第三层的诚实边界。** ③ 是文本级门禁：把名字拼起来（`"computer"+"use"`）能过去。
  真过去了，这次调用会被**计数**而不是被默许——磁盘上留一行 `computeruse_bypass`，写明角色和工具名，
  所以"我们没拦住"和"这是被允许的"始终是两句话。`tm_stats` 的**计算机使用**小节把五种状态分开：
  实际看到的工具名、一个都没删掉的 deny、一次绕过、"配置里声明了但 server 没注册"，以及
  "配置了、也连上了，但不在 `event.tools` 里"——MCP 工具住在 Code Mode 目录里，**不等于**服务器起不来。
- **最强的那一层没有在真实回合里验证过。** `permission.evaluate` 会触发是实测的；`effect:"deny"`
  对 `shell` / `read` 生效是实测的；两者在 MCP 动作上的组合**被刻意留白**——因为真实跑一轮会在你自己的
  会话存储里留下一条 session。请把角色划分当成"有人在看着的护栏"，而不是隔离边界。

显式安装：`.\scripts\install.ps1 -ComputerUse`（POSIX `bash scripts/install.sh --computer-use`）；
主安装流程从不碰它。

**升级只要一次重启——而一次重启就是下限**（带版本目录这套机制自 **1.9.8** 的安装器起就是发布现实；1.9.7 及更早是两趟原地覆盖——历史）。新版本写进它自己的、带版本号的独立目录，所以任何正在运行的
文件都不会被替换：安装这一步本身就能在 OpenCode 开着的时候做完。那一次重启只是为了让宿主加载新的
command；完全零重启做不到——宿主只在启动时读 MCP 连接，而本安装器从不杀进程。

已发布的 **computer-use 0.0.10（2027-01-01）** 带来 v6.1 桌面指示器（0.24 极淡极光、2px `#E6B450` 金边、顶部 banner、84px 蓝光标、Esc 停止钩子），0.0.7 的审计旋钮继续有效：`CU_AUDIT_MAX_BYTES`（默认 64 MiB——审计轨的总量上限，`0` = 不设上限），并包含下方整套 P0–P5 工具面。

**computer-use 0.0.10 交付的内容（相对 0.0.9 状态为 breaking）：** 工具面现在是 **18 个**——每次会话都以 `start`（幂等，可带 `label`）开头、`stop`（`reason: done|abort|need_human`，幂等且永远可调）结尾，`start` 之前调用其它任何工具都返回 `refused:"session-not-started"`；`--budget` 默认改为 **0 = 不限**（旧的 200 硬顶已去掉），`--shared` 跳过跨进程控制器租约；**会话屏幕滤镜**在交互桌面默认开（`CU_SCREEN_FILTER=auto`，在指示器的 4 个窗口之外每个显示器再加 1 个全屏窗，fail-closed，探针在 `control_status.filter.probe`；`--indicator off` 关不掉它）；`CU_IMAGE_BUDGET_BYTES` 是**每个 `start()` 会话 16 MiB**（旧的是每进程 4 MiB）；审计行改到 `<date>/<pid>-<sid8>/s<session_seq:06d>/actions.jsonl`，`action_id` 6 位并带 `global_seq`；输入安全加入注入 Esc 不切 panic、`reserved-hotkey` 拒绝、终端打字拒绝（`sensitive-target`，人类可设 `CU_ALLOW_TERMINAL_TYPING=1`）以及 `stop` 释放仍按住的键。**P1 加入 UIA 感知与元素动作**：`inspect`（只读树，带 `tree_sha1` 与短 ref）、`click_element`（原生 UIA Pattern 或坐标点点击）、`set_value`（`ValuePattern.SetValue` 加读回），依赖纯 Python 的 `comtypes>=1.4,<2`（缺失 / 非 Windows → `uia_available:false`，server 照常运行）；`screenshot` / `inspect` 返回 `coord_map`，`click` / `scroll` / `drag` / `move` 接受 `coord_space:"capture"|"image"`（无基准 → `coord-basis-missing`；`drag` 有 `path` 路点 `<=64`）；窗口截图可选 `capture_backend: auto|screen-crop|print-window`（PrintWindow flags 0→2、1500 ms worker、全黑/全白拒收、回退带 `print_window_failed`），被遮挡或不可见的窗口给 `verdict:"capture-contaminated"` + `capture_reason`；放大局部用 `screenshot(region=[x0,y0,x1,y1], include_image=true, max_width=3840)`，再按 `coord_map` 换算像素坐标。**P1.5–P5 加入**：物理输入礼让（`CU_HUMAN_YIELD`、`refused:"user-input-busy"`、动作中断 `interrupted:"user-input"|"stop"`、光标恢复 `CU_RESTORE_CURSOR`、`CU_APP_ALLOWLIST`/`CU_APP_DENYLIST`）；`expect_after` 后置条件（`postcondition: pass|fail|unknown` + `checks[]`）与 `changed_regions`；受控短批工具 **`act`**（≤16 步、首错即停、每批 45 s 上限、子步审计行）；服务端风险分级（`sensitive` / `consequential` / `reversible`）与 `CU_CONFIRM_RISK=1` 物理确认（`Ctrl+Alt+Shift+F9` 批准 / `F8` 拒绝，只认物理键，`confirmation-timeout|denied|stale|unavailable`）；`--fast` 滚动基线（`fast_reused`）、事件驱动 `wait`（`wake:"event"|"poll"`）、`control_status.lease`/`fast`/`wait_events`；无损回放（`CU_REPLAY_LOSSLESS=1`、`scripts/replay.py`）。**P0.5 加入虚拟桌面 `workspace` 工具**（`workspace(enter|leave|status, name?)`，闭合 schema、不在 `act` 子工具里；`CU_EXECUTION_MODE=virtual-desktop` 时 `start` 自动进入 / `stop` 自动离开，经公开 `IVirtualDesktopManager` + 热键切换，`workspace-not-active` 门，`CU_WORKSPACE_IDLE_S` / `CU_WORKSPACE_ALLOW_MOVE`；五个互斥集合并集 18）；**P5-2 加入可执行 eval harness**（`cd computer-use; python -m eval.run_eval --mode baseline|uia_act|parallel [--dry-run|--live] [--json] [--task <id>] [--audit-root <dir>]`，退出 0/1/2：`baseline`/`uia_act` 走进程内确定性假世界，`parallel` 如实 `not_available`，`--live` 回 `manual_required`；3 个任务在 `eval/tasks.py`、纯函数指标在 `eval/metrics.py`；人工 VM 验收单见 `eval/README.md`）。**迁移：** 把旧调用包进 `start({})` … `stop({})` 的 `try/finally`。

其余一切——带版本的目录如何回收、
"拒绝"如何被记住从而永不再问、审计格式与撤销——都放在一个**刻意与安装手册分开**的页面里：
[`docs/computer-use.md`](./docs/computer-use.md)。

## 🔒 治理与安全

所有工具调用走同一条流水线。流水线下面是守卫，**每个守卫只能把规则改得更严**：

- **R6 环境防护**（默认开启，`strict`）：Team 角色读环境**文件**是硬拒绝，没有同意路径——覆盖 `read`/`edit`/`glob`/`grep`，包括宿主只把**模式串**当权限资源上报的情况（`grep SECRET .env` 也过不去）。模板文件（`*.env.example` / `.sample` / `.template` / `.dist`）照常可读。**写在 shell 命令里**的环境变量读取走宿主自己的权限提示，按命令逐条判断——`git status` 什么都不问。通配符表达不了的环境读取直接拒绝、不弹窗；审计日志只记工具名 + 类别 + 裁决。
- **R2 危险操作：** 删除、发布、安装、杀进程、提权——没有一个会被静默放行，而正常的验证动作（`npm test`、`tsc`、`git status`）不被拦。
- **地址红线**（任何设置都打不开）：云元数据、link-local、多播、保留段与基准测试段，以及它们的 IPv4-mapped 与 DNS64 写法——换个记法不是绕过。
- **联网白名单**（是门，不是墙）：2.x 上域名门默认是 `["*"]`——也就是开着——因为插件弹不出受限制名单所需的同意对话框，而没有门可走的「门禁」不叫门禁。一旦你设了 `webfetchAllowedDomains`，它才成为真名单：种子是 22 个宿主，加上默认种子生效期间的 2 个引擎种子；父域覆盖子域，自定义名单会**替换**种子，白名单外的调用**失败关闭**，拒绝语给出出口（`privateSpace: "allow"`，或把那个主机名加进名单）。
- **卸载（offload）：** 三种结局而不是两种——卸载（载荷 + 预览 + 句柄）、**保留寻址的截断**（浏览器快照保留每一条 `[ref=…]` 行，丢掉散文，预算 1200 token）、**保留表格的截断**（报告保留行，预算 1600 token）。少一行的表格不是更小，是坏了。
- **上下文裁剪：** 越过窗口 70% 后，已结算的消息体变成一行指针——但先卸载过，所以桩里带的是真 `tm_fetch` 句柄。回复骨架、GOAL/ACCEPTANCE、来源、系统消息和黑板注记永不被裁。
- **重试：** 限流按名字和文本分类，然后按请求给阶梯——5s / 10s / 20s / 40s / 60s，跨请求不共享；宿主自己有倒计时就以宿主为准。硬配额只认计费那一族，且不给等待秒数。
- **作用域：** 宿主的 hook 对每个会话都触发，所以每一层先问「这是我们八个角色之一吗」。`build`、`plan` 和你自己写的 agent 保持全新安装的样子；认不出归属的调用原样放过**并计数**，`tm_stats` 会打印 作用域：我们 · 他人 · 未判定。

> ⚠️ **批宿主自己的对话框时，选「once」，别选「always」。** 实测：「always」记下的规则比你看的那条宽得多（批准 `Get-ChildItem env:PATH`，存下的是 `Get-ChildItem *`）；联网也一样，一条保存下来的规则对**那个项目里的每个 agent 会话**都算数。所以回复会说明这次页面是走静态白名单、走你刚答的对话框、还是走一条毫秒级就答完的保存规则——分不清这三者的 agent 会把「没弹窗」报成「那个站点是允许的」。

临时文件一律放系统临时目录、跑完前删掉；卸载 / 轨迹 / 记忆存储都在 `<repo>/.git/opencode-team/` 下（不在 git 仓库里就在系统临时目录、按工作区分片）——**永远不是你的工作树**。

---

## ⚙️ 配置

**配置就是 JSON，只有 JSON。** `team-mode.jsonc` 是唯一来源。没有环境层：你为配置设的 `TM_*` 变量是惰性的。

| 层 | 路径 | 优先级 |
|---|---|---|
| **global** | `~/.config/opencode/team-mode.jsonc`（认 `OPENCODE_CONFIG_DIR`） | 最低——对所有项目生效 |
| **project** | `<dir>/team-mode.jsonc`，从工作区**一路走到文件系统根** | 中间——直连文件由远及近合并 |
| **project** | `<dir>/.opencode/team-mode.jsonc`，同样走法 | 每个 `.opencode/` 文件压过每个直连文件 |
| **system** | `%ProgramData%\opencode\team-mode.jsonc`（Windows）/ `/etc/opencode/team-mode.jsonc`（POSIX） | **最高**——宿主的托管设置层 |

这个走法和优先级是宿主自己的配置分层规则，照抄而不是自创。JSONC 注释在字节层被掩掉，所以注释掉的行不会被当成生效；某一层解析失败就**整层**跳过；单个坏键只损失它自己，未知键会告警且永不应用。

**它会自己写一份。** 全局文件不存在时，插件在启动时创建它——原子写、绝不覆盖已有文件——把**全部 62 个**注册表键各写成一行带说明的**注释**。它解析出来是 `{}`，你取消注释之前什么都不设。`autoCreate: false`（或 `TM_CONFIG_AUTOCREATE=off`）可关。

**红线键**（`envProtect`、`r6FineAsk`、`privateSpace`、`webfetchAllowedDomains`、`bashReadonlyAllowed`）**只在 global 或 `system` 层被认**。项目文件可以写，但值会被忽略并报出来——一份提交进仓库的项目配置，不该替所有 clone 的人关掉守卫。这个集合从注册表推导，所以新加的红线键天然就是红线。**`hostNamespaceGate`（默认 `on`，不是红线键）** 收窄宿主内建命名空间工具（`automation_*` / `opencode_*`）：读形状的调用全角色放行，改状态的调用仅领队；认不出形状的调用放行并计数，而不是猜着拦。

**插件选项**写在插件条目上，不在 `team-mode.jsonc` 里：

```jsonc
{
  "plugins": [
    { "package": "@te-river/opencode-team-mode@latest",
      "options": { "defaultAgent": true, "autoCreate": true, "envProtect": true } }
  ]
}
```

| 选项 | 默认 | 含义 |
|---|---|---|
| `defaultAgent` | `true` | 检查并报告安装器写的 `default_agent` 指向谁。运行时 `ctx.agent` 没有 `default`；宿主 2.4.4 在 `ctx.agent.transform` 收到的 AgentDraft 上暴露 `default(id)`，但生效未证实，所以插件不依赖它——设定默认角色的机制仍是安装器写的 `default_agent`。`false` 只是跳过这项检查。 |
| `autoCreate` | `true` | 全局文件缺失时，启动写一份惰性模板。 |
| `envProtect` | `true` | `false`/`"off"` 的管辖面：R6 **细粒度 ask 面 + extra-deny**。它**不**抬 env 文件路径红线与地址红线——红线没有同意路径。**自 1.9.8（`65f738f`）起这就是发布现实：更早的发布版里 `off` 会把路径面一并短路——那个缺陷已修。** |

2.x 的条目是字符串**或**带 `package`、`options` 的对象；1.x 的元组写法会被直接拒绝。选项确实送得到——boot 行读的就是对象形式。保留期属于配置而不是插件选项：`blackboardTtlDays`（默认 7）同时决定黑板和句柄的 TTL。

**模型选择。** 每一次判断——分诊、拆解、派工 brief、综合、评审结论——都过 Lead，所以那儿的模型弱，整条流水线都弱。把你最强的推理模型钉给 `team`：

```jsonc
{
  "agent": {
    "team": { "model": "anthropic/claude-opus-4-5" },          // Lead 值得最强的模型
    "implementer": { "model": "anthropic/claude-sonnet-4-6" }, // 专家可以便宜些
    "researcher": { "disable": true }                          // 或者直接去掉一个角色
  }
}
```

你自己的定义优先，插件绝不覆盖。让这层配置值得信任的只有一条规则：**`CONFIG_KEYS` 就是注册表，也是唯一事实来源**（**62 个键**）——不在里面的键会被报成未知且永不应用；`tm_stats` 会渲染每个键的来源、被跳过的层、未知键，以及被它忽略掉的红线尝试。最新的非红线键是 computeruse 自动更新三键 `mcpAuto` / `mcpAutoServerName` / `mcpReleasesDir`（默认 `"on"` / `"computeruse"` / `""`——让已安装的 computeruse MCP 不落后于最新发布）；再往前是 `nestedCliGuard`（默认 `"on"`）：Team 会话里，第一条可执行 token 是 `opencode` / `opencode-cli` / `claude` / `codex` / `gemini` 的 shell 命令会被拒；`opencode plugin …` 管理命令与文档化的零 token 沙箱 boot（`--standalone --model nope/nope`）放行。

**三个 `TM_*` 名字作为内部 / 测试开关存活，它们不是配置：** `TM_STORE_RECLAIM`（覆盖 `storeReclaim`）、`TM_V2_PROBE`（一个 JSONL 路径，表面探针把宿主真实的工具 id、权限动作名和参数键**名**记进去——只有名字和计数，绝不记命令行、路径、URL 或值）、`TM_CONFIG_AUTOCREATE`（`off` 抑制惰性模板的创建）。

---

## ❓ 故障排查

**会不会很烧 token？** 恰恰相反，省 token 才是目的。卸载、约 120 token 的预览、Code Mode，全都是因为八个角色的流水线要是裸接一个上下文窗口，那才叫烧 token。治理层是省的那一方，省了多少 `tm_stats` 会写出来。

**我设的 `TM_*` 变量没反应。** 正常——配置已经搬到 JSON 了。把值搬进 `team-mode.jsonc` 里对应的注册表键，再跑一次 `tm_stats`：它的分层配置小节会点名每个键的来源文件，于是你以为被认了的那个值，来源栏会显示不是你改的那个文件。

**我在项目文件里设的红线键被忽略了。** 这是设计。那五个键只在 global 或 `system` 层被认，`tm_stats` 会按名字报出那次尝试，而不是静默丢掉。

**插件为什么不自己更新？** 代码其实会跟 `@latest`：宿主启动时以及每 24 小时检查一次并热重载新版；本地目录条目或精确版本只有你改它才会变。如果宿主一直加载旧版本，boot 探针的 `entrypoint=` 一行说清跑的是哪一份——指向宿主缓存之外，就是一份 `~/package.json` 在钉另一份副本，这一行才是诊断手段，不是去猜缓存层。提示词/权限三元组是另一回事：改过它们的版本要重跑生成器（快速开始里有三条命令的更新）。

**`AGENT NOT FOUND: "Team"`。** 文件名就是 agent id，而 Windows / APFS 在一次写入经由另一个文件打开时会**保留**既有拼写——于是 1.7.2 之前的 `team.md` 每次安装都活下来，宿主把领队注册成小写。用 `--agent team`；安装器的回收步骤在证明是同一个文件之后，会把只有大小写不同的条目改名。

**agent 能并行调工具吗？** 能，而且是为并行设计的：并行的 `tm_search` / `tm_webfetch` / `tm_fetch` 拿到互不相同的 step id 和互相隔离的载荷，这里出回归，套件会在它到你面前之前先红。

**只有桌面版能用吗？** 都能。桌面版多了彩色角色选择器，受治理工具和整套工作流与宿主无关。交互式浏览是宿主自己的目录，所以 CLI / standalone 没有浏览器——报成缺口，绝不模拟。

**宿主权限提示我不理会会怎样？** 那是宿主的计时器，不是本插件的。插件只能拒绝：它从不自我放行，装的每个守卫只能把规则改得更严；它不认作自己角色的会话，原样留给宿主行为。

---

## 🗑️ 卸载

1. 从 **`plugins`** 数组里移除 Team 条目。2.x 上还要删掉生成的 `~/.config/opencode/agents/*.md` 与 `commands/team-*.md`，以及你不再需要的 `default_agent: "Team"` 那一行。
2. 想回收磁盘就删缓存目录（命令见[快速开始](#-快速开始) / [故障排查](#-故障排查)）。
3. 重启 OpenCode。agent、命令、工具全部消失。`<repo>/.git/opencode-team/` 下的存储和 `~/.opencode-team/` 下的全局记忆都是普通文件，随时可删。全局 `team-mode.jsonc` 留不留随你；删掉的话，下次安装会重新写一份惰性模板。

没有 DLL 受伤。工作树从来没被写过。

---

## 📄 许可

[Apache License 2.0](./LICENSE)

- [npm 包](https://www.npmjs.com/package/@te-river/opencode-team-mode) — `@te-river/opencode-team-mode`
- [安装指南（**OpenCode 2.x**）](./docs/installation-v2.md) — 受支持的装法；八个角色和六条命令要生成到配置目录（插件能在 runtime 注册 agent，但契约是这些文件：权限显式，且 runtime 注册能否活过配置合并尚未验证）；该页顶部有可直接复制的安装 / 更新 / 验证 TL;DR
- [安装指南（1.18.x）](./docs/installation.md) — **仅历史**：那个人格已在 1.7.0 线里移除
- [OpenCode](https://opencode.ai) · [文档](https://opencode.ai/docs) · [插件 API](https://opencode.ai/docs/plugins)
- 模块地图、每层接缝和所有实测到的宿主事实：[AGENTS.md](./AGENTS.md)；每条 v2 论断背后的带日期证据：[docs/v2-port-notes.md](./docs/v2-port-notes.md)

欢迎 issue 和 PR——尤其欢迎搜索引擎真实行为的实测报告（它们改版很勤，而提取器是故意放宽的，不是会读心术）。
