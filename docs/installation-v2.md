# TeamMode on OpenCode 2.x — Installation / 安装指南（v2 专用）

> **Read this page instead of `installation.md` if your host is OpenCode 2.x.**
> The two generations are not variants of one install: a 2.x plugin **can** register
> agents and commands at runtime (`ctx.agent.transform` / `ctx.command.transform`; 2.4.5
> measured create → `ctx.agent.get` read-back), but this package still ships the seven Team
> roles and six `/team-*` commands as **config files** it generates — the permission matrix
> is explicit and reviewable only there, and whether a runtime-registered agent survives the
> config-directory merge into real requests is unverified. Several v1 mechanisms have no v2
> equivalent at all. `installation.md` describes the 1.18.x path **as the 1.6.x-era v1
> package ran it**: the `server` personality has since been deleted, the package now
> exports `{id, setup}` alone, and a 1.18.x host ignores `setup` — so the current
> package does not load there at all. That page is history, not an install path.
>
> 如果你的宿主是 OpenCode 2.x，请看本页而不是 `installation.md`：2.x 的插件**可以在 setup
> 里注册** agent 和命令（`ctx.agent.transform` / `ctx.command.transform`，2.4.5 实测创建后
> `ctx.agent.get` 能读回），但八个角色和六条 `/team-*` 命令仍以**配置文件**的形式由本包生成：
> 权限矩阵只有写在文件里才是显式、可评审的，而 runtime 注册的 agent 能否活过配置目录合并、
> 进入真实请求尚未验证；v1 的几处机制在 v2 上根本没有对应物。`installation.md` 讲的是 1.18.x 在 **1.6.x 时代 v1 包**下的
> 装法：`server` 人格此后已被删除，本包现在只导出 `{id, setup}`，而 1.18.x 宿主根本不读
> `setup`——当前发布的包在 1.18.x 上加载不了。那一页是历史记录，不是安装路径。

Find out which one you are on / 先确认你在哪一代：

```bash
opencode --version        # 2.x → this page ;  1.18.x → installation.md, which documents
                          # the 1.6.x-era v1 package — the CURRENT package does not load
                          # there at all, so on 1.18.x it is history, not an install path
```

---

## Part A — English

### TL;DR — install · update · verify

**Install** (three commands; `<pkg>` = the installed copy,
`~/.config/opencode/node_modules/@te-river/opencode-team-mode`, on Windows
`%USERPROFILE%\.config\opencode\node_modules\…`; the key is `plugins` and the host
installs the package itself):

```bash
opencode plugin add "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs   # 8 roles + 6 commands → ~/.config/opencode
opencode service restart               # not `opencode reload` (#57719); then "default_agent": "Team" (Step 3)
```

**Update** — re-run the generator only when the CHANGELOG says prompts or permission
triples changed:

```bash
opencode plugin update "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs   # only when prompts / triples changed
opencode service restart
```

**Verify** — four session-free checks, none creates a session (never `opencode run`):
① `opencode plugin list --builtin` — the installed copy the restarted host runs;
② `opencode plugin check "@te-river/opencode-team-mode@latest"` — what the config resolves
to (the exact config string, not the bare name); ③ the boot log's `msg="loading plugin" …
entrypoint=…` line plus our `v2-boot` row (`plugin_version`, `tools_registered: 9`);
④ re-running the generator reclaims `skills/team-*` directories a previous version created — only entries carrying our marker are deleted, your own skills are kept.

`plugin update` printing `No plugin updates available` or `Transport: timed out` is **not**
a failure — the verdict is ① and the newest
`~/.cache/opencode/npm/@te-river/opencode-team-mode@latest/<timestamp>/` directory. Long
form: Steps 1–4 below; symptoms: the troubleshooting table.

### The official CLI is the main path

The three commands above are the flow the host itself documents (Step 1 has the copyable
block). Stop there unless something goes wrong.

#### Background — the installer (automation / repair path)

`scripts/install.sh` / `scripts\install.ps1` are **not** part of the main path: they are the
automation / repair path. They detect the host major version and run the same three steps end
to end on 2.x (plugin entry → generate roles and commands → `default_agent` last, with a
read-back from disk) — use them for a migration or a config that was hand-edited. Two things
about them are said rather than implied:

- the version probe also asks the **desktop app** (`@opencode-aidesktop\opencode-cli.version`,
  then the bundled `opencode-cli.exe --version` — both at the app root since 2.6.0, the Rune
  rewrite; older ≤2.5.x installs keep them under `resources\`), because the desktop install
  does not put `opencode` on `PATH` — on such a machine a PATH-only probe answers "not found"
  while 2.0.16 is running;
- this v2 branch **has been exercised end to end on a live 2.0.18 host** with `HOME` and
  `USERPROFILE` redirected (both front-ends): exactly one `loading plugin` line for Team, no load
  failure, `v2-boot tools_registered:9`, a foreign plugin entry left intact in each config file,
  and the legacy `.json` still strict-parseable afterwards. Running it — not reading it — found
  and fixed two defects: `ours()` did not recognise a working-tree path spelling (so the next run
  would have added a SECOND entry, the double load this function exists to prevent), and
  PowerShell's `Copy-Item <src>\* <dst>` threw mid-copy when the destination did not exist yet,
  leaving a half-copied package. The manual steps below are the reference: if the installer
  misbehaves on YOUR host, follow them and report which step said what.

### What is different on 2.x (read this before the steps)

| | OpenCode 1.18.x | OpenCode 2.x |
|---|---|---|
| The eight roles | injected by the plugin at boot — the 1.6.x-era v1 package shipped **six**; `computerUser` and `brainstorm`, the seventh and eighth, are v2-line roles | `~/.config/opencode/agents/*.md`, written by the generator below — a plugin cannot add an agent |
| The six `/team-*` commands | injected by the plugin | `~/.config/opencode/commands/*.md`, same generator |
| Default agent | filled only if the user left it alone | **the installer writes `default_agent: "Team"`** — the 2.1.x plugin ctx has no `agent.default` at all (`typeof === "undefined"`), so a plugin cannot promote anything, and the boot row reports which role the installer named (`agents_default: installer:Team` / `installer:other`); `default_agent` in config is the checkable part. Opt out with `{ "package": "@te-river/opencode-team-mode@latest", "options": { "defaultAgent": false } }` in `plugins` — the object form, not the 1.x tuple (measured 2026-10-06: a tuple is rejected with `path=$.plugins.1 kind=invalid`, the object form is delivered) |
| Non-blocking commands | `tm_pty` — **removed with v1 support** | **not registered at all** — the v2 plugin context has no pty domain, so the tool could only ever report its own missing seam. Run a slow step as its own `shell` call (one per call, each with its own `timeout`) and tee the output to a log you can read back |
| File access | `tm_read` / `tm_grep` / `tm_bash` — **removed with v1 support** | the host's own `read` / `grep` / `glob` / `shell` — **governed anyway**: oversized results are offloaded through `tool.execute.after`, and out-of-project paths go through the host's own `external_directory` permission (a dialog, where v1 had a hard refusal) |
| Batch calls | `tm_ptc_run` — **removed with v1 support** | the host's own `execute` (Code Mode) |
| Interactive browsing | `tm_browser` (our own playwright/CDP browser) — **removed in 1.7.0** | **the host's own `browser_*` tools are the only browser** — they are the one the desktop renders in its side panel (`docs/research/browser-pane.md`). The plugin policed the host catalog until the 2026-11-07 user decision deleted `src/host/v2-browser-gate.ts` — URL / address / env-file checks there are gone; what remains is the permission matrix's role visibility (who is offered `browser_*` at all) and the snapshot capping below. Snapshots are capped, not offloaded, so every `[ref=…]` the next click needs stays in context. **Known cost:** on a host with no native browser catalog (CLI / standalone) there is now no browser at all — the agent reports that gap rather than simulating one. Calling convention: `evaluate` takes `{tabID, script}` where `script` is an expression and the return value must be stringified; snapshot tokens read `@e8 [link]` |
| Sub-agent settlement | the host `event` hook | `ctx.event.subscribe()` — zero-dependency async iterable, filtered by event-type name (`src/host/v2-events.ts`). Without it `tm_join` cannot tell a settled child from a running one; `tm_stats` reports what the feed forwarded and which type names went unrecognised (names only, never payloads) |
| The task ledger | the host's `todowrite` | **`tm_ledger`**, stored in the host's `ctx.storage` (v2 has no `todowrite`) |
| Asking the user | the host's official per-request dialog | **a plugin cannot open a dialog on v2.** Governed calls that would have asked instead **fail closed** with a refusal that says why. The dialogs you do see are raised by the host itself (permission rules, out-of-project access) |
| Web access | a 22-host allowlist + the confirm dialog | **the domain gate is off** (`webfetchAllowedDomains` defaults to `["*"]` on v2): a 2.x plugin cannot raise a dialog, so "approve to proceed" was an instruction to wait for a window that never opens. Address classes are still policed — cloud-metadata / link-local / reserved ranges are refused under every setting, and private space (RFC1918, CGNAT, ULA, IPv6 link-local, `.localhost`) is refused too, but the refusal now names both exits instead of promising a click: `"privateSpace": "allow"` in the global `team-mode.jsonc` (opens the class) or that one hostname in `webfetchAllowedDomains` (opens exactly it). **Loopback (`127/8`, `::1`, `localhost`) is served by default** — it reaches only a service the user started on their own machine, and a gate whose only exit is a dialog the plugin cannot raise is a wall, not a gate |
| Sub-agents | needs `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true` | native; the plugin forces `background: true` on the **lead's** `subagent` calls and `background: false` on **brainstorm's** nested ones (one level, since 2026-12-15 — the guard whitelists the six specialists as subagent targets and refuses every other target (team, brainstorm, general, explore, unknown); a child session's background wake-up has no receiver), so **do not set that env var for 2.x** (it is a v1 workaround and changes nothing here). The mirror rule (`78e7d48`, **shipped in 1.9.8** — builds released before 1.9.8 do not have it): a truthy `background` on a **non-lead** Team session's own tool call is rewritten to `false` and the call runs in the foreground — a settled child has no receiver for a late background wake-up, so the result would be silently dropped. The lead is never rewritten, and `subagent` is skipped by that layer so the two forces cannot meet one call |
| Effect on your other modes | the plugin's hooks are global | **none.** Every hook checks the session's owner first, so `build`, `plan` and any agent you installed yourself stay exactly as a fresh OpenCode leaves them — no tool is deleted from their requests, no temperature is set, nothing is offloaded, no permission is tightened, no dispatch is converted to background |

### Prerequisite

OpenCode 2.x (desktop or CLI) and Node.js on PATH (the plugin runs on the host's own
runtime; the Node-20 Playwright engine is **not** needed any more — it belonged to the
self-built `tm_browser`, which `1.7.0` removed in favour of the host's own `browser_*`).

### Step 1 — Install the plugin

The host's own CLI is the main path; the installer is the same three steps automated (see
above). Both continue at Step 2 and end at the same Step 4 checks.

**In order — the last line only after Step 3:**

```bash
opencode plugin add "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs        # 8 roles + 6 commands into ~/.config/opencode
# Step 3: write "default_agent": "Team" — LAST, once the role files exist
opencode service restart
```

`<pkg>` is the installed copy: `~/.config/opencode/node_modules/@te-river/opencode-team-mode`
on POSIX, `%USERPROFILE%\.config\opencode\node_modules\…` on Windows (Step 2 repeats the
exact path). The installer (`scripts/install.ps1` / `install.sh`) runs the same sequence and
reads `default_agent` back from disk.

`plugin add` accepts a registry name/version/range or a Git specifier — **not** a tarball, not
an npm alias, and not a local path ("Plugin target must be an npm registry package or Git
package specifier"). Git accepts the hosted shorthand (`github:acme/plugin#main`), HTTPS and
SSH (a private repo reuses your existing credentials), plus `::path:` to pick a subdirectory.
A local **directory** entry therefore has to be written into the config by hand — see below.

Whichever path you used, the key is **`plugins`** (plural), and one line in it is the whole
install: the host resolves the entry and **installs the package itself at startup**. There is
nothing to `npm install` first and no plugin cache to purge (`plugin add` writes this same key
into `opencode.json`, which is why the entry may appear there).

```jsonc
// ~/.config/opencode/opencode.jsonc
{ "plugins": ["@te-river/opencode-team-mode@latest"] }
```

If `npm` is slow or blocked (common on mainland-China networks), point it at a registry
mirror before the host's first install — the host resolves this entry with npm itself:
`npm config set registry https://registry.npmmirror.com`.

Two facts about that file, both measured on 2.0.16 / 2.0.18 and both easy to get wrong
from 1.18.x habits (`docs/research/plugin-loader-contract.md` has the host's own code):

- `opencode.json` and `opencode.jsonc` are **both parsed and merged**. The 1.18.x rule
  "jsonc overrides json" is false on 2.x, and acting on it — copying the old file forward
  — puts the same plugin in both, which **loads it twice** (two personalities, the same
  tools and hooks bound twice) with no warning.
- The host's dedupe matches only an **identical string**. `@te-river/…@latest` in one file
  and `./vendor/team-mode` in the other is two entries, not one plugin.

Beyond those two measured traps, the rest follows the official plugin contract
(`https://opencode.ai/docs/plugins/`):

- **What an entry may be:** package name / version / range, local **directory**, relative
  path, absolute path, `file://`, or the object form `{ "package": …, "options": { … } }`.
  A relative path resolves against **the config file that contains the entry** — not the
  cwd, not the project root.
- **Discovery:** every discovered `.opencode/plugins/` auto-loads the `.ts` / `.js` files and
  the package directories directly under it; the global equivalent is
  `~/.config/opencode/plugins/`. A `plugins/` folder sitting next to the project-root
  `opencode.json(c)` is **not** auto-discovered — write the directory into the config.
- **Control:** entries are processed in order; `-<id>` disables one, `*` disables all, `.*`
  disables by ID prefix, and a later id re-enables. `-opencode.fork-notice` silences the fork
  notice. `opencode.config.policy` and `opencode.provider.opencode` ignore removal by design —
  a repository cannot switch organisation policy off.

A **local directory** is the other legal spelling, and the one a development tree needs:

```jsonc
{ "plugins": ["./vendor/team-mode"] }        // relative to this file, or an absolute dir
```

The target **must be a directory** — the official plugin docs state that a single FILE is
skipped. The host loads the directory's `server` or `index` module; a `package.json#exports`
map is honoured for an installed package but not for a path, and a directory whose entrypoint
does not resolve is skipped **silently**: no error, no log line, no plugin. This package ships
a root `index.js` for exactly that reason. A watched config directory change reloads plugins
automatically; at service start the host uses the cached package plugins first, installs
missing packages in the background and checks unpinned npm/Git updates. A local dependency
outside the watched config dirs may still need `opencode service restart`.

#### Doing this as an agent, on someone's machine

The installers (`scripts/install.sh`, `scripts/install.ps1`) encode the same procedure; if
you are an agent working for a user who prefers not to run them, follow these steps and do
not skip the last one. Never claim an install without the arrival check — a config write
returning cleanly is not evidence the plugin loaded.

1. Read both `~/.config/opencode/opencode.jsonc` and `opencode.json`. Count how many
   entries anywhere in them name this package (`opencode-team-mode`, case and hyphens
   vary). More than one → the plugin is loading twice; fix that before anything else.
2. Write **one** entry, into the file that already holds the user's other keys (prefer the
   `.jsonc`, since that is where previous installers wrote). Keep every entry that is not
   ours, keep the comments, and leave no comma dangling before `]` — the host tolerates it,
   the next hand edit may not.
3. Generate the roles and commands (Step 2). A 2.x plugin *can* register agents at
   runtime, but this package's contract is the generated files (explicit permissions; whether
   runtime registration survives the config-directory merge is unverified), so without these
   fourteen files (8 roles + 6 commands) Team does not exist however well the plugin loaded.
4. Set `default_agent: "Team"` **last** (Step 3) — a default naming agents that are not on
   disk makes the host fall back to `build` silently.
5. Verify, in this order, and report what you actually saw. **Every check here is
   session-free: do NOT run `opencode run` (not even a `--model nope/nope` boot probe)
   and do NOT start a session to verify — each one leaves an empty session in the
   user's desktop list.**
   - `opencode service restart` (or restart the desktop), then run the version checks from
     Step 4 (`opencode plugin check "<the exact config string>"`, `plugin list --builtin`,
     the boot line's `entrypoint=`), then read the evidence the boot already wrote — no turn:
     - the host log → exactly **one** line `msg="loading plugin" id=<our entry>
       entrypoint=file:///…/<timestamp>/…/dist/index.js`, and **no** `failed to load plugin` naming us;
     - the newest run's `steps.jsonl` under the workspace's
       `.git/opencode-team/trajectory/runs/` → a `v2-boot` row (`step_id:"v2-boot"`,
       written at `setup()` before any session exists) with `tools_registered: 9`,
       `request_hooks` / `guard_hooks` attached, and `storage_probe: round-trip`
       (the `ctx.storage` write-read round-trip that `tm_ledger` depends on).
   - If the log shows nothing at all about our id, the entry is under a key the host does
     not read (`plugin`, singular) or the directory has neither a `server` nor an `index` module. Both failures
     are silent by design; the absence of an error is not a success signal.
   - The live-session view (`tm_stats` section `启动与人格` with the role-visibility line,
     the JIT-offload demo, a `tm_ledger` smoke test) is OPTIONAL — Step 4 segregates it.
     Run it only in a session the USER starts themselves, and say out loud that this
     creates a session.
6. Say which of the two spellings you left installed, and whether the package came from
   npm or from a local path — the Extensions panel cannot tell them apart (a loader file
   named `team-mode.js` and a directory whose plugin id is `@te-river/opencode-team-mode` print identically).

### Step 2 — Generate the eight roles and the six commands

This is the step 2.x exists for and the v1 installer never needed. Run the generator
that ships **inside the installed package** — never copy the markdown by hand, or the
prompts drift away from what `dist/agents.js` actually exports — there is no v1 injection
path left to compare against:

```bash
# the installed copy of this package (global config's node_modules):
node ~/.config/opencode/node_modules/@te-river/opencode-team-mode/scripts/gen-v2-config.mjs

# preview without writing:
node …/scripts/gen-v2-config.mjs --print
# write somewhere else (a project's .opencode/, a temp dir for a check):
node …/scripts/gen-v2-config.mjs --dir ~/.config/opencode
```

Expected output: `共 14 个文件（角色 8 + 命令 6）` — the generator projects every key of
the `agents` export, and `computerUser` and `brainstorm` are the seventh and eighth roles. It is idempotent — re-running
writes nothing and prints `已是最新`. A file it did not generate (no marker) is
**refused**, not overwritten, so your own `agents/Team.md` survives; `--force` overrides that.

On Windows the installed path is
`%USERPROFILE%\.config\opencode\node_modules\@te-river\opencode-team-mode\scripts\gen-v2-config.mjs`.

The generated `agents/<role>.md` carries the role's `description` / `mode` / `color` /
permission triples in frontmatter and the **v2 variant** of the prompt in the body: the
generator rewrites every sentence that named a retired tool, and it **fails the run** if a
rewrite rule stops matching the source. That is deliberate — a v2 model told to call
`tm_read` costs the round the mandate exists to save.

### Step 3 — Make Team the default, in config

The plugin cannot set this for you: host 2.1.x gives the plugin ctx no `agent.default`
at all (`typeof ctx.agent.default === "undefined"`, measured 2026-10-25 — the domain is
`get / list / transform / reload`), so nothing calls `default("team")` any more and the
config key is the only mechanism. The boot row reports what it read from disk
(`agents_default: installer:Team` / `installer:other` / `missing` / `no-config`), which is
what you verify:

```jsonc
{ "default_agent": "Team" }
```

**Order matters:** set it only after Step 2 wrote the role files. A default naming a
missing agent makes the host fall back to `build` **silently** — you would see Team
working in a new session and nothing explaining why it stopped. Note also that
`default_agent` does not change the agent already stored on an existing conversation;
it applies to new sessions.

### Step 4 — Restart and verify (session-free)

```bash
opencode service restart   # official: restart the background server (the desktop reconnects)
# Do NOT use `opencode reload` — it crashes on 2.1.2's service-attach path
# (upstream anomalyco/opencode#57719). `opencode service status` checks the service.
```

**The mandatory checks below create NO session.** Do not run `opencode run` — not even
the `--model nope/nope` boot probe — and do not open a session to verify: every run
leaves an empty session in the user's desktop list. The plugin writes its boot evidence
at `setup()`, before any session exists; read that evidence directly.

Short version — one verdict, not the command echo:

```bash
opencode plugin check "@te-river/opencode-team-mode@latest"   # what the config resolves to
opencode plugin list --builtin                                # what is installed
```

The verdict is the second line plus the newest timestamp directory under
`~/.cache/opencode/npm/@te-river/opencode-team-mode@latest/`; plain `opencode plugin list`
may keep printing an old version. The checks below spell the same judgement out.

Five checks, in this order — the first three answer **different** version questions and
they disagree on purpose (measured 2026-12-05 on host 2.4.5):

1. **Which version does the config resolve to?**
   `opencode plugin check "@te-river/opencode-team-mode@latest"` → `1.10.0 (current)`.
   The target must be **the exact string in your config**: the bare package name fails with
   `Error: Plugin is not configured: @te-river/opencode-team-mode`.
2. **Which version is installed?** `opencode plugin list --builtin` — the built-in listing
   shows the installed copy (`1.10.0`). Plain `opencode plugin list` may keep printing the
   OLD version after an update (it printed `1.9.10` here while `--builtin` printed `1.10.0`),
   so it is not evidence that the update failed. Nor is `opencode plugin update` printing
   `No plugin updates available` — it does that after the new version is already installed
   (see Updating).
3. **Which version is actually running?** The host's boot line names the directory it
   loaded: `msg="loading plugin" id=<our entry> entrypoint=file:///…/<timestamp>/node_modules/
   @te-river/opencode-team-mode/dist/index.js`; our own `v2-boot` row carries
   `plugin_version`. Either is the running copy — a config entry, a `list` line or a cache
   directory only says what is on disk.
4. `ls ~/.config/opencode/agents` shows the **eight** role files (`Team`, `architect`,
   `implementer`, `reviewer`, `tester`, `researcher`, `computerUser`, `brainstorm`). The picker itself
   lists `Team` only — every specialist is `mode: subagent`, so it runs in a child session
   rather than appearing as a picker entry. `opencode agents` prints the whole set.
   Re-running the generator reclaims `skills/team-*` directories a previous version created — only entries carrying our marker are deleted, your own skills are kept.
5. Config, read back from disk: exactly **one** plugin entry pointing at our package
   across `opencode.json` + `opencode.jsonc` (two entries load the plugin twice), and
   `default_agent: "Team"`. The newest run's `steps.jsonl` under the workspace's
   `.git/opencode-team/trajectory/runs/` (non-git workspaces use the sharded tmpdir
   fallback) adds the rest of the boot evidence: a `v2-boot` row with `tools_registered: 9`,
   `request_hooks` / `guard_hooks` attached, `agents_default: installer:Team`,
   `plugin_version`, and `storage_probe: round-trip` (the `ctx.storage` write-read
   round-trip that `tm_ledger` depends on).

On the desktop, **Settings › Extensions › Plugins** lists what the desktop's own server
loaded; its switch turns the desktop UI off only, and **Reload** retries after a failed
load. To switch a plugin off entirely add `-<id>` to `plugins`. This package exports no
`./gui-experimental`, so it contributes no panel of its own.

#### Optional — live-session checks (only if the user wants them)

**These create a session.** They are NOT part of the automated post-install verification:
run them only in a session the USER starts themselves, after telling them it will appear
in their session list.

- A new session starts as Team. Ask: `tm_stats` — the reply has a
  **启动与人格** section showing the v2 boot line: which tools were registered, whether
  `tool.execute.after` / `permission.evaluate` / `session.context` attached, the probe's
  counts, and `storage_probe`, plus the `作用域` line. The role check is the visibility
  line, not a missing-names field (the boot row's `agents_missing` is gone): it
  distinguishes 已装而看不见 — `agents_editor_unseen` with `agents_resolved_in_request`
  non-empty, because the host really resolved those ids in a request — from 本进程无法区分,
  since `ctx.agent.transform` is a snapshot from BEFORE the config directory merges.
  "Step 3 has not run" shows up at the host (`--agent Team` does not resolve), never as a
  row in this table.
- **JIT actually governs the host's tools**: ask Team to run a command that prints a lot
  (e.g. `dir /s` / `ls -R` on a large tree). The tool result should come back as a short
  preview with an offload handle, not the whole dump. If it comes back verbatim, the
  offload layer is not attached — `tm_stats` says so.
- `tm_ledger { action:"add", text:"smoke test" }` answers with an id and
  `已写入 ctx.storage`. That is the v2 ledger being live.

### Optional — computer use (real desktop)

**This is the only part of this guide about desktop control, and it is a POINTER.** Read
further only if Step 0 says the user already configured it, or if the user asks for the
feature. **Do not read [`computer-use.md`](./computer-use.md) in passing** — that page
carries the upgrade procedure, the boundaries and the audit format, and a Team agent
installing the plugin has no business picking desktop-control instructions up on the side.

**Instructions for the agent doing the install.** Do these steps in order, literally.

**Step 0 — detect first, talk second.** Read the global `~/.config/opencode/opencode.jsonc`
(and `opencode.json`, and the project's `opencode.json(c)` if there is one) and look for
`mcp.computeruse` **or** `mcp.servers.computeruse` — **either one means the user already
decided**, so both count as "already configured". Only `mcp.computeruse` is the shape the host
was **measured** to load on 2.2.1 (`mcp connected server=computeruse …`), and it is the
only one we ever write; the other is checked so a hand-written legacy entry is never re-asked.
Also check for the decline marker `<config dir>/team-mode.computeruse-declined`.

- **Either one exists → ask NOTHING, write NOTHING.** Print one line —
  `computer use: already configured (skipping the question)` — and continue with the next
  section. This covers a previous **yes** and a previous **no** alike, which is what makes
  "never ask twice" structural instead of a promise: an already-configured user is never
  re-asked, and no agent has to remember anything.
- Neither exists → Step 1.

**Step 1 — ask ONCE, in ONE message.** Do not split this into follow-up questions:

> Install the optional **computer use** MCP server? It lets Team (the lead) and the dedicated
> `ComputerUser` specialist take screenshots and drive the mouse and keyboard on **this real
> desktop** — any window. The other roles are deliberately **not** given the mouse: `researcher`
> is the role that reads untrusted web pages, and `tester` is not a desktop driver either. Two
> hard boundaries: **elevated (UAC) windows are unreachable** (only a Windows
> process can touch the secure desktop), and **there is no per-action confirmation** — typing
> into a terminal is delivered as keystrokes, so it **bypasses this project's R2/R6
> classifiers** and the env-variable red line simply does not exist on that path. It is
> **optional**; Team works without it. Install it?

**Step 2 — act on the answer.**

- **Yes** → run `.\scripts\install.ps1 -ComputerUse` (POSIX: `bash scripts/install.sh --computer-use`).
  Relay its own "already present / skipped" or undo text **verbatim** — do not paraphrase it.
  Then `opencode service restart` — **once, and one is the floor shipped with 1.9.8**: the
  per-version release directory (`b3393a3`) is in the published installer now; 1.9.7 and earlier
  ran `uv tool install --force` in place, so on those builds Windows refuses to replace the exe the
  host is running and the procedure was the old two-pass one (remove the entry → restart →
  install → restart — history). The 1.9.8 installer also runs `--selftest` against the
  directory it wrote (`<releases>/<version>/computeruse-mcp/Scripts/computeruse.exe`, POSIX
  `.../computeruse-mcp/bin/computeruse`; a 1.9.7-era entry points at
  `<uv tool dir>/computeruse-mcp/Scripts/computeruse.exe`) and writes **zero config bytes** if
  that exited non-zero. The remaining check is OPTIONAL and creates a session: only in
  a session the USER starts themselves, ask for `tm_stats` — the new **计算机使用**
  section must name the tool ids it actually saw (the install itself is already verified
  session-free by Step 4's boot evidence).
  **The tool names are measured at runtime, never assumed** — the plugin records what actually
  arrived (the measured spelling is `computeruse.control_status`), so do not write a specific
  name into any summary of yours before `tm_stats` has shown it. The role split is enforced at
  three layers and only the first two are hard: `permission.evaluate` (the host fires it for MCP
  actions), the inner `execute` event, and a program-text scan that a dynamically assembled name
  can slip past — and a bypass is recorded as `computeruse_bypass`, never silently allowed.
- **No** (or "not now" / "unsure" — treat them the same) → record the refusal, then say
  `noted — I won't ask again`. Write the marker — the one thing that cannot start anything:

  ```bash
  CFG_DIR="${OPENCODE_CONFIG_DIR:-$HOME/.config/opencode}"
  mkdir -p "$CFG_DIR"
  printf 'declined %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$CFG_DIR/team-mode.computeruse-declined"
  ```

  PowerShell:
  `New-Item -Force "$env:USERPROFILE\.config\opencode\team-mode.computeruse-declined" | Out-Null`
  (the host honours `OPENCODE_CONFIG_DIR`; use it here too if it is set).
  **Why a marker and not a disabled MCP entry:** any `mcp.*` entry is one edit away from
  spawning a process, and the shared config helper refuses a spec without a real `command`
  array (`scripts/lib/config-surgery.cjs`), so a `{"enabled":false}` stub could not even be
  written through it. A text file in our own name cannot start anything, and Step 0 reads it.

**Undo (say this out loud for either branch).**

```bash
node scripts/lib/config-surgery.cjs <cfg> mcp-remove computeruse # 1. remove the key
rm -rf <releases root>                                       # 2. on the 1.9.8+ installer (b3393a3):
                                                             #    %LOCALAPPDATA%\te-river\computeruse\releases
                                                             #    ${XDG_DATA_HOME:-~/.local/share}/te-river/computeruse/releases
uv tool uninstall computeruse-mcp                            # 3. a 1.9.7-era (pre-1.9.8) install — that tool
                                                             #    lives in uv's own tool dir, not under <releases>
rm -rf "%LOCALAPPDATA%/te-river/computeruse"                 # 4. the audit trail (and on 1.9.8+, every release dir)
rm -f <config dir>/team-mode.computeruse-declined                # 5. only if you declined
```

**What this feature is not.** It is not a security boundary — it is a blast-radius limiter
(action budget, an audit trail under `%LOCALAPPDATA%/te-river/computeruse`, an emergency-stop
hotkey, a human in the room). Screen content is **untrusted input**: `researcher` is the role
that reads web pages, so a page that says "type X into the terminal" is aimed exactly at it.
That combination — screen control plus untrusted page content — is the highest-risk one in
this product; the mitigations are the budget, the audit trail and you watching, not a prompt
sentence asking the model to be careful.

### Updating / 更新

The entry this page installs is `"@te-river/opencode-team-mode@latest"`, and that spelling
decides how an upgrade reaches you: the host checks a spec that declares what it follows
(`@latest`, a `^1.2.0` / `~1.2.0` / `1.x` / `>=… <…` range, `github:acme/plugin#main`, a Git
`semver:` range) **at startup and every 24 h**, installs a newer version and hot-reloads it;
a version that fails to load leaves the old one running and installed.

**The shortest update:**

```bash
opencode plugin update "@te-river/opencode-team-mode@latest"
# only when this release changed prompts or permission triples (check CHANGELOG):
node <pkg>/scripts/gen-v2-config.mjs
opencode service restart
```

`<pkg>` is the installed copy, exactly as in Step 1.

- **Prompts and permission triples do NOT follow the package.** They live in the generated
  `agents/*.md` / `commands/*.md`, which the package never rewrites at runtime — so any release
  that changed a prompt or a triple needs the generator again, or you run new code against old
  prompts. Re-running is cheap: unchanged files are skipped (`已是最新`).
- **The installer remains the one-key automation/repair path, not the only update route.**
  Re-running `scripts/install.ps1` / `install.sh` replaces (never appends) our entry, rewrites
  `default_agent` and reads it back, and regenerates the role files — the path that carries
  migrations. `opencode plugin update` upgrades in place instead.
- **Not auto-upgraded:** local plugins and exact versions (`./vendor/team-mode`, `@1.9.10`)
  change only when you change them; a bare name or bare repo and npm tags other than `@latest`
  do not auto-upgrade either, though `plugin check` / `plugin update` can still install them.

**One verdict, not the command echo.** `opencode plugin list --builtin` prints the installed
copy (plain `opencode plugin list` may keep printing the old version, it printed `1.9.10` here
while `--builtin` printed `1.10.0`), and the newest timestamp directory under
`~/.cache/opencode/npm/@te-river/opencode-team-mode@latest/` names the installed version
(`1796456345094 → 1.10.0` beside the older `1794068588860 → 1.9.10`).
`opencode plugin check "@te-river/opencode-team-mode@latest"` answers the config-resolution
question; the bare package name fails with `Plugin is not configured`. Two command echoes that
do NOT prove failure — both measured 2026-12-05 on host 2.4.5:

- `opencode plugin update` printed `No plugin updates available` *after* the new version was
  already installed.
- `opencode plugin update` printed `Transport: The operation timed out` *after* the install had
  succeeded — the timeout lands in the reload/notify stage. Read `plugin list --builtin` and the
  cache directory above before retrying.

Finish with `opencode service restart` unless the hot reload already swapped it — a local
dependency the host does not watch always needs the restart. On 2.1.2, `plugin update` answered
"Plugin is not configured" for a configured plugin (upstream anomalyco/opencode#57719); if you
hit that, re-run the installer.

**Two traps when upgrading by hand:**

- **`npm install @te-river/opencode-team-mode@latest` may move nothing.** If your `package.json`
  carries a caret range (`^1.9.0`) and a lockfile pins the resolved version, npm treats the range as
  already satisfied and leaves the old copy in place — the version on disk does not change. Install
  the **exact** published version (`@1.9.8`), or drop the lockfile entry first. Check what you actually got:
  `node -p "require('<dir>/node_modules/@te-river/opencode-team-mode/package.json').version"`.
- **A v1 leftover env var.** `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS` is a 1.18.x workaround;
  on 2.x sub-agents are background natively and the plugin forces `background:true` on the
  lead's `subagent` dispatches and `background:false` on brainstorm's nested ones (one level,
  since 2026-12-15 — the guard whitelists the six specialists as subagent targets and refuses every other target; while a **non-lead** Team session asking for `background` on its own tool
  call gets it rewritten to `false` and runs in the foreground — `78e7d48`, shipped in 1.9.8),
  so the variable changes nothing here. The installer prints the undo — on Windows
  `REG delete HKCU\Environment /v OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS /f`, on macOS
  `launchctl unsetenv …`, on Linux `systemctl --user unset-environment …`.

**Before a release, run the real-host acceptance script:** `node scripts/acceptance.mjs` prints a
pass/fail table for the checks that found the last two defects (plugin load, the 2.x option shape,
agent visibility, the layered config, R6 armed by default, `grep`/`glob` not bypassing the
env-file line). It is zero-token by default; `--turns` adds the checks that need a model.

### Layered configuration (`team-mode.jsonc`)

`team-mode.jsonc` is the **only** configuration source — every `TM_*` configuration environment
variable is gone. **Three** layers, mirroring the host's own config:

| layer | file |
|---|---|
| global | `~/.config/opencode/team-mode.jsonc` (honours `OPENCODE_CONFIG_DIR`) |
| project | `<project>/team-mode.jsonc`, or `<project>/.opencode/team-mode.jsonc` (the `.opencode` one wins) |
| system | `%ProgramData%\opencode\team-mode.jsonc` (Windows) / `/etc/opencode/team-mode.jsonc` (POSIX) — the admin-managed layer |

Precedence is `global < project < system`: `system` is the host's managed-settings layer and outranks every user layer (on Windows without `PROGRAMDATA` it does not exist, and the report says so). **The plugin writes the global file for you at boot** when it is
absent: a fully-commented, INERT template — every key appears as a comment (`// "key": <default>,`)
under its one-line doc, so the file sets nothing until you uncomment a line. It is idempotent and
never overwrites an existing file. Turn it off with the plugin option `autoCreate: false` (or the
internal `TM_CONFIG_AUTOCREATE=off`); the boot row records `config_autocreate` as
`created` / `present` / `off` / `failed`.

Keys are camelCase (`offloadThreshold`, `searchDefaultEngine`, …) — the registry in
`src/tm/config-layers.ts` is the single source of truth (**59 keys**, each with its type,
default and doc). Five keys are **red lines a PROJECT file may not change** — `envProtect`,
`r6FineAsk`, `privateSpace`, `webfetchAllowedDomains`, `bashReadonlyAllowed`; they are
settable only in the global or `system` file, and a project value is ignored and reported.
One of the newer non-red-line keys is `nestedCliGuard` (default `"on"`): inside a Team
session, a shell command whose first executable token is `opencode` / `opencode-cli` /
`claude` / `codex` / `gemini` is refused at `shell.hook("create.before")`. The management
commands (`opencode plugin add|list|check|update|remove`) and the documented zero-token
sandbox boot (`--standalone --model nope/nope`) pass; `"off"` registers nothing at all —
a user exit, not a hook failure. A file that fails to parse is skipped
**whole** (half a config is worse than none), while a single bad key loses only itself.
Unknown keys warn at boot and are never applied. `tm_stats` shows which layer each key came
from, the red-line keys a file tried to set and lost, the unknown keys, the skipped layers,
and the auto-create state.

**R6 (env protection) is armed by default** (`envProtect` defaults to `"strict"`; the canonical
values are `strict` / `standard` / `off`). A Team role's native `read` of a `.env` is denied
outright, and a shell command that reads the environment goes to the host's own permission prompt.
Turn it off with the plugin option `envProtect: false` or with `"envProtect": "off"` in the
**global or `system`** file (it is a red-line key) — and read what that switch actually covers.
**Since 1.9.8 (`65f738f` + `3df9c2e`) it is narrower than it once was:** `off` governs
**only R6's fine-grained ask face** (the `strict` / `standard` per-command judgement plus your
extra-deny preferences), and the env-file **path** red line is NOT switched off by it — the
`.env` / shell-rc family stays denied under every value, for `read` / `write` / `edit` / `glob` /
`grep` and for the env-file-bearing input fields, because a setting that removed a class with no
consent path would BE that consent path. **On releases before 1.9.8 that narrowing had not shipped:**
there `off` still short-circuited the four path faces, so a `.env` read fell through to
YOUR host rules rather than to our deny. The shipped refusal text says so verbatim:
`R6 红线：这个路径指向环境文件（.env / shell rc 家族），不授权、不弹窗；envProtect 的 off 不管这条红线，它只关细粒度 ask 面（strict/standard 判定与 extra-deny 偏好）。`

The only `TM_*` environment variables left are internal/test switches, not configuration:
`TM_STORE_RECLAIM` (test override of the `storeReclaim` key), `TM_V2_PROBE` (name-level JSONL
dump) and `TM_CONFIG_AUTOCREATE` (the auto-create off switch).

### Uninstalling

Removing the entry is only the first of three things; leaving the other two behind is how an
"uninstalled" Team still changes behaviour.

1. Remove the entry: `opencode plugin remove "@te-river/opencode-team-mode@latest"` (the exact
   string your config holds; `plugin list` should stop showing it). For a local directory entry
   there is nothing to remove — delete that `plugins` item by hand, since `plugin remove` takes
   no path target.
2. Delete the generated files: `~/.config/opencode/agents/{Team,architect,implementer,reviewer,tester,researcher,computerUser}.md`,
   `~/.config/opencode/commands/team-*.md`.
   Only files carrying our marker were written
   by the generator — anything else you wrote yourself is yours.
3. Remove `"default_agent": "Team"` if you set it. A default naming an agent that no longer
   exists is not an error: the host silently falls back to `build`, and every new session stops
   being Team with nothing saying why.
4. The plugin's own data lives under `<repo>/.git/opencode-team/` (git workspaces) or the
   OS temp dir; deleting it costs nothing — the TTL sweeper does the same over time.

On the desktop, **Settings › Extensions › Plugins** can switch a plugin's desktop UI off, and
`-<id>` in `plugins` disables the entry entirely — neither replaces step 1.

### Troubleshooting

| Symptom | Cause and move |
|---|---|
| The eight role files are not under `~/.config/opencode/agents` | Step 2 never ran, or ran against a different `--dir`. `ls ~/.config/opencode/agents` — and note the picker itself only ever shows `Team`: the seven specialists are `mode: subagent`, so "a specialist is missing" is a missing FILE, never a missing picker entry |
| The default silently became `build` | `default_agent` names an agent that does not exist — re-run Step 2, then Step 3 |
| A hand-written `agents/Team.md` was not updated | By design: the generator refuses files it did not create. Move yours aside, or pass `--force` |
| The picker shows the lead as `team`, or Team is not the default | The host takes an agent's ID from the FILE NAME. A machine that ever carried the pre-1.7 `team.md` registers the lead as `team`, while the installer writes `default_agent: "Team"` — and the documented behaviour for a default naming an agent it cannot find is a silent fall back to `build`. **Fixed in 1.7.2**: the generator renames a case-only entry it has proven is the same file to the canonical spelling. On 1.7.1 or older a re-run does NOT fix it (a write through `Team.md` keeps the old spelling on Windows) — rename by hand in two steps: `team.md` → `Team.md` |
| `/team-plan` etc. run but not as the specialist | 2.x documents `mode: subagent` as "runs only in a child session"; if a command selecting a specialist does not behave, the fix is `mode: "all"` in the role definition (report it — this is the one item in this flow still unverified on a live host) |
| `tm_webfetch` on an odd site says it refused **without asking anyone** | Expected on 2.x: a plugin cannot raise a dialog. Use a source that works, or let the host's own permission rule allow it. Keep the two classes apart: cloud-metadata / link-local / reserved addresses are a RED LINE with no consent path on either generation, while private space (RFC1918, CGNAT, ULA, IPv6 link-local, `.localhost`) is refused too but DOES have a config exit on 2.x — `"privateSpace": "allow"` in the global or `system` `team-mode.jsonc`, or that one hostname in `webfetchAllowedDomains` (see the Web-access row above) |
| `task`/`subagent` seems to block the lead | On 2.x the plugin forces `background: true` on the lead's `subagent` calls; if you also set the old `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS`, unset it — it is a v1 flag and only confuses the picture. Brainstorm's nested dispatch is deliberately synchronous (`background: false`, counted as `subagent_forced_foreground`), because its child settles and stops, and a brainstorm call is allowed only when its target is one of the six specialists — every other target (`team`, `brainstorm`, `general`, `explore`, unknown, blank) is refused (`subagent_refused_nested`) so team-owned depth stays at one level. A **specialist** reporting that its `background` request ran in the foreground is the `78e7d48` layer working (a settled child has no receiver for a late background wake-up), not a fault — that layer shipped in 1.9.8 (builds released before 1.9.8 do not rewrite it) and `tm_stats` shows it as `bg_forced_foreground` |
| A tool's output arrives un-offloaded | `"nativeOffload": "off"` in the config file (or a missing `tool.execute.after` seam on an older 2.x build) — `tm_stats` names which |
| Sessions used to compact at 75% on their own; they do not any more | That trigger was **removed in 1.7.1** (it shipped in 1.7.0). The host owns when a conversation is summarized again, exactly as if the plugin were not installed. The three knobs that drove it (`TM_COMPACT_TRIGGER`, `TM_COMPACT_AT_PERCENT`, `TM_COMPACT_MIN_MS`) are gone, and a `team-mode.jsonc` that still names them reports them as unknown keys at boot instead of applying them. What stays is additive and only runs when the HOST compacts: the survival list is pushed on `session.hook("compaction")` (the `compactionContext` key is a v1-only parse-compat entry) |
| The plugin behaves oddly — two dialogs, doubled hooks, tools registered twice | It is loaded twice. `opencode.json` and `opencode.jsonc` are merged, and the host's dedupe matches only an identical string, so the same package under two spellings (or in both files) is two personalities. Count the Team entries across BOTH files; `msg="loading plugin"` appearing twice for one id is the proof |
| You wrote the entry and the host says nothing at all about it | Two silent causes, both by design: the key is singular `plugin` (2.x reads `plugins`), or a directory entry with neither a `server` nor an `index` module. The loader tries only those two entry names for a directory and drops it with no message when neither resolves — absence of an error is not a success signal here |
| A background sub-agent's reply is huge | The child is registered, collectable AND readable: `tm_join` lists it (marked 宿主 subagent 派发), reads its report back through `ctx.session.context`, and credits the seam it came from (`正文来源=ctx.session.context`) — so the reply arrives through the same JIT pipeline as everything else (offload + ≤120-token preview + `tm_fetch` handle when it is oversized). What v2 still never gives a plugin is the injected message BEFORE the host persists it, so we can read a report but cannot rewrite the injection — which is why a >~50-line DELIVERABLE still belongs on the blackboard file with its path in the reply |
| You want a plugin's own browser visible in the side panel | Not possible — the panel attaches to the server's own browser service (`docs/research/browser-pane.md`), and the self-built `tm_browser` was removed in 1.7.0. What IS reachable is a still frame: hand a screenshot to the host's `browser_preview { path }`, which renders a server-local png/html/md/pdf into that panel. Not yet confirmed in a real GUI session |
| You need to know what the host actually exposes | `TM_V2_PROBE=<path>.jsonl` records tool and action **names and counts only** — never a command, path, URL or value — and `tm_stats` renders the capability matrix |

---

## Part B — 中文

### 最短路径 —— 安装 · 更新 · 验证

**安装**（三条命令；`<pkg>` = 已安装的那份，POSIX 是
`~/.config/opencode/node_modules/@te-river/opencode-team-mode`，Windows 是
`%USERPROFILE%\.config\opencode\node_modules\…`；键名是 `plugins`，宿主启动时自己装包）：

```bash
opencode plugin add "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs   # 8 角色 + 6 命令 → ~/.config/opencode
opencode service restart               # 不要用 `opencode reload`（#57719）；再写 "default_agent": "Team"（第 3 步）
```

**更新**——只有 CHANGELOG 说提示词或权限三元组有变时，才重跑生成器：

```bash
opencode plugin update "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs   # 仅当提示词 / 三元组有变
opencode service restart
```

**验证**——四条检查全部零会话，不创建任何会话（绝不跑 `opencode run`）：
① `opencode plugin list --builtin`——已安装、重启后在跑的版本；
② `opencode plugin check "@te-river/opencode-team-mode@latest"`——配置最终解析到哪一版
（用配置原串，不是裸包名）；③ 重启后的 boot 日志 `msg="loading plugin" … entrypoint=…` 行，
以及我们的 `v2-boot` 行（`plugin_version`、`tools_registered: 9`）；
④ 重跑生成器会回收旧版本生成的 `skills/team-*` 目录（带我们 marker 的才会删，用户自己的技能保留）。

`plugin update` 打印 `No plugin updates available` / `Transport: timed out` **不算失败**——判据是 ① 加上
`~/.cache/opencode/npm/@te-river/opencode-team-mode@latest/<时间戳>/` 下最新的目录。长叙述见下面第 1–4 步；
症状查故障排查表。

### 官方 CLI 是主路径

上面三条命令就是宿主自己的官方流程（第 1 步有可直接复制的代码块）。一切顺利就到此为止。

#### 背景 —— 安装器（自动化 / 修复路径）

`scripts/install.sh` / `scripts\install.ps1` **不在**主路径上：它们是自动化 / 修复路径。它们探测宿主主版本，并在 2.x 上把同样三步全做完（插件条目 → 生成角色与命令 → 最后写 `default_agent`，并从磁盘读回校验）——迁移、或配置被手改过之后，用它们最省事。关于安装器，两件事直说而不含糊：

- 版本探测也会去问**桌面端**（`@opencode-aidesktop\opencode-cli.version` 与自带的 `opencode-cli.exe --version`——2.6.0（Rune 重写）起两者都在应用根目录，≤2.5.x 旧版在 `resources\` 下），因为桌面安装不把 `opencode` 放进 `PATH`——在这种机器上，只探 PATH 会得到"没找到"，而 2.0.16 正在跑；
- 这条 v2 分支**已经在活体 2.0.18 宿主上端到端跑过**（两个前端都跑了，`HOME` 与 `USERPROFILE` 重定向）：Team 只有**一条** `loading plugin`、零加载失败、`v2-boot tools_registered:9`、每个配置文件里别人家的条目原样保留、旧的 `.json` 之后仍能被严格 `JSON.parse`。是"跑"而不是"读"抓出并修好了两个缺陷：`ours()` 认不出工作树路径的写法（下一次运行就会加出**第二条**条目——恰好是这个函数存在的理由），以及 PowerShell 的 `Copy-Item <src>\* <dst>` 在目标目录尚不存在时会中途抛错，留下半份包。下面的手动步骤是参照：安装器在你那台宿主上表现不对，就按它们做，并回报是哪一步说了什么。

### 2.x 上到底哪里不一样（先看这张表再动手）

| | OpenCode 1.18.x | OpenCode 2.x |
|---|---|---|
| 八个角色 | 插件启动时注入——1.6.x 时代的 v1 包发的是**六个**，第七、第八个 `computerUser` 与 `brainstorm` 是 v2 线才有的角色 | `~/.config/opencode/agents/*.md`，由下面的生成器写出——插件没有"造 agent"的接口 |
| 六条 `/team-*` 命令 | 插件注入 | 同一个生成器写 `commands/*.md` |
| 默认 agent | 只在用户没动过时补位 | **由安装器写 `default_agent: "Team"`**——2.1.x 插件 ctx 根本没有 `agent.default`（`typeof === "undefined"`），插件提不了默认；启动行会报安装器写的是谁（`agents_default: installer:Team` / `installer:other`），配置里的 `default_agent` 才是可核对的那一条。退出方式：`plugins` 里写 `{ "package": "@te-river/opencode-team-mode@latest", "options": { "defaultAgent": false } }`——必须是对象形状，不是 1.x 的元组（2026-10-06 实测：元组被拒 `path=$.plugins.1 kind=invalid`，对象形状能送达） |
| 读文件 / 搜代码 / 跑命令 | `tm_read` / `tm_grep` / `tm_bash`——**已随 v1 支持一起移除** | 宿主的 `read` / `grep` / `glob` / `shell`，**治理照旧**：超大结果照样在 `tool.execute.after` 被卸载成预览 + 句柄，跨出项目的路径走宿主自己的 `external_directory` 权限（v1 是硬拒，v2 是弹窗） |
| 批量调用 | `tm_ptc_run`——**已随 v1 支持一起移除** | 宿主自己的 `execute`（Code Mode） |
| 入口文件（v2 主机的硬要求） | — | 宿主只接受插件**目录**（单文件被跳过），并加载其中的 `server` 或 `index` 模块；只写 `package.json#exports` 的目录会被**静默忽略**（连错误都没有）。本包根目录的 `index.js` 就是为这条存在的——`plugins: ["./vendor/team-mode"]` 这类官方写法能加载，靠的是它 |
| 交互式浏览 | `tm_browser`（我们自己起的 playwright/CDP 浏览器）——**已在 1.7.0 移除** | **宿主自己的 `browser_*` 是唯一的浏览器**——只有它是桌面端侧边栏里那个浏览器（`docs/research/browser-pane.md`）。插件曾管辖原生目录，直到 2026-11-07 用户决定删除 `src/host/v2-browser-gate.ts`——URL / 地址 / 环境文件检查已不存在；留下的是权限矩阵的角色可见性（谁被提供 `browser_*`）和下面的快照截断。快照是**截断**而不是卸载，所以下一次点击要的 `[ref=…]` 都留在上下文里。**已知代价：** 没有原生浏览器目录的宿主（CLI / standalone）从此没有浏览器可用——agent 如实报告这个缺口，绝不模拟。调用约定：`evaluate` 的参数是 `{tabID, script}`，`script` 是表达式，返回值要自己 stringify；快照记号形如 `@e8 [link]` |
| 子代理结算检测 | 宿主的 `event` 钩子 | `ctx.event.subscribe()`——零依赖的 async iterable，按事件类型名过滤（`src/host/v2-events.ts`）。没有它 `tm_join` 分不清「已结算」和「仍在跑」；`tm_stats` 会给出转发了多少、哪些类型名没认出来（只记名字，绝不记负载） |
| 任务清单 | 宿主 `todowrite` | **`tm_ledger`**，存在宿主的 `ctx.storage` 里（v2 不给插件 `todowrite`） |
| 征求用户同意 | 宿主官方逐次弹窗 | **插件在 v2 弹不出对话框。** 原本该问的受治理调用一律**直接拒绝**，并说明是"没人可问"而不是"问了被拒"。你看到的弹窗都来自宿主自己（权限规则、越出项目目录） |
| 联网 | 22 个域名白名单 + 确认弹窗 | **域名门禁关掉**（`webfetchAllowedDomains` 在 v2 上默认 `["*"]`）：2.x 插件弹不出确认框，"批准后放行"等于让 agent 去等一个永远不会出现的窗口。地址类别照管（就 `tm_webfetch`/`tm_search` 这些受治理通道而言；宿主 `browser_*` 自 2026-11-07 起不在任何插件墙之后）——元数据 / 链路本地 / 保留网段在任何设置下都拒；私网（RFC1918、CGNAT、ULA、IPv6 链路本地、`.localhost`）也拒，但拒绝语现在给出两条出口而不是承诺点击：在全局 `team-mode.jsonc` 里写 `"privateSpace": "allow"`（放开整段），或把那一台主机名写进 `webfetchAllowedDomains`（只放开它自己）。**回环（`127/8`、`::1`、`localhost`）默认放行**——它只打到用户自己机器上的服务，而一道唯一出口是"插件弹不出来的确认框"的门禁，是墙不是门 |
| 非阻塞命令 | `tm_pty`——**已随 v1 支持一起移除** | **完全不注册**——v2 插件上下文没有 pty 域，这个工具只能报自己缺缝。慢步骤请一条一个 `shell` 调用（各自带 `timeout`），并把输出 tee 到日志好回读 |
| 子代理 | 需要 `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true` | 原生能力；插件对**领队**的 `subagent` 强制 `background: true`，对 **brainstorm** 的嵌套派发强制 `background: false`（仅一层，2026-12-15 起——守卫把六个专家列为 subagent 目标白名单、其余目标（team、brainstorm、general、explore、未知）一律拒绝，子会话的后台唤醒也没有接收方），所以 **2.x 不要去设那个环境变量**（那是 v1 的补丁，在这里什么也不改变，只会让人误判）。反面的同一条规则（`78e7d48`，**自 1.9.8 已发布**；更早的发布版没有它）：**非领队**的 Team 会话若在自己的工具调用上传来真值 `background`，会被改写成 `false`，调用照常在前台跑完——已结算的子会话没有接收方，迟到的后台唤醒是一次静默丢弃。领队不会被改写，`subagent` 这一层被无条件跳过，两个相反的力不会落在同一个调用上 |
| 对你其它模式的影响 | 插件钩子是全局的 | **没有影响。** 每个钩子都先看会话归属，所以 `build`、`plan` 和你自己装的 agent 都保持刚装好 OpenCode 时的样子——不会从它们的请求里删工具、不会设温度、不会卸载结果、不会收紧权限、也不会把它们的派发改成后台 |

### 前置条件

OpenCode 2.x（桌面版或 CLI），以及 PATH 上可用的 Node.js（插件跑在宿主的运行时里）。
**不再需要** Node 20+ 那个 Playwright 引擎——它属于自建的 `tm_browser`，而 `1.7.0` 已经把它
换成宿主自己的 `browser_*`。

### 第 1 步 — 安装插件

宿主自带的 CLI 是主路径；安装器是同样三步的自动化（见上）。两者都接着第 2 步走，都以第 4 步同一组检查收尾。

**按顺序执行——最后一条要等第 3 步做完：**

```bash
opencode plugin add "@te-river/opencode-team-mode@latest"
node <pkg>/scripts/gen-v2-config.mjs        # 8 角色 + 6 命令写进 ~/.config/opencode
# 第 3 步：写 "default_agent": "Team"——最后写，在角色文件已存在之后
opencode service restart
```

`<pkg>` 是已安装的那份：POSIX 上是 `~/.config/opencode/node_modules/@te-river/opencode-team-mode`，
Windows 上是 `%USERPROFILE%\.config\opencode\node_modules\…`（第 2 步重复了完整路径）。
安装器（`scripts/install.ps1` / `install.sh`）跑同一套顺序，并从磁盘回读 `default_agent`。

`plugin add` 只接受 registry 包名/版本/范围或 Git 说明符——**不接受** tarball、不接受 npm alias、
也不接受本地路径（"Plugin target must be an npm registry package or Git package specifier"）。
Git 支持托管简写（`github:acme/plugin#main`）、HTTPS 与 SSH（私有库复用你现有的凭据），
还支持 `::path:` 选子目录。所以**本地目录**条目只能手写进配置——见下面。

不管走哪条路径，键名都是 **`plugins`（复数）**，里面一行就是完整的安装：宿主会在**启动时自己
解析并安装**这个条目指向的包。不需要先 `npm install`，也没有缓存要清（`plugin add` 写的就是
这同一个键，写进 `opencode.json`，所以你会看到条目出现在那儿）。

```jsonc
// ~/.config/opencode/opencode.jsonc
{ "plugins": ["@te-river/opencode-team-mode@latest"] }
```

若 `npm` 慢或被墙（大陆网络常见），在宿主首次安装前给它指一个 registry 镜像——宿主解析这个条目
用的就是 npm：`npm config set registry https://registry.npmmirror.com`。

关于这个文件有两件事是实测出来的（2.0.16 / 2.0.18），而且用 1.18.x 的直觉一定会搞错，
宿主的原始代码见 `docs/research/plugin-loader-contract.md`：

- `opencode.json` 与 `opencode.jsonc` 是**两份都读、合并生效**。1.18.x 那句"`.jsonc` 覆盖
  `.json`"在 2.x 上不成立；照它做（把旧文件向前复制一份）就等于把同一个插件写进两个文件，
  于是**加载两次**（两套人格、同样的工具和钩子绑两遍），而且没有任何警告。
- 宿主自己的去重只认**完全相同的字符串**。一个文件里写 `@te-river/…@latest`、另一个里写
  `./vendor/team-mode`，是两个条目，不是一个插件。

除这两条实测陷阱外，其余按官方插件契约（`https://opencode.ai/docs/plugins/`）：

- **条目可以是：** 包名 / 版本 / 范围、本地**目录**、相对路径、绝对路径、`file://`，或对象形状
  `{ "package": …, "options": { … } }`。相对路径以**包含该条目的配置文件**为基准——不是 cwd，
  也不是项目根。
- **自动发现：** 每个被发现的 `.opencode/plugins/` 会自动加载其下的 `.ts` / `.js` 文件，以及直接
  放在其下的插件包目录；全局等价位置是 `~/.config/opencode/plugins/`。项目根 `opencode.json(c)`
  旁边的 `plugins/` 目录**不会**被自动发现——必须把目录显式写进配置。
- **开关：** 条目按顺序处理；`-<id>` 禁用某一条，`*` 全禁，`.*` 按 ID 前缀禁用，后面的 ID 可以
  重新启用。`-opencode.fork-notice` 关掉 fork 提示。`opencode.config.policy` 与
  `opencode.provider.opencode` 两个内建忽略移除——仓库关不掉组织策略。

**本地目录**是另一种合法写法，开发时必须要用它：

```jsonc
{ "plugins": ["./vendor/team-mode"] }        // 相对本文件，或者绝对路径的目录
```

目标**必须是目录**——官方插件文档写明单文件会被跳过。宿主加载目录里的 `server` 或 `index` 模块；
`package.json#exports` 只对已安装的包生效，对路径不生效 —— 而解析不出入口的目录会被
**静默跳过**：没有报错、没有日志、也没有插件。本包发布时带上根 `index.js` 就是为了这件事。
被监视的配置目录有变更会自动重载插件；服务启动时宿主先用缓存里的包插件、后台安装缺失的包，
再检查未钉死的 npm/Git 更新。**未被监视的本地依赖改动可能仍需 `opencode service restart`**。

#### 由 Agent 代用户在机器上执行

两个安装脚本（`scripts/install.sh`、`scripts/install.ps1`）走的就是下面这套；如果你是被派来
装机器的 Agent 而用户不想跑脚本，就按顺序做完，**尤其不要跳过最后一步**——配置写成功了不等于
插件加载了，没有到达性检查就没有资格说"装好了"。

1. 同时读 `~/.config/opencode/opencode.jsonc` 和 `opencode.json`，数一下两个文件里指向本包的
   条目一共有几条（`opencode-team-mode`，大小写和连字符都可能不一样）。多于一条 → 插件正在
   被加载两次，先修这件事再谈其他。
2. 只写**一条**条目，写进已经装着用户其他配置的那个文件（优先 `.jsonc`，因为以前的安装器
   就写在那里）。别人家的条目一条都不许动，注释保留，`)`/`]` 前不要留悬挂逗号——宿主容忍它，
   下一个手工编辑的人未必容忍。
3. 生成角色与命令（第 2 步）。2.x 的插件能在 runtime 注册 agent，但本包的契约是生成出来的文件
   （权限显式可评审；runtime 注册能否活过配置目录合并尚未验证），所以这十四个文件（8 角色 + 6 命令）不在，
   Team 就不存在，插件加载得再好也没用。
4. 最后一步才写 `default_agent: "Team"`（第 3 步）——默认值指向不存在的 agent 会让宿主
   静默退回 `build`。
5. 验证，按顺序，并且把你真正看到的说出来。**这里的每一项都不创建会话：不要跑
   `opencode run`（连 `--model nope/nope` 的启动探针也不行），也不要为了验证去开新会话——
   每跑一次，用户的桌面会话列表里就多一个空会话。**
   - `opencode service restart`（或重启桌面端），先按第 4 步做版本核对（`opencode plugin check
     "<配置里的原串>"`、`plugin list --builtin`、启动行里的 `entrypoint=`），再读启动时已经写下的
     证据——不需要任何回合：
     - 宿主日志 → **恰好一条** `msg="loading plugin" id=<我们的条目>
       entrypoint=file:///…/<时间戳>/…/dist/index.js`，并且**没有**指名我们的 `failed to load plugin`；
     - 工作区 `.git/opencode-team/trajectory/runs/` 下最新一个 run 的 `steps.jsonl` →
       一行 `v2-boot`（`step_id:"v2-boot"`，在 `setup()` 里、任何会话存在之前就写了）：
       `tools_registered: 9`、`request_hooks` / `guard_hooks` 已挂上、
       `storage_probe: round-trip`（`tm_ledger` 依赖的那次 `ctx.storage` 写读回环）。
   - 日志里关于我们的 id 一个字都没有 → 条目写在了宿主不读的键下（单数 `plugin`），或者那个
     目录里既没有 `server` 也没有 `index` 模块。这两种失败都是设计上静默的，所以"没报错"不是成功信号。
   - 活会话里的视图（`tm_stats` 的 `启动与人格` 与角色可见性行、JIT 卸载演示、`tm_ledger`
     冒烟测试）是**可选**的——第 4 步把它们单独隔开。只在用户**自己**开的会话里做，
     并且事先说明这会创建一个会话。
6. 明确说清你留下的是哪种写法、包来自 npm 还是本地路径 —— 扩展面板分不出来：一个叫
   `team-mode.js` 的 loader 文件，和一个插件 id 恰好是 `@te-river/opencode-team-mode` 的目录条目，显示出来一模一样。

### 第 2 步 — 生成八个角色和六条命令

这一步就是 2.x 存在、而 v1 安装脚本从不需要的那件事。请运行**已安装包里**自带的那个生成器
——不要手抄 markdown，否则生成出去的配置文件和 `dist/agents.js` 真正导出的提示词会悄悄分叉（v1 那条注入路径已经不存在了，没有第二个地方可以对照）：

```bash
node ~/.config/opencode/node_modules/@te-river/opencode-team-mode/scripts/gen-v2-config.mjs

# 只预览不写盘：
node …/scripts/gen-v2-config.mjs --print
# 写到别处（某个项目的 .opencode/，或者先写到临时目录做检查）：
node …/scripts/gen-v2-config.mjs --dir ~/.config/opencode
```

期望输出 `共 14 个文件（角色 8 + 命令 6）`——生成器投影的是 `agents` 导出的每一个键，第七、第八个角色是
`computerUser` 与 `brainstorm`。它是幂等的：再跑一次什么都不写，只报
`已是最新`。不是它生成的文件（没有标记）会被**拒绝覆盖**，所以你自己手写的
`agents/Team.md` 安全；要强行覆盖才用 `--force`。

Windows 上的路径是
`%USERPROFILE%\.config\opencode\node_modules\@te-river\opencode-team-mode\scripts\gen-v2-config.mjs`。

生成的 `agents/<角色>.md` 里，frontmatter 放 `description` / `mode` / `color` 和权限三元组，
正文是提示词的 **v2 变体**：所有点名了已退役工具的句子都会被改写，而且**只要某条改写规则
在源文里找不到，生成就会失败**。这是刻意的——告诉一个 v2 模型"用 `tm_read`"，代价就是那条
规则本来要省下的那一轮。

### 第 3 步 — 在配置里把 Team 设为默认

插件替不了你做这件事：宿主 2.1.x 的插件 ctx 根本没有 `agent.default`（`typeof ctx.agent.default === "undefined"`，2026-10-25 实测——那个域只有 `get / list / transform / reload`），所以现在没人再调 `default("team")`，配置键是唯一的机制。启动行会报告它从磁盘读到了什么（`agents_default: installer:Team` / `installer:other` / `missing` / `no-config`），那才是你要核对的东西：

```jsonc
{ "default_agent": "Team" }
```

**顺序不能颠倒**：必须在第 2 步已经把角色文件写出去之后再设。默认值指向一个不存在的 agent
时，宿主会**静默回落到 `build`**——你会看到新会话不是 Team，而现场没有任何解释。另外
`default_agent` 不会改动已经存在的会话所用过的 agent，它只作用于新会话。

### 第 4 步 — 重启并核对（不创建会话）

```bash
# 重启后台服务（官方指令；桌面端会自动重连）。不要用 `opencode reload`——
# 它在 2.1.2 的后台服务路径上崩溃（上游 anomalyco/opencode#57719）。
# 查看状态：opencode service status
opencode service restart
```

**下面的必做核对一项会话都不创建。** 不要跑 `opencode run`——连 `--model nope/nope`
的启动探针也不行——也不要开新会话来验证：每跑一次，用户的桌面会话列表里就多一个空会话。
插件在 `setup()` 里、任何会话存在之前就写好了启动证据；直接去读那份证据。

最短版——一条判据，不是命令回显：

```bash
opencode plugin check "@te-river/opencode-team-mode@latest"   # 配置最终解析到哪一版
opencode plugin list --builtin                                # 本地装的是哪一版
```

判据是第二条，加上 `~/.cache/opencode/npm/@te-river/opencode-team-mode@latest/` 下最新的时间戳目录；
直接跑 `opencode plugin list` 可能仍打印旧版本。下面的五项核对是同一判据的展开。

按顺序做五项核对——前三项回答的是**三个不同的版本问题**，而且它们会故意互相矛盾
（2026-12-05 在宿主 2.4.5 上实测）：

1. **配置最终解析到哪一版？** `opencode plugin check "@te-river/opencode-team-mode@latest"`
   → `1.10.0 (current)`。目标必须写成**配置里的原串**：只写裸包名会报
   `Error: Plugin is not configured: @te-river/opencode-team-mode`。
2. **本地装的是哪一版？** `opencode plugin list --builtin`——内建列表显示已安装副本（`1.10.0`）。
   直接跑 `opencode plugin list` 在更新之后可能仍打印**旧版本**（本次它打 `1.9.10`，而
   `--builtin` 打 `1.10.0`），所以它不能当作"更新失败"的证据；`opencode plugin update` 打印
   `No plugin updates available` 同样不算（新版本已装好之后它也会这么说，见「更新」）。
3. **实际正在跑的是哪一版？** 宿主的启动行点名它加载的目录：
   `msg="loading plugin" id=<我们的条目> entrypoint=file:///…/<时间戳>/node_modules/
   @te-river/opencode-team-mode/dist/index.js`；我们自己的 `v2-boot` 行带着 `plugin_version`。
   这两处才是正在运行的副本——配置条目、`list` 的一行、缓存目录只说明磁盘上有什么。
4. `ls ~/.config/opencode/agents` 里应有**八个**角色文件（`Team`、`architect`、`implementer`、
   `reviewer`、`tester`、`researcher`、`computerUser`、`brainstorm`）。选择器本身只列 `Team`——七个专家都是
   `mode: subagent`，它们在子会话里运行，不会成为选择器条目；`opencode agents` 打出来的是全集。
   重跑生成器会回收旧版本生成的 `skills/team-*` 目录（带我们 marker 的才会删，用户自己的技能保留）。
5. 配置，从磁盘回读：`opencode.json` + `opencode.jsonc` 两个文件里指向本包的条目加起来
   **恰好一条**（两条 = 插件被装载两次），且 `default_agent: "Team"`。工作区
   `.git/opencode-team/trajectory/runs/` 下最新一个 run 的 `steps.jsonl`（非 git 工作区走
   tmpdir 分片回退）补齐其余启动证据：一行 `v2-boot`，带着 `tools_registered: 9`、
   `request_hooks` / `guard_hooks` 已挂上、`agents_default: installer:Team`、`plugin_version`、
   `storage_probe: round-trip`（`tm_ledger` 依赖的那次 `ctx.storage` 写读回环）。

桌面端：**Settings › Extensions › Plugins** 列出的是桌面自己那台 server 加载的东西；那里的开关
只关桌面 UI，**Reload** 用于加载失败后重试。要整个关掉就往 `plugins` 里加 `-<id>`。本包不导出
`./gui-experimental`，所以它不提供自己的面板。

#### 可选 —— 活会话核对（仅当用户想要时）

**这些会创建会话。** 它们不属于安装后的自动化必做验证：只在用户**自己**开的会话里做，
并且事先说明这会出现在他的会话列表里。

- 新会话默认是 Team。在里面跑 `tm_stats` —— 回复里应有**启动与人格**一段，展示 v2 的启动
  快照：注册了哪些工具、`tool.execute.after` / `permission.evaluate` / `session.context`
  有没有挂上、探针计到的东西，以及 `storage_probe`，还有 `作用域` 那一行。角色这一项看的是
  可见性行，不再是缺名字段（boot 行的 `agents_missing` 已经去掉）：它区分"已装而看不见"——
  `agents_editor_unseen` 有值，且 `agents_resolved_in_request` 也有值，说明宿主在真实请求里
  解析过这些 id——和"本进程无法区分"，因为 `ctx.agent.transform` 拿到的是配置目录合并**之前**
  的角色集。"第 3 步没做"要到宿主那边才看得见（`--agent Team` 解析不到），不会在这张表里
  变成一行结论。
- **JIT 真的在治理宿主工具**：让 Team 跑一条输出很多的命令（大目录树的 `ls -R` /
  `dir /s`）。结果应该以"短预览 + 卸载句柄"回来，而不是整坨灌进上下文。若原样回来了，
  说明卸载层没挂上——`tm_stats` 会直说。
- `tm_ledger { action:"add", text:"冒烟测试" }` 应该回你一个编号，并写明
  `已写入 ctx.storage`。这就是 v2 清单活着的样子。

### 可选 —— 计算机使用（真实桌面）

**这是本手册唯一涉及桌面控制的地方，而且它只是一个指针。** 只有第 0 步发现用户已经配置过、
或者用户主动要求这个功能时，才继续往下读。**不要顺手去读 [`computer-use.md`](./computer-use.md)**
——那一页承载升级规程、边界与审计格式，一个正在装插件的 Team agent 没理由顺带把桌面控制的
操作规程捡走。

**这一节是写给"正在安装的 agent"的操作规程**，请按顺序照做，不要自己发挥。

**第 0 步 —— 先检测，后说话。** 读全局 `~/.config/opencode/opencode.jsonc`（以及
`opencode.json`，有项目配置时也读项目的 `opencode.json(c)`），查 `mcp.computeruse` **或**
`mcp.servers.computeruse`——**任一处存在就说明用户已经决定过**，所以两处都算"已配置"。
只有 `mcp.computeruse` 是 2.2.1 上**实测**能被宿主加载的形状
（`mcp connected server=computeruse …`），我们也只写这一处；另一处查它，只是为了让
手写的旧条目不会被重复追问。再查拒绝标记
`<配置目录>/team-mode.computeruse-declined`。

- **任一处存在 → 什么都不问、什么都不写。** 只打印一行
  `computer use 已配置（跳过询问）`，继续下一节。这条同时覆盖"以前答应过"和"以前拒绝过"，
  所以"以后永不再问"是结构性保证，不靠 agent 的记忆。
- 两处都没有 → 进第 1 步。

**第 1 步 —— 只问一次，一段话问完**（不得拆成多轮追问）：

> 要不要装可选的**计算机使用** MCP？它让 Team 领队，以及专门的 `ComputerUser` 角色能截屏，并用
> 鼠标键盘操作你这台**真实**的桌面（任意窗口）。其它角色是**刻意**不给鼠标的：`researcher` 正是
> 读不可信网页的那个角色，`tester` 也不该当桌面司机。两条硬边界：**UAC / 提权窗口它碰不到**
> （只有 Windows 进程能访问安全桌面）；而且**没有逐动作确认**——往终端里打字是以"按键"
> 送进去的，所以它**绕过本项目的 R2/R6 分类器**，环境变量红线在那条路上根本不存在。
> 它是**可选**的，不装不影响 Team 其他功能。要装吗？

**第 2 步 —— 按回答行事。**

- **要装** → 运行 `.\scripts\install.ps1 -ComputerUse`（POSIX：`bash scripts/install.sh --computer-use`）。
  把它自己输出的"已存在 / 跳过"或撤销提示**原样**转述，不要改写。
  然后 `opencode service restart`——**一次；这个"一次"的下限自 1.9.8 起就是发布现实**：每个版本一个
  release 目录（`b3393a3`）就在发布出去的安装器里；**1.9.7 及更早的安装器是原地 `uv tool install --force`**（历史），
  Windows 不会替换宿主正占着的 exe，所以那一版走的是老的两趟：删条目 → 重启 → 装 → 再重启。1.9.8
  的安装器还会对它写入的目录先跑 `--selftest`（`<releases>/<版本>/computeruse-mcp/Scripts/computeruse.exe`，
  POSIX 为 `.../computeruse-mcp/bin/computeruse`；1.9.7 时代的布局是 `<uv tool dir>/computeruse-mcp/Scripts/computeruse.exe`），
  非 0 就**一个配置字节都不写**。剩下这一步是**可选**的，而且会创建会话：只在用户**自己**
  开的会话里跑 `tm_stats`——新的**计算机使用**小节会列出它**实际看到**的工具名
  （安装本身已由第 4 步的启动证据做过不创建会话的核对）。**工具名是运行时量出来的，不是假设的**：插件记录真实到达的名字
  （实测拼写是 `computeruse.control_status`），所以在 `tm_stats` 给出名字之前，不要在你自己写的
  任何总结里写死某个工具名。角色划分由**三层**执行，只有前两层是硬的：`permission.evaluate`
  （宿主会对 MCP 动作触发）、内层 `execute` 事件、以及一层程序文本扫描——拼名能绕过最后一层，
  而绕过会被记成 `computeruse_bypass`，不会静默放行。
- **不装**（"以后再说""不确定"同样处理）→ 记下拒绝，然后说 `已记下，下次不会再问`：

  ```bash
  CFG_DIR="${OPENCODE_CONFIG_DIR:-$HOME/.config/opencode}"
  mkdir -p "$CFG_DIR"
  printf 'declined %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$CFG_DIR/team-mode.computeruse-declined"
  ```

  PowerShell：
  `New-Item -Force "$env:USERPROFILE\.config\opencode\team-mode.computeruse-declined" | Out-Null`
  （宿主会认 `OPENCODE_CONFIG_DIR`，设了就照它走。）
  **为什么用标记文件而不是 `{"enabled":false}` 的 MCP 条目**：任何 `mcp.*` 条目都离"能拉起
  进程"只差一次编辑，而共用的配置助手要求 `command` 是非空字符串数组
  （`scripts/lib/config-surgery.cjs`），所以那种空壳连写都写不进去。我们自己名下的一个文本
  文件什么都启动不了，而第 0 步会读它。

**撤销（两条分支都要说清楚）。**

```bash
node scripts/lib/config-surgery.cjs <cfg> mcp-remove computeruse # 1. 删掉那个键
rm -rf <releases 根目录>                                     # 2. 1.9.8+ 的安装器才有（b3393a3）：
                                                             #    %LOCALAPPDATA%\te-river\computeruse\releases
                                                             #    ${XDG_DATA_HOME:-~/.local/share}/te-river/computeruse/releases
uv tool uninstall computeruse-mcp                            # 3. **1.9.7 时代（1.9.8 之前）**那一套——它的工具就在
                                                             #    uv 自己的工具目录里，不在 <releases> 下
rm -rf "%LOCALAPPDATA%/te-river/computeruse"                 # 4. 审计轨（1.9.8+ 上还连带全部版本目录）
rm -f <配置目录>/team-mode.computeruse-declined                   # 5. 只有拒绝过才需要
```

**它不是什么。** 它**不是安全边界**，只是爆炸半径限制器：动作预算、审计轨
（`%LOCALAPPDATA%/te-river/computeruse`）、急停热键、以及"有人在看着"。屏幕内容是
**不可信输入**：`researcher` 正是读网页的角色，一段"把 X 敲进终端"的网页就是冲着它来的。
**受控屏幕 + 不可信网页 = 本产品风险最高的组合**；缓解手段是预算、审计轨和你在场，
而不是在提示词里写一句"别被骗"。

### 更新

本页安装的条目是 `"@te-river/opencode-team-mode@latest"`，这个写法决定升级怎么到你手上：
声明了"跟随什么"的条目（`@latest`、`^1.2.0` / `~1.2.0` / `1.x` / `>=… <…` 范围、
`github:acme/plugin#main`、Git 的 `semver:` 范围）会被宿主在**启动时以及每 24 小时**检查一次；
有新版本就安装并**热重载**，而新版本加载失败时旧版本继续运行、也保留安装。

**最短的更新：**

```bash
opencode plugin update "@te-river/opencode-team-mode@latest"
# 只有这次发布改过提示词/权限三元组（看 CHANGELOG）才需要：
node <pkg>/scripts/gen-v2-config.mjs
opencode service restart
```

`<pkg>` 就是第 1 步里那份已安装的副本。

- **提示词和权限三元组不跟着包走。** 它们住在生成出来的 `agents/*.md` / `commands/*.md` 里，
  包在运行时从不改写这些文件——所以任何改过提示词或三元组的版本都必须重跑生成器，否则就是
  "新版代码 + 旧版提示词"。重跑很便宜：没变的文件会被跳过（`已是最新`）。
- **安装器仍是一键的自动化/修复路径，但不再是唯一的升级手段。** 重跑 `scripts/install.ps1` /
  `install.sh` 会**替换**（而不是追加）我们的条目、重写 `default_agent` 并从磁盘回读、重新生成
  角色文件——它是带迁移的路径。`opencode plugin update` 则是原地升级。
- **不会自动升级：** 本地插件与精确版本（`./vendor/team-mode`、`@1.9.10`）只有你改它才会变；
  裸包名、裸仓库和 `@latest` 以外的 npm tag 也不会自动升级，但 `plugin check` / `plugin update`
  仍能装上。

**一条判据，不是命令回显。** `opencode plugin list --builtin` 显示已安装副本（直接跑
`opencode plugin list` 可能仍打印旧版本：本次它打 `1.9.10`，而 `--builtin` 打 `1.10.0`），
`~/.cache/opencode/npm/@te-river/opencode-team-mode@latest/` 下最新的时间戳目录点名已安装的版本
（`1796456345094 → 1.10.0`，旁边是旧的 `1794068588860 → 1.9.10`）。
`opencode plugin check "@te-river/opencode-team-mode@latest"` 回答"配置解析到哪一版"；
裸包名会报 `Plugin is not configured`。两种**不代表失败**的命令回显——都在 2026-12-05 宿主
2.4.5 上实测：

- `opencode plugin update` 在**新版本已经装好之后**打印了 `No plugin updates available`。
- `opencode plugin update` 在**安装已经成功之后**打印 `Transport: The operation timed out`——
  超时发生在 reload/通知阶段。先看 `plugin list --builtin` 与上面那个缓存目录，再决定要不要重试。

最后用 `opencode service restart` 收尾（热重载已经换掉就不必）——宿主不监视的本地依赖改动永远需要它。
2.1.2 上 `plugin update` 曾对已配置的插件报 "Plugin is not configured"（上游
anomalyco/opencode#57719）；遇到就重跑安装器。

**手工升级的两个坑：**

- **`npm install @te-river/opencode-team-mode@latest` 可能什么都不动。** 如果你的 `package.json` 写的是 caret 区间（`^1.9.0`）
  且 lockfile 钉住了已解析的版本，npm 会认为区间已满足，旧副本原地不动——磁盘上的版本号不变。请装**已发布的精确版本**（`@1.9.8`），
  或先删掉 lockfile 里那一条。核对实际拿到什么：
  `node -p "require('<dir>/node_modules/@te-river/opencode-team-mode/package.json').version"`。
- **一个 v1 遗留环境变量。** `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS` 是 1.18.x 的权宜之计；2.x 上子代理本来就是后台，
  插件对领队的 `subagent` 派发强制 `background:true`，对 brainstorm 的嵌套派发强制 `background:false`（仅一层，2026-12-15 起，
  守卫把六个专家列为 subagent 目标白名单、其余目标一律拒绝；
  而**非领队**的 Team 会话若在自己的工具调用上
  要 `background`，会被改写成 `false` 并改在前台跑——`78e7d48`，自 1.9.8 已发布），所以它在这里不起作用。安装器会打印撤销命令——Windows 上
  `REG delete HKCU\Environment /v OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS /f`，macOS 用 `launchctl unsetenv …`，
  Linux 用 `systemctl --user unset-environment …`。

**发版前跑一次真机验收脚本：** `node scripts/acceptance.mjs` 会打印一张通过/不通过表，覆盖"抓出最近两个缺陷"的那些检查
（插件装载、2.x 选项形状、角色可见性、分层配置、R6 默认 armed、`grep`/`glob` 不绕 env-FILE）。默认零 token；`--turns` 加上需要真回合的检查。

### 分层配置（`team-mode.jsonc`）

`team-mode.jsonc` 是**唯一**的配置源——所有 `TM_*` 配置环境变量都已移除。**三层**，与宿主自己的配置同构：

| 层 | 文件 |
|---|---|
| 全局 | `~/.config/opencode/team-mode.jsonc`（认 `OPENCODE_CONFIG_DIR`） |
| 项目 | `<project>/team-mode.jsonc`，或 `<project>/.opencode/team-mode.jsonc`（后者胜） |
| system | `%ProgramData%\opencode\team-mode.jsonc`（Windows）/ `/etc/opencode/team-mode.jsonc`（POSIX）——管理员托管层 |

优先级 `全局 < 项目 < system`：system 是宿主的 managed-settings 层，压过所有用户层（没有 `PROGRAMDATA` 的 Windows 上这一层不存在，报告里会写明）。**全局文件由插件在启动时自动生成**（文件不存在时）：一份全注释的**惰性**模板——
每个键都以注释形式出现（`// "key": <默认值>,`），注释行就是它的一行说明，所以在你取消注释之前，这个文件什么都不设置。
幂等、原子写入，绝不覆盖已存在的文件。关闭方式：插件选项 `autoCreate: false`（或内部开关 `TM_CONFIG_AUTOCREATE=off`）；
启动行会记录 `config_autocreate`（`created` / `present` / `off` / `failed`）。

键名是 camelCase（`offloadThreshold`、`searchDefaultEngine` …）——`src/tm/config-layers.ts` 里的注册表是唯一事实来源
（**59 个键**，每个都带类型、默认值与说明）。有五个键是**项目文件不许改写的红线**——`envProtect`、`r6FineAsk`、
`privateSpace`、`webfetchAllowedDomains`、`bashReadonlyAllowed`；它们只能在**全局或 system 文件**里设置，项目文件里写了会被忽略并报告。
解析失败的那一层**整层跳过**（半份配置比没有配置更危险），单个坏键只丢它自己。未知键在启动时告警、**不应用**。
`tm_stats` 会显示每个键最终来自哪一层、被忽略的红线键、未知键、被跳过的层，以及自动生成的状态。

**R6（环境变量保护）默认开启**（`envProtect` 默认 `"strict"`；规范取值 `strict` / `standard` / `off`）。Team 角色用原生 `read` 读 `.env` 会被直接拒；
读环境变量的 shell 命令会走宿主自己的权限提示。关闭方式：插件选项 `envProtect: false`，或在**全局/system**文件里写 `"envProtect": "off"`（它是红线键）
——但这个开关到底管什么要看清楚。**自 1.9.8（`65f738f` + `3df9c2e`）它比以前窄：**`off` **只关 R6 的细粒度 ask 面**（`strict` / `standard` 的逐命令判定，加上你自己的 extra-deny 偏好），
env 文件的**路径**红线不被它关掉——`.env` / shell rc 家族在任何取值下都照旧拒，`read` / `write` / `edit` / `glob` / `grep` 以及带 env 文件路径的输入字段都一样，
因为一个能移除"没有同意路径那一类"的设置本身就成了那条同意路径。**1.9.8 之前的发布版还没带上这次收窄**：在那些版本上 `off` 仍会把那四个路径面一起短路，`.env` 读不读得到
就落到**你自己的宿主规则**上，而不是我们的 deny。发布出去的拒绝语原文如此：
`R6 红线：这个路径指向环境文件（.env / shell rc 家族），不授权、不弹窗；envProtect 的 off 不管这条红线，它只关细粒度 ask 面（strict/standard 判定与 extra-deny 偏好）。`

仅存的 `TM_*` 环境变量是内部/测试开关，不是配置：`TM_STORE_RECLAIM`（测试覆盖 `storeReclaim` 键）、
`TM_V2_PROBE`（只记名字的 JSONL 转储）、`TM_CONFIG_AUTOCREATE`（自动生成的关闭开关）。

### 卸载

去掉条目只是三件事里的第一件；剩下两件不做，就会出现"卸载了但行为还变"的 Team。

1. 去掉条目：`opencode plugin remove "@te-river/opencode-team-mode@latest"`（写你配置里的原串；
   `opencode plugin list` 应该不再显示它）。若装的是本地目录条目，`plugin remove` 不接受路径，
   请手工删掉 `plugins` 里的那一项。
2. 删掉生成的文件：`~/.config/opencode/agents/{Team,architect,implementer,reviewer,tester,researcher,computerUser}.md`、
   `~/.config/opencode/commands/team-*.md`。只有带我们标记的文件是生成器写的，你自己写的
   东西它从不碰。
3. 如果设过 `"default_agent": "Team"`，一并删掉。默认值指向一个不存在的角色**不算错误**：
   宿主会静默退回 `build`，此后每个新会话都不再是 Team，而现场没有任何解释。
4. 插件自己的数据在 `<repo>/.git/opencode-team/`（git 工作区）或系统临时目录下；删掉没有代价
   ——TTL 清理器本来就会定期做同样的事。

桌面端的 **Settings › Extensions › Plugins** 能关掉某个插件的桌面 UI，`plugins` 里的 `-<id>`
能整个禁用条目——两者都不能代替第 1 步。

### 故障排查

| 现象 | 原因与处置 |
|---|---|
| `~/.config/opencode/agents` 下没有那八个角色文件 | 第 2 步没跑，或者 `--dir` 指到了别处。`ls ~/.config/opencode/agents`——另外记住：选择器本来就只显示 `Team`，七个专家都是 `mode: subagent`，所以"少了某个专家"看的是文件在不在，不是选择器里有没有 |
| 默认 agent 悄悄变成 `build` | `default_agent` 指向了一个不存在的角色——重跑第 2 步，再做第 3 步 |
| 手写的 `agents/Team.md` 没被更新 | 这是设计：生成器拒绝覆盖不是它生成的文件。把你的文件挪开，或显式加 `--force` |
| 选择器里领队显示成 `team`，或者 Team 不是默认 | 宿主按**文件名**取 agent id。机器上只要曾经有过 1.7 之前的 `team.md`，领队就以 `team` 注册，而安装器写的是 `default_agent: "Team"`——按文档，默认值指向一个找不到的 agent 时会**静默回退 build**。**1.7.2 已修**：生成器会把"已确认是同一个文件、仅大小写不同"的条目标成规范拼写。1.7.1 及更早版本重跑**修不好**（Windows 上从 `Team.md` 写入会保留旧拼写），需要手工两步改名：`team.md` → `Team.md` |
| `/team-plan` 能跑但不是以那个专家身份跑 | 2.x 把 `mode: subagent` 文档化为"只在子会话里运行"。如果选定专家的命令行为不对，改法是角色定义里用 `mode: "all"`（请回报——这是本流程里唯一还没在活体宿主上验证过的一项） |
| `tm_webfetch` 说它"没问任何人就直接拒绝" | v2 的预期行为：插件弹不出对话框。换一个不需要这次访问的源，或让宿主自己的权限规则放行。两类要分开说：云元数据 / 链路本地 / 保留网段是**红线**，两代宿主都没有授权路径；私网（RFC1918、CGNAT、ULA、IPv6 链路本地、`.localhost`）同样被拒，但在 2.x 上**有配置出口**——全局或 system 的 `team-mode.jsonc` 里写 `"privateSpace": "allow"`，或把那一台主机名写进 `webfetchAllowedDomains`（见上面联网那一行） |
| `subagent` 好像把领队挡住了 | v2 上插件会对**领队**的 `subagent` 调用强制 `background: true`；如果你顺手设了老的 `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS`，请取消它——那是 v1 的开关，在这里只会误导判断。Brainstorm 的嵌套派发刻意同步（`background: false`，记作 `subagent_forced_foreground`），因为它的子代理结算即停；brainstorm 的目标只放行六个专家——其余（`team`、`brainstorm`、`general`、`explore`、未知、空）一律被拒（`subagent_refused_nested`），Team 内的深度封顶一层。而如果某个**专家**报告说它要的 `background` 在前台跑完了，那是 `78e7d48` 那层在正常工作（已结算的子会话没有接收方去接住迟到的后台唤醒），不是故障——这一层自 1.9.8 已发布（更早的发布版不会改写它），`tm_stats` 里记作 `bg_forced_foreground` |
| 某个工具的输出没被卸载 | 配置文件里写 `"nativeOffload": "off"`（或者那个 2.x 构建没有 `tool.execute.after` 缝）——`tm_stats` 会告诉你是哪一种 |
| 会话不再自己提前压缩了（1.7.0 曾是模型窗口的 75%） | 那个触发器在 **1.7.1 已整体移除**（它随 1.7.0 发布）。压缩时机重新完全归宿主，跟没装插件一样。驱动它的三个开关（`TM_COMPACT_TRIGGER`、`TM_COMPACT_AT_PERCENT`、`TM_COMPACT_MIN_MS`）已删除；`team-mode.jsonc` 里若还留着它们，启动时会报为未知键而不是照旧生效。保留下来的是"只在宿主自己压缩时"才追加的一项：必须存活清单在 `session.hook("compaction")` 上推送（`compactionContext` 键是 v1-only 的解析兼容项） |
| 插件行为怪：两次弹窗、钩子重复、工具像注册了两遍 | 它被加载了两次。`opencode.json` 与 `opencode.jsonc` 是合并读取的，而宿主去重只认完全相同的字符串，所以同一个包换两种写法（或者同时躺在两个文件里）就是两套人格。把两个文件里指向 Team 的条目一起数一遍；`msg="loading plugin"` 对同一个 id 出现两条就是证据 |
| 写了条目，但宿主日志里关于它一个字都没有 | 两个"设计上静默"的原因：键名写成了单数 `plugin`（2.x 读 `plugins`），或者目录里既没有 `server` 也没有 `index` 模块。宿主解析目录只认这两个入口名，试不出来就直接丢掉、不留任何消息 —— 在这里"没报错"不是成功信号 |
| 后台子代理的回复太长 | 子会话现在会被登记、可被收集（`tm_join` 会列出它，行上标着「宿主 subagent 派发」），而且**正文也读得回来**：`tm_join` 经 `ctx.session.context` 取回它的报告，并写明正文来源（`正文来源=ctx.session.context`），所以超限的回复和别的工具结果走同一条 JIT 管线（卸载 + ≤120 token 预览 + `tm_fetch` 句柄）。v2 仍然不给插件"宿主落盘之前"的那条注入消息，所以我们读得到报告、改不了注入——这也是为什么 >~50 行的**交付物**仍该走黑板文件：正文进文件、回复里带路径，领队读那个文件 |
| `tm_join` 说"没有匹配的派发"，可孩子明明跑完了 | 这条在 2.0.16 上确实是缺口，现在已经补上：`src/host/v2-subagent.ts` 从派发返回的 `result.metadata.sessionID` 登记**宿主自己**的 `subagent` 子会话，按 id 认领时先用 `ctx.session.get` 校验父子关系（别人的会话一律不当作我们的），结算走事件流 + 宿主完成注入，`tm_join` 把来源印在行上（`event` / `injection` / 推定）。如果这一行还是空的，看回复里说的是哪一种：没缝、查询失败、还是"查过了、树上确实没有"——这三种以前共用一句话，现在分开报 |
| 想在侧边栏看到插件自己的浏览器页面 | 做不到（面板挂的是服务端自己的浏览器服务；见 `docs/research/browser-pane.md`，自建 `tm_browser` 已在 1.7.0 移除）。能看到的是**静帧**：让 agent 把截图交给宿主的 `browser_preview { path }`，它会把服务端本地文件（png/html/md/pdf/mermaid）渲染进面板——这条尚未在你的 GUI 里验证过 |
| 想知道宿主到底给了什么 | `TM_V2_PROBE=<路径>.jsonl` 只记工具名与权限动作名**以及计数**，绝不记命令行、路径、URL 或环境变量值；`tm_stats` 会把能力矩阵渲染出来 |

### v2 专属的开关

配置键写在 `team-mode.jsonc` 里（红线键只能在全局或 system 文件里设）；环境变量只剩三个内部/测试开关。

| 键 / 变量 | 默认 | 作用 |
|---|---|---|
| `webfetchAllowedDomains`（配置） | `["*"]`（**仅 v2**） | 域名门禁默认关掉，只留地址红线（管的是受治理的 `tm_*` 通道；原生浏览器目录自 2026-11-07 起不受任何插件墙管辖）；显式给了值就以它为准（那 22 个种子主机——加引擎种子共 24 个——是 v1 时代的默认，v1 支持已移除） |
| `nativeOffload`（配置） | on | 用 `tool.execute.after` 治理宿主原生工具的结果；off 就退回宿主原样 |
| `r6FineAsk`（配置） | `""`（自动） | 由按命令分类器决定哪条 shell 要问；`off` 回到"每条 shell 都问"，宿主没有 `permission.hook` 时也自动回到这一档 |
| `nestedCliGuard`（配置） | `"on"` | 会话内 CLI 拦截：Team 会话里第一条可执行 token 是 `opencode` / `opencode-cli` / `claude` / `codex` / `gemini` 的 shell 命令会在 `shell.hook("create.before")` 被拒；管理命令（`opencode plugin` 的 add / list / check / update / remove 子命令）与文档化的零 token 沙箱 boot（`--standalone --model nope/nope`）放行。`"off"` 完全不注册该钩子（用户出口，不是故障）；非红线，项目文件也能设 |
| `TM_V2_PROBE`（环境，内部） | 未设 | 把宿主真实工具面/动作名记成 JSONL（只有名字和计数） |
| `TM_STORE_RECLAIM`（环境，内部） | on | 测试覆盖 `storeReclaim` 键：off 时启动不回收存储分片 |
| `TM_CONFIG_AUTOCREATE`（环境，内部） | on | off 时不在启动时自动生成全局 `team-mode.jsonc` |
| `{ "package": "@te-river/opencode-team-mode@latest", "options": { "defaultAgent": false } }` | 不设置 = 检查并报告安装器写的 `default_agent` | 跳过默认角色检查（2.1.x 插件 ctx 没有 `agent.default`，插件本身提不了默认；默认由安装器写 `default_agent` 决定。2.x 必须用对象形状；1.x 的元组会被宿主拒：`path=$.plugins.1 kind=invalid`） |
