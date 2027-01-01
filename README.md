# OpenCode TeamMode

**[English](./README.md)** | **[中文](./README.zh-CN.md)**

[![npm version](https://img.shields.io/npm/v/@te-river/opencode-team-mode.svg)](https://www.npmjs.com/package/@te-river/opencode-team-mode)
[![npm downloads](https://img.shields.io/npm/dm/@te-river/opencode-team-mode.svg)](https://www.npmjs.com/package/@te-river/opencode-team-mode)
[![license](https://img.shields.io/npm/l/@te-river/opencode-team-mode.svg)](./LICENSE)

> 🤝 **Your OpenCode just hired a team.** Eight roles — a Lead, an Architect, an Implementer, a Reviewer, a Tester, a Researcher, a **ComputerUser** (dispatched only when a desktop-control MCP is present) and a **Brainstorm** (opens an open question up before the team commits) — with governed tools, structured handoffs and a plan-first approval gate. One plugin, no files to copy.

> 💡 **Best for medium-to-large projects.** The governance layer (approval gate, context offload, tool allowlists) is an asset once a codebase has real surface area — and mostly overhead on tiny scripts and one-off questions. Use it where the work is.

---

## 📑 Contents

- [TL;DR](#tldr--skip-the-docs)
- [Why TeamMode?](#-why-teammode)
- [Quick start](#-quick-start)
- [The team](#-the-team)
- [What's new in 1.9.8](#-whats-new-in-198)
- [How the team works](#-how-the-team-works)
- [Tools](#-tools)
- [Optional: computer use](#-optional-computer-use-real-desktop)
- [Governance & security](#-governance--security)
- [Configuration](#️-configuration)
- [Troubleshooting](#-troubleshooting)
- [Uninstall](#️-uninstall)
- [License](#-license)

---

## TL;DR — skip the docs

**The shortest path, no agent needed.** `<pkg>` = `~/.config/opencode/node_modules/@te-river/opencode-team-mode` (Windows `%USERPROFILE%\.config\opencode\node_modules\…`); the config key is **`plugins`**, and the host installs the package itself — no `npm install` first.

```bash
opencode plugin add "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs   # 8 roles + 6 commands
opencode service restart               # not `opencode reload` (#57719); then "default_agent": "Team" (step 2 below)
```

Updating is the same three commands with `plugin update` instead of `plugin add`; re-run the generator **only** when the CHANGELOG says prompts or permission triples changed:

```bash
opencode plugin update "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs   # only when prompts / triples changed
opencode service restart
```

Verify without creating a session (never `opencode run`): `opencode plugin list --builtin` (the installed copy), `opencode plugin check "@te-river/opencode-team-mode@latest"` (what the config resolves to — the exact config string, not the bare name), the boot log's `loading plugin … entrypoint=` line plus our `v2-boot` row (`tools_registered: 9`), and a re-run of the generator reclaiming any older `skills/team-*` it once generated. `No plugin updates available` / `Transport: timed out` from `plugin update` is **not** a failure — the verdict is the `--builtin` list plus the cache directory.

> **The lazy path:** paste this to any coding agent and let it do the work:
>
> ```text
> Install the OpenCode plugin @te-river/opencode-team-mode. This package supports **OpenCode 2.x
> only** — the 1.18.x personality was removed in the 1.7.0 line. Follow
> https://raw.githubusercontent.com/Te-River/Opencode-TeamMode/main/docs/installation-v2.md
> (a 2.x plugin *can* register agents at runtime, but this package still ships the eight roles and six `/team-*` commands as generated files — the permission matrix is explicit there, and runtime registration surviving the config merge is unverified — so the generator step in that guide is not optional.) Then run its verification checks — they must be
> session-free: do NOT run `opencode run` or start a new session (that leaves empty sessions in the user's
> list); verify by reading the boot log/trajectory after a service restart instead.
> If a URL is unreachable — common on mainland-China networks — retry with the mirror prefix
> https://ghproxy.net/ + the same path. If `npm` is slow or blocked, run
> `npm config set registry https://registry.npmmirror.com`.
> ```
>
> **The one command to remember afterwards:** `/team-run <task>` — the Team Lead plans it, shows you the plan, waits for your approval, then runs the whole team.

> **The upgrade path:** already installed and want the latest release? Paste this to any coding agent:
>
> ```text
> Upgrade the OpenCode plugin @te-river/opencode-team-mode (OpenCode 2.x only).
> The config entry is @te-river/opencode-team-mode@latest, so the host checks for and hot-reloads a newer
> version at startup and every 24 h (a version that fails to load leaves the old one running and installed);
> opencode plugin update "@te-river/opencode-team-mode@latest" also upgrades it by hand.
> The prompts and permission triples live in the generated files, so after any release that changed them
> you MUST re-run node <pkg>/scripts/gen-v2-config.mjs to regenerate the eight roles and six /team-* commands.
> The installer (scripts/install.ps1 / install.sh) still does the whole job and is the only path that carries
> migrations: it replaces (never appends) the plugin entry, rewrites + reads back default_agent, and regenerates
> the role files.
> Finish with opencode service restart (do not use opencode reload), then verify with
> opencode plugin check "@te-river/opencode-team-mode@latest" (the config string, not the bare name),
> opencode plugin list --builtin (the installed copy), and the boot log's loading plugin … entrypoint= line
> (the version actually running). "No plugin updates available" from plugin update is not proof that nothing
> updated. default_agent must still be Team, not silently fallen back to build. Verification must be
> session-free: do NOT run `opencode run` or start a new session (that leaves empty sessions in the user's
> list); verify by reading the boot log/trajectory after the restart instead.
> Follow the "Updating" section of
> https://raw.githubusercontent.com/Te-River/Opencode-TeamMode/main/docs/installation-v2.md
> If a URL is unreachable, retry with the mirror prefix https://ghproxy.net/ + the same path. If npm is slow or
> blocked, run npm config set registry https://registry.npmmirror.com. If the version did not change after npm
> install, a caret range + lockfile is likely pinning the old copy — install the exact published version.
> ```

---

## 🤔 Why TeamMode?

One agent doing everything ends the way you have seen it: a context window stuffed with 5000-line file dumps, twenty `shell` round-trips for what one script could do, sub-agents that quietly read `.env`, and web "research" that is the model's imagination. Each one gets a mechanism, not a promise:

| Pain | What is actually enforced |
|---|---|
| 🔥 **Context flooding** | Every result above its content-class boundary (prose 4000 / data 2000 tokens, CJK-aware) is offloaded to a local run store and replaced by an ~120-token preview plus an HMAC handle. `tm_fetch` pages back only what is needed. |
| 🐌 **Round-trip overhead** | The host's own `execute` (Code Mode): one program, N governed calls, zero LLM round-trips in between. |
| 🕳️ **Silent side effects** | R6: a Team role reading a `.env` is **denied** with no consent path; an env-reading shell command goes to the host's own prompt. Every guard can only make a rule stricter — the plugin never self-allows. |
| 🌫️ **Hallucinated research** | The web is a two-role grant over allowlisted tools with per-hop redirect checks; a fact that could not be fetched is reported as a gap, never simulated. |
| 🎯 **Goal drift** | The Lead opens with `GOAL:` in your words plus checkable `ACCEPTANCE:` criteria, the ledger holds every ask as an item, and `tm_join` says 目标未达成 while items are still open. A host goal, when you ask for one, is bridged by `tm_goal` rather than re-implemented. |
| 🗣️ **Replies in a language you never chose** | The governed tools answer in Chinese; every role carries a reply-language rule — your language in the prose, a Chinese string quoted verbatim only where it *is* the evidence. |
| ⏱️ **Rounds spent looking careful** | 效率至上: one wide call over three narrow ones, independent calls batched into one round, ≥3 probes folded into one `execute` program — and efficiency never buys its way out of the evidence rule. |

Under the table sits the workflow discipline: deterministic routing, a ≤30-line plan you approve before ≥2 dispatches, `STATUS/CHANGES/FINDINGS/EVIDENCE/HANDOFF` replies, and static verification (build / typecheck / tests) instead of vibes.

---

## ⚡ Quick start

**1 · Install.** Paste the [TL;DR](#tldr--skip-the-docs) block, run an installer, or follow [docs/installation-v2.md](./docs/installation-v2.md) by hand. Two things decide whether it works:

- The key is **`plugins` (plural)**, and a 2.x entry is a string or `{ "package": …, "options": { … } }`. Entries across config files are **applied lowest→highest rather than replacing one another**, so keep exactly one Team entry — writing ours into both `opencode.json` and `opencode.jsonc` loads the plugin twice.
- A 2.x plugin **can** register agents at runtime (`ctx.agent.transform`; `editor.update` is an upsert, and 2.4.5 measured create → `ctx.agent.get` read-back), but this package still ships the eight roles and six `/team-*` commands as generated files: their permission matrix is explicit and reviewable there, and whether a runtime-registered agent survives the config-directory merge into the real request is unverified. `node <pkg>/scripts/gen-v2-config.mjs` writes them into the config directory (`agents/`, `commands/`). The installer does this; doing it by hand means doing this.

Then restart with `opencode service restart` (or quit Desktop from the tray, not just the window). A restart is safe mid-session: the conversation survives, only an in-flight tool call is aborted.

**2 · Team is your default.** The installer writes `default_agent: "Team"` **last**, after the role files exist — a default naming a missing agent silently falls back to `build`, which is why the order matters and why boot reports what it found. Team is the picker's default; the seven specialists run as subagents (dispatched by the Lead) and do not appear in the picker. The `/team-*` commands run as Team and dispatch the named specialist.

**3 · Ask.** `/team-run <task>`, or `@team <task>`. If the run needs ≥2 dispatches you get a ≤30-line plan first and it waits for your approval.

**Updates.** The code follows `@latest` — the host checks at startup and every 24 h, installs a newer version and hot-reloads it (a version that fails to load leaves the old one running). Prompts and permission triples are generated files, so a release that changed them needs the generator again:

```bash
opencode plugin update "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs   # only when CHANGELOG says prompts / triples changed
opencode service restart
```

`opencode plugin update` may print `Transport: The operation timed out` **after** the install already succeeded (the timeout lands in the reload/notify stage) — the verdict is `opencode plugin list --builtin` plus the newest directory under `~/.cache/opencode/npm/@te-river/opencode-team-mode@latest/`, not the command echo. `opencode plugin check "@te-river/opencode-team-mode@latest"` (the config string, not the bare name) says what the config resolves to. The `~/package.json` shadowing trap and the `entrypoint=` diagnosis are in [Troubleshooting](#-troubleshooting).

<details>
<summary><b>What the installer changes on your machine</b></summary>

All of it is outside this repo; the installer prints what it changed and reads the value back:

- **Config entry** → `~/.config/opencode/opencode.jsonc` (created if missing; our entry is reclaimed from `opencode.json` — the two files merge, so exactly one Team entry is kept) — until you delete the line.
- **Eight roles + six commands** → `~/.config/opencode/agents/*.md` and `~/.config/opencode/commands/*.md`, generated from the installed package (a 2.x plugin could register them at runtime, but the files are the contract — explicit permissions, and runtime registration's survival through the config merge is unverified — so this step is not optional).
- **Default agent** → `default_agent: "Team"` written last, after the role files exist, and read back from disk.
- **Not touched:** the host's npm cache and `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS` — 2.x runs background sub-agents natively (host **2.3.0** made background the default, and the installer's 2.x path never sets the flag), so no env flag is needed on the tested **2.4.x** host line.
- **Undo:** delete the `plugins` line (optionally the generated `agents/` / `commands/` files) and restart.

</details>

---

## 👥 The team

| Agent | Role | When it runs |
|---|---|---|
| 🎯 **Team Lead** (`@team`) | Orchestrator | Every complex task: plans, dispatches, verifies, reports |
| 🏗️ **Architect** | System designer | Design docs, module structure, API contracts — **only when the design is genuinely unknown** |
| 💻 **Implementer** | Code writer | Building features, writing production code |
| 🔍 **Reviewer** | Dimension-focused auditor | One dimension by default; 3 in parallel only for high-risk changes |
| 🧪 **Tester** | Test engineer | Real edge-case tests, static verification, UI verification through the host's `browser_*` tools |
| 🔎 **Researcher** | Knowledge finder | Local repo first, then the web — one of the two network roles |
| 🖱️ **ComputerUser** | Desktop operator | Only when a computer-use MCP is installed: drives **one named window**, screenshots before acting, reports the verdict instead of assuming the click landed |
| 🧠 **Brainstorm** | Ideation specialist | An open question to think through: up to 3 genuinely different options (one deliberately wild) with costs, consequences, assumptions and unknowns, then a recommendation — read-only, no edits; may dispatch ONE nested specialist (synchronous) |

Grants follow the job, not seniority: Lead `task / edit / write / shell / question`, Brainstorm `task` only (one nested dispatch level: the guard whitelists the six specialists as subagent targets and refuses every other target — `team`, `brainstorm`, `general`, `explore`, unknown; the six specialists carry `subagent: deny`, so team-owned depth is capped at one; synchronous), Implementer and Tester `edit / write / shell`, Reviewer `shell` only, Architect, Researcher and ComputerUser **nothing** beyond the governed tools; the desktop MCP itself is gated to Lead and ComputerUser. Only the Lead dispatches — the one exception is Brainstorm's single nested level.

Slash commands map onto the same specialists: `/team-plan` (Architect), `/team-implement` (Implementer), `/team-review` (Reviewer), `/team-test` (Tester), `/team-research` (Researcher), `/team-run` (Team Lead).

---

## ✨ What's new in 1.9.8

*1.9.8 is the feature batch below; **1.9.9** is the current release — a patch fixing tm_fetch's two hiding bugs (see the CHANGELOG).*

**1.9.8 — the enforcement batch.** Everything below is a shipped fact; each bullet names what a pre-1.9.8 build did.

- **The seven specialists may no longer background their own work.** Three layers: a `SHARED_RULES` hard rule for every specialist, a self-awareness clause in the Lead's Delegation section, and a hard guard that rewrites a truthy `background` on a non-lead call to `false` and lets the call run in the foreground — enforcement, not a failure (the Lead is exempt: its own background wake-ups do come back). The mechanism: once a child settles, a later background wake-up reaches neither it nor the Lead, so the result would have no receiver. Every rewrite lands in `tm_stats` as `bg_forced_foreground`.
- **`envProtect: "off"` no longer lifts the env-file path red line** (`65f738f` + `3df9c2e`). `off` now governs only R6's fine-grained ask face + extra-deny; the `.env` / shell-rc family stays denied under every value, for `read` / `write` / `edit` / `glob` / `grep` and for env-file-bearing input fields — and the shipped refusal text says so verbatim. Releases before 1.9.8 let `off` short-circuit the path faces: that was a bug, now fixed.
- **A computer-use upgrade takes one restart — and one restart is the floor** (`b3393a3`). Each version installs into its own versioned directory, so no running file is replaced and the install completes while OpenCode is up; the one restart is only what lets the host load the new MCP command. The 1.9.7 and earlier installers did the in-place `uv tool install --force` two-pass dance (history).
- **The plugin no longer gates the host's built-in browser.** The 2026-11-07 user decision deleted `v2-browser-gate.ts` whole. **Accepted and stated consequence:** a role offered the `browser_*` catalog can reach cloud-metadata and private-space addresses through the browser — no interception, and no dialog (2.x gives a plugin none). What stays: `tm_webfetch` / `tm_search`'s own address red lines, the permission matrix's role visibility, and snapshot capping-keeping-addressing in `v2-offload`.
- **computer-use 0.0.10 is released** — the desktop indicator keeps the **v6.1** look (faint 0.24 aurora fading 60–160 px inward, 2 px `#E6B450` warm-gold edge, top single-line banner, 84 px blue cursor glow, Esc stop hook — never swallowing a key) while keeping **zero indicator pixels in AI captures**, now shipped on the **18-tool** surface: P0–P5 (mandatory `start`/`stop` bracket, unlimited `--budget` default, default-on session screen filter, UIA `inspect` / `click_element` / `set_value`, `coord_map`/`coord_space`, native capture backends, `act`, human yield, risk grading + physical confirmation, `--fast`, event-driven `wait`, lossless replay) plus P0.5 (virtual-desktop `workspace`) and P5-2 (executable `eval/` harness) — all listed under **Optional: computer use** below. (The 11-tool surface and per-process 4 MiB image budget were the 0.0.9 state.)

**v2 registers nine governed tools:** `tm_fetch`, `tm_webfetch`, `tm_search`, `tm_memory`, `tm_join`, `tm_stats`, `tm_board_write`, `tm_ledger`, `tm_goal`.

**Earlier (1.9.7)** — the goal feature in both halves (`tm_goal`: reads the host goal; writes forwarded to the host's `/goal` — **submitted, never active** — ending gated on the ledger, writes Lead-only) and computer-use 0.0.6 window scoping (`window:` on every tool): full text in the [CHANGELOG](./CHANGELOG.md).

---

## 🏗️ How the team works

Sub-agents cannot message each other live, so coordination is a **structured reply skeleton** — every specialist reply is `STATUS: / CHANGES: / FINDINGS: / EVIDENCE: / HANDOFF:`, ≤50 lines, relayed verbatim into the next dispatch. A deliverable over ~50 lines goes to one board file (`tm_board_write`) under `<repo>/.git/opencode-team/` — round-suffixed, never overwritten, working tree untouched.

- **Routing table (deterministic):** question → direct answer; docs-only → Implementer; product change → Implementer → Tester → Reviewer; multi-module → Architect → Implementer → Tester → Reviewer(s); unknown tech → Researcher first. A product change routed below three dispatches is a routing bug.
- **One dispatch, one verifiable deliverable** — if the Lead cannot say how a child's result will be verified *on its own*, it is a wish, not a dispatch. The Architect is conditional: with a verified root cause (file:line evidence), skip it.
- **Parallel by default where independence holds:** Tester and Reviewer in the same round; Implementers with disjoint file ownership; Testers on disjoint packages.
- **Approval gate (count-based):** ≥2 dispatches → plan (≤30 lines) → **your approval** → execute. Blocking questions are batched and asked immediately. Splitting one ask into sub-2-dispatch slices to dodge the gate is a protocol violation.
- **Ledger:** every new ask becomes a `tm_ledger` item *before* the work starts; an interruption is an insertion, not a replacement. `blocked` is a state, not an exit.
- **Blackboard:** files are the exception. One file per deliverable, named by the tool (`NN-<role>-<topic>[-rN].md`), role taken from the session — a child cannot file under a borrowed name.
- **Static verification:** build / typecheck / lint / tests. Improvised browser automation is not verification; unverified UI work ends with `UI NOT VERIFIED: <what to check>`, and every done / fixed / passed claim carries output, logs or a diff.
- **Truncation:** a user stop is a scope change, not permission to abandon work in flight. Land what is open, issue no new work, skip verification, and hand over in four sections — 已落盘 / 未开始 / 验证 / 提交与发布.

---

## 🧰 Tools

**Native host tools come first.** Read / grep / glob / edit / write / shell are the host's own, and JIT governance covers them through `tool.execute.after` — a measured 12,902-token `shell` result arrives as a 78-token preview plus a handle. **Code Mode (`execute`)** is the host's one-program-many-calls surface, and it is the answer to round-trip cost: several governed calls, one round, only the aggregate comes back.

| Governed tool | In one line | Roles |
|---|---|---|
| `tm_fetch` | Pages an offloaded result by handle; JSON handles take a `fields` dot-path projection (`items[].name`). | every role |
| `tm_webfetch` | One governed GET of an allowlisted page; redirects re-checked per hop, the whole chain named on refusal. | Lead + Researcher |
| `tm_search` | Multi-engine search: parallel fan-out, host+path dedup, weighted-RRF fusion, an extractable hit list. | Lead + Researcher |
| `tm_memory` | Session / project / global memory: add / search / list / forget / compact, with near-duplicate folding. | every role |
| `tm_join` | The read side of sub-agent work: status, bounded `waitMs`, `cancel:true` with five distinct verdicts, a named child's whole reply. | Lead only |
| `tm_stats` | Reads this plugin's own trajectory back: tokens kept out, dispatch overlap, capability matrix, layered-config sources. | every role |
| `tm_board_write` | The board's write side: one new `NN-<role>-<topic>[-rN].md`, named by the tool, never overwritten. | every role |
| `tm_ledger` | The Lead's task ledger in the host's `ctx.storage` — 2.x gives a plugin no `todowrite`. | Lead only |
| `tm_goal` | Reads the host's goal; forwards set / pause / resume / clear to `/goal`. **已提交 ≠ 已生效.** | read: every role · write: Lead only |

**There is no plugin-side dispatcher.** `tm_dispatch` was removed (this sentence is history, not a current option): a child a plugin creates is a session you can neither open from a card nor stop from the interface. Delegation goes through the host's own `task` — for the Lead, `{ background: true }` is the standard shape (the plugin forces it), the card is visible and stoppable in the host, and `tm_join` is the collect side. Brainstorm may dispatch ONE nested specialist (one level: the guard whitelists the six specialists as subagent targets and refuses every other target — `team`, `brainstorm`, `general`, `explore`, unknown — and its children are the six `subagent: deny` specialists), and the plugin forces its `subagent` calls to `background: false` so the nested report returns synchronously to a session that is still alive (`tm_stats` counts it as `subagent_forced_foreground`; refusals as `subagent_refused_nested`). Since **1.9.8** the seven specialists may not background their own work: a truthy `background` on a non-lead call is rewritten to `false` and the call proceeds in the foreground — enforcement, not a failure, because once a child settles, its later background wake-up reaches neither side, so the result would have no receiver.

**Browser and network grants.** Interactive browsing is the host's `browser_*` catalog — the plugin stopped policing it with the 2026-11-07 decision that deleted `v2-browser-gate.ts`; who is offered the catalog at all stays the permission matrix's call. The Tester carries it for UI verification of your project; open web belongs to the Lead and the Researcher. Architect, Implementer, Reviewer and Brainstorm have **no network grant** — a web question there is reported as a gap, never simulated. A host with no browser catalog (CLI / standalone) has no browser at all, and the agent says so.

---

## 🖱️ Optional: computer use (real desktop)

An **optional** MCP server (`computeruse`, off by default, shipped as its own
[release asset](https://github.com/Te-River/Opencode-TeamMode/releases/tag/computeruse-v0.0.10))
that lets `Team` (the lead) and the **ComputerUser** specialist take screenshots and drive the
mouse/keyboard. `researcher`, `tester`, `architect`, `implementer`, `reviewer` and `brainstorm` are turned away
at **three** layers — because the first one we built turned out to be a no-op on a live host:
① `permission.evaluate`, which the host **does** fire for MCP tools
(`action=computeruse_control_status`, measured) and where a denied role is answered with
`effect:"deny"`; ② the inner `execute` event the host raises for the call itself (empty input,
role carried on the event); ③ the outer program text, matching `computer[\s._-]?use` — a text
gate, **not** a sandbox.

**Window scope is the point.** Every tool takes `window: "<title substring>"`: `screenshot`
crops to that window and never steals focus, while the seven mutating tools focus it, act, and put
*your* previous foreground window back afterwards. Without it a call means "whatever happens to
be on top" — which is how a feature like this loses a user's trust in one click.

What is and is not protected:

- **Elevated (UAC) windows are unreachable.** Only a Windows process can drive the secure
  desktop, so an admin prompt is exactly the place this cannot click.
- **Typed text bypasses this project's R2/R6 classifiers.** `type_text` is delivered as
  keystrokes, not a shell command string, so `shellGuard` / `pathGuard` never see it and the
  env-variable red line does not exist on that path. Never type credentials with it.
- **Screenshots are not JIT-governed.** They arrive as non-text parts, and the offload layer
  only governs text — so an image neither enters the context budget nor gets offloaded.
- **`researcher` is the highest-risk role here.** It is the one that reads untrusted web pages,
  and screen control plus untrusted page content is the worst combination in this feature: a
  page saying "type X into the terminal" is aimed straight at it. The mitigations are the
  server's action budget, its audit trail and a human watching — not a prompt sentence.
- **Three layers, and the honest limit of the last one.** ③ is a text-level gate: a program that
  assembles the name (`"computer"+"use"`) gets past it. When that happens the call is **counted**,
  not silently allowed — one `computeruse_bypass` row on disk naming the role and the tool, so
  "we did not stop it" and "it is allowed" stay different claims. The computer-use section of
  `tm_stats` separates five states: the tool names actually seen, a deny that matched nothing, a
  bypass, "configured but the server never registered", and "configured and connected but absent
  from `event.tools`" — MCP tools live in the Code Mode catalog, which is **not** the same as a
  server that failed to start.
- **The strongest layer is not verified on a live turn.** `permission.evaluate` firing is
  measured; `effect:"deny"` working is measured for `shell` and `read`; the composition on an MCP
  action was deliberately left untested, because a live turn writes a session into your own store.
  Treat the role split as a guardrail under observation, not as an isolation boundary.

Install it explicitly: `.\scripts\install.ps1 -ComputerUse` (POSIX
`bash scripts/install.sh --computer-use`); the installer's main flow never touches it.

**Upgrading takes one restart — and one restart is the floor** *(shipped since **1.9.8** — installs made by the 1.9.7 and earlier installers still do the two-pass in-place dance: history)*. A new version is written into its
own versioned directory, so no file the host is running gets replaced: the install itself happens
while OpenCode is up. That one restart is only what lets the host load the new command, and a
fully zero-restart upgrade is impossible — the host reads its MCP connections at startup, and this
installer never kills a process.

**computer-use 0.0.10 (released, 2027-01-01)** brings the v6.1 desktop indicator (faint 0.24 aurora, 2 px `#E6B450` gold edge, top banner, 84 px cursor glow, Esc stop hook), keeps the 0.0.7 audit knob: `CU_AUDIT_MAX_BYTES` (default 64 MiB — the total-size cap on the audit trail, `0` = no cap), and ships the whole P0–P5 surface below.

**What computer-use 0.0.10 ships (breaking since the 0.0.9 state):** the surface is now **18 tools** — every session is bracketed by `start` (idempotent, optional `label`) and `stop` (`reason: done|abort|need_human`, idempotent and always allowed), and any other tool called before `start` answers `refused:"session-not-started"`; `--budget` defaults to **0 = unlimited** (the old 200 cap is gone) and `--shared` skips the cross-process controller lease; the **session screen filter** is on by default on an interactive desktop (`CU_SCREEN_FILTER=auto`, one extra full-screen window per monitor on top of the indicator's 4, fail-closed, probe in `control_status.filter.probe`; `--indicator off` does not turn it off); `CU_IMAGE_BUDGET_BYTES` is now **16 MiB per `start()` session** (was 4 MiB per process); audit rows move to `<date>/<pid>-<sid8>/s<session_seq:06d>/actions.jsonl` with a 6-digit `action_id` and a `global_seq`; input safety adds injected-Esc immunity, `reserved-hotkey` refusal, terminal-typing refusal (`sensitive-target`, opt-in `CU_ALLOW_TERMINAL_TYPING=1`) and held-key release on `stop`. **P1 adds UIA perception and element actions**: `inspect` (read-only tree with `tree_sha1` + short refs), `click_element` (native UIA Pattern or point click) and `set_value` (`ValuePattern.SetValue` with read-back) through the pure-Python `comtypes>=1.4,<2` dependency (missing / off Windows → `uia_available:false`, the server still runs); `screenshot` / `inspect` return `coord_map`, `click` / `scroll` / `drag` / `move` accept `coord_space:"capture"|"image"` (`coord-basis-missing` without a basis; `drag` takes `path` waypoints `<=64`); window screenshots pick `capture_backend: auto|screen-crop|print-window` (PrintWindow flags 0→2, 1500 ms worker, black/white rejected, fallback `print_window_failed`) and an occluded or hidden target yields `verdict:"capture-contaminated"` + `capture_reason`; zoom a small area with `screenshot(region=[x0,y0,x1,y1], include_image=true, max_width=3840)` and map its pixels with `coord_map`. **P1.5–P5 add**: physical-input yield (`CU_HUMAN_YIELD`, `refused:"user-input-busy"`, mid-action `interrupted:"user-input"|"stop"`, cursor restore `CU_RESTORE_CURSOR`, `CU_APP_ALLOWLIST`/`CU_APP_DENYLIST`); `expect_after` postconditions (`postcondition: pass|fail|unknown` + `checks[]`) and `changed_regions`; the controlled batch tool **`act`** (≤16 steps, first stop wins, 45 s batch cap, per-step audit rows); server-side risk grading (`sensitive` / `consequential` / `reversible`) with `CU_CONFIRM_RISK=1` physical confirmation (`Ctrl+Alt+Shift+F9` approve / `F8` deny, physical keys only, `confirmation-timeout|denied|stale|unavailable`); `--fast` rolling baseline (`fast_reused`), event-driven `wait` (`wake:"event"|"poll"`), `control_status.lease`/`fast`/`wait_events`; and lossless replay (`CU_REPLAY_LOSSLESS=1`, `scripts/replay.py`). **P0.5 adds the virtual-desktop `workspace` tool** (`workspace(enter|leave|status, name?)`, closed schema, not an `act` sub-tool; `CU_EXECUTION_MODE=virtual-desktop` auto-enters on `start` / leaves on `stop`, hotkey switching through the public `IVirtualDesktopManager`, `workspace-not-active` gate, `CU_WORKSPACE_IDLE_S` / `CU_WORKSPACE_ALLOW_MOVE`; five disjoint sets, union 18); **P5-2 adds the executable eval harness** (`cd computer-use; python -m eval.run_eval --mode baseline|uia_act|parallel [--dry-run|--live] [--json] [--task <id>] [--audit-root <dir>]`, exit 0/1/2: deterministic in-process fake world for `baseline`/`uia_act`, `parallel` reports `not_available`, `--live` returns `manual_required`; 3 tasks in `eval/tasks.py`, pure metrics in `eval/metrics.py`; manual VM checklist in `eval/README.md`). **Migration:** wrap old calls in `start({})` … `stop({})` with `try/finally`.

Everything else — how the release directory you left behind gets reclaimed, how a "no" is
remembered so you are never asked twice, the audit format and the undo — lives in a page kept
deliberately apart from the install guide:
[`docs/computer-use.md`](./docs/computer-use.md).

## 🔒 Governance & security

Every tool call runs under one pipeline. Under it sit the guards, and **each can only make a rule stricter**:

- **R6 env protection** (armed by default, `strict`): an env-*file* read by a Team role is a hard **deny** with no consent path — for `read`/`edit`/`glob`/`grep`, including the case where the host reports only the *pattern* as the resource (`grep SECRET .env`). Templates (`*.env.example` / `.sample` / `.template` / `.dist`) stay readable. An env read *inside a shell command* goes to the host's own prompt, decided per command — `git status` asks nothing. Env reads no wildcard can express are refused, never asked, and the audit log records only tool name + category + verdict.
- **R2 dangerous operations:** delete, publish, install, kill, privilege changes — none silently allowed, while the normal verification stack (`npm test`, `tsc`, `git status`) is not gated.
- **Address red lines** (no setting opens them): cloud-metadata, link-local, multicast, reserved and benchmarking ranges, in their IPv4-mapped and DNS64 spellings too — changing the notation is not a bypass.
- **Web allowlist** (a gate, not a wall): on 2.x the domain gate defaults to `["*"]` — open — because a plugin cannot raise the dialog a restricted list would need, and a gate with no door is not a gate. Set `webfetchAllowedDomains` and it becomes a real list: the seed is 22 hosts plus 2 engine seeds while the default seed is in play, parent domains cover subdomains, a custom list **replaces** the seed, and an off-list call **fails closed** with a refusal naming the exits (`privateSpace: "allow"`, or that one hostname on the list).
- **Offload:** three outcomes, not two — offload (payload + preview + handle), **cap keeping addressing** (a browser snapshot keeps every `[ref=…]` line, drops prose, 1200-token budget), **cap keeping tables** (a report keeps its rows, 1600-token budget). A table with a row missing is not smaller, it is broken.
- **Context pruning:** past 70% of the window a settled body becomes a one-line pointer — but only after it was offloaded, so the stub carries a real `tm_fetch` handle. Reply skeleton, GOAL/ACCEPTANCE, provenance, system messages and the board note are never cut.
- **Retries:** a throttle is classified by name and text, then answered per request — 5s / 10s / 20s / 40s / 60s, never shared across requests; the host's own countdown wins when it has one. A hard quota is the billing family only and names no wait.
- **Scope:** every hook fires for every session on the host, so each layer asks "is this one of our eight roles?" first. `build`, `plan` and your own agents stay exactly as a fresh install leaves them; calls whose owner was not identified are left alone and **counted**, and `tm_stats` prints 作用域: 我们 · 他人 · 未判定.

> ⚠️ **When you approve the host's own dialog, pick "once" — not "always".** Verified live: "always" records a far broader rule than the command you saw (approving `Get-ChildItem env:PATH` stores `Get-ChildItem *`), and one saved web rule answers for **every agent session in that project**. The reply says which path let a page in — static allowlist, the dialog you just answered, or a saved rule that answered in milliseconds — because an agent that cannot tell them apart reports "no dialog" as "that site is allowed".

Scratch work is told to live in the OS temp dir and be deleted before a run reports done; the offload / trajectory / memory stores sit under `<repo>/.git/opencode-team/` (outside a git repo: the OS temp dir, sharded per workspace) — never your working tree.

---

## ⚙️ Configuration

**Configuration is JSON, and only JSON.** `team-mode.jsonc` is the single source. There is no environment layer: a `TM_*` variable you set for configuration is inert.

| Layer | Path | Precedence |
|---|---|---|
| **global** | `~/.config/opencode/team-mode.jsonc` (honours `OPENCODE_CONFIG_DIR`) | lowest — every project |
| **project** | `<dir>/team-mode.jsonc`, walking from the workspace **up to the filesystem root** | middle — direct files merge farthest→closest |
| **project** | `<dir>/.opencode/team-mode.jsonc`, same walk | every `.opencode/` file overrides every direct file |
| **system** | `%ProgramData%\opencode\team-mode.jsonc` (Windows) / `/etc/opencode/team-mode.jsonc` (POSIX) | **highest** — the host's managed-settings layer |

That walk and precedence are the host's own config-layering rule, copied rather than invented. JSONC comments are masked at the byte level, so a commented-out key cannot read as live; a layer that fails to parse is skipped **whole**; a single bad key loses only itself, and unknown keys are warned about and never applied.

**It writes itself.** When the global file is absent the plugin creates it — atomically, never overwriting an existing file — with all **62** registry keys present as *comments* under a one-line description. It parses to `{}` and sets nothing until you uncomment. `autoCreate: false` (or `TM_CONFIG_AUTOCREATE=off`) turns that off.

**Red-line keys** (`envProtect`, `r6FineAsk`, `privateSpace`, `webfetchAllowedDomains`, `bashReadonlyAllowed`) are honored **only in the global or `system` layer**. A project file may set them; the value is ignored and reported, because a committed project config must not switch off a guard for everyone who clones the repo. The set is derived from the registry, so a new red-line key is red-line by declaration. **`hostNamespaceGate` (default `on`, not a red-line key)** narrows the host's own built-in namespaced tools (`automation_*` / `opencode_*`): read-shaped calls pass for every role, state-changing calls are lead-only, and a shape the gate does not recognise passes and is counted rather than guessed at.

**Plugin options** live on the plugin entry, not in `team-mode.jsonc`:

```jsonc
{
  "plugins": [
    { "package": "@te-river/opencode-team-mode@latest",
      "options": { "defaultAgent": true, "autoCreate": true, "envProtect": true } }
  ]
}
```

| Option | Default | Meaning |
|---|---|---|
| `defaultAgent` | `true` | Check and report which agent the installer's `default_agent` names. The runtime `ctx.agent` has no `default`; host 2.4.4 exposes `default(id)` on the AgentDraft handed to `ctx.agent.transform`, but its effect is unverified, so the plugin does not rely on it — the installer's `default_agent` is the mechanism. `false` skips the check. |
| `autoCreate` | `true` | Write the inert global `team-mode.jsonc` at boot when absent. |
| `envProtect` | `true` | Scope of `false`/`"off"`: the R6 **fine-grained ask face + extra-deny**. It does NOT lift the env-file path red line or the address red lines — a red line has no consent path. **Shipped as of 1.9.8 (`65f738f`) — releases before 1.9.8 let `off` short-circuit the path face; that bug is fixed.** |

On 2.x an entry is a string **or** an object with `package` and `options`; the 1.x tuple form is rejected outright. Options do arrive — the object form is what the boot row reads back. Retention is configuration rather than an option: `blackboardTtlDays` (default 7) sets the blackboard and handle TTL.

**Model choice.** Every judgement — triage, decomposition, dispatch briefs, synthesis, review verdicts — flows through the Lead, so a weak model there degrades the whole pipeline. Pin your best reasoning model to `team`:

```jsonc
{
  "agent": {
    "team": { "model": "anthropic/claude-opus-4-5" },          // Lead earns your best model
    "implementer": { "model": "anthropic/claude-sonnet-4-6" }, // specialists tolerate cheaper
    "researcher": { "disable": true }                          // or drop a role entirely
  }
}
```

Your own definitions win; the plugin never clobbers them. The one rule that makes the layer trustworthy: **`CONFIG_KEYS` is the registry and the single source of truth** (**62 keys**) — a key absent from it is reported and never applied, and `tm_stats` renders per-key source, skipped layers, unknown keys and the red-line attempts it ignored. The newest non-red-line keys are the computeruse auto-update trio `mcpAuto` / `mcpAutoServerName` / `mcpReleasesDir` (defaults `"on"` / `"computeruse"` / `""` — they keep an installed computeruse MCP from drifting behind the latest release); before them `nestedCliGuard` (default `"on"`): inside a Team session it refuses a shell command whose first executable token is `opencode` / `opencode-cli` / `claude` / `codex` / `gemini`, while the `opencode plugin …` management commands and the documented zero-token sandbox boot (`--standalone --model nope/nope`) pass.

**Three `TM_*` names survive as internal / test switches — not configuration:** `TM_STORE_RECLAIM` (overrides `storeReclaim`), `TM_V2_PROBE` (a JSONL path where the surface probe records the host's real tool ids, action names and argument key **names** — names and counts only, never a command line, path, URL or value), `TM_CONFIG_AUTOCREATE` (`off` suppresses the inert template).

---

## ❓ Troubleshooting

**Will this eat my tokens?** The opposite is the point. Offload, ~120-token previews and Code Mode exist because a seven-role pipeline naively bolted onto one context window *would* eat your tokens. The governance is the token-saver; `tm_stats` shows the count.

**A `TM_*` variable I set does nothing.** Correct — configuration moved to JSON. Move the value into the matching registry key in `team-mode.jsonc`, then run `tm_stats`: its layered-config section names each key's source file, so a value you thought was accepted shows up as coming from somewhere you did not edit.

**A red-line key in my project file was ignored.** By design. Those five are honored only in the global or `system` layer, and `tm_stats` names the attempt instead of dropping it silently.

**The plugin will not update itself?** The code follows `@latest` — the host checks at startup and every 24 h and hot-reloads a newer version; a local directory entry or an exact version changes only when you change it. If the host keeps loading a previous version, the boot probe's `entrypoint=` line says which copy is running — if it points outside the host's own cache, a `~/package.json` is pinning a different copy; that line is the diagnosis, not a guess about cache layers. Prompts and permission triples are separate: re-run the generator after a release that changed them (Quick start has the three-command update).

**`AGENT NOT FOUND: "Team"`.** The file name is the agent id, and Windows / APFS keep the existing spelling when a write opens that file through another one — so a pre-1.7.2 `team.md` survived every install and the host registered a lowercase lead. Use `--agent team`; the installer's reclaim step renames a case-only entry once it has proven it is the same file.

**Can agents call tools in parallel?** Yes, and it is designed for it: concurrent `tm_search` / `tm_webfetch` / `tm_fetch` get distinct step ids and isolated payloads, and a regression there turns the suite red before it reaches you.

**Desktop only, or CLI too?** Both. The desktop adds the coloured role picker; the governed tools and the whole workflow are host-agnostic. Interactive browsing is the host's own catalog, so CLI / standalone has no browser — reported as a gap, never simulated.

**What happens if I ignore a host permission prompt?** That is the host's timer, not this plugin. The plugin can only reject: it never self-allows, every guard it installs only tightens, and a session it does not recognise as one of ours is left exactly as it found it.

---

## 🗑️ Uninstall

1. Remove the Team entry from the **`plugins`** array. On 2.x also delete the generated `~/.config/opencode/agents/*.md` and `commands/team-*.md`, and the `default_agent: "Team"` line if you no longer want it.
2. Delete the cache directory if you want the disk back (commands in [Quick start](#-quick-start) / [Troubleshooting](#-troubleshooting)).
3. Restart OpenCode. Agents, commands and tools are gone. The stores under `<repo>/.git/opencode-team/` and the global memories under `~/.opencode-team/` are ordinary files — delete them whenever. The global `team-mode.jsonc` is yours to keep or remove; delete it and the next install writes a fresh inert one.

No DLLs harmed. Nothing was ever written to your working tree.

---

## 📄 License

[Apache License 2.0](./LICENSE)

- [npm](https://www.npmjs.com/package/@te-river/opencode-team-mode) — `@te-river/opencode-team-mode`
- [Install guide (**OpenCode 2.x**)](./docs/installation-v2.md) — the supported path; the eight roles and six commands are generated into the config directory (the plugin can register agents at runtime, but the files are the contract: explicit permissions, and runtime registration surviving the config merge is unverified); the page opens with a copy-paste install / update / verify TL;DR
- [Install guide (1.18.x)](./docs/installation.md) — **historical only**: that personality was removed in the 1.7.0 line
- [OpenCode](https://opencode.ai) · [docs](https://opencode.ai/docs) · [plugin API](https://opencode.ai/docs/plugins)
- Module map, per-layer seams and every measured host fact: [AGENTS.md](./AGENTS.md); dated evidence behind each v2 claim: [docs/v2-port-notes.md](./docs/v2-port-notes.md)

Issues and PRs welcome — especially measured reports of engine behaviour (search engines change shape often, and the extractor is deliberately lenient rather than telepathic).
