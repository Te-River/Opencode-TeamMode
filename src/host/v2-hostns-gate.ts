import { isLeadAgent, normalizeAgentName } from "../identity.js"
import type { V2Registration } from "./v2-types.js"
import type { TeamScope } from "./v2-scope.js"

/**
 * Host 2.4.x built-in NAMESPACED tools (`automation_*`, `opencode_*`) refused per
 * ROLE, at the one seam that provably sees every one of their names.
 *
 * WHY NOT A NAMED PERMISSION TRIPLE — the measurement (run
 * `r-20261205-004056-a85e5a`, `v2-surface` rows, host 2.4.4):
 *
 *   permission.evaluate actions : browser edit external_directory glob grep
 *                                 read shell subagent opencode_list_mcp_events
 *   execute.before tool names   : automation_list opencode_list_mcp_events
 *                                 opencode_worktree_list browser_tabs_* tm_* …
 *
 * Three facts follow, and each one is a line of code below rather than a hypothesis:
 *
 *  1. `automation_*` NEVER reached `permission.evaluate`, while `browser` did — so
 *     `browser` keeps its named action (`src/agents.ts` `permission["browser"]`) and
 *     an `automation` triple would claim a capability this host does not evaluate.
 *     AGENTS.md red line: never write allow/deny for an action name the host never
 *     registers.
 *  2. `opencode_*` is INCONSISTENT inside one host build: `opencode_list_mcp_events`
 *     was evaluated, its sibling `opencode_worktree_list` was not. A namespace whose
 *     action names arrive sometimes cannot be governed by them; the seam that saw
 *     BOTH is `execute.before`.
 *  3. `generate_image` / `generate_video` / `opencode_session_move` appeared at
 *     NEITHER seam (never called in that run). Per the pre-agreed rule, an unobserved
 *     name gets NO rule written from memory — this module therefore gates only the two
 *     namespaces with direct evidence, and reports the rest as unobserved (v2.ts boot
 *     note + `tm_stats`).
 *  4. 2.6.0 re-measured (binary string `Deprecated: opencode.session.create and
 *     opencode.session.prompt are now always available in local sessions.`): session
 *     create/prompt are on by default, and the host's tool names are FLAT
 *     (`opencode_session_create` / `opencode_session_prompt` / `opencode_session_rename`
 *     / `opencode_session_move`), so `prompt` and `rename` joined WRITE_SEGMENTS —
 *     before that they fell to unshaped and passed a specialist.
 *
 * READ vs WRITE vs UNSHAPED, and why the read side is deliberately untouched: a
 * refused probe costs the agent a whole extra round to guess what was allowed, which
 * is the exact inefficiency this package prices everything in. The verb lists decide:
 * WRITE wins and is scanned across EVERY segment — `opencode_worktree_remove_all` /
 * `automation_data_delete` hide the mutation verb in a MIDDLE slot, and a first/tail-
 * only scan passed them as "unshaped", a silent miss on a state-changing tool. READ
 * then checks the FIRST or TAIL segment (the observed shapes: `automation_list` /
 * `opencode_list_mcp_events` lead, `opencode_worktree_list` / `opencode_config_show`
 * end). A name neither rule claims (`opencode_models`,
 * `opencode_<server>_mcp_resource`) is UNSHAPED: it passes for every role and is
 * counted (`hostns_unshaped`), because refusing a noun-shaped read probe as a fake
 * write was the false block (review M2), and the count is the queue for the list fix.
 *
 * STATE-MUTATING names of the gated namespaces are refused on the six specialist
 * roles and allowed on the lead:
 *  · `automation_create` schedules a prompt or a Code Mode program to fire later —
 *    a standing dispatch capability, the same class as T3 ("only the lead dispatches,
 *    only the lead passes the approval gate"): a cron entry a specialist minted would
 *    keep running long after its round settled, with no card the user can stop.
 *  · `opencode_worktree_remove` / `worktree_create` / `session` moves change the
 *    working tree and where a session lives; a forced removal deletes files with no
 *    rollback.
 *
 * The refusal is a THROW, the shape the computer-use gate's inner layer proved the
 * host honours for an inner `execute.before` event, and it names both exits. It is
 * never silent and never renders as success. `execute.after` counts a TRUE leak
 * (`afterDeniedSeen`) only when the event's `id` matches a call this layer actually
 * refused at `execute.before` — a write-shaped call that reached `after` because the
 * before step fail-opened by design (no role name, analysis threw) is counted as
 * `afterUnrefused`, the normal state, never accused as a plugin defect. "The throw
 * stopped it" and "the host reported a result anyway" are different facts and must
 * not print the same.
 *
 * Team-scoped (#22): a foreign or unknown-scope call is left completely untouched and
 * counted; `unknown` is NOT ours. No exception ever escapes the hook body: a broken
 * analysis fails OPEN (the call runs, counted in `threw`), because this layer guards a
 * capability, not correctness, and a guard that breaks the host's tool call is worse
 * than the missing rule it tried to add.
 *
 * Privacy: names and counts only — never arguments, paths, cron expressions or URLs.
 * The R6 rule binds our own diagnostics too.
 */

/** The namespaces this gate owns. NAMES ONLY, and only those with direct evidence of
 *  arriving at `execute.before` on this host (see the header). */
export const HOST_NS_PREFIXES = ["automation_", "opencode_"] as const

/** Segments that make a name a read-only probe. VERBS only: `output` used to sit here
 *  and turned `automation_delete_output` into a "read" via its tail slot — a noun is
 *  not a read verb (review M2). */
const READ_SEGMENTS: readonly string[] = ["list", "lists", "get", "status", "read", "info", "show"]

/** Segments that ARE a state-changing verb, scanned in EVERY slot: a write verb in
 *  the middle (`worktree_remove_all`) is still a write. The verdict comes from the
 *  verb itself — `capture` makes `opencode_capture_output` a mutation even though its
 *  tail segment is a noun.  `prompt` / `rename` arrived with the 2.6.0 flat session
 *  tools (`opencode_session_prompt` / `opencode_session_rename`) and are the only
 *  entries beyond the base family with probe evidence; speculative verbs (`send` /
 *  `enqueue` / `deliver` / `append` / `archive` / `unarchive` / `fork`) are NOT
 *  listed — refusing a name nobody observed is the false-block class M2 fixed.
 *  Read nouns (`search` / `read`) stay OUT. */
const WRITE_SEGMENTS: readonly string[] = [
  "create", "delete", "remove", "move", "update", "add", "set", "put", "write",
  "patch", "kill", "stop", "start", "pause", "resume", "clear", "publish",
  "capture", "reload", "prompt", "rename",
]

/** The gated tool name, or "" when this name is not this layer's business.  The
 *  single definition of the roster: no other file lists these names (a second list is
 *  how the two copies drift), and `src/agents.ts` only points here in a comment. */
function gatedHostNsName(name: unknown): string {
  const n = typeof name === "string" ? name.trim() : ""
  if (!n) return ""
  for (const prefix of HOST_NS_PREFIXES) if (n.startsWith(prefix)) return n
  return ""
}

/** The three verdict shapes a gated name can have; "" = not this layer's business. */
export type HostNsShape = "read" | "mutation" | "unshaped"

/**
 * Classify a gated name.  WRITE beats READ, and the write scan covers EVERY segment:
 * `opencode_worktree_remove_all` / `opencode_session_move_all` / `automation_data_delete`
 * put the mutation verb in a middle slot, and the old first/tail-only scan passed
 * them as unshaped — letting a state-changing tool through under a "not recognised"
 * label is the silent miss this gate exists to refuse.  The order bites both ways:
 * `automation_list_delete` must land on `mutation`, never be rescued into "read" by
 * its leading read verb — a name that deletes is a delete whatever slot the verb
 * sits in.  READ keeps the narrower first/tail check on purpose: widening it would
 * flip noun-shaped probes back into false refusals (review M2 stays fixed).  A name
 * neither rule claims is UNSHAPED — passed and counted, never refused.
 */
export function classifyHostNsName(name: string): HostNsShape | "" {
  const gated = gatedHostNsName(name)
  if (!gated) return ""
  const prefix = HOST_NS_PREFIXES.find((p) => gated.startsWith(p)) ?? ""
  const segments = gated.slice(prefix.length).split("_").filter(Boolean)
  if (!segments.length) return "unshaped"
  if (segments.some((s) => WRITE_SEGMENTS.includes(s))) return "mutation"
  const first = segments[0]
  const last = segments[segments.length - 1]
  if (READ_SEGMENTS.includes(first) || READ_SEGMENTS.includes(last)) return "read"
  return "unshaped"
}

/** The sentence the model reads when a specialist is refused.  It states who refused,
 *  why, and the two exits — a refusal without an exit is a dead end the agent pays a
 *  round to discover. */
function hostNsRefusal(agent: string, tool: string): string {
  return (
    `${agent} 这个角色不能自主调用 ${tool}，我在它执行前拦下了（这一层是 execute.before 按工具名判定，不是宿主权限表）。` +
    `理由按家族：automation_* 建的是定时 / cron / 事件触发的派发入口，会绕过本包 T3「只有 lead 派发、只有 lead 过审批门」——` +
    `它在你这轮结算之后还会继续跑，用户界面上没有可停的卡片；opencode_* 的 worktree_create / worktree_remove / session 移动会新建或强删工作树、改会话所在目录，删掉的未提交文件没有回滚路径。` +
    `出口两条：① 要让这件事发生，就把它交给 lead，由 lead 调用同一个工具不受本层限制（这里只收窄六个专家角色）；` +
    `② 用户侧可整族关掉——宿主配置里 "automations": false（宿主 2.4.0 成文）之后 automation_* 不再出现在表面上。` +
    `这一层的判定规则：任一槽位命中写动词（create/delete/remove/move/update/capture/prompt/rename 等）就按状态变更拦——动词在哪一段都一样；首尾段命中读动词（list/get/status/read/info/show）才算只读；两条都不命中的名字不会被拒。` +
    `如果这确是一次只读探测，那是动词表把这个名字误判了——把工具名报给你的 lead 修正名单，不要换写法反复重试。`
  )
}

export interface HostNsRow {
  event: "hostns_denied" | "hostns_after_denied" | "hostns_unshaped"
  agent: string
  /** the tool name the host minted — never its arguments */
  hostns_tool: string
}

export interface HostNsGateReport {
  /** gated-namespace calls seen at `execute.before` on a Team session */
  seen: number
  /** read-shaped names allowed for any role */
  readSeen: number
  /** write-shaped names allowed because the caller is the lead */
  leadSeen: number
  /** write-shaped names refused on a specialist role */
  refused: number
  refusedByRole: Record<string, number>
  refusedByTool: Record<string, number>
  /** every gated name observed, names only (the "观测" column of tm_stats) */
  observed: Set<string>
  /** names no rule claims — no write verb in any segment, no read verb in the
   *  first/tail segment: passed and counted so the verb list gets fixed from the
   *  trajectory, never refused (review M2) */
  unshapedSeen: number
  /** a call this layer REFUSED (by `event.id`) still reached `execute.after`: the
   *  throw did not stop it — the only shape that may be called a leak */
  afterDeniedSeen: number
  /** write-shaped calls that reached `execute.after` WITHOUT a refusal on record:
   *  the before step fail-opened by design (no role name, analysis threw). Normal
   *  state — counting these as leaks was the misattribution (finding 2) */
  afterUnrefused: number
  /** out-of-scope calls left completely alone, counted rather than invisible */
  foreignSkipped: number
  /** calls the scope could not attribute to a role at all — `unknown` is NOT ours */
  unknownSkipped: number
  /** Team calls whose role could not be determined — never guessed at */
  noAgentSkipped: number
  /** threwBefore + threwAfter — the total the `v2-shutdown` / `v2-surface` rows read */
  threw: number
  /** `execute.before` analysis threw: the call was let through (fail-open), a number */
  threwBefore: number
  /** `execute.after` analysis threw: the call had ALREADY run, so nothing was let
   *  through — an observation lost, not a guard opened (finding 3, the split) */
  threwAfter: number
  /** `hostNamespaceGate: "off"` — no hooks were registered at all (user opt-out) */
  disabled: boolean
  /** trajectory rows actually appended */
  rows: number
  /** rows we wanted to write and could not */
  rowFailed: number
}

export interface HostNsGate {
  registrations: V2Registration[]
  report: HostNsGateReport
  /** Both hook bodies are exported so a test can drive them without a live host. */
  fireBefore: (event: unknown) => void
  fireAfter: (event: unknown) => void
}

export function applyV2HostNsGate(
  ctx: unknown,
  opts: {
    scope?: TeamScope
    /** Immediate, unthrottled trajectory sink (v2.ts wires it to the run store). */
    onRow?: (row: HostNsRow) => void
    /** `false` when `hostNamespaceGate` resolves to `off` (v2.ts passes it): the gate
     *  then registers NOTHING — the user's opt-out, not a seam failure. */
    enabled?: boolean
  } = {},
): HostNsGate {
  const report: HostNsGateReport = {
    seen: 0,
    readSeen: 0,
    leadSeen: 0,
    refused: 0,
    refusedByRole: {},
    refusedByTool: {},
    observed: new Set<string>(),
    unshapedSeen: 0,
    afterDeniedSeen: 0,
    afterUnrefused: 0,
    foreignSkipped: 0,
    unknownSkipped: 0,
    noAgentSkipped: 0,
    threw: 0,
    threwBefore: 0,
    threwAfter: 0,
    disabled: false,
    rows: 0,
    rowFailed: 0,
  }
  const registrations: V2Registration[] = []

  const writeRow = (row: HostNsRow): void => {
    if (!opts.onRow) {
      report.rowFailed++
      return
    }
    try {
      opts.onRow(row)
      report.rows++
    } catch {
      report.rowFailed++
    }
  }

  if (opts.enabled === false) {
    // The opt-out key: no hook is attached, so `classifyHostNsName` has no execution
    // path at all.  The report stays readable (all zeros + `disabled`) so the boot row
    // does not print "gate present, never called" over a deliberate `off`.
    report.disabled = true
    return { registrations, report, fireBefore: () => {}, fireAfter: () => {} }
  }

  // Ids of calls THIS process refused at `execute.before`, bounded FIFO — the same
  // shape `v2-subagent.ts` uses for `seenCalls`. The after hook credits a leak ONLY
  // against one of these; the host's `execute.before` event carries `id` (measured).
  const REFUSED_ID_CAP = 64
  const refusedIds = new Set<string>()
  const refusedOrder: string[] = []
  const rememberRefusal = (id: string): void => {
    if (!id || refusedIds.has(id)) return
    refusedIds.add(id)
    refusedOrder.push(id)
    while (refusedOrder.length > REFUSED_ID_CAP) {
      const oldest = refusedOrder.shift()
      if (oldest) refusedIds.delete(oldest)
    }
  }
  const callIdOf = (event: { id?: unknown; callID?: unknown } | null): string => {
    const raw = event?.id ?? event?.callID
    return typeof raw === "string" ? raw : ""
  }

  /** Scope first, exactly as every other writer: a build/plan session is the user's own
   *  configuration's business, and a call the scope cannot attribute is left alone too —
   *  `unknown` is NOT ours.  Both are counted, separately, because "somebody else's
   *  session" and "the host stopped telling us the role" are different failures. */
  const skipOutOfScope = (event: { agent?: unknown; sessionID?: unknown } | null): boolean => {
    if (!opts.scope) return false
    const verdict = opts.scope.count(opts.scope.decide(event))
    if (verdict === "ours") return false
    if (verdict === "unknown") report.unknownSkipped++
    else report.foreignSkipped++
    return true
  }

  /** The role, falling back to the name the scope already learned for this session —
   *  the same move `applyV2NonLeadBackgroundDeny` makes. "" means no answer. */
  const agentOf = (
    event: { agent?: unknown; sessionID?: unknown } | null,
    sessionID: string,
  ): string => {
    const raw = normalizeAgentName(event?.agent)
    if (raw) return raw
    return opts.scope && typeof opts.scope.agentOf === "function" && sessionID
      ? normalizeAgentName(opts.scope.agentOf(sessionID))
      : ""
  }

  const fireBefore = (raw: unknown): void => {
    let refuse: { agent: string; tool: string; id: string } | null = null
    try {
      const event = raw as { tool?: unknown; name?: unknown; agent?: unknown; sessionID?: unknown; id?: unknown; callID?: unknown } | null
      const tool = gatedHostNsName(event?.tool ?? event?.name ?? "")
      if (!tool) return
      if (skipOutOfScope(event)) return
      report.seen++
      report.observed.add(tool)
      const shape = classifyHostNsName(tool)
      if (shape === "read") {
        report.readSeen++
        return
      }
      const sessionID = typeof event?.sessionID === "string" ? event.sessionID : ""
      if (shape === "unshaped") {
        // No verb the rule claims: NOT refused (that default was the false block),
        // counted AND rowed — the trajectory is the queue for fixing the verb list.
        report.unshapedSeen++
        writeRow({ event: "hostns_unshaped", agent: agentOf(event, sessionID), hostns_tool: tool })
        return
      }
      const agent = agentOf(event, sessionID)
      if (!agent) {
        // With no role there is no answer to "may this caller schedule a cron job",
        // and a guessed refusal lands on the lead.  Counted, not guessed.
        report.noAgentSkipped++
        return
      }
      if (isLeadAgent(agent)) {
        report.leadSeen++
        return
      }
      refuse = { agent, tool, id: callIdOf(event) }
    } catch {
      report.threw++
      report.threwBefore++
      return
    }
    // The throw happens OUTSIDE the try: an intentional refusal must not be swallowed
    // by the fail-open path, and an accidental one must not be reported as a refusal.
    if (refuse) {
      const { agent, tool, id } = refuse
      report.refused++
      report.refusedByRole[agent] = (report.refusedByRole[agent] ?? 0) + 1
      report.refusedByTool[tool] = (report.refusedByTool[tool] ?? 0) + 1
      rememberRefusal(id)
      writeRow({ event: "hostns_denied", agent, hostns_tool: tool })
      throw new Error(hostNsRefusal(agent, tool))
    }
  }

  const fireAfter = (raw: unknown): void => {
    try {
      const event = raw as { tool?: unknown; name?: unknown; agent?: unknown; sessionID?: unknown; id?: unknown; callID?: unknown } | null
      const tool = gatedHostNsName(event?.tool ?? event?.name ?? "")
      if (!tool || classifyHostNsName(tool) !== "mutation") return
      if (skipOutOfScope(event)) return
      const sessionID = typeof event?.sessionID === "string" ? event.sessionID : ""
      const agent = agentOf(event, sessionID)
      if (!agent || isLeadAgent(agent)) return
      const id = callIdOf(event)
      if (id && refusedIds.has(id)) {
        // A call this layer REFUSED still produced a result here: the throw did not
        // stop the call (or the host reports results for refused calls).  This — and
        // ONLY this — is the leak the user must see.
        report.afterDeniedSeen++
        writeRow({ event: "hostns_after_denied", agent, hostns_tool: tool })
      } else {
        // Reached `after` with no refusal on record: the before step fail-opened by
        // design (no role name, or the analysis threw).  Normal state, not a plugin
        // defect — charging it to `afterDeniedSeen` was the misattribution (finding 2).
        report.afterUnrefused++
      }
    } catch {
      report.threw++
      report.threwAfter++
    }
  }

  const hold = (reg: unknown): void => {
    registrations.push({
      dispose: async () => {
        try {
          await (reg as Promise<V2Registration>).then?.((r) => r?.dispose?.())
        } catch {
          /* a host that already tore down its registry has nothing left to free */
        }
      },
    })
  }

  const toolDomain = (ctx as { tool?: { hook?: unknown } } | null | undefined)?.tool
  if (typeof toolDomain?.hook === "function") {
    const hook = toolDomain.hook as (name: string, cb: (e: unknown) => void) => unknown
    for (const [name, cb] of [
      ["execute.before", fireBefore],
      ["execute.after", fireAfter],
    ] as const) {
      try {
        hold(hook(name, cb))
      } catch {
        /* the capability probe reports a hook the host would not take */
      }
    }
  }

  return { registrations, report, fireBefore, fireAfter }
}

/** The `v2-shutdown` / `v2-surface` sentence: observed, refused and unobserved are
 *  three states, and a zero says WHICH zero it is. */
export function hostNsGateSummary(r: HostNsGateReport): string {
  if (r.disabled) {
    return `hostNamespaceGate=off：宿主命名空间门禁未注册，automation_* / opencode_* 不再按工具名做角色判定（这是用户配置的出口，不是门禁没拦住；不影响 R6 与网络地址红线）`
  }
  const names = [...r.observed].sort()
  if (!r.seen) {
    return (
      `宿主内建命名空间工具（${HOST_NS_PREFIXES.join(" / ")}）门禁在场，本进程一次都没见到（0 次 execute.before 命中）——` +
      `这是「没调用」还是「宿主不再发内层事件」，看 v2-surface 的 probe_executed 判断，别当成已拦截` +
      `（非 Team 跳过 ${r.foreignSkipped} · 角色未知 ${r.unknownSkipped} · 无名跳过 ${r.noAgentSkipped} · before 分析抛异常放行 ${r.threwBefore}）`
    )
  }
  const observed = names.map((n) => `\`${n}\``).join(" ")
  const roles = Object.entries(r.refusedByRole)
    .map(([a, n]) => `${a}×${n}`)
    .join("/")
  const tools = Object.entries(r.refusedByTool)
    .map(([t, n]) => `${t}×${n}`)
    .join("/")
  const refuse = r.refused ? `拒绝 ${r.refused} 次（角色 ${roles} · 工具 ${tools}）` : "没有拒绝发生过"
  const leak = r.afterDeniedSeen
    ? ` · ⚠ ${r.afterDeniedSeen} 次拒绝有同 id 的 execute.after 到达：抛出没拦住它（或宿主照旧回报结果），见 hostns_after_denied 行`
    : ""
  const unrefused = r.afterUnrefused
    ? ` · after 到达 ${r.afterUnrefused} 次但 before 没有对应拒绝记录（fail-open 放行路径，设计内，不是泄漏）`
    : ""
  const rows = r.rowFailed ? ` · ⚠ ${r.rowFailed} 行没写进轨迹（「没记下来」不是「没发生」）` : r.rows ? ` · 轨迹行 ${r.rows}` : ""
  return (
    `宿主命名空间门禁：观测 ${names.length} 个名字（${observed}） · ` +
    `只读放行 ${r.readSeen} · 形状未识放行 ${r.unshapedSeen} · lead 放行 ${r.leadSeen} · ${refuse}${leak}${unrefused}${rows} · ` +
    `非 Team 跳过 ${r.foreignSkipped} · 角色未知跳过 ${r.unknownSkipped} · 无名跳过 ${r.noAgentSkipped} · before 抛异常放行 ${r.threwBefore} · after 抛异常（调用已发生，只少一次观测）${r.threwAfter} · ` +
    `名单是「命名空间 + 动词形状」的规则而非字面量清单：${HOST_NS_PREFIXES.join(" / ")} 的写动词（含 create / remove / session_move / session_prompt / session_rename）按同一条规则拦；` +
    `动词表未命中的名字（全段无写动词、首尾无读动词，opencode_models 这类）不拦、计入形状未识，由 lead 据此修表；` +
    `generate_* 两个 seam 都没观测到，本层不为它设任何规则`
  )
}
