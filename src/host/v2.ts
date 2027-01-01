/**
 * The v2 personality: `Plugin.define({id, setup(ctx)})` — the only personality
 * since 1.7.0 (v1 support was removed).
 *
 * `Plugin.define` in @opencode/plugin@2.0.16 is literally `plugin => plugin`,
 * so this module exports the plain object and the v2 SDK never becomes a
 * runtime dependency.
 *
 * Scope of this file (milestone M2): build the governed runtime on a
 * filesystem-backed client shim, register the tm_* tools through
 * `ctx.tool.transform`, and normalize the permission matrix onto the agents the
 * CONFIG declares. It deliberately does NOT touch: the approval gate (#94), the
 * session hooks / compaction / description appends (#93), or the browser
 * (#95). Those need this seam proven live first.
 *
 * Two host limits are stated rather than discovered later:
 *  - creating agents: `AgentEditor` has no `add`, so the eight roles must come
 *    from the user's config (the installer writes `agents/*.md`).
 *  - the default agent: NOT a plugin capability.  Probed on a live 2.1.4 host
 *    (2026-10-25), the plugin ctx `agent` domain carries `get / list / transform /
 *    reload` and no `default` at all (`typeof ctx.agent.default === "undefined"`),
 *    so the old `editor.default("Team")` call could only throw into its own catch
 *    and then report a state nobody had measured.  The one mechanism that works is
 *    the installer writing `default_agent` into the global `opencode.jsonc`, so the
 *    boot reports what THAT key says.  `defaultAgent: false` in the plugin options
 *    opts out of the check and the report — it never implied the plugin could
 *    promote anything.
 *
 * The official confirmation dialog is absent as well, and for a different
 * reason: probed on the live host, a plugin has no way to raise one.
 * `askFnOf` therefore finds no bridge and every governed call fails closed with
 * the v2-worded refusal set below.
 */

import { readFileSync } from "node:fs"

import { agents } from "../agents.js"
import { normalizeAgentName } from "../identity.js"
import { DEFAULT_TTL_DAYS, resolveTtlMs, startBlackboardMaintenance } from "../blackboard.js"
import { resolveEnvProtectMode } from "../envprotect.js"
import { createTmTools } from "../tm/index.js"
import { agentVisibilityLine } from "../tm/stats.js"
import { setAskUnavailableNote } from "../tm/perm-ask.js"
import { setPrivateSpacePolicy } from "../tm/webfetch.js"
import type { PluginInput, ToolDefinition } from "../types.js"
import { blackboardNote } from "./note.js"
import { applyV2BackgroundForce, applyV2EnvFileInputGuard, applyV2NonLeadBackgroundDeny, applyV2PermissionGuards, applyV2ShellTimeoutClamp, needsCoarseShellAsk } from "./v2-guard.js"
import { applyV2EventFeed } from "./v2-events.js"
import { createV2SessionReader } from "./v2-session-client.js"
import { applyV2Probe, probeSummary } from "./v2-probe.js"
import { applyV2NativeOffload } from "./v2-offload.js"
import { applyV2SubagentRegistry, applyV2CompletionWatch } from "./v2-subagent.js"
import { applyV2ComputerUseGate, computerUseGateSummary } from "./v2-computeruse-gate.js"
import { applyV2HostNsGate, hostNsGateSummary, HOST_NS_PREFIXES } from "./v2-hostns-gate.js"
import { applyV2ShellCliGuard, shellCliGuardSummary } from "./v2-shell-cli-guard.js"
import { applyV2HttpObserve, httpObserveFields, NO_MESSAGE_THROW } from "./v2-http-observe.js"
import { applyMcpAutoUpdate } from "./v2-mcp.js"
import { v2CapabilityRows } from "./v2-capabilities.js"
import { applyV2SessionLayer, removalPlan, resolveSplitConfig } from "./v2-session.js"
import { applyV2RetryGovernor, createRetryGovernor, resolveRetryConfig, roleOfSession, sessionIDOf } from "./v2-retry.js"
import type { RedriveRequest } from "./v2-retry.js"
import { applyV2StateCard } from "./v2-state.js"
import { applyV2DynamicTail, createDynamicSink, resolveDynamicTailConfig } from "./v2-tail.js"
import { applyV2SessionInstructions, resolveSessionInstructionsConfig, sessionInstructionsSeamOf } from "./v2-session-instructions.js"
import { checkDefaultAgentRole, globalConfigDir, type DefaultAgentCheck } from "./v2-default-agent.js"
import { createStorageLedgerStore } from "../tm/ledger.js"
import { HOST_GOAL_RPC_DEFINITION, watchGoalChanges, type GoalToolDeps } from "../tm/goal.js"
import { createTeamScope } from "./v2-scope.js"
import { bindV2Tool, type V2ToolBinding } from "./v2-tool.js"
import { mergeTriples, triplesFromAgentPermission, V1_ONLY_TOOLS } from "./v2-permissions.js"
import type { V2AgentInfo, V2Context, V2Plugin, V2Registration, V2ToolInfo } from "./v2-types.js"

/** The refusal has to name the real reason: on v2 the absence is the new
 *  protocol, and "旧版协议" would send the model looking for an upgrade the
 *  user already installed.  It must ALSO not point at a domain gate this
 *  personality no longer runs (the default is `"*"`), so the knob it names is
 *  the host's own permission config, and the address red line is excluded from
 *  "ask the user" because that one has no consent path at all. */
export const V2_NO_DIALOG_NOTE =
  "这个宿主（OpenCode v2）不给插件弹出确认窗的入口，所以我没有问任何人就直接拒绝了——" +
  "我不会在没有对话框的情况下假装用户同意。请换一个不需要这次访问的源，" +
  "或让用户在宿主的权限设置里放行（私网/元数据地址是红线，那条没有放行路径），不要重复调用。"

function directoryOf(ctx: V2Context): string {
  const loc = ctx?.location as { directory?: unknown; project?: { directory?: unknown } } | undefined
  if (typeof loc?.directory === "string" && loc.directory) return loc.directory
  if (typeof loc?.project?.directory === "string" && loc.project.directory) return loc.project.directory
  return process.cwd()
}

/**
 * The plugin's own build version, for the boot row — "which personality ran"
 * gains "which build ran", so a user reporting a bug can name the install.
 *
 * Resolved from THIS module's URL (`dist/host/v2.js` sits two levels under the
 * package root), never from `process.cwd()`: the cwd is the user's workspace,
 * which is a different package or none at all.  Every failure path (manifest
 * missing, torn JSON, a `version` that is not a non-empty string) answers
 * `"unknown"` — the boot row is a diagnostic, and a diagnostic that can fail
 * the boot is worse than one that admits it does not know.  Only the version
 * string is returned; the path it was read from never leaves this function.
 */
function readPluginVersion(): string {
  try {
    const manifest = JSON.parse(readFileSync(new URL("../../package.json", import.meta.url), "utf8")) as {
      version?: unknown
    }
    return typeof manifest.version === "string" && manifest.version.trim() ? manifest.version : "unknown"
  } catch {
    return "unknown"
  }
}

/** The live seams the host's own goal feature exposes (measured on host 2.2.1):
 *  `ctx.rpc` is a client FACTORY, `ctx.session.command` is how a plugin reaches
 *  the user-facing `/goal` command, and `ctx.session.get` supplies the parent
 *  link a child session walks.  Typed here rather than in `v2-types.ts` because
 *  `rpc` is new in this generation and one tool reads it — the v2-types table is
 *  the host contract every layer shares, not a place for one feature's cast. */
interface HostGoalSeams {
  rpc?: (definition: unknown) => { get?: (input: { sessionID: string }) => Promise<unknown> } | null | undefined
  session?: {
    command?: (input: { sessionID: string; name: string; text: string }) => unknown
    get?: (input: { sessionID: string }) => unknown
  }
}

/** Resolve the goal bridge from the LIVE ctx, never from a captured method:
 *  `const f = api.method` drops the receiver and the host answers
 *  `Cannot read properties of undefined (reading 'client')` (the SDK calling
 *  rule this file has already paid for once).  Never throws — a host without
 *  the goal plugin simply leaves those seams `undefined`, and `tm_goal` then
 *  reports the missing seam instead of pretending the session has no goal. */
function buildGoalDeps(ctx: V2Context): GoalToolDeps {
  const deps: GoalToolDeps = {}
  const host = ctx as unknown as HostGoalSeams
  if (typeof host.rpc === "function") {
    deps.rpc = (definition) => (ctx as unknown as HostGoalSeams).rpc?.(definition)
    // The goal plugin also declares an `events.changed` surface.  MEASURED 2026-11-01 on
    // 2.2.5: `client.events.on(name, cb)` is a real subscription (`for await` internally)
    // and returns an abort function.  Absent → `tm_goal` stays pull-only.
    deps.subscribe = (cb) => {
      try {
        const client = (ctx as unknown as HostGoalSeams).rpc?.(HOST_GOAL_RPC_DEFINITION) as
          | { events?: { on?: (name: string, handler: (payload: unknown) => void) => unknown } }
          | undefined
        const on = client?.events?.on
        if (!client || !client.events || typeof on !== "function") return undefined
        return on.call(client.events, "changed", cb)
      } catch {
        return undefined
      }
    }
  }
  if (host.session && typeof host.session.command === "function") {
    deps.command = (input) => (ctx as unknown as HostGoalSeams).session?.command?.(input)
  }
  if (host.session && typeof host.session.get === "function") {
    deps.sessionGet = (input) => (ctx as unknown as HostGoalSeams).session?.get?.(input)
  }
  return deps
}

export const v2Personality: V2Plugin = {
  // #45: the display id (host plugin list) — the npm package name.  NOT the
  // storage/audit names (`team-mode/selfcheck`, `team-mode/ledger/`,
  // `team-mode-env-protect`), which stay put so existing data is not orphaned.
  id: "@te-river/opencode-team-mode",

  async setup(ctx: V2Context) {
    if (!ctx || typeof ctx.tool?.transform !== "function") {
      // Nothing can be registered without the tool domain.  Say it in the
      // server log instead of failing the load silently: a plugin that injects
      // nothing looks identical to one that was never installed.
      console.error("[team-mode] v2 setup aborted: ctx.tool.transform is missing on this host")
      return
    }

    const directory = directoryOf(ctx)
    // Same value on every row this process writes (boot / surface / shutdown), read
    // once: the build cannot change under a live process.
    const pluginVersion = readPluginVersion()
    // ---------- Team-scope isolation (#22, the user's requirement 2026-09-25) ----------
    // Every v2 hook fires for EVERY agent on this host.  This one object is what
    // each layer asks before it mutates a request, a result, or a permission —
    // build/plan and any third-party agent must look exactly like a fresh install.
    const scope = createTeamScope(Object.keys(agents))
    setAskUnavailableNote(V2_NO_DIALOG_NOTE)

    const options = (ctx.options ?? {}) as Record<string, unknown>
    // R6 is ARMED BY DEFAULT, matching v1 (which was always armed).  The old form
    // (`options.envProtect ? … : "off"`) made the env-file red line opt-IN, and
    // `docs/installation-v2.md` never mentioned the option — so a default install
    // read `.env` in plaintext while AGENTS.md called that rule "hard".  Two
    // explicit switches turn it off, and only those two: the plugin option
    // `envProtect:false`, or `TM_ENV_PROTECT=off` (resolved below, which also
    // fails CLOSED into "strict" for a typo).  On v2 the shell face is `ask`
    // (the host's own dialog) and the env-FILE face is `deny`; the resolved mode
    // rides the boot row's `env_protect` field so the user can see which world
    // they are in.
    const envProtectOff = options.envProtect === false

    // ---------- the v2 network policy: no domain gate, IP red line only ----------
    // The user's standing instruction (2026-09-25): do not block network
    // access at all EXCEPT sensitive and internal addresses.  A plugin cannot
    // raise the host's official per-request dialog, so an allowlist would be a
    // set of pages the agent can never see and no one can approve -- a gate with
    // no door.  `"*"` therefore
    // replaces the DEFAULT here (via `configDefaults`, so a file value still
    // wins), and what still holds absolutely is `checkWebUrl`'s
    // address policy underneath it: link-local / metadata / reserved ranges are a hard
    // deny no config can open (and were never consentable), and private space
    // (loopback / RFC1918 / CGNAT / .localhost) stays gated — refused through our
    // tools, which have no dialog to ask with, and opened only by the host's own
    // `effect:"ask"` for the native tools.  IPv4-mapped and DNS64 spellings are
    // unwrapped before that check, so the notation is not a way around it.
    // The DOMAIN gate is off on this personality (see the note above): 2.x gives a
    // plugin no dialog, so "approve to proceed" is an instruction to wait for a
    // window that never opens.  Private space is NOT opened by the same logic,
    // because that is not a whitelist question — a default that let a governed tool
    // GET 192.168.1.1 would put the user's router in the trajectory for a mistake the
    // model made.  So the answer here is a refusal that names both exits
    // (privateSpace=allow, or the one host in webfetchAllowedDomains) instead
    // of promising a dialog, and `deny` is what a quiet v2 host gets.

    // ---------- how our tools reach the model at all (measured in the binary) ----------
    // 2.0.16 decides tool visibility with `options.codemode`: a tool whose value is
    // not `false` is offered ONLY inside the Code Mode catalog, where the host keeps
    // the first line of its description (≤120 chars) under a ~2 000-token budget.
    // `bindV2Tool` used to send no `options` at all, which is the real explanation
    // for the live session that showed six tools and zero `tm_*` after a successful
    // registration: the tools were there, and almost none of the governance text we
    // wrote for them ever arrived.  `TM_V2_CODEMODE=direct` sends the flag; the
    // default keeps today's behaviour until the token cost is measured, because the
    // other half of that sentence is that a direct tool definition rides EVERY
    // request (our own estimate for the full set is 9 528 tokens).
    // Delivered as REAL tools by default: the user's call (2026-09-25) was "slim the
    // description first, then go direct", and the descriptions are now slim enough
    // that the measured per-role cost is 2 660 build-class / 4 726 tester /
    // 6 391 researcher / 7 793 lead.
    // `TM_V2_CODEMODE=off` restores catalog-only for anyone who wants the tokens back
    // — and the boot note says which world this is, because in catalog mode most of
    // our governance text never reaches the model at all.
    // `TM_V2_CODEMODE` is now OPT-IN for direct delivery. Measured on a live 2.0.16
    // desktop session (export read 2026-09-26): with `options.codemode:false` sent for
    // every tool, the host still delivered all ten `tm_*` inside the Code Mode catalog
    // ("They cannot be called directly…"), and the model's own callable list was the
    // nine native tools. So the flag changes what we send, not what the model gets —
    // and shipping it as the default made the README claim a delivery mode the host
    // never gave. `direct` stays available as an experiment for a build that honours it,
    // and the shutdown line reports both halves: `tools_codemode` (sent) and
    // `tools_in_request` (what the assembled request actually carried).

    // No SDK client.  The v2 plugin ctx carries no `file.read` / `find.text` /
    // `session.*` / `pty.*` object, and the fs shim that used to stand in for the
    // first two went away with `tm_read`/`tm_grep` (the native tools, governed at
    // `execute.after`, are the file ladder now).
    // What IS bridged is the one thing the collect path cannot be honest without:
    // `tm_join` must be able to check whether a named session id is really the
    // caller's child, and a live 2.0.16 run proved that without it the tool reports
    // "no pending dispatch matched" about a child that already finished. v2 has
    // `ctx.session.get`, so `v2-session-client.ts` wraps it in the shape the existing
    // code reads. `session.children` has no counterpart, so adoption from the host's
    // tree keeps reporting `no_seam` rather than implying we looked.
    const sessionReader = createV2SessionReader(ctx)
    // ONE store instance for the whole personality: `tm_ledger` writes through
    // it and the request-side state card reads through the SAME object, so the
    // card can never report a list the tool would not.
    const ledgerStore = createStorageLedgerStore((ctx as { storage?: unknown }).storage)
    // The host's goal `changed` events arrive here and wait for the LEAD's next
    // request.  One line, consumed once — a note that lingered would be a claim
    // about a state that has since moved on again.
    const goalNotes = new Map<string, string>()
    const goalDeps = buildGoalDeps(ctx)
    const tmRuntime = await createTmTools(
      { directory, project: "", client: sessionReader.client, $: undefined } as unknown as PluginInput,
      {
        mode: envProtectOff ? "off" : undefined,
        // The v2 personality opens the domain allowlist by DEFAULT (a plugin
        // cannot raise the dialog an allowlist would need).  `configDefaults` is
        // BELOW the file layers, so an explicit `webfetchAllowedDomains` in the
        // global file still wins.
        configDefaults: { webfetchAllowedDomains: ["*"] },
        autoCreate: options.autoCreate !== false,
        // The matrix is built from observations that do not exist yet at this line
        // (the probe, the guards, the offloader all register below), so it is a
        // LATE-BOUND closure rather than a snapshot taken too early — a row read
        // before the observation would be exactly the "declared" lie this table
        // exists to avoid.
        capabilities: () => v2Matrix(),
        // The LEDGER's home.  v2 has no `todowrite` and no `session.todo` to
        // read, so the lead's list lives in the host's own storage domain and
        // `tm_join`'s goal tripwire checks THAT — see src/tm/ledger.ts.  When the
        // domain is missing the tool refuses with the reason rather than keeping
        // the list in process memory and calling it recorded.
        ledgerStore,
        // The host's OWN goal feature, bridged rather than re-implemented: READ
        // through the `opencode.goal` RPC (its state lives in that plugin's own
        // storage namespace, which `ctx.storage` cannot see), WRITE through the
        // user-facing `/goal` command (the RPC has no setter).  The write is
        // fire-and-forget, so the tool's reply says submitted, never active.
        goalDeps,
        sessionReaderReport: () => sessionReader.report,
      },
    )
    let v2Matrix: () => ReturnType<typeof v2CapabilityRows> = () => []

    // The resolved runtime config — the ONE source every host layer reads from
    // (no more `process.env` reads scattered across the modules).
    const cfg = tmRuntime.config
    const envProtectMode = envProtectOff ? "off" : resolveEnvProtectMode(cfg.envProtect)
    // Deliberately no `envProtectExtra = parseExtraDeny(cfg.envProtectExtraDeny)`
    // here (it was computed and read by nothing): the v2 guard face — `shellGuard`
    // and `pathGuard` in src/host/v2-guard.ts — takes NO extra-deny list, and the
    // only consumer of that list is `createTmTools`' own `extra` (src/tm/index.ts),
    // which the retired v1 tm_bash/tm_read/tm_grep layer used to feed. REPORTED
    // GAP, not wired: handing the list to the guard would mint new denies, which
    // is a behaviour change for a fix round that must not make one.
    const privateSpace = setPrivateSpacePolicy(cfg.privateSpace || "deny")
    const v2CodeModeDirect = /^(1|true|yes|on|direct)$/i.test(cfg.v2CodeMode.trim())

    const registrations: V2Registration[] = []
    const notes: string[] = []

    // ---------- the default agent belongs to the INSTALLER, not the plugin ----------
    // Probed on a live 2.1.4 host (2026-10-25): `typeof ctx.agent.default === "undefined"`
    // — the ctx `agent` domain is `get / list / transform / reload`.  The
    // `editor.default("Team")` call this file used to make therefore could only ever
    // throw into its own catch, and the boot row then published a verdict nobody had
    // measured (`called-unverified`).  The mechanism that actually decides the default
    // is the installer writing `default_agent` into the global `opencode.jsonc`, so the
    // boot reads THAT file and reports what it says.  `defaultAgent:false` keeps its
    // documented meaning — skip the check/report — and no longer implies a promotion.
    //
    // #38's warning survives unchanged in substance: the plugin cannot see
    // config-directory roles through ctx.agent (the editor snapshot holds only the 7
    // built-ins), so a `default_agent` naming a role file that does not exist makes the
    // host fall back to `build` SILENTLY.  Reading the global config is the only way to
    // say so; it never throws, never affects startup, and prints only the role name and
    // the file path it looked for (never config content).
    const defaultAgentEnabled = options.defaultAgent !== false
    let defaultAgentCheck: DefaultAgentCheck = { state: "no-config" }
    if (defaultAgentEnabled) {
      try {
        defaultAgentCheck = checkDefaultAgentRole({ configDir: globalConfigDir() })
      } catch {
        defaultAgentCheck = { state: "unreadable" }
      }
    }
    /** The boot rows' `agents_default` — which role the INSTALLER's `default_agent`
     *  names, never a promotion verdict.  `missing` = no usable key on disk,
     *  `no-config` = no global config file to read, `unreadable` = it exists but did
     *  not parse, `opt-out` = the `defaultAgent:false` option. */
    const agentsDefault: string = !defaultAgentEnabled
      ? "opt-out"
      : defaultAgentCheck.state === "ok"
        ? normalizeAgentName(defaultAgentCheck.defaultAgent ?? "") === normalizeAgentName("team")
          ? "installer:Team"
          : "installer:other"
        : defaultAgentCheck.state === "missing-role" || defaultAgentCheck.state === "no-default"
          ? "missing"
          : defaultAgentCheck.state === "unreadable"
            ? "unreadable"
            : "no-config"
    if (defaultAgentEnabled) {
      if (defaultAgentCheck.state === "missing-role") {
        console.warn(
          `[team-mode] 全局配置的 default_agent="${defaultAgentCheck.defaultAgent}" 指向的角色文件不存在（${defaultAgentCheck.roleFile}）：` +
            "宿主会静默退回 build，会话不再是 Team。重跑 scripts/install.ps1（Windows）或 scripts/install.sh 修复。" +
            "（2.1.x 插件 ctx 没有 agent.default，默认只能由安装器写 default_agent 决定。）",
        )
      } else if (agentsDefault !== "installer:Team") {
        // Only spoken when the default is NOT confirmed to be Team: a measured
        // "installer:Team" needs no note (the boot row carries it), and a note that
        // repeated the happy case would just train the reader to skip the block.
        notes.push(
          agentsDefault === "installer:other"
            ? `Team 不是默认角色：全局 default_agent="${defaultAgentCheck.defaultAgent}"。` +
                "2.1.x 插件 ctx 没有 agent.default，插件无法设置默认——默认只能由安装器写 default_agent 决定，重跑 scripts/install.ps1 / install.sh 即可。"
            : `默认角色不是 Team（installer 口径：${agentsDefault}）。` +
                "2.1.x 插件 ctx 没有 agent.default，插件无法设置默认——默认只能由安装器写 default_agent 决定，重跑 scripts/install.ps1 / install.sh 即可。",
        )
      }
    }

    // ---------- register the governed tools ----------
    const entries = Object.entries(tmRuntime.tools as Record<string, ToolDefinition>)
    // The retired tools are not registered.  The host's own `execute` (Code
    // Mode) already runs "one program, N governed calls, zero round-trips, only
    // the aggregate entering the context", and a live session showed our
    // governed results still come back offloaded through it — so shipping a
    // second batch runner would hand the model two tools for one job.  The
    // prompts the config files carry are forked by gen-v2-config.mjs.
    const V2_UNREGISTERED = V1_ONLY_TOOLS
    const bindings: V2ToolBinding[] = []
    const derived: string[] = []
    for (const [name, def] of entries) {
      if (V2_UNREGISTERED.has(name)) continue
      const bound = await bindV2Tool(name, def, directory, (agent, sessionID) => scope.learn(agent, sessionID), {
        codemodeDirect: v2CodeModeDirect,
      })
      if (!bound) {
        notes.push(`${name}: 没有 execute，未注册`)
        continue
      }
      if (!bound.inputExact) notes.push(`${name}: 参数表不精确（${bound.note ?? "未知原因"}）`)
      else if (bound.inputSource === "descriptor") derived.push(name)
      bindings.push(bound)
    }
    // A descriptor-derived table is `exact` in the sense that the model sees the
    // parameter names, but the TYPES were read off a `name: type` prefix by
    // regex, not by zod.  Saying nothing would let the log imply a zod-grade
    // shape, so name the tools and say how they were obtained.
    const retired = entries.map(([name]) => name).filter((n) => V2_UNREGISTERED.has(n))
    if (retired.length) {
      // Deliberate absences are said, not silently missing: an agent that looks
      // for `tm_read` needs to learn from the boot log that this is the design,
      // not a failed install.
      notes.push(
        `不注册 ${retired.join("/")} —— 同一件工作交给宿主自己的 read/grep/shell/execute（结果照样被 execute.after 治理）`,
      )
    }
    if (derived.length) {
      notes.push(
        `${derived.join("/")} 没有 zod 形状，参数表是从描述符文本推出来的（类型靠 name: type 前缀判定，不是 zod 保证）`,
      )
    }
    // How our tools reach the model at all — said every boot, because the two
    // answers differ by thousands of tokens and by whether our governance text
    // arrives at all. Both branches describe ONLY what WE send (sent). The host's own
    // word is the probe-collected `codemode` flag on its execute events (observed —
    // the `delivery*` fields); the assembled-request reading `tools_in_request` is an
    // inference on top of that. On 2.0.16 a live session showed
    // `options.codemode:false` does not actually move the tools out of the catalog.
    notes.push(
      v2CodeModeDirect
        ? "v2CodeMode: \"direct\"：我们发了 options.codemode=false（发出侧）。宿主是否因此改成直接交付，看 tm_stats 的「宿主投递(observed)」（execute 事件自带的 codemode 实测）与「请求内可见(inferred)」，不看这个发出标记（2.0.16 实测：发了 direct 仍只在 Code Mode 目录里）"
        : "tm_* 未带 options.codemode=false：按目录投递发出（模型看到描述首行 ≤120 字，我们的治理文案大部分没送到）。真实交付以「宿主投递(observed)」为准，请求面另有「请求内可见(inferred)」三态（unobserved=没见到组装请求，不下结论）；发出标记本身不是证据（2.0.16 实测：v2CodeMode: \"direct\" 也不改变结果）",
    )
    registrations.push(
      await ctx.tool.transform((editor) => {
        for (const b of bindings) editor.add(b.tool)
      }),
    )

    // Did they actually land?  Ask the host, do not assume — the whole reason
    // this plugin has a capability probe is that "registered" and "live" are
    // different facts on this platform.
    let registeredNames: string[] = []
    try {
      const live = (await ctx.tool.list()) as ReadonlyArray<V2ToolInfo & { id?: string }>
      const ids = new Set(live.map((t) => String((t as { id?: string }).id ?? t.name ?? "")))
      registeredNames = bindings.map((b) => b.tool.name).filter((n) => ids.has(n))
    } catch (err) {
      notes.push(`tool.list 失败：${(err as { message?: unknown })?.message ?? String(err)}`)
    }
    const missing = bindings.map((b) => b.tool.name).filter((n) => !registeredNames.includes(n))

    // ---------- normalize the agents the config declares ----------
    // ---------- the permission guard (egress red line + R6 per command) ----------
    // Installed BEFORE the agent transform because whether the config still needs
    // the coarse `shell -> ask` escalation depends on this hook being there.
    const guards = await applyV2PermissionGuards(ctx, {
      envProtectMode,
      scope,
      // The sub-agent concurrency cap counts what tm_join's own registry knows
      // is running, plus the dispatches still in flight (see the gate's header:
      // counting only registered children is exactly the hole that let a burst
      // of 24 through).
      subagentConcurrency: cfg.subagentConcurrency,
      // Rows, not a number: the cap leaves out the ones nothing will ever settle
      // (adopted rows, and anything older than the staleness window), because a
      // running row with no observation path used to count forever and turn the
      // ceiling into a permanent lock.
      subagentRunning: () => tmRuntime.dispatches(),
    })
    // Said out loud because it is a promise with a boundary: the user's rule is
    // that nothing outside Team may be touched, and the honest consequence is that
    // the red lines we inject are therefore NOT protecting a build session either.
    notes.push(
      "已按 Team 作用域收口：工具面裁剪、温度、黑板提示、原生结果卸载、R6 与地址红线、subagent 按调用者分流（领队强制后台、非领队专家强制同步），都只对我们 Team 角色的会话生效；build / plan 等其余模式保持宿主出厂行为（代价：那些会话也不由我们补红线，需要全局红线请让宿主自己的 permission 规则承担）",
    )
    registrations.push(...guards.registrations)
    // #58: the SAME R6 file-path face, on the seam that sees the whole input.
    // `permission.evaluate`'s resource for `grep`/`glob` is the PATTERN, not the
    // search path, so the red line had a hole the width of those two tools —
    // `read .env` was denied while `grep SECRET in .env` succeeded (2.0.24).
    const envFileInput = await applyV2EnvFileInputGuard(ctx, { envProtectMode, scope, report: guards.report })
    registrations.push(...envFileInput.registrations)
    const bgForce = await applyV2BackgroundForce(ctx, { scope })
    registrations.push(...bgForce.registrations)
    // The MIRROR of the force (the user's standing rule 2026-11-04): a specialist
    // session may not background its OWN work — once a child settles the session
    // stops, so the wake-up of a backgrounded call has no reader and the reply is
    // silently dropped.  Registered immediately AFTER the force, so the two
    // background layers stay adjacent and every existing relative order (guards →
    // force → this → clamp → offload) is untouched; the collision that ordering
    // would otherwise create is closed by construction, because this layer skips
    // `subagent` unconditionally (see v2-guard.ts's header) and the force only
    // ever writes `subagent`.  The row lands AT THE MOMENT of the rewrite — the
    // throttled `v2-surface` snapshot alone is the shape #80/#33 already caught
    // (a one-shot CLI round exits before any flush), and a rewrite nobody can see
    // is the overstated claim this product exists to refuse.  Tool name, role and
    // session id only: no command line, path or arg value (the R6 口径).
    const bgDeny = await applyV2NonLeadBackgroundDeny(ctx, {
      scope,
      onDeny: (info) => {
        try {
          tmRuntime.pipelines.store.appendTrajectory({
            tool: "host",
            step_id: "v2-bg-deny",
            event: "bg_forced_foreground",
            // The row's `tool` key is the trajectory's own discriminator ("host"
            // here, as on every host-layer row), so the observed tool name rides
            // `native_tool` — the spelling the observation rows already use, not a third.
            native_tool: info.tool,
            agent: info.agent,
            sessionID: info.sessionID ?? "",
          })
        } catch {
          /* the trajectory is an extra, never a reason to fail the call */
        }
      },
    })
    registrations.push(...bgDeny.registrations)
    // The shell timeout clamp (issue #6), ported here when the v1 personality was
    // cut: the host gives `execute.before` a mutable `input`, the same seam
    // `applyV2BackgroundForce` writes, so the protection survives the deletion —
    // but only if it is counted, because a clamp nobody can see is a clamp a user
    // reads as "the tool killed my probe for no reason".
    const shellTimeout = await applyV2ShellTimeoutClamp(ctx, {
      probeMs: tmRuntime.config.bashTimeoutProbeMs,
      maxMs: tmRuntime.config.bashTimeoutMaxMs,
      readonlyAllowed: tmRuntime.config.bashReadonlyAllowed,
      scope,
      onClamp: (info) => {
        try {
          tmRuntime.pipelines.store.appendTrajectory({
            tool: "shell",
            step_id: "timeout-clamp",
            event: "clamped",
            via: info.via,
            from_ms: info.from,
            to_ms: info.to,
            sessionID: info.sessionID ?? "",
          })
        } catch {
          /* the trajectory is an extra, never a reason to fail the call */
        }
      },
    })
    registrations.push(...shellTimeout.registrations)
    // Nested-CLI refusal (host 2.4.5 `ctx.shell.hook("create.before")`, registration
    // verified in a zero-token sandbox): the prompt rule "never drive a real model turn
    // from inside a session" becomes a runtime refusal.  Registered right after the
    // guard family and BEFORE the probe, so the throttled surface snapshot can carry its
    // counters — a counter that only lands at teardown is a counter nobody sees.  Scoped
    // like every other writer: `foreign` / `unknown` are counted and untouched.
    const cliGuard = applyV2ShellCliGuard(ctx, {
      scope,
      // `nestedCliGuard: "off"` is the user's exit: no hook is attached at all.
      enabled: cfg.nestedCliGuard !== "off",
      onRow: (row) => {
        try {
          tmRuntime.pipelines.store.appendTrajectory({ tool: "host", step_id: "cli-guard", api: 2, ...row })
        } catch {
          /* the trajectory is an extra, never a reason to fail a call */
        }
      },
    })
    registrations.push(...cliGuard.registrations)
    // Three states, three sentences: "you turned it off", "the seam is absent / refused
    // the registration", and "registered".  A missing gate may never read as a passing one.
    if (cfg.nestedCliGuard === "off") {
      notes.push('nestedCliGuard: "off"：会话内 CLI 拦截未注册（用户配置的出口，不是故障；opencode/claude 等仍可在会话内启动）')
    } else if (cliGuard.report.seam === "missing") {
      notes.push('ctx.shell.hook("create.before") 不存在：会话内 CLI 拦截装不上（missing），opencode / opencode-cli / claude / codex / gemini 仍可能在会话内启动')
    } else if (cliGuard.report.seam === "register-failed") {
      notes.push('ctx.shell.hook("create.before") 注册失败：会话内 CLI 拦截未生效（missing）')
    }
    // JIT governance over the HOST's tools, so the offload promise does not depend
    // on which tool the model happened to pick (see v2-offload.ts for why a
    // per-tool promise is no promise).  Registered BEFORE the probe so the probe's
    // throttled snapshot can carry its counters — a counter that only lands at
    // teardown is a counter that does not exist.
    const offload = await applyV2NativeOffload(ctx, { pipelines: tmRuntime.pipelines, scope, config: cfg })
    registrations.push(...(await Promise.all(offload.registrations)))
    // The host's own sub-agents, entered into tm_join's registry (decision 4,
    // 2026-09-26).  On v2 every dispatch IS the host's `subagent` tool, so without this
    // the collect side had nothing to collect: tm_join answered 没有待收集的派发 about
    // children the user could see on screen, and the settle events the feed forwards
    // were dropped because the dispatcher ignores ids it has never heard of.
    const hostChildren = applyV2SubagentRegistry(ctx, {
      register: (child) => {
        const opened = tmRuntime.registerHostChild(child)
        // A real child now exists, so the in-flight slot that admitted the call
        // is no longer pending.  Without this the cap would count the same work
        // twice (once as pending, once as running) and halve the user's ceiling.
        // Released BY ID: a release keyed on the caller alone could free another
        // in-flight call's slot when the host replays an ack.
        if (opened) {
          const id = Number(child.admissionId ?? 0)
          if (id > 0) guards.cap.release(id, "register")
          else guards.cap.releaseOldest(child.parentSessionID, "register")
        }
        return opened
      },
      pairAdmission: (caller) => guards.cap.pair(caller),
      onCallEnd: (caller, why, admissionId) => {
        const id = Number(admissionId ?? 0)
        // `id > 0` means this call's slot is known: release exactly it, and an
        // already-released id is a harmless no-op.  `id === 0` is the pre-pairing
        // path (a plugin reload replaying hooks), where the caller's oldest slot is
        // the only honest guess.
        if (id > 0) guards.cap.release(id, "call-end")
        else guards.cap.releaseOldest(caller, "call-end")
        try {
          tmRuntime.pipelines.store.appendTrajectory({
            tool: "host",
            step_id: "subagent-cap",
            event: "slot_released",
            why,
            sessionID: caller,
          })
        } catch {
          /* the trajectory is an extra, never a reason to fail the call */
        }
      },
      scope,
    })
    registrations.push(...(await Promise.all(hostChildren.registrations)))
    if (!hostChildren.active) {
      notes.push("宿主 subagent 的认领没装上（ctx.tool.hook 不可用）：后台子代理会回到 tm_join 看不见的状态")
    }
    // The settle path. Measured on 2.0.18: a child's own `session.idle` never reaches a
    // plugin subscriber, and the parent-idle presumption cannot fire mid-turn, so a child
    // whose report had already been injected stayed 运行中. The host's completion envelope
    // IS the observation, so watch the two session seams that can carry it and count both.
    const completion = applyV2CompletionWatch(ctx, {
      settle: tmRuntime.settleHostChild,
      hasOpen: tmRuntime.hasOpenHostChild,
      scope,
    })
    registrations.push(...(await Promise.all(completion.registrations)))
    if (!completion.active) {
      notes.push("子代理完成注入的监听没装上（ctx.session.hook 不可用）：tm_join 会把已完成的后台子代理报成运行中")
    }
    // The host's own browser catalog is NO LONGER policed by us (user decision
    // 2026-11-07, "删除我们对内置浏览器的一切保护"): the `v2-browser-gate` layer
    // that checked its URLs against the domain list, the address red line and the
    // R6 env-file rule was removed outright, so the host's `browser_*` tools run
    // with the host's own permissions and nothing of ours. The address red lines
    // and the allowlist stay enforced on OUR web channel (`tm_webfetch` /
    // `tm_search`), and the per-role catalog VISIBILITY stays trimmed by the
    // request layer (`BROWSER_CATALOG`); only the gate is gone.
    // The optional desktop-control MCP server: refused per ROLE at three layers.
    // Primary = `permission.evaluate` (MEASURED firing for MCP tools:
    // `action=computeruse_control_status`), then the INNER `execute.before` event
    // whose tool IS the MCP name with an empty input, then the outer program text
    // (`input.code`, the measured key).  `event.tools` never carries MCP tools on a
    // 2.2.1 host, so the request-layer delete is a leftover, not the defence.
    // The `onLeak` sink writes the row AT THE MOMENT a denied role is seen — the
    // throttled `v2-surface` row is not enough: a one-shot CLI round exits before any
    // flush, and a bypass with no row on disk is the defect the counter exists for.
    const computerUseGate = applyV2ComputerUseGate(ctx, {
      scope,
      onLeak: (row) => {
        try {
          tmRuntime.pipelines.store.appendTrajectory({ tool: "host", step_id: "v2-computeruse", api: 2, ...row })
        } catch {
          /* the trajectory is an extra, never a reason to fail a call */
        }
      },
    })
    if (!computerUseGate.report.permissionSeam) {
      notes.push("computeruse 的权限层没装上（ctx.permission.hook 不可用）：主防线缺席，只剩 execute 的内层/外层代码路径")
    }
    if (!computerUseGate.registrations.length) {
      notes.push("computeruse 的门禁一条都没装上（ctx.tool.hook / ctx.permission.hook 都不可用）：被拒角色仍能驱动桌面")
    }
    registrations.push(...computerUseGate.registrations)
    // The host's own namespaced built-in tools (`automation_*`, `opencode_*` on 2.4.x):
    // MEASURED on 2.4.4 that `automation_*` never reaches `permission.evaluate` and that
    // `opencode_*` reaches it for only ONE of two observed names
    // (`opencode_list_mcp_events` yes, `opencode_worktree_list` no) — so no named action
    // triple is written for either family (AGENTS.md red line: an allow/deny for an
    // action the host never evaluates claims a capability that does not exist).  The seam
    // that saw EVERY name is `execute.before`, so that is where the roster lives, in one
    // place: `HOST_NS_PREFIXES` in v2-hostns-gate.ts.  Read verbs pass for all seven
    // roles; write verbs pass for the lead only.
    // REGISTERED LATER, right below the probe — see the m6 note there for why the order
    // is load-bearing rather than cosmetic.
    // 2.4.4 `session.hook("http.request")` — the observation-only half of the ADR
    // (candidate 2): key names and counts, Team-scoped, and NEVER an `event.response`
    // write (the takeover would burn the cache 口径, the isolation rule and retry
    // ownership; a future takeover needs its own ADR + measurements from this row).
    // Registered BEFORE the probe because the probe's `onSummary` closure spreads this
    // layer's fields at its attach-time flush — a `const` declared after would sit in
    // the temporal dead zone the comment below names, and the swallowed throw would
    // silently delete the whole surface row.
    const httpObs = await applyV2HttpObserve(ctx, { scope })
    registrations.push(...httpObs.registrations)
    if (!httpObs.report.seamPresent) {
      notes.push('session.hook("http.request")（2.4.4 传输层观测）没接上：这个宿主的 session 域没有 hook()——能力行=missing，这是宿主事实，不是「没有模型请求」')
    } else if (!httpObs.report.registered) {
      notes.push(`session.hook("http.request") 注册失败（${httpObs.report.registerError || NO_MESSAGE_THROW}）：传输层观测缺席，能力行=missing`)
    }
    // ---- late-bound observation readers (A2 / A3) ----
    // Both of these are `let` for one reason each: the layers they read register
    // BELOW this point, and the probe takes its first snapshot at attach — a closure
    // that touched a not-yet-initialized `const` would throw inside `onSummary`, the
    // try/catch there would swallow it, and the row would silently disappear.  So
    // until the real reader is installed, each one says "nothing observed yet"
    // instead of inventing a zero.
    /** How many times `ctx.agent.transform` actually handed us an editor.  Zero is
     *  "nobody has looked", which is NOT the same fact as "all eight roles found". */
    let agentsEditorRounds = 0
    /** The role ids the HOST resolved in a real request — the only observation that
     *  separates "installed but invisible to the snapshot" from "not installed". */
    let resolvedAgentIds: () => string[] = () => []
    /** #58: `tools_in_request` used to live ONLY on `v2-shutdown`, which the CLI
     *  never writes — so on a CLI run the field was unobservable.  Late-bound for
     *  the same reason as the counters: the request layer registers BELOW the
     *  probe, and a closure that touched a not-yet-initialized `const` would throw
     *  inside `onSummary`, where the try/catch would swallow the whole row. */
    let tmInRequestSurface: () => string = () => "unobserved"
    /** A3: the in-process observation counters.  Measured today: three runs wrote
     *  ZERO `v2-shutdown` rows, because the CLI path never reaches dispose — so the
     *  final totals have to survive on the throttled surface snapshot too, and a row
     *  has to say WHERE its counters were read (`counters_at`) or "absent" gets read
     *  as "never fired". */
    let observationCounters: (source: "surface" | "shutdown") => Record<string, unknown> = () => ({
      counters_at: "attach",
      // The build is known at this point even though no counter is: an attach row
      // that stayed silent about it would print 未记录 beside a boot row that has it.
      plugin_version: pluginVersion,
      counters_note:
        "观察计数器还没接上（请求层与事件流当时尚未注册）——这一行里缺失的字段是「没有地方去读」，不是 0 次，别把它读成「宿主从没调用过」",
    })
    /** Times the throttled surface row could not be written at all.  A MISSING `v2-surface`
     *  row and a row whose construction threw are different facts, and the old silent swallow
     *  made the second one read like the first — which is how "we looked and recorded nothing"
     *  becomes "nobody ever looked".  Counted, and written as its own fallback row. */
    let surfaceRowFailed = 0
    const probe = await applyV2Probe(ctx, {
      // Registered BEFORE the session layer registers its own context hook, so the
      // probe sees the host's full surface rather than the set we trimmed — that
      // difference is exactly what it is there to record.
      onSummary: (summary) => {
        try {
          tmRuntime.pipelines.store.appendTrajectory({
            tool: "host",
            step_id: "v2-surface",
            event: "personality",
            api: 2,
            native_seen: offload.report.seen,
            // The coverage denominator (#23): every call we resolved to a Team
            // session, and the part of it whose tool we do not touch. Printed by
            // tm_stats, so "most tool calls are JIT-governed" is checkable.
            native_ours: offload.report.ours,
            native_unmatched: offload.report.unmatched,
            native_offloaded: offload.report.offloaded,
            // P2: payloads we knowingly did NOT govern because tm_fetch had just
            // served them out of the store.  Without this count, "we skipped on
            // purpose" and "we never saw the call" print the same row.
            native_fetch_passthrough: offload.report.passthroughFetch,
            native_envelopes: offload.report.envelopes,
            native_tokens_saved: offload.report.tokensSaved,
            native_offload_active: offload.active && offload.registrations.length > 0,
            host_subagent_seen: hostChildren.report.seen,
            host_children_registered: hostChildren.report.registered,
            host_children_unpaired: hostChildren.report.unpaired,
            // The session seam rides the throttled snapshot too, not only teardown: a run
            // that is interrupted never reaches dispose, and "did ctx.session.context
            // answer" is exactly the fact an interrupted round is there to establish.
            session_get_attempts: sessionReader.report.attempted,
            session_get_shape: sessionReader.report.usedShape ?? "(none)",
            session_get_resolved: sessionReader.report.resolved,
            session_context_ok: sessionReader.report.contextOk,
            session_context_keys: sessionReader.report.contextKeys.join(","),
            // #33: the stop seam rides the throttled snapshot too, so an interrupted round
            // still records whether cancel:true reached the host at all.
            stop_tried: sessionReader.report.interruptTried,
            stop_confirmed: sessionReader.report.interruptConfirmed,
            completion_context_fired: completion.report.contextFired,
            completion_skipped: completion.report.skipped,
            completion_settled: completion.report.settled,
            // A3: the whole counter set rides the throttled snapshot, not only
            // teardown — dispose is not guaranteed to run, and a run that is
            // interrupted is exactly the run whose counters someone needs.
            ...observationCounters("surface"),
            // #58: the delivery fact the CLI could never see — it only rode
            // `v2-shutdown`, which a CLI run never reaches.
            tools_in_request: tmInRequestSurface(),
            // The transport-seam counters ride the throttled snapshot too: a run that
            // never reaches dispose still records whether the seam fired.
            ...httpObserveFields(httpObs.report),
            ...summary,
          })
        } catch (err) {
          // THE ROW IS STILL WRITTEN. Everything above this line is a dozen field reads on
          // other layers' reports; a single TypeError used to abort the write in silence, and
          // tm_stats then had NO row to describe — which reads as "we never observed anything",
          // the exact inversion goal #6 forbids. So: count it, and append a degraded row that
          // keeps the probe's own summary plus two fields naming the failure.
          surfaceRowFailed++
          const message = (err as { message?: unknown } | null | undefined)?.message
          try {
            tmRuntime.pipelines.store.appendTrajectory({
              tool: "host",
              step_id: "v2-surface",
              event: "personality",
              api: 2,
              surface_row_failed: surfaceRowFailed,
              surface_row_error: (typeof message === "string" ? message : "").slice(0, 120) || "写入抛出且无消息",
              ...summary,
            })
          } catch {
            /* a store that cannot write AT ALL is carried by the counter on the boot/shutdown row */
          }
        }
      },
    })
    registrations.push(...probe.registrations)
    if (probe.report.hooksMissing.length) {
      notes.push(`探针没挂上的钩子：${probe.report.hooksMissing.join(", ")}`)
    }
    // ---- the hostns gate, registered AFTER the probe (m6, order is load-bearing) ----
    // Its refusal is a THROW from `execute.before`, and a throwing handler earlier in the
    // chain costs every layer registered after it that observation: with the gate BEFORE
    // the probe, a name WE blocked never reached `probe_executed` — while
    // `hostNsGateSummary` and tm_stats' hostns section both teach the reader to settle
    // "nobody called it" versus "the host stopped raising the inner event" with exactly
    // that list.  A blocked name then printed the same as an unobserved one, which is the
    // overstated claim in the opposite direction.  So: observe (probe) first, refuse (gate)
    // last.  Relative order versus the guard and the computer-use gate is unchanged — the
    // probe only observes, so it cannot weaken the gate, and the gate's throw still stops
    // the call.  Both facts are now readable side by side:
    // `hostns_refused_tools` AND `probe_executed`.
    const hostNsGate = applyV2HostNsGate(ctx, {
      scope,
      // `hostNamespaceGate: "off"` is the user's exit: the gate registers nothing and
      // reports `disabled`.  That is a configuration, not a broken seam.
      enabled: cfg.hostNamespaceGate !== "off",
      onRow: (row) => {
        try {
          tmRuntime.pipelines.store.appendTrajectory({ tool: "host", step_id: "v2-hostns", api: 2, ...row })
        } catch {
          /* the trajectory is an extra, never a reason to fail a call */
        }
      },
    })
    // Only a gate we ASKED for can fail to install: when the key is `off` there is nothing
    // registered by design, and saying 一条都没装上 would report an opt-out as a defect.
    if (cfg.hostNamespaceGate !== "off" && !hostNsGate.registrations.length) {
      notes.push(
        `宿主命名空间门禁一条都没装上（ctx.tool.hook 不可用）：${HOST_NS_PREFIXES.join(" / ")} 的写动词对六个专家角色不再受限`,
      )
    }
    registrations.push(...hostNsGate.registrations)
    // Three states, three sentences: "no seam", "you turned it off" and "it is
    // running" are different facts for the user, and collapsing them is how a
    // fallback gets read as a setting.
    if (offload.registrations.length === 0) {
      notes.push('这个宿主没有 tool.hook("execute.after")：原生 read/shell 的大输出不会被卸载，JIT 承诺只在 tm_* 上成立')
    } else if (!offload.active) {
      notes.push("nativeOffload: \"off\"：原生工具的大输出按宿主原样进上下文（承诺退回 tm_* 范围）")
    }
    if (!guards.installed) {
      notes.push("ctx.permission.hook 不存在：原生 webfetch 的元数据/私网红线和 R6 的按命令行判定都没地方落")
    }

    const missingAgents: string[] = []
    const unmappedActions = new Set<string>()
    // A collision is a REPORTED fact: two matrix keys mapped onto one v2 action
    // with different effects (deny > ask > allow decides, but silently choosing
    // would hide a matrix that no longer says what its author meant).
    const mergeConflicts = new Set<string>()
    const wantedIds = Object.keys(agents as Record<string, unknown>)
    // R6 on v2: the plugin cannot raise a dialog (probed), but an `ask` EFFECT
    // the host evaluates DOES open one.  A live `--standalone` run recorded
    // `{action:"shell", resourceCount:1}` reaching `permission.evaluate` for a real
    // command, so the per-command classifier is now in charge and the config keeps
    // the COARSE escalation (every command asks) only as the fallback:
    // `TM_R6_FINE_ASK=off`, or no hook installed to hand the decision to.
    const escalateShellAsk =
      envProtectMode !== "off" && needsCoarseShellAsk(cfg, guards.installed)
    if (typeof ctx.agent?.transform === "function") {
      registrations.push(
        await ctx.agent.transform((editor) => {
          agentsEditorRounds++
          for (const id of wantedIds) {
            const existing = editor.get(id)
            if (!existing) {
              missingAgents.push(id)
              continue
            }
            const { triples, unmapped, conflicts } = triplesFromAgentPermission(
              (agents as Record<string, { permission?: Record<string, unknown> }>)[id]?.permission,
              { escalateShellAsk, agentName: id },
            )
            for (const u of unmapped) unmappedActions.add(u)
            for (const c of conflicts) mergeConflicts.add(`${c.action}:${c.effects.join("+")}=>${c.kept}`)
            // `V1_ONLY_TOOLS` is passed as the reclaim set: a triple naming a
            // retired action can only have come from an earlier boot, and a
            // permission rule for a tool the host has never heard of reads as a
            // capability the user granted.
            const merged = mergeTriples((existing as V2AgentInfo).permissions, triples, V1_ONLY_TOOLS)
            if (merged.changed) editor.update(id, (a) => { a.permissions = merged.triples })
          }
          // Recorded HERE, at the moment of observation.  The host defers this
          // callback, so the boot record cannot claim anything about what has not
          // happened yet — least of all `agents_missing: ""`, which reads as
          // "all eight roles found" when the truth at that instant was "nobody has
          // looked".  `agents_default` is NOT part of the observation: it comes from
          // the installer's `default_agent` key (read synchronously at boot), because
          // 2.1.x gives the plugin no `editor.default` to call at all.
          try {
            tmRuntime.pipelines.store.appendTrajectory({
              tool: "host",
              step_id: "v2-agents",
              event: "personality",
              api: 2,
              agents_missing: missingAgents.join(" "),
              // A2: the three fields tm_stats' `agentVisibilityLine` needs to keep
              // the three states apart.  The editor snapshot is blind by construction
              // (it gets the agent set from BEFORE the config directory merges), so
              // "not in the snapshot" is never evidence of a missing file — the
              // decisive observation is whether the host resolved the id in a request.
              agents_editor_rounds: agentsEditorRounds,
              agents_editor_unseen: missingAgents.join(","),
              agents_resolved_in_request: resolvedAgentIds().join(","),
              agents_default: agentsDefault,
              agents_unmapped: [...unmappedActions].join(" "),
              agents_merged_conflicts: [...mergeConflicts].join(" "),
              agents_normalized: true,
              // Is "all eight missing" the host having no roles, or the callback
              // firing before it loaded them?  Those need different fixes and the
              // difference is not guessable from the outside — the editor's own view
              // is the only witness.
              agents_in_editor: (() => {
                try {
                  return (editor.list?.() ?? []).length
                } catch {
                  return -1
                }
              })(),
              // The ids the transform callback can SEE — which is the set from BEFORE the config
              // directory merges, so it never contains our eight roles. Named for what it measures:
              // the old name implied "the editor's ids" and the filter made it look truncated
              // (2 of 7) when the truth is that the transform runs too early to see them.
              agents_editor_ids_at_transform: (() => {
                try {
                  return (editor.list?.() ?? [])
                    .map((a: { id?: string }) => String(a?.id ?? "?"))
                    .join(" ")
                } catch {
                  return "list-threw"
                }
              })(),
            })
          } catch {
            /* the record is an extra, never a reason to fail the transform */
          }
        }),
      )
    } else {
      notes.push("ctx.agent.transform 不存在，角色权限矩阵未规范化")
    }
    if (unmappedActions.size) {
      notes.push(`白名单里这些键在 v2 没有对应动作，已如实丢弃：${[...unmappedActions].join(",")}`)
    }
    if (mergeConflicts.size) {
      notes.push(
        `白名单里同一 v2 动作由多个键声明且效果不同，已按更严者（deny > ask > allow）合并：${[...mergeConflicts].join(",")}`,
      )
    }
    if (escalateShellAsk) {
      notes.push(
        guards.installed
          ? "R6 已开，但 r6FineAsk: \"off\" 显式要回粗粒度：shell 在配置里升为 ask（每条命令都问），按命令行判定的 evaluate 钩子不再决定这件事。"
          : "R6 已开，但这个宿主没给 permission.hook：按命令行的红线无处可挂，只能把 shell 整体升为 ask（每条命令都问）——这是退路，不是设计。",
      )
    }

    // ---------- the request layer ----------
    // The whitelist was only ever a DENY, which stops a call but leaves the
    // tool's description in every request.  Here it becomes a request-level
    // removal, and the resolved board root rides the request instead — a v2 agent
    // is a config FILE and cannot carry a per-workspace path.  This also starts
    // the blackboard TTL sweeper, which this
    // personality otherwise silently lacked: the note promises a sweep, so
    // shipping it without the sweeper would be the exact overstated claim this
    // product is built to refuse.
    const ttlMs = resolveTtlMs(options as never)
    const ttlDays = Math.round(ttlMs / (24 * 60 * 60 * 1000)) || DEFAULT_TTL_DAYS
    // The board root is resolved ONCE here: the note advertises it to the lead and
    // the state card repeats it, so a second `teamRootFor` call could only drift.
    const boardRoot = startBlackboardMaintenance(directory, ttlMs)
    const note = blackboardNote(boardRoot, ttlDays)
    const plan = removalPlan(agents as unknown as Record<string, { permission?: Record<string, unknown> }>)
    // ---------- does ctx.storage actually round-trip? ----------
    // The LEDGER needs somewhere to live and `ctx.storage` is the candidate; the
    // difference between "the domain exists" and "a value we wrote comes back"
    // is not something a type file can settle, so boot asks it one question with a
    // key that carries no user data and records the answer.
    const storageProbe: { state: string; detail?: string } = { state: "absent" }
    {
      const st = (ctx as { storage?: { set?: unknown; get?: unknown } } | undefined)?.storage
      if (st && typeof st.set === "function" && typeof st.get === "function") {
        const key = "team-mode/selfcheck"
        const marker = `boot-${process.pid}`
        try {
          await (st.set as (k: string, v: unknown) => unknown)(key, { marker, at: Date.now() })
          const back = await (st.get as (k: string) => unknown)(key)
          const got = (back as { value?: { marker?: unknown } } | null)?.value?.marker ?? (back as { marker?: unknown } | null)?.marker
          storageProbe.state = got === marker ? "round-trip" : "read-back-mismatch"
          if (got !== marker) storageProbe.detail = `写回的值不是刚写进去的那个（拿到 ${JSON.stringify(got)?.slice(0, 40)}）`
        } catch (err) {
          storageProbe.state = "threw"
          storageProbe.detail = String((err as Error)?.message ?? err).slice(0, 80)
        }
      }
    }

    // 易变上下文搬到请求末尾 (P0).  `dynamicTail: "on"` (default) means the four
    // volatile producers (state card, window entry, retry directive, split advice)
    // write into ONE process-wide sink and the LAST `session.hook("context")`
    // renders it as a single message appended to `event.messages`.  The prefix —
    // role prompt, tool surface, board note — therefore stops changing turn to
    // turn, which is what the provider's prefix cache keys on.
    const dynamicTailConfig = resolveDynamicTailConfig(cfg)
    const dynamicTailEnabled = dynamicTailConfig.enabled
    const dynamicSink = createDynamicSink()
    // 易变上下文的去处，优先级写成一条线（而不是三个各自为政的开关）：
    //   ① 宿主的 keyed session instructions（2.2.0+，`sessionInstructions` 默认 on）——
    //      官方承诺不破缓存、跨压缩存活、不额外起一轮，所以它是首选；
    //   ② `dynamicTail`（手动开启）——请求末尾一条消息；
    //   ③ 今天的 system 注入——两条缝都不在时的回退（`fallback-system`）。
    // 生产者只认一件事：有没有 sink 可写。所以这里是**唯一**决定它们走哪条路的地方。
    const sessionInstructionsConfig = resolveSessionInstructionsConfig(cfg)
    const sessionInstructionsSeam = sessionInstructionsSeamOf(ctx)
    const sessionInstructionsEnabled = sessionInstructionsConfig.enabled && sessionInstructionsSeam !== null
    const volatileSink = sessionInstructionsEnabled || dynamicTailEnabled ? dynamicSink : undefined
    const session = await applyV2SessionLayer(ctx, {
      note,
      noteAgents: ["Team"],
      plan,
      scope,
      // `undefined` hands the producers the pre-1.9 system path, byte for byte.
      sink: volatileSink,
      // #49 feature 4: 拆分任务.  The layer owns no store, so the trajectory sink
      // is wired here — same shape as the retry governor's `onEvent`.
      split: resolveSplitConfig(cfg),
      onSplit: (row) => {
        try {
          tmRuntime.pipelines.store.appendTrajectory({ tool: "host", step_id: "v2-split", api: 2, ...row })
        } catch {
          /* the trajectory is an extra, never a reason to fail the call */
        }
      },
    })
    // #58: point the late-bound reader at the real observation now that the
    // request layer exists, so `v2-surface` carries `tools_in_request` too.
    // Three states: with NO assembled request ever seen, "catalog-only" would
    // launder "we never looked" into a conclusion — the probe's tool-name set is the
    // evidence that a request surface was actually observed. This channel stays an
    // INFERENCE either way; the host's own word on delivery is the `delivery*` fields.
    tmInRequestSurface = () =>
      probe.report.toolNames.length === 0
        ? "unobserved"
        : session.report.tmInRequestSurface
          ? "tm-in-request"
          : "catalog-only"
    // 任务状态卡: the LEAD's request carries its own state — ledger totals,
    // running children and the board root — as ONE ≤300-token entry whose sections
    // the tail layer renders into the request's LAST message.  It reads the SAME
    // `LedgerStore` instance `tm_ledger` writes through, and it registers after the
    // session layer (board note already on the request) and BEFORE the retry
    // layer, so the tail layer — registered last — sees every producer's section.
    // The ledger gate: `clear`/`pause` refuse while our own ledger still has open
    // items.  Wired here because this is where the store is in scope — the tool
    // holds this same deps object, so assigning after construction is enough.
    goalDeps.loadLedger = (sid) => ledgerStore.load(sid)
    // Turn the host's goal `changed` events into ONE deferred note for the lead,
    // plus a trajectory row so "how did this goal die" is answerable later.
    watchGoalChanges(goalDeps, (change) => {
      goalNotes.set(change.sessionID, change.note)
      try {
        // The transition, never the objective text (R6 binds our own diagnostics).
        tmRuntime.pipelines.store.appendTrajectory({
          tool: "tm_goal",
          event: "goal_changed",
          session: change.sessionID,
          from: change.from,
          to: change.to,
          rounds: change.rounds,
        })
      } catch {
        // A trace must never break the host's own emit loop.
      }
    })
    const stateCard = await applyV2StateCard(ctx, {
      enabled: cfg.stateCard !== "off",
      // Read-and-consume: a note describes ONE transition, so it is dropped as soon
      // as it has been rendered — otherwise the card would keep claiming a state the
      // host has already moved past.
      goalNote: (sid) => {
        const note = goalNotes.get(sid)
        if (note !== undefined) goalNotes.delete(sid)
        return note
      },
      boardRoot,
      scope,
      // 状态卡与窗口条目进易变上下文通道（keyed 指令或尾部滞留区，同一实例）——不走 system。
      sink: volatileSink,
      loadLedger: (sid) => ledgerStore.load(sid),
      children: () => tmRuntime.hostChildren(),
      onEvent: (row) => {
        try {
          tmRuntime.pipelines.store.appendTrajectory({ tool: "host", step_id: "v2-state", api: 2, ...row })
        } catch {
          /* a diagnostic that cannot be written never breaks the request it describes */
        }
      },
    })
    // #49 feature 3: 错峰重试.  We have no seam that intercepts the model's own
    // retry, so this layer only (1) recognises a provider throttle from the event
    // feed, (2) injects an exact wait into the next request, and (3) denies new
    // dispatches during the breaker's cooldown.  Registered AFTER the permission
    // guards so its `evaluate` hook runs after them — both only ever deny, so
    // whichever fires first keeps its message and the stricter effect (deny)
    // stands either way.
    const retryConfig = resolveRetryConfig(cfg)
    // The layer owns no store, so the trajectory sink is wired here — same shape
    // as the shell-timeout clamp's `onClamp`.
    const retrySink = (row: Record<string, unknown>): void => {
      try {
        tmRuntime.pipelines.store.appendTrajectory({ tool: "host", step_id: "v2-retry", api: 2, ...row })
      } catch {
        /* the trajectory is an extra, never a reason to fail the call */
      }
    }
    const retryGovernor = createRetryGovernor({
      ...retryConfig,
      onEvent: retrySink,
      // ③ Re-drive is late-bound: the governor decides WHEN (ladder rung, budget,
      // hard-quota rules); the LAYER performs it (setTimeout → ctx.session.synthetic,
      // verified callable on 2.1.2).  Until the layer binds, the decision goes nowhere.
      redrive: (req) => {
        try {
          redriveBound?.(req)
        } catch {
          /* a re-drive that cannot be scheduled must not break the classification */
        }
      },
      roleOf: (sid) => roleOfSession(sid, tmRuntime.hostChildren(), (id) => scope.agentOf(id)),
    })
    let redriveBound: ((req: RedriveRequest) => void) | null = null
    const retry = retryConfig.enabled
      ? await applyV2RetryGovernor(ctx, {
          scope,
          governor: retryGovernor,
          onEvent: retrySink,
          bindRedrive: (fn) => {
            redriveBound = fn
          },
          sink: volatileSink,
        })
      : { registrations: [], report: retryGovernor.report, cancelRedrive: () => {} }
    registrations.push(...retry.registrations)
    // `sessionInstructions` 层 — 生产者已经把四段易变上下文写进同一个 sink，本层把
    // 它 drain 成宿主的 keyed 指令（`team-state` / `team-window` / `team-retry` /
    // `team-advice`），只在内容真的变了时 put。先于尾层注册：两者同时开启时本层先
    // 取走 sink，尾层看到空 sink 一个字节都不动（首选通道先拿，不是谁先注册谁赢）。
    // 宿主没有这个缝时它**不注册**，并把实际值报成 `fallback-system`。
    const sessionInstructions = await applyV2SessionInstructions(ctx, {
      enabled: sessionInstructionsConfig.enabled,
      sink: dynamicSink,
      scope,
      onEvent: (row) => {
        try {
          tmRuntime.pipelines.store.appendTrajectory({ tool: "host", step_id: "v2-instructions", api: 2, ...row })
        } catch {
          /* a diagnostic that cannot be written never breaks the request it describes */
        }
      },
    })
    // 易变注入的尾巴 — registered LAST, after every producer, so every producer
    // has already written its section.  `dynamicTail: "off"` registers nothing.
    const dynamicTail = await applyV2DynamicTail(ctx, {
      scope,
      enabled: dynamicTailEnabled,
      sink: dynamicSink,
      onEvent: (row) => {
        try {
          tmRuntime.pipelines.store.appendTrajectory({ tool: "host", step_id: "v2-tail", api: 2, ...row })
        } catch {
          /* a diagnostic that cannot be written never breaks the request it describes */
        }
      },
    })
    // computeruse MCP auto-update (`mcpAuto`) — HOST-level config, not session
    // governance: it reads the host's own `mcp` domain, so there is NO Team scope
    // gate here (the config keys are the exit, and the module itself answers
    // `disabled` / `no-ctx-mcp` without registering anything).  It is deliberately
    // NOT awaited: the host applies transform callbacks after setup returns, so
    // awaiting here would park the boot.  The module swallows its own failures
    // into a `threw` row; the two catches below are the belt for the suspenders.
    try {
      void applyMcpAutoUpdate(ctx, cfg, {
        onEvent: (row) => {
          try {
            tmRuntime.pipelines.store.appendTrajectory({ tool: "host", step_id: "v2-mcp", api: 2, ...row })
          } catch {
            /* a diagnostic that cannot be written never breaks the boot it describes */
          }
        },
      }).catch(() => {
        /* the module reports its own failures; this is the never-throw-into-host guard */
      })
    } catch {
      /* a layer that cannot even register must not take the boot down with it */
    }
    // Everything the matrix reports now exists, so the late-bound closure can be
    // pointed at the real observations.
    v2Matrix = () =>
      v2CapabilityRows({
        ctx,
        probe,
        guardsInstalled: guards.installed,
        backgroundForced: true,
        offload,
        sessionHooks: 2,
        // Both derived, not asserted: "we think v2 has no X" has to come from the
        // object we were handed, so a host that grows the seam shows up here
        // automatically instead of leaving a stale "missing" row forever.
        // tm_join reads the todo list through the SDK client, and this personality
        // passes none — so the row is false until #8 bridges `ctx.session` into the
        // path the tool actually consumes.  Deriving it from ctx rather than
        // hard-coding `false` is what keeps that honest either way.
        eventFeed: feed.report,
        // #33: the stop seam's counters, read off the bridge the tool actually calls.
        stop: {
          tried: sessionReader.report.interruptTried,
          confirmed: sessionReader.report.interruptConfirmed,
          refused: sessionReader.report.interruptRefused,
          unknown: sessionReader.report.interruptUnknown,
          error: sessionReader.report.interruptError,
        },
        hasTodoSeam: typeof (ctx as { session?: { todo?: unknown } }).session?.todo === "function",
        hasAsk: typeof (ctx as { tool?: unknown }).tool === "function",
        storageState: storageProbe.state,
        scope,
      })
    // The 2.4.4 transport seam's row is appended HERE rather than inside
    // v2-capabilities.ts: every state reads off `httpObs.report`, and the layer that
    // makes the observation owns its matrix line. The four states are the ADR's claim
    // discipline — `missing` (no hook() at all, or the registration threw: the layer
    // AWAITS the call, so a refusal always lands here with `registerError` filled, even
    // when the host gives no message), `not-seen` (registered, nothing fired: armed and
    // waiting, NOT a break) and `ok` (a real firing). `declared` is kept as the defensive
    // bucket for a registration that neither resolved nor threw — which this layer cannot
    // produce today, so its note says "无法归因" and no longer claims the host merely has
    // not settled yet. A never-firing seam therefore never reads as health through silence.
    const baseV2Matrix = v2Matrix
    v2Matrix = () => [
      ...baseV2Matrix(),
      {
        seam: 'session.hook("http.request")',
        feature: "2.4.4 模型 HTTP 请求的传输层证据（只观测：键名+计数；绝不写 event.response，接管要先有新 ADR）",
        state:
          !httpObs.report.seamPresent || httpObs.report.registerError
            ? "missing"
            : !httpObs.report.registered
              ? "declared"
              : httpObs.report.fired > 0
                ? "ok"
                : "not-seen",
        evidence: httpObs.report.fired > 0 ? "hook" : "runtime",
        note:
          !httpObs.report.seamPresent
            ? "这个宿主的 session 域没有 hook()，seam 无从注册——missing 是宿主事实，不是我们的层坏了"
            : httpObs.report.registerError
              ? `hook("http.request") 注册未成功（调用抛出）：${httpObs.report.registerError}`
              : !httpObs.report.registered
                ? "session 域有 hook()，注册调用既没抛错也没记为成功——无法归因（本层 await 了注册，所以这不是「还没落定」，也不是宿主拒绝）"
                : httpObs.report.fired
                  ? `本进程实测 ${httpObs.report.fired} 次触发（ours=${httpObs.report.scopedOurs} · foreign=${httpObs.report.scopedForeign} · unknown=${httpObs.report.scopedUnknown}）——细节见 tm_stats「传输层观测」小节`
                  : "缝已注册，本进程还没等到一次触发——not-seen 是「没等到」，不是「缝坏了」",
      },
    ]
    registrations.push(...session.registrations)
    registrations.push(...stateCard.registrations)
    registrations.push(...sessionInstructions.registrations)
    registrations.push(...dynamicTail.registrations)
    if (!session.registrations.length) {
      notes.push("ctx.session.hook 不存在：工具面裁剪、温度、黑板根目录三项请求层治理都没装上")
    }
    // This personality had no event subscription at all (#8), so a child that
    // settled two seconds after the dispatch stayed "running" for the whole wait
    // budget and `tm_join` reported a state it had never observed — goal #6's
    // failure shape, and a bug rather than a limitation now that
    // `ctx.event.subscribe()` is measured to work.
    const feed = await applyV2EventFeed(ctx, {
      onEvent: (ev) => tmRuntime.observeDispatchEvent(ev),
      // #49 feature 3: the retry governor's error tap.  `session.error` is the only
      // place a provider throttle is published; the governor classifies its text and
      // arms the next-request directive / the cooldown.  A tap that throws never
      // closes the feed (the governor itself never throws).
      onError: (data) => retryGovernor.observeEvent(data),
      onIdle: (sid) => retryGovernor.observeIdle(sid),
      onRetryScheduled: (data) => {
        // The host is retrying this session itself — stand down the plugin re-drive
        // (two countdowns fighting is worse than none), then record the host's attempt.
        const sid = sessionIDOf(data)
        if (sid) retry.cancelRedrive(sid)
        retryGovernor.observeHostRetry(data)
      },
    })
    if (!feed.report.active) {
      notes.push(`事件流没接通（${feed.report.stopped ?? "原因未知"}）：tm_join 的结算检测只剩等待预算内的轮询，子代理结算了也要等到超时才报告`)
    }
    // Every layer the counters live in is registered now, so point the late-bound
    // readers at the real observations. From here on, both the throttled `v2-surface`
    // row and `v2-shutdown` carry the same set — labelled by `counters_at`, because
    // "no dispatch happened" and "we were deaf to it" must never print one sentence.
    resolvedAgentIds = () => {
      const ids = new Set<string>(probe.report.agentsSeen)
      for (const id of Object.keys(session.report.removed)) ids.add(id)
      return [...ids].filter((id) => wantedIds.some((w) => normalizeAgentName(w) === normalizeAgentName(id))).sort()
    }
    // The sub-agent concurrency cap's counters, read through the SAME gate the
    // permission hook decided with — a second counter would be a second truth.
    const capCounters = (): Record<string, number> => {
      try {
        const c = guards.cap.counts()
        return {
          subagent_cap_limit: c.limit,
          subagent_cap_seen: c.seen,
          subagent_cap_denied: c.denied,
          subagent_cap_pending: c.pending,
          subagent_cap_pending_max: c.pendingMax,
          subagent_cap_released: c.released,
          subagent_cap_ttl_released: c.ttlReleased,
          // The running side's exclusions, so an under-count is a number rather than
          // a silent loosening of the ceiling (see SUBAGENT_RUNNING_STALE_MS).
          subagent_cap_running: c.runningCounted,
          subagent_cap_running_stale: c.runningStale,
          subagent_cap_running_adopted: c.runningAdopted,
        }
      } catch {
        return {}
      }
    }
    observationCounters = (source) => ({
      counters_at: source,
      // The two faces of "a row that should exist and does not", counted rather than
      // inferred: `probe_summary_failed` = `probeSummary` itself threw (v2-probe's guard
      // still delivered a row of `unobserved` fields), `surface_row_failed` = the row could
      // only be written in degraded form. Both are 0 on a healthy process, and a NON-zero
      // number means the rows in this run are thinner than they look, NOT that the host was
      // quiet. Names and counts only — no path, command or value (R6 binds a diagnostic).
      probe_summary_failed: probe.report.summaryFailed,
      surface_row_failed: surfaceRowFailed,
      // The build that wrote this row. It rides the shared counter set (boot /
      // surface / shutdown) so a reader never has to cross-reference two rows to
      // learn the version of the process a snapshot came from.
      plugin_version: pluginVersion,
      guard_seen: guards.report.seen,
      guard_actions: Object.entries(guards.report.byAction).map(([k, v]) => `${k}=${v}`).join(" "),
      guard_shell_matched: guards.report.shellMatched,
      guard_strictened: guards.report.strictened,
      guard_denied: guards.report.denied,
      guard_envfile_denied: guards.report.envFileDenied,
      guard_envfile_denied_by_input: guards.report.envFileDeniedByInput,
      guard_envfile_input_seen: guards.report.envFileInputSeen,
      guard_envfile_input_threw: guards.report.envFileInputThrew,
      guard_envfile_input_foreign_skipped: guards.report.envFileInputForeignSkipped,
      guard_foreign_skipped: guards.report.foreignSkipped,
      subagent_seen: bgForce.report.seen,
      subagent_forced: bgForce.report.forced,
      subagent_forced_foreground: bgForce.report.forcedForeground,
      subagent_refused_nested: bgForce.report.refusedNested,
      subagent_no_agent_skipped: bgForce.report.noAgentSkipped,
      subagent_threw: bgForce.report.threw,
      // The mirror (2026-11-04): every field of its report, so a silent stop is a
      // number.  `bg_deny_seen` counts every named tool call this layer looked at
      // (the subagent exception is checked first, hence `bg_deny_subagent_skipped`),
      // and the three skip counters say WHICH calls were left alone and why.
      bg_deny_seen: bgDeny.report.seen,
      bg_deny_forced_foreground: bgDeny.report.denied,
      bg_deny_lead_skipped: bgDeny.report.leadSkipped,
      bg_deny_subagent_skipped: bgDeny.report.subagentSkipped,
      bg_deny_foreign_skipped: bgDeny.report.foreignSkipped,
      bg_deny_no_agent_skipped: bgDeny.report.noAgentSkipped,
      bg_deny_sink_threw: bgDeny.report.sinkThrew,
      bg_deny_threw: bgDeny.report.threw,
      ...capCounters(),
      shell_timeout_seen: shellTimeout.report.seen,
      shell_timeout_clamped: shellTimeout.report.clamped,
      shell_timeout_foreign_skipped: shellTimeout.report.foreignSkipped,
      shell_timeout_threw: shellTimeout.report.threw,
      // Nested-CLI refusal: `seen` counts every Team shell creation the guard examined
      // (the liveness signal), so `seen:0` reads as "nothing to judge", never "blocked 0".
      cli_guard_seen: cliGuard.report.seen,
      cli_guard_refused: cliGuard.report.refused,
      cli_guard_allowed_management: cliGuard.report.allowedManagement,
      cli_guard_allowed_sandbox: cliGuard.report.allowedSandbox,
      cli_guard_foreign_skipped: cliGuard.report.foreignSkipped,
      cli_guard_unknown_skipped: cliGuard.report.unknownSkipped,
      cli_guard_no_agent_skipped: cliGuard.report.noAgentSkipped,
      cli_guard_threw: cliGuard.report.threw,
      cli_guard_disabled: cliGuard.report.disabled,
      cli_guard_seam: cliGuard.report.seam,
      cli_guard_rows: cliGuard.report.rows,
      cli_guard_row_failed: cliGuard.report.rowFailed,
      cli_guard_note: shellCliGuardSummary(cliGuard.report),
      // (a) The PLAN, not our hook's own cut.  `session.report.removed` counts what
      // THIS layer deleted from `event.tools`, and on a live host that is 0 because
      // the permission layer already excluded the denied names before the request
      // reached us — so the old field read as "nothing was trimmed" while the boot
      // row's `request_removed_plan` said `team=7`.  The whitelist's effect on the
      // request IS the removal, so this reports the plan (aligned with
      // `request_removed_plan`); the hook's own cut is an implementation detail that
      // is 0 by design, not a fact the user needs a separate field for.
      tools_removed: [...plan.entries()].map(([k, v]) => `${k}=${v.size}`).join(" "),
      note_pushed: session.report.notePushed,
      compaction_lines: session.report.compactionLines,
      // #49 feature 4: 拆分任务 — briefs measured and advice injected.
      split_seen: session.report.splitSeen,
      split_advised: session.report.splitAdvised,
      // 易变注入尾部 (P0): 开关状态 + 本进程追加次数与累计字符数。
      dynamic_tail: dynamicTail.report.enabled ? "on" : "off",
      dynamic_tail_msgs: dynamicTail.report.messages,
      dynamic_tail_bytes: dynamicTail.report.bytes,
      dynamic_tail_stripped: dynamicTail.report.stripped,
      dynamic_tail_empty: dynamicTail.report.empty,
      dynamic_tail_foreign_skipped: dynamicTail.report.foreignSkipped,
      dynamic_tail_no_messages: dynamicTail.report.noMessages,
      dynamic_tail_threw: dynamicTail.report.threw,
      // `sessionInstructions`（2.2.0 keyed 指令）：实际生效的通道 + 三个计数。
      // `instructions` 是三条路的选择结果：on / off / fallback-system（宿主没有该缝）。
      instructions: sessionInstructions.report.status,
      instructions_put: sessionInstructions.report.put,
      instructions_removed: sessionInstructions.report.removed,
      instructions_failed: sessionInstructions.report.failed,
      instructions_absent: sessionInstructions.report.absent,
      // 任务状态卡 — one entry per lead request, and every outcome is its own
      // number: injected / replaced / unchanged / empty / skipped never collapse
      // into one silent count.
      state_card_injected: stateCard.report.injected,
      state_card_replaced: stateCard.report.replaced,
      state_card_unchanged: stateCard.report.unchanged,
      state_card_empty: stateCard.report.empty,
      state_card_skipped: stateCard.report.skipped,
      state_card_cleared: stateCard.report.cleared,
      state_card_agent_skipped: stateCard.report.agentSkipped,
      state_card_foreign_skipped: stateCard.report.foreignSkipped,
      state_card_threw: stateCard.report.threw,
      // 窗口占用是独立条目：注入 / 未变 / 已摘除 / 本来就没有，四个数字互不吞并。
      state_window_injected: stateCard.report.windowInjected,
      state_window_unchanged: stateCard.report.windowUnchanged,
      state_window_cleared: stateCard.report.windowCleared,
      state_window_absent: stateCard.report.windowAbsent,
      // #49 feature 3: 错峰重试 — recognition counts, breaker trips, cooldown
      // denials and the last computed wait, so "we backed off" is a number.
      retry_enabled: retry.report.enabled,
      retry_quota_seen: retry.report.quotaSeen,
      retry_rate_seen: retry.report.rateSeen,
      retry_transient_seen: retry.report.transientSeen,
      retry_unknown_seen: retry.report.unknownSeen,
      retry_break_trips: retry.report.breakTrips,
      retry_cooldowns: retry.report.cooldowns,
      retry_last_delay_ms: retry.report.lastDelayMs,
      retry_directives_injected: retry.report.directivesInjected,
      retry_cooldown_denied: retry.report.cooldownDenied,
      retry_foreign_skipped: retry.report.foreignSkipped,
      retry_threw: retry.report.threw,
      retry_child_exhausted: retry.report.childExhausted,
      retry_main_exhausted: retry.report.mainExhausted,
      retry_chains_reset: retry.report.chainsReset,
      retry_lead_notices: retry.report.leadNotices,
      retry_host_retries: retry.report.hostRetries,
      retry_plugin_retries: retry.report.pluginRetries,
      scope_ours: scope.report.ours,
      scope_foreign: scope.report.foreign,
      scope_unknown: scope.report.unknown,
      host_subagent_seen: hostChildren.report.seen,
      host_children_registered: hostChildren.report.registered,
      host_children_unpaired: hostChildren.report.unpaired,
      host_children_no_id: hostChildren.report.noChildId,
      host_children_settled_at_once: hostChildren.report.settledAtOnce,
      session_get_attempts: sessionReader.report.attempted,
      session_get_shape: sessionReader.report.usedShape ?? "(none)",
      session_get_resolved: sessionReader.report.resolved,
      session_context_ok: sessionReader.report.contextOk,
      // AGENTS.md says a `child_body_missing` row can be checked against the shape the
      // seam saw — until now `report.contextShape` was write-only (the trajectory rows
      // printed the return value, `session_get_shape` printed `usedShape`), so the claim
      // had no readback. Names and counts only, never a value (R6 binds a diagnostic).
      session_context_shape: sessionReader.report.contextShape ?? "(none)",
      session_context_keys: sessionReader.report.contextKeys.join(","),
      session_get_error: sessionReader.report.lastError ?? sessionReader.report.contextError ?? "",
      completion_context_fired: completion.report.contextFired,
      completion_prompt_fired: completion.report.promptFired,
      completion_skipped: completion.report.skipped,
      completion_envelopes: completion.report.seen,
      completion_settled: completion.report.settled,
      // FIX-3: two readings that must not collapse into 「没结算」. `quoted` = the text
      // carried an envelope shape but ALSO prose around it, i.e. a quotation, deliberately
      // not treated as a delivery. `unmatched_tag` = we read a tag carrying `state=` and a
      // `ses_…` id that is NOT on the list — the host renamed again. Silent before this
      // round, and that silence is the root cause of the defect this package fixes.
      completion_quoted: completion.report.quoted,
      completion_unmatched_tag: completion.report.unmatchedTag,
      completion_malformed: completion.report.malformedHead,
      // FIX-7's fourth reading: a part EXPLICITLY marked `synthetic:false` whose whole text
      // is an envelope — seen, and deliberately not treated as a delivery.  Without this key
      // the bucket had no surface reader at all.
      completion_typed_refused: completion.report.typedRefused,
      event_feed: feed.report.active ? "subscribed" : "absent",
      event_stopped: feed.report.stopped ?? "",
      event_received: feed.report.received,
      event_forwarded: feed.report.forwarded,
      event_unknown_types: Object.entries(feed.report.unknown).map(([k, v]) => `${k}=${v}`).join(" "),
      computeruse_gate_refused: computerUseGate.report.refused,
      computeruse_gate_bypass: computerUseGate.report.bypass,
      computeruse_gate_layers: `permission=${computerUseGate.report.permissionSeen} inner=${computerUseGate.report.innerSeen} outer=${computerUseGate.report.seen}`,
      computeruse_leak_rows: computerUseGate.report.leakRows,
      computeruse_leak_rows_failed: computerUseGate.report.leakRowFailed,
      computeruse_permission: computerUseGate.report.permissionSeam ? "ok" : "missing",
      computeruse_gate_note: computerUseGateSummary(computerUseGate.report),
      hostns_seen: hostNsGate.report.seen,
      hostns_read: hostNsGate.report.readSeen,
      // Names the classifier could not put a verb shape on (noun-shaped probes and any
      // future family member): released by design AND counted, because "not refused" and
      // "not recognised" must not print as one another.
      hostns_unshaped: hostNsGate.report.unshapedSeen,
      hostns_lead: hostNsGate.report.leadSeen,
      hostns_refused: hostNsGate.report.refused,
      hostns_refused_roles: Object.entries(hostNsGate.report.refusedByRole).map(([k, v]) => `${k}=${v}`).join(" "),
      hostns_refused_tools: Object.entries(hostNsGate.report.refusedByTool).map(([k, v]) => `${k}=${v}`).join(" "),
      hostns_observed: [...hostNsGate.report.observed].sort().join(" "),
      hostns_after_denied: hostNsGate.report.afterDeniedSeen,
      // An `execute.after` whose `execute.before` carries no matching refusal — the gate's
      // fail-open paths, i.e. the NORMAL state.  Only `hostns_after_denied` may be read as
      // a plugin defect, so the two are separate numbers.
      hostns_after_unrefused: hostNsGate.report.afterUnrefused,
      hostns_foreign_skipped: hostNsGate.report.foreignSkipped,
      hostns_unknown_skipped: hostNsGate.report.unknownSkipped,
      hostns_no_agent_skipped: hostNsGate.report.noAgentSkipped,
      // The total, unchanged in meaning (tm_stats reads it); the split says WHICH failure
      // it was: before = a call went unjudged, after = the call happened and only our
      // observation was lost.
      hostns_threw: hostNsGate.report.threw,
      hostns_threw_before: hostNsGate.report.threwBefore,
      hostns_threw_after: hostNsGate.report.threwAfter,
      hostns_rows: hostNsGate.report.rows,
      hostns_disabled: hostNsGate.report.disabled,
      hostns_gate_note: hostNsGateSummary(hostNsGate.report),
      native_seen: offload.report.seen,
      native_ours: offload.report.ours,
      native_unmatched: offload.report.unmatched,
      native_offloaded: offload.report.offloaded,
      native_fetch_passthrough: offload.report.passthroughFetch,
      native_envelopes: offload.report.envelopes,
      native_tokens_saved: offload.report.tokensSaved,
      native_capped: offload.report.capped,
      native_report_capped: offload.report.reportCapped,
    })
    const removedPlanSizes = [...plan.entries()].map(([id, set]) => `${id}=${set.size}`).join(" ")

    try {
      tmRuntime.pipelines.store.appendTrajectory({
        tool: "host",
        step_id: "v2-boot",
        event: "personality",
        api: 2,
        // Which BUILD is answering, not just which personality — "用 status 看版本"
        // was unanswerable from this section before. `unknown` is a real answer
        // (manifest unreadable); it is never omitted or guessed.
        plugin_version: pluginVersion,
        directory,
        tools_registered: registeredNames.length,
        tools_v1_only: [...V2_UNREGISTERED].join(","),
        tools_total: bindings.length,
        tools_missing: missing.join(","),
        // A2: the boot row no longer carries `agents_missing`.  At this instant the
        // host may not have called the transform at all, so the old placeholder
        // ("待观察") was pasted by tm_stats as 配置里缺角色 — an assertion about files
        // nobody had measured.  The three fields below are what the three-state
        // renderer reads; the observation itself lands in the `v2-agents` row.
        agents_editor_rounds: agentsEditorRounds,
        agents_editor_unseen: agentsEditorRounds ? missingAgents.join(",") : "",
        agents_resolved_in_request: resolvedAgentIds().join(","),
        // The INSTALLER's verdict, read synchronously at boot (see the block beside
        // `notes`): `installer:Team` / `installer:other` / `missing` / `no-config` /
        // `unreadable` / `opt-out`.  Not a promotion verdict — 2.1.4 gives the plugin
        // no `agent.default`, so the plugin has nothing to promote with.
        agents_default: agentsDefault,
        request_hooks: session.registrations.length,
        guard_hooks: guards.registrations.length,
        storage_probe: storageProbe.state,
        storage_probe_detail: storageProbe.detail ?? "",
        // Read at teardown, so these are counts of what actually happened in this
        // process — the number that says whether the isolation was exercised at all.
        scope_ours: scope.report.ours,
        scope_foreign: scope.report.foreign,
        scope_unknown: scope.report.unknown,
        private_space: privateSpace,
        // SENT side only: what OUR config asked the host to do — never the outcome.
        // The host's own answer arrives as `delivery*` (probe-observed `codemode`) on
        // the surface/shutdown rows; `tools_in_request` is a request-surface INFERENCE.
        tools_codemode: v2CodeModeDirect ? "direct" : "catalog",
        // 2.4.4 `session.http.request` — observation-only (ADR candidate 2). The field
        // set prints even when the host has no seam, so "missing" is a reading here
        // rather than an absence the reader has to guess.
        ...httpObserveFields(httpObs.report),
        guard_foreign_skipped: guards.report.foreignSkipped,
        subagent_background: bgForce.registrations.length ? "lead:true,specialist:false" : "no-hook",
        subagent_cap_limit: cfg.subagentConcurrency,
        event_feed: feed.report.active ? "subscribed" : "absent",
        event_feed_detail: feed.report.stopped ?? "",
        guard_shell_coarse: escalateShellAsk,
        request_removed_plan: removedPlanSizes,
        board_ttl_days: ttlDays,
        // #38: the runtime fallback's verdict — "ok" / "missing-role" / "no-default"
        // / "no-config" / "unreadable", plus "opt-out" when `defaultAgent:false` told
        // us to skip the check entirely (so a skipped read is never printed as
        // "no-config").  `default_agent_missing` names the role only when one is
        // actually missing, so a clean boot prints an empty string.
        default_agent_check: defaultAgentEnabled ? defaultAgentCheck.state : "opt-out",
        default_agent_missing: defaultAgentCheck.state === "missing-role" ? defaultAgentCheck.defaultAgent ?? "" : "",
        env_protect: envProtectMode,
        // Seam verdict only — the COUNTERS stay off the boot row on purpose (same trap
        // the http observation documents: a boot row carrying `seen:0` would become the
        // row `tm_stats` reads, making "fired N times" unreachable). The stats section
        // reads the newest row that actually carries `cli_guard_seen`.
        cli_guard_seam: cliGuard.report.seam,
        note: notes.join(" · "),
      })
    } catch {
      /* the trajectory is an extra here, never a reason to fail the boot */
    }

    // A user reading their own logs would otherwise conclude the plugin was
    // silently broken: these facts are the visible difference between a working
    // install and a silent one.
    // A2: three states, ONE definition.  The sentence that used to live here —
    // `配置里缺角色：…` — asserted a fact about files from a snapshot that is blind by
    // construction (`ctx.agent.transform` receives the agent set from before the
    // config directory merges), and a real gap is never laundered into "看不见" either:
    // `agentVisibilityLine` only says that when the host never resolved the id.
    const agentGap =
      agentVisibilityLine({
        agents_editor_rounds: agentsEditorRounds,
        agents_editor_unseen: missingAgents.join(","),
        agents_resolved_in_request: resolvedAgentIds().join(","),
      }) ||
      (agentsEditorRounds
        ? ""
        : "角色集还没观察：宿主尚未调用 ctx.agent.transform（它是异步的）——此刻既不能说六个角色都在，也不能说缺哪个，判据是 v2-agents 行的 agents_editor_rounds 与 agents_resolved_in_request")
    if (agentGap || missing.length || notes.length) {
      const detail = [
        agentGap,
        missing.length ? `工具未出现在宿主表面：${missing.join(",")}` : "",
        notes.length ? notes.join(" · ") : "",
      ].filter(Boolean).join("；")
      console.warn(`[team-mode] v2 人格已启动，但有缺口：${detail}`)
    }

    return async () => {
      // The counters only exist in this process, so they have to be written down
      // before teardown — otherwise "did permission.evaluate ever fire for
      // shell?" (#12, the thing gating the fine-grained R6 ask) is unanswerable
      // after the fact, and tm_stats would keep showing a boot line that says
      // what was installed but never what it saw.
      try {
        tmRuntime.pipelines.store.appendTrajectory({
          tool: "host",
          step_id: "v2-shutdown",
          event: "personality",
          api: 2,
          guard_seen: guards.report.seen,
          guard_actions: Object.entries(guards.report.byAction).map(([k, v]) => `${k}=${v}`).join(" "),
          guard_shell_matched: guards.report.shellMatched,
          guard_strictened: guards.report.strictened,
          guard_denied: guards.report.denied,
          guard_envfile_denied: guards.report.envFileDenied,
          guard_envfile_denied_by_input: guards.report.envFileDeniedByInput,
          guard_envfile_input_seen: guards.report.envFileInputSeen,
          guard_envfile_input_threw: guards.report.envFileInputThrew,
          guard_envfile_input_foreign_skipped: guards.report.envFileInputForeignSkipped,
          subagent_seen: bgForce.report.seen,
          subagent_forced: bgForce.report.forced,
          subagent_forced_foreground: bgForce.report.forcedForeground,
          subagent_refused_nested: bgForce.report.refusedNested,
          subagent_no_agent_skipped: bgForce.report.noAgentSkipped,
          subagent_threw: bgForce.report.threw,
          // The mirror's own record, spelled out in this row's literal (n8: a field
          // only the spread adds is a field that can silently drift).
          bg_deny_seen: bgDeny.report.seen,
          bg_deny_forced_foreground: bgDeny.report.denied,
          bg_deny_lead_skipped: bgDeny.report.leadSkipped,
          bg_deny_subagent_skipped: bgDeny.report.subagentSkipped,
          bg_deny_foreign_skipped: bgDeny.report.foreignSkipped,
          bg_deny_no_agent_skipped: bgDeny.report.noAgentSkipped,
          bg_deny_sink_threw: bgDeny.report.sinkThrew,
          bg_deny_threw: bgDeny.report.threw,
          ...capCounters(),
          shell_timeout_seen: shellTimeout.report.seen,
          shell_timeout_clamped: shellTimeout.report.clamped,
          shell_timeout_foreign_skipped: shellTimeout.report.foreignSkipped,
          shell_timeout_threw: shellTimeout.report.threw,
          // Nested-CLI refusal — the same field set as `observationCounters` (n8: a field
          // only the spread carries can silently drift out of this row).
          cli_guard_seen: cliGuard.report.seen,
          cli_guard_refused: cliGuard.report.refused,
          cli_guard_allowed_management: cliGuard.report.allowedManagement,
          cli_guard_allowed_sandbox: cliGuard.report.allowedSandbox,
          cli_guard_foreign_skipped: cliGuard.report.foreignSkipped,
          cli_guard_unknown_skipped: cliGuard.report.unknownSkipped,
          cli_guard_no_agent_skipped: cliGuard.report.noAgentSkipped,
          cli_guard_threw: cliGuard.report.threw,
          cli_guard_disabled: cliGuard.report.disabled,
          cli_guard_seam: cliGuard.report.seam,
          cli_guard_rows: cliGuard.report.rows,
          cli_guard_row_failed: cliGuard.report.rowFailed,
          cli_guard_note: shellCliGuardSummary(cliGuard.report),
          note_pushed: session.report.notePushed,
          compaction_lines: session.report.compactionLines,
          // #49 feature 4: 拆分任务 — the same counter set as the surface row.
          split_seen: session.report.splitSeen,
          split_advised: session.report.splitAdvised,
          state_card_injected: stateCard.report.injected,
          state_card_replaced: stateCard.report.replaced,
          state_card_unchanged: stateCard.report.unchanged,
          state_card_empty: stateCard.report.empty,
          state_card_skipped: stateCard.report.skipped,
          state_card_cleared: stateCard.report.cleared,
          // 计数口径以 `observationCounters` 为准：下面那一行是 boot 专属的，
          // 而这里漏过一个字段时，展开会把它补上、值看起来仍然对——两处必然
          // 漂移，所以本块只保留 boot 记录需要的字段并显式补齐同名字段。
          state_card_agent_skipped: stateCard.report.agentSkipped,
          state_card_foreign_skipped: stateCard.report.foreignSkipped,
          state_card_threw: stateCard.report.threw,
          // 窗口占用条目：四个结果各占一个字段。
          state_window_injected: stateCard.report.windowInjected,
          state_window_unchanged: stateCard.report.windowUnchanged,
          state_window_cleared: stateCard.report.windowCleared,
          state_window_absent: stateCard.report.windowAbsent,
          // 易变注入尾部：与 surface 行同一口径（两处必须一致）。
          dynamic_tail: dynamicTail.report.enabled ? "on" : "off",
          dynamic_tail_msgs: dynamicTail.report.messages,
          dynamic_tail_bytes: dynamicTail.report.bytes,
          dynamic_tail_stripped: dynamicTail.report.stripped,
          dynamic_tail_empty: dynamicTail.report.empty,
          dynamic_tail_foreign_skipped: dynamicTail.report.foreignSkipped,
          dynamic_tail_no_messages: dynamicTail.report.noMessages,
          dynamic_tail_threw: dynamicTail.report.threw,
          // `sessionInstructions`: 与 surface 行同一口径（两处必须一致）。
          instructions: sessionInstructions.report.status,
          instructions_put: sessionInstructions.report.put,
          instructions_removed: sessionInstructions.report.removed,
          instructions_failed: sessionInstructions.report.failed,
          instructions_absent: sessionInstructions.report.absent,
          // #49 feature 3: 错峰重试 — the same counter set as the surface row.
          retry_enabled: retry.report.enabled,
          retry_quota_seen: retry.report.quotaSeen,
          retry_rate_seen: retry.report.rateSeen,
          retry_transient_seen: retry.report.transientSeen,
          retry_unknown_seen: retry.report.unknownSeen,
          retry_break_trips: retry.report.breakTrips,
          retry_cooldowns: retry.report.cooldowns,
          retry_last_delay_ms: retry.report.lastDelayMs,
          retry_directives_injected: retry.report.directivesInjected,
          retry_cooldown_denied: retry.report.cooldownDenied,
          retry_foreign_skipped: retry.report.foreignSkipped,
          retry_threw: retry.report.threw,
          retry_child_exhausted: retry.report.childExhausted,
          retry_main_exhausted: retry.report.mainExhausted,
          retry_chains_reset: retry.report.chainsReset,
          retry_lead_notices: retry.report.leadNotices,
          retry_host_retries: retry.report.hostRetries,
          retry_plugin_retries: retry.report.pluginRetries,
          // Accumulates for the whole process, so it can only be written at
          // teardown: this is the number that answers "did the feed stay alive, and
          // did the host rename the event types under us after the last upgrade?"
          event_received: feed.report.received,
          event_forwarded: feed.report.forwarded,
          event_unknown_types: Object.entries(feed.report.unknown).map(([k, v]) => `${k}=${v}`).join(" "),
          event_stopped: feed.report.stopped ?? "",
          computeruse_gate_refused: computerUseGate.report.refused,
          computeruse_gate_bypass: computerUseGate.report.bypass,
          computeruse_gate_layers: `permission=${computerUseGate.report.permissionSeen} inner=${computerUseGate.report.innerSeen} outer=${computerUseGate.report.seen}`,
          computeruse_leak_rows: computerUseGate.report.leakRows,
          computeruse_leak_rows_failed: computerUseGate.report.leakRowFailed,
          computeruse_permission: computerUseGate.report.permissionSeam ? "ok" : "missing",
          computeruse_gate_note: computerUseGateSummary(computerUseGate.report),
          hostns_seen: hostNsGate.report.seen,
          hostns_read: hostNsGate.report.readSeen,
          hostns_unshaped: hostNsGate.report.unshapedSeen,
          hostns_lead: hostNsGate.report.leadSeen,
          hostns_refused: hostNsGate.report.refused,
          hostns_refused_roles: Object.entries(hostNsGate.report.refusedByRole).map(([k, v]) => `${k}=${v}`).join(" "),
          hostns_refused_tools: Object.entries(hostNsGate.report.refusedByTool).map(([k, v]) => `${k}=${v}`).join(" "),
          hostns_observed: [...hostNsGate.report.observed].sort().join(" "),
          hostns_after_denied: hostNsGate.report.afterDeniedSeen,
          hostns_after_unrefused: hostNsGate.report.afterUnrefused,
          hostns_foreign_skipped: hostNsGate.report.foreignSkipped,
          hostns_unknown_skipped: hostNsGate.report.unknownSkipped,
          hostns_no_agent_skipped: hostNsGate.report.noAgentSkipped,
          hostns_threw: hostNsGate.report.threw,
          hostns_threw_before: hostNsGate.report.threwBefore,
          hostns_threw_after: hostNsGate.report.threwAfter,
          hostns_rows: hostNsGate.report.rows,
          hostns_disabled: hostNsGate.report.disabled,
          hostns_gate_note: hostNsGateSummary(hostNsGate.report),
          // What the model could actually call, read off the assembled requests — an
          // INFERENCE, three-valued now: "never saw a request" is not "catalog-only".
          tools_in_request: tmInRequestSurface(),
          ...httpObserveFields(httpObs.report),
          native_capped: offload.report.capped,
          native_report_capped: offload.report.reportCapped,
          // Did the collect side see the host's children at all?  A zero here with a
          // non-zero `seen` is the tm_join gap still open, and that is the difference
          // between "nothing was dispatched" and "we were deaf to it".
          host_subagent_seen: hostChildren.report.seen,
          host_children_registered: hostChildren.report.registered,
          host_children_unpaired: hostChildren.report.unpaired,
          host_children_no_id: hostChildren.report.noChildId,
          host_children_settled_at_once: hostChildren.report.settledAtOnce,
          // The session-read seam, recorded rather than assumed: this bridge failed for a
          // whole release cycle because the argument shape was guessed, and a guess that
          // fails looks identical to a host that has no such method.
          session_get_attempts: sessionReader.report.attempted,
          session_get_shape: sessionReader.report.usedShape ?? "(none)",
          session_get_resolved: sessionReader.report.resolved,
          session_context_ok: sessionReader.report.contextOk,
          session_context_keys: sessionReader.report.contextKeys.join(","),
          session_get_error: sessionReader.report.lastError ?? sessionReader.report.contextError ?? "",
          // #33 — the stop path, counted rather than assumed. `stop_refused` is the host's
          // documented idle no-op (interrupted=false), which is a REAL answer and not a
          // failure; `stop_unknown` is the case where the call worked and gave no boolean,
          // and only a human or the next host build can tell which of the two we are in.
          stop_tried: sessionReader.report.interruptTried,
          stop_confirmed: sessionReader.report.interruptConfirmed,
          stop_refused: sessionReader.report.interruptRefused,
          stop_unknown: sessionReader.report.interruptUnknown,
          stop_keys: sessionReader.report.interruptKeys.join(","),
          stop_error: sessionReader.report.interruptError ?? "",
          completion_context_fired: completion.report.contextFired,
          completion_prompt_fired: completion.report.promptFired,
          completion_skipped: completion.report.skipped,
          completion_envelopes: completion.report.seen,
          completion_settled: completion.report.settled,
          completion_quoted: completion.report.quoted,
          completion_unmatched_tag: completion.report.unmatchedTag,
          completion_malformed: completion.report.malformedHead,
          completion_typed_refused: completion.report.typedRefused,
          // A3: same set as the throttled snapshot, labelled as the final total.
          // The explicit fields above stay (they are this row's own record); the
          // spread is what stamps `counters_at:"shutdown"` and adds the rest.
          ...observationCounters("shutdown"),
          ...probeSummary(probe.report),
        })
      } catch {
        /* the trajectory is an extra, never a reason to fail teardown */
      }
      for (const r of registrations) {
        try {
          await r.dispose()
        } catch {
          /* a host that already tore down its own registry has nothing left to free */
        }
      }
      // A tool may own a child process — teardown must await it.
      await tmRuntime.dispose()
    }
  },
}
