/**
 * tm_stats — read the plugin's own trajectory back (2026-09-19).
 *
 * Why: the project's whole justification is throughput ("if Team isn't
 * faster, Team has no point"), and until now every claim about it was
 * unfalsifiable — the run store and `steps.jsonl` were append-only outputs
 * nothing read back.  This module turns that log into the two numbers that
 * actually decide the argument:
 *
 *   1. TOKENS kept out of the context window  (offload events, measured by
 *      the same CJK-aware estimator the offload decision used, net of the
 *      preview that DID come back);
 *   2. SECONDS saved by overlap              (dispatch children's own
 *      durations summed against the wall-clock window they actually
 *      occupied — serial cost minus parallel cost).
 *
 * Plus the governance and degrade counts a user needs to see whether the
 * guardrails are biting (clamped bash timeouts, web-cache hits, offload
 * degradation).  Counters whose producer was deleted with the v1 personality
 * or the self-built browser are RETIRED rather than left rendering a 0 that
 * reads as "never blocked" — see the `governance` block below.
 *
 * Honesty rules baked in: the numbers are an ESTIMATE over the retained
 * trajectory (TTL-swept, run-per-process), the window is stated alongside
 * them, and the host-capability matrix rides the same reply so "what broke
 * after the upgrade" is answerable in one call.  Read-only, no network, no
 * new surface: it reads files this plugin wrote.
 */

import * as fs from "node:fs"
import * as path from "node:path"
import type { ToolDefinition, ToolResult } from "../types.js"
import { renderCapabilityMatrix, type CapabilityRow } from "../capabilities.js"
import { HOST_COMPLETION_TAGS } from "../task-offload.js"
import { tmError, toToolResult } from "./result.js"
import type { RunStore } from "./store.js"

/** One `steps.jsonl` line; unknown fields stay reachable. */
export interface TrajEvent {
  ts?: string
  run_id?: string
  tool?: string
  step_id?: string
  event?: string
  [k: string]: unknown
}

/** Torn/crashed tail lines are normal in an append-only log — skip, never throw. */
export function parseTrajectoryJsonl(text: string): TrajEvent[] {
  const out: TrajEvent[] = []
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue
    try {
      const e = JSON.parse(line) as TrajEvent
      if (e && typeof e === "object") out.push(e)
    } catch {
      /* skip */
    }
  }
  return out
}

export interface RunFile {
  runId: string
  file: string
  mtimeMs: number
  bytes: number
}

/** Newest-first trajectory runs (one dir per plugin process). */
export function listTrajectoryRuns(trajectoryRoot: string, limit = 10): RunFile[] {
  const runsRoot = path.join(trajectoryRoot, "runs")
  let names: string[] = []
  try {
    names = fs.readdirSync(runsRoot)
  } catch {
    return []
  }
  const files: RunFile[] = []
  for (const name of names) {
    const file = path.join(runsRoot, name, "steps.jsonl")
    try {
      const st = fs.statSync(file)
      if (st.isFile()) files.push({ runId: name, file, mtimeMs: st.mtimeMs, bytes: st.size })
    } catch {
      /* run without a trajectory file — nothing to read */
    }
  }
  files.sort((a, b) => b.mtimeMs - a.mtimeMs)
  return files.slice(0, Math.max(1, Math.min(50, Math.round(limit) || 1)))
}

export interface ToolStat {
  tool: string
  calls: number
  results: number
  offloaded: number
  tokens: number
  savedTokens: number
}

export interface TmStats {
  window: { runs: number; events: number; from?: number; to?: number; wallMs: number }
  tools: ToolStat[]
  dispatch: {
    starts: number
    settled: number
    failed: number
    adopted: number
    /** Host `task` children tm_join claimed by explicit id (parentage checked). */
    claims: number
    cancelled: number
    sumMs: number
    maxMs: number
    /** serial cost minus the wall-clock window the children really used. */
    overlapSavedMs: number
    /** Σ ms the LEAD spent blocked inside tm_join (the price of waiting). */
    waitMs: number
    waits: number
    /** waits that followed a wait that settled nothing — the anti-pattern. */
    repeatWaits: number
  }
  governance: {
    clampedTimeouts: number
    clampSavedMs: number
    offloadDegraded: number
    /** URL-cache hits — every one is a fetch this round did NOT pay for. */
    webCacheHits: number
  }
  /** `v2-cache` rows: the prompt-cache reading of the newest usage in that request.
   *  `samples` counts only rows whose rate was computable — a row carrying `input`
   *  but no `cache` object says nothing about caching and must not dilute the ratio
   *  (it lands in `unavailable` instead, so the omission is visible). */
  cache: {
    samples: number
    unavailable: number
    read: number
    write: number
    input: number
  }
  /** `tool:"host"` lines — which personality booted, what it could not do.
   *  Without this the v2 boot record is written and never read back, so "the
   *  plugin loaded" stays a claim the user cannot check from a session. */
  boot: Array<Record<string, unknown>>
}

function num(v: unknown): number {
  const n = typeof v === "number" ? v : Number(v)
  return Number.isFinite(n) ? n : 0
}

function tsMs(e: TrajEvent): number {
  const t = Date.parse(String(e.ts ?? ""))
  return Number.isFinite(t) ? t : 0
}

/** The preview that DID reach the context — fall back to the 80-token cap.
 *  Deliberately NOT tied to `previewMaxTokens`: an older trajectory event recorded no
 *  `preview_tokens`, and its preview was produced under the cap in force back then, so
 *  re-basing this estimate on today's default would rewrite history's accounting. */
const PREVIEW_FALLBACK_TOKENS = 80

export function summarizeEvents(events: readonly TrajEvent[]): TmStats {
  const stats: TmStats = {
    window: { runs: 0, events: events.length, wallMs: 0 },
    tools: [],
    dispatch: { starts: 0, settled: 0, failed: 0, adopted: 0, claims: 0, cancelled: 0, sumMs: 0, maxMs: 0, overlapSavedMs: 0, waitMs: 0, waits: 0, repeatWaits: 0 },
    governance: { clampedTimeouts: 0, clampSavedMs: 0, offloadDegraded: 0, webCacheHits: 0 },
    cache: { samples: 0, unavailable: 0, read: 0, write: 0, input: 0 },
    boot: [],
  }
  const byTool = new Map<string, ToolStat>()
  const runs = new Set<string>()
  let first = 0
  let last = 0
  // dispatch overlap window: from the first start to the last settle
  let dFirstAt = 0
  let dLastAt = 0
  /** child session id -> its first observed start, to derive a duration the
   *  event itself may not carry. */
  const startAt = new Map<string, number>()

  const row = (tool: string): ToolStat => {
    let r = byTool.get(tool)
    if (!r) {
      r = { tool, calls: 0, results: 0, offloaded: 0, tokens: 0, savedTokens: 0 }
      byTool.set(tool, r)
    }
    return r
  }

  for (const e of events) {
    const tool = String(e.tool ?? "?")
    const ev = String(e.event ?? "")
    if (e.run_id) runs.add(String(e.run_id))
    const at = tsMs(e)
    if (at) {
      if (!first || at < first) first = at
      if (at > last) last = at
    }
    // A `v2-cache` row is a per-request measurement, not a boot/surface snapshot:
    // letting it into `boot` would add a junk line to 启动与人格 for every request.
    if (tool === "host" && e.step_id && e.step_id !== "v2-cache") stats.boot.push({ ...e })
    if (tool === "host" && e.step_id === "v2-cache") {
      // Only a computable rate is summed. A row with `rate: null` carries `input`
      // without a `cache` object — a provider that does not report caching — and
      // folding that into the denominator would print "low hit rate" for a missing
      // field. `unavailable` keeps the omission countable instead of silent.
      if (typeof e.rate === "number" && Number.isFinite(e.rate)) {
        stats.cache.samples++
        stats.cache.read += num(e.read ?? e.hit)
        stats.cache.write += num(e.write)
        stats.cache.input += num(e.input)
      } else {
        stats.cache.unavailable++
      }
    }
    if (ev === "call") row(tool).calls++
    if (ev === "result") {
      const r = row(tool)
      r.results++
      const tokens = num(e.tokens)
      r.tokens += tokens
      if (e.offloaded === true) {
        r.offloaded++
        // what actually entered the window is the preview, not the payload
        r.savedTokens += Math.max(0, tokens - (num(e.preview_tokens) || PREVIEW_FALLBACK_TOKENS))
      }
    }
    if (tool === "tm_dispatch" && ev === "start") {
      stats.dispatch.starts++
      const cid = String(e.child ?? "")
      if (at && cid && !startAt.has(cid)) startAt.set(cid, at)
      if (at) {
        if (!dFirstAt || at < dFirstAt) dFirstAt = at
        dLastAt = Math.max(dLastAt, at)
      }
    }
    if (tool === "tm_dispatch" && (ev === "idle" || ev === "error")) {
      if (ev === "idle") stats.dispatch.settled++
      else stats.dispatch.failed++
      // The child's OWN duration: the live path writes `ms`, but an event that
      // only says "this child stopped" still pins it from the timestamps — and
      // a failed child that worked for 12 s must not count as free.
      const started = startAt.get(String(e.child ?? ""))
      const dur = num(e.ms) || (at && started && at > started ? at - started : 0)
      stats.dispatch.sumMs += dur
      stats.dispatch.maxMs = Math.max(stats.dispatch.maxMs, dur)
      if (at) dLastAt = Math.max(dLastAt, at)
      // Since tm_dispatch is gone the only starts we ever see are the ones we
      // DERIVE from a settle (`at - ms`) — a host `task` child we collect has
      // no dispatch line, but its own duration says when it began. Without
      // this the overlap row would read "—" forever and the throughput claim
      // would lose its number.  A real start line always wins over the
      // derivation (older trajectories recorded both, and it is the truth).
      if (at && dur > 0 && started === undefined) {
        const childStart = at - dur
        if (!dFirstAt || childStart < dFirstAt) dFirstAt = childStart
      }
    }
    if (tool === "tm_dispatch" && ev === "adopt") stats.dispatch.adopted++
    if (tool === "tm_dispatch" && ev === "claim_host_task") stats.dispatch.claims++
    if (tool === "tm_dispatch" && ev === "cancel") stats.dispatch.cancelled++
    if (tool === "tm_dispatch" && ev === "wait") {
      // The cost the parallelism claim has to be netted against: every ms the
      // LEAD spent parked inside tm_join is a ms it did no lead work.
      stats.dispatch.waitMs += num(e.waited_ms)
      stats.dispatch.waits++
      if (e.repeat === true) stats.dispatch.repeatWaits++
    }
    if (ev === "cache_hit") stats.governance.webCacheHits++
    // v1 labelled the row by its tool name `bash`; on v2 the host's own id is
    // `shell`, and the clamp is the same protection either way.
    if ((tool === "bash" || tool === "shell") && e.step_id === "timeout-clamp") {
      stats.governance.clampedTimeouts++
      stats.governance.clampSavedMs += Math.max(0, num(e.from_ms) - num(e.to_ms))
    }
    if (e.degraded === true) stats.governance.offloadDegraded++
  }

  const dispatchWindow = dFirstAt && dLastAt > dFirstAt ? dLastAt - dFirstAt : 0
  stats.dispatch.overlapSavedMs =
    stats.dispatch.settled + stats.dispatch.failed > 1
      ? Math.max(0, stats.dispatch.sumMs - dispatchWindow)
      : 0
  stats.window.runs = runs.size
  stats.window.from = first || undefined
  stats.window.to = last || undefined
  stats.window.wallMs = last > first ? last - first : 0
  stats.tools = [...byTool.values()].sort(
    (a, b) => b.savedTokens - a.savedTokens || b.calls - a.calls || a.tool.localeCompare(b.tool),
  )
  return stats
}

function secs(ms: number): string {
  return `${(ms / 1000).toFixed(ms >= 10_000 ? 0 : 1)}s`
}

/** Newest-first host lines worth showing.  A run appends several `v2-surface`
 *  snapshots of itself (one at attach, then one whenever the counters move), and
 *  the early ones are legitimately all-zero — showing them buries the line that
 *  says what actually happened, which is how a working native offload read as a
 *  dead tool.  Per (run, step_id) the LAST snapshot supersedes the earlier ones. */
export function bootSnapshots(
  lines: ReadonlyArray<Record<string, unknown>>,
  limit = 5,
): Array<Record<string, unknown>> {
  const last = new Map<string, number>()
  lines.forEach((line, i) => last.set(`${String(line.run_id ?? "?")}|${String(line.step_id ?? "?")}`, i))
  // NEWEST FIRST, by the event's own timestamp — NOT by array position. The window
  // arrives newest-first (`listTrajectoryRuns` is newest-first), so an index sort here
  // selected the OLDEST boots in the window and printed them as the current process,
  // which is exactly the row a user reads after an upgrade or a re-install. A live
  // session caught it: the process that had just restarted was absent from the section
  // and the model invented a "配置 A（较新）" column to explain rows that were stale.
  const timeOf = (i: number): number => {
    const t = Date.parse(String(lines[i]?.ts ?? ""))
    return Number.isFinite(t) ? t : -1
  }
  // Two questions the old code answered with one array sort, in the wrong direction for
  // the second one:
  //  · within one process's run, the LAST write is the informative one (the surface
  //    snapshot is throttled and rewritten as the host surface changes);
  //  · across processes, tm_stats feeds these NEWEST-run-first, so an index sort promoted
  //    the OLDEST boots and the row a user reads after an upgrade was simply absent.
  // So: order by the event's own timestamp when there is one, and keep "last write wins"
  // only as the tie-break for rows that carry no timestamp at all.
  const byNewest = (a: number, b: number): number => {
    const dt = timeOf(b) - timeOf(a)
    return dt !== 0 ? dt : b - a
  }
  const idx = [...last.values()].sort(byNewest)
  // The boot record is the line that answers "which personality ran, and what did
  // it find missing" — and it is also the only carrier of the Team-scope counts.
  // A plain newest-N used to drop it: the probe writes
  // `v2-surface` whenever the host surface changes, so a long session pushed
  // `v2-boot` out of the window and tm_stats quietly stopped showing the two facts
  // the user asked about (a live session searched the output for them and found
  // neither). Reserve the slots for the records that matter, then fill.
  const prio = (i: number) => {
    const s = String(lines[i]?.step_id ?? "")
    return s === "v2-shutdown" ? 1 : s === "v2-boot" || s === "boot" ? 0 : 2
  }
  const ordered = [...idx].sort((a, b) => prio(a) - prio(b) || byNewest(a, b))
  return ordered.slice(0, Math.max(1, limit)).map((i) => lines[i])
}

/** A2: the sentence about roles the editor snapshot did not list — ONE definition,
 *  printed by both places that used to paste "配置里缺角色".  That phrase was a false
 *  assertion: measured on 2.0.20 all eight role files exist and the host runs them
 *  (`--agent team` resolves, child sessions start), while `ctx.agent.transform` hands
 *  the agent set from BEFORE the config directory merged.
 *
 *  "已装" is a PER-ID observation, so the line is built per id.  The first version only
 *  required `agents_resolved_in_request` to be non-empty and then asserted "installed,
 *  snapshot blind" for the WHOLE unseen list — but on a cold 2.0.20 boot the pre-merge
 *  snapshot misses all seven while the request has resolved just `team`, so six roles
 *  nobody had ever observed were written up as a conclusion.  Two strengths, never mixed
 *  inside one sentence; when both sets are non-empty the line says them as two segments:
 *   · unseen AND resolved in a request ⇒ installed, snapshot blind;
 *   · unseen and never resolved anywhere ⇒ this process cannot tell the two apart, so
 *     the segment names the deciding observation (that id appearing in
 *     agents_resolved_in_request) instead of asserting either half;
 *   · a legacy row (pre-A2 build, still inside the window) carrying `agents_missing`
 *     ⇒ printed as what that field actually measured, not as a claim about files. */
export function agentVisibilityLine(line: Record<string, unknown>): string {
  const unseen = String(line.agents_editor_unseen ?? "").trim()
  const resolved = String(line.agents_resolved_in_request ?? "").trim()
  if (unseen) {
    const rounds = String(line.agents_editor_rounds ?? "?")
    const splitIds = (s: string) => s.split(/[,\s;]+/).map((x) => x.trim()).filter(Boolean)
    const resolvedSet = new Set(splitIds(resolved))
    const unseenIds = splitIds(unseen)
    const observed = unseenIds.filter((id) => resolvedSet.has(id))
    const neverObserved = unseenIds.filter((id) => !resolvedSet.has(id))
    const segments: string[] = []
    if (observed.length) {
      segments.push(`editor 快照里看不到 ${observed.join(",")}（transform 观察 ${rounds} 次，那是配置合并前的角色集）——宿主请求里已解析这些 id，所以是已装而看不见，不是文件缺失`)
    }
    if (neverObserved.length) {
      segments.push(`editor 快照里看不到 ${neverObserved.join(",")}（transform 观察 ${rounds} 次），宿主请求里也没出现过这些 id——本进程无法区分两种情况，不写成结论：真没装的判据是宿主连 --agent team 都解析不到（交给安装器），已装而看不见的判据是该 id 出现在本行的 agents_resolved_in_request 里`)
    }
    return segments.join("；")
  }
  const legacy = String(line.agents_missing ?? "").trim()
  return legacy
    ? `旧版行的 editor 未列角色：${legacy}（该字段记的是合并前的 editor 快照，不作为文件缺失的结论）`
    : ""
}

/** A3: where a row's observation counters were read — the shutdown row is the final
 *  total, a surface row a value-in-progress, and the attach-time row has none at all.
 *  Collapsing these is how "0" gets read as "never fired". */
function countersSourceLine(line: Record<string, unknown>): string {
  const at = String(line.counters_at ?? "")
  if (!at) return ""
  const gloss =
    at === "shutdown" ? "终值" : at === "surface" ? "快照进行值" : "未接上（请求层/事件流当时还没注册）"
  return `观察计数器来源=${at}（${gloss}）`
}

/**
 * The optional `computeruse` MCP server, as three states rather than adjectives.
 *
 * This row exists because the failure it reports is SILENT by construction: the
 * deny lives at the request layer, so "our prefix matched nothing" and "the tools
 * were never there" both render as "0 tools".  `computeruse_tools` names what was
 * actually seen (MEASURED 2026-10-30: `computeruse_control_status` on
 * `permission.evaluate`, `computeruse.control_status` inside Code Mode),
 * `computeruse_deny_leak` names the survivors on a role we deny, and
 * `computeruse_absent` separates the four states a "0 tools" request can mean —
 * including the one that used to be a lie: declared AND connected, but delivered
 * through the Code Mode catalog (`declared-off-surface`) is NOT "the server did not
 * register".  Names, never adjectives.
 */
export function computerUseLines(line: Record<string, unknown>): string[] {
  const tools = String(line.computeruse_tools ?? "").trim()
  const offSurface = String(line.computeruse_off_surface ?? "").trim()
  const leak = String(line.computeruse_deny_leak ?? "").trim()
  const absent = String(line.computeruse_absent ?? "").trim()
  if (!tools && !offSurface && !leak && !absent) return []
  const out: string[] = []
  if (leak) {
    out.push(
      `⚠ deny 没匹配上：${leak} —— 被拒角色仍然到达了 MCP 工具（或被拒角色真的跑了起来）。` +
        `插件缺陷，不是用户操作问题：把这串名字连同这一行报上来。`,
    )
  }
  if (tools) {
    out.push(
      `观测到的工具名：${tools.split(" ").filter(Boolean).map((n) => `\`${n}\``).join(" ")}` +
        `（运行时量的，不是假设的）`,
    )
  }
  if (offSurface) {
    out.push(
      `请求表面之外见到的工具名：${offSurface.split(" ").filter(Boolean).map((n) => `\`${n}\``).join(" ")}` +
        `（宿主把 MCP 工具放进 execute 的 Code Mode 目录，所以 \`event.tools\` 里没有它们）`,
    )
  }
  const state =
    absent === "declared-off-surface"
      ? "配置里声明了 `mcp.computeruse`，而且这个进程里确实见到了它的工具名——但 `event.tools` 里一个都没有：这不是「server 没注册」，是宿主把这些工具放在 Code Mode 目录里。所以「请求表面 0 个」永远不能当成 server 没起来。"
      : absent === "declared-not-seen"
        ? "配置里声明了 `mcp.computeruse`，但请求表面 0 个工具、别的通道也一个都没见到 —— server 没注册：多半是装完没重启宿主，或 uv / Python 环境坏了（重跑 `-ComputerUse` 会回滚重装）。"
        : absent === "not-declared"
          ? "配置里没有 `mcp.computeruse`：这台机器没装，或用户拒绝了（安装指导书会把拒绝记下来，所以不会再问第二次）。"
          : absent === "declaration-unread"
            ? "读不到宿主配置，所以「声明了没声明」没有判定 —— 这一格是「没看到」，不是「没有」。"
            : absent === "unobserved"
              ? "还没看到一个装配好的请求表面：这一格是「没观测」，不是「没有工具」。"
              : ""
  if (state) out.push(state)
  if (tools || offSurface) {
    out.push(
      "防线顺序（按能否真正拦住排）：① `permission.evaluate` 按角色拒绝——宿主对 MCP 动作实测会触发；" +
        "② execute 的内层事件（`tool` 就是 MCP 工具名、input 为空）当场拒绝；" +
        "③ execute 外层程序文本扫描——它是文本，拼名字可绕过，绕过时被拒角色那次调用会当场写 `computeruse_bypass` 轨迹行。" +
        "截图是非文本部件，JIT 不过它（`v2-offload` 只治理文本）。",
    )
  }
  return out
}

/**
 * The host's own namespaced built-in tools (`automation_*` / `opencode_*` on 2.4.x),
 * as OBSERVED / REFUSED / UNOBSERVED rather than adjectives.
 *
 * This section exists because the honest answer to "is the lead the only one who can
 * schedule a cron job?" is a measurement, not a rule we wrote: the roster lives in
 * `src/host/v2-hostns-gate.ts`, and what happened to it lives on these rows.  A
 * `hostns_seen: 0` is NOT "nothing to refuse" — it is either "nobody called one" or
 * "this host stopped raising the inner event", and only `probe_executed` tells them
 * apart, so the line says which of the two it can prove.
 */
export function hostNamespaceLines(line: Record<string, unknown>): string[] {
  if (line.hostns_seen === undefined) return []
  const seen = Number(line.hostns_seen ?? 0)
  const read = Number(line.hostns_read ?? 0)
  const lead = Number(line.hostns_lead ?? 0)
  const refused = Number(line.hostns_refused ?? 0)
  const afterDenied = Number(line.hostns_after_denied ?? 0)
  const afterUnrefused = Number(line.hostns_after_unrefused ?? 0)
  const foreign = Number(line.hostns_foreign_skipped ?? 0)
  const unknownScope = Number(line.hostns_unknown_skipped ?? 0)
  const noAgent = Number(line.hostns_no_agent_skipped ?? 0)
  const threw = Number(line.hostns_threw ?? 0)
  const threwBefore = Number(line.hostns_threw_before ?? 0)
  const threwAfter = Number(line.hostns_threw_after ?? 0)
  const observed = String(line.hostns_observed ?? "").trim()
  const out: string[] = []
  if (line.hostns_disabled === true) {
    // The user's exit, said FIRST: `hostns_seen` can only be 0 when the gate never
    // registered, and the sentence below would then report "nobody called one" from a
    // counter that cannot move.  Not a seam failure, not a block, not an absence of calls.
    out.push(
      "宿主命名空间门禁（`automation_*` / `opencode_*`）本进程未注册：`hostNamespaceGate: \"off\"`（用户配置的出口，不是缝故障，也不是「没调用」或「已拦住」；R6 与网络地址红线不受影响）。",
    )
    return out
  }
  if (!seen) {
    out.push(
      `宿主命名空间门禁（\`automation_*\` / \`opencode_*\`）本进程 0 次命中：这一格是「没观测到调用」，不是「已拦住」。` +
        `同一行的 \`probe_executed\` 里有没有这些名字才是判据——有名字而这里为 0，说明宿主不再为它们发内层事件，规则就落空了。` +
        `（本层注册在探针之后，被拦下的名字同样会进 \`probe_executed\`，所以「被我们拦了」与「没人看见」是两个分得开的状态。）`,
    )
  } else {
    out.push(
      `观测到的名字：${observed.split(" ").filter(Boolean).map((n) => `\`${n}\``).join(" ")}` +
        ` · 只读放行 ${read} · lead 放行 ${lead} · 拒绝 ${refused}` +
        (String(line.hostns_refused_roles ?? "").trim() ? `（角色 ${line.hostns_refused_roles}）` : "") +
        (String(line.hostns_refused_tools ?? "").trim() ? `（工具 ${line.hostns_refused_tools}）` : ""),
    )
  }
  if (afterDenied) {
    // THE one leak signal in this family, and it hangs on this number alone:
    // `hostns_after_unrefused` counts the arrivals whose `execute.before` carries NO
    // matching refusal, i.e. the gate's fail-open paths working as designed. Charging
    // those to this sentence would read a design as a defect.
    out.push(
      `⚠ ${afterDenied} 次拒绝有同 id 的 \`execute.after\` 到达：execute.before 的抛出没拦住它（或宿主对被拒调用照旧回报结果）。` +
        `这是插件缺陷线索，不是用户操作问题——把 \`hostns_after_denied\` 行连同工具名一起报上来。`,
    )
  }
  if (afterUnrefused) {
    out.push(
      `\`execute.after\` 另有 ${afterUnrefused} 次到达而 before 没有同 id 的拒绝记录：放行路径，设计内，不是泄漏（判泄漏只看 \`hostns_after_denied\`）。`,
    )
  }
  const note = String(line.hostns_gate_note ?? "").trim()
  if (note) out.push(note)
  const blind = [
    foreign ? `非 Team 会话跳过 ${foreign}（不碰、只计数）` : "",
    unknownScope ? `角色无法归因（scope=unknown）跳过 ${unknownScope}（unknown ≠ ours，所以也没碰）` : "",
    noAgent ? `角色无法确定 ${noAgent}（不猜，故不拦）` : "",
    // Which half threw is a different fact: a `before` throw left that call UNJUDGED, an
    // `after` throw only cost an observation of a call that already happened.  `hostns_threw`
    // stays the sum and is printed only when the row predates the split.
    threwBefore ? `before 分析抛异常放行 ${threwBefore}（该次判定没做成）` : "",
    threwAfter ? `after 抛异常 ${threwAfter}（调用已发生，只少一次观测）` : "",
    threw && !threwBefore && !threwAfter ? `分析抛异常放行 ${threw}（这一行没有 before/after 拆分字段）` : "",
  ].filter(Boolean)
  if (blind.length) out.push(`未拦下的原因，逐个计数：${blind.join(" · ")}`)
  out.push(
    "为什么没有具名权限三元组：实测 `automation_*` 从不进 `permission.evaluate`，" +
      "`opencode_*` 两个观测名里只有一个进了（`opencode_list_mcp_events` 进了、`opencode_worktree_list` 没进）——" +
      "对一个宿主不 evaluate 的动作名写 allow/deny 就是声称一个不存在的能力，所以名单只在 execute 层定义一次。" +
      "`generate_image` / `generate_video` / `opencode_session_move` 两个 seam 都没出现过，本层不为未观测的名字设规则。",
  )
  return out
}

/**
 * The nested-CLI refusal at the host's shell-creation seam (`ctx.shell.hook("create.before")`,
 * `src/host/v2-shell-cli-guard.ts`).  Three facts must never collapse into one number:
 *  · `seen: 0` — no Team shell creation was observed (nothing to judge; it is NOT
 *    "blocked zero times", and this layer has no second seam to prove the hook still fires);
 *  · `seen > 0, refused: 0` — the hook is live and simply saw no banned CLI (that IS
 *    "blocked zero times");
 *  · `seam: missing / register-failed / off` — there was nowhere to block (a seam fact or
 *    the user's own exit, never a count).
 * The rule itself is restated here because tm_stats is where an agent looks it up; the
 * roster lives once, in the guard module.
 */
export function nestedCliGuardLines(line: Record<string, unknown>): string[] {
  if (line.cli_guard_seen === undefined && line.cli_guard_seam === undefined) return []
  const seam = String(line.cli_guard_seam ?? "")
  const out: string[] = []
  if (line.cli_guard_disabled === true || seam === "off") {
    out.push(
      "`nestedCliGuard: \"off\"`：本进程未注册会话内 CLI 拦截（用户配置的出口，不是钩子故障，也不是「拦住了 0 次」；管理命令与沙箱 boot 的判定随之不存在）。",
    )
    return out
  }
  if (seam === "missing") {
    out.push(
      "`ctx.shell.hook(\"create.before\")` 不存在：拦截装不上（missing）。这一格不是「拦住了 0 次」——是根本没有地方拦。",
    )
    return out
  }
  if (seam === "register-failed") {
    out.push("`ctx.shell.hook(\"create.before\")` 注册失败（register-failed）：拦截未生效。当故障报，别读成「拦住了 0 次」。")
    return out
  }
  const seen = Number(line.cli_guard_seen ?? 0)
  const refused = Number(line.cli_guard_refused ?? 0)
  const mgmt = Number(line.cli_guard_allowed_management ?? 0)
  const sandbox = Number(line.cli_guard_allowed_sandbox ?? 0)
  if (line.cli_guard_seen !== undefined) {
    if (!seen) {
      out.push(
        "已注册，本进程 0 次观测到 Team 会话的 shell 创建：这一格是「没有输入可判定」——" +
          "既不是「没有会话内 CLI 调用」（本层没有独立判据），也不是「拦住了 0 次」（被拦次数是另一个数）。" +
          "本层也没有第二个 seam 能证明宿主仍会触发 create.before。",
      )
    } else {
      out.push(
        `观测 Team 会话 shell 创建 ${seen} 次 · 拒绝 ${refused} · 管理命令放行 ${mgmt} · 沙箱 boot 放行 ${sandbox} · ` +
          `其余非 CLI 放行 ${Math.max(0, seen - refused - mgmt - sandbox)}`,
      )
    }
    const blind = [
      Number(line.cli_guard_foreign_skipped ?? 0)
        ? `非 Team 会话跳过 ${Number(line.cli_guard_foreign_skipped)}（不碰、只计数）`
        : "",
      Number(line.cli_guard_unknown_skipped ?? 0)
        ? `角色无法归因（scope=unknown）跳过 ${Number(line.cli_guard_unknown_skipped)}（unknown ≠ ours）`
        : "",
      Number(line.cli_guard_no_agent_skipped ?? 0)
        ? `角色无法确定 ${Number(line.cli_guard_no_agent_skipped)}（不猜，故不拦）`
        : "",
      Number(line.cli_guard_threw ?? 0) ? `分析抛异常放行 ${Number(line.cli_guard_threw)}（该次判定没做成）` : "",
      Number(line.cli_guard_row_failed ?? 0)
        ? `⚠ ${Number(line.cli_guard_row_failed)} 行没写进轨迹（「没记下来」不是「没发生」）`
        : "",
    ].filter(Boolean)
    if (blind.length) out.push(`未拦下的原因，逐个计数：${blind.join(" · ")}`)
  }
  const note = String(line.cli_guard_note ?? "").trim()
  if (note) out.push(note)
  out.push(
    "规则：每个命令分段的首个可执行 token（`cmd /c`、`&&`、`;`、`|` 之后的分段同理）basename ∈ " +
      "`opencode` / `opencode-cli` / `claude` / `codex` / `gemini` 即拒绝；放行两条——" +
      "① `opencode plugin add|list|check|update|remove`（管理命令，不建会话；`list` 可带 `--builtin`），" +
      "② 同一条调用同时带 `--standalone` 与 `--model nope/nope`（或 `--model=nope/nope`，文档化零 token 沙箱 boot）。",
  )
  return out
}

/** The host's completion-injection spellings, rendered from the ONE list
 *  (`HOST_COMPLETION_TAGS` in `../task-offload.js`).  This section used to say `<task>`,
 *  a generation this host stopped using, and 2.4.4's `<background-result …>` then read as
 *  "the probe found nothing" — a stale label wearing a measurement's clothes.  The names
 *  are NOT re-listed here. */
const ENVELOPE_TAG_HINT = HOST_COMPLETION_TAGS.map((tag) => `<${tag} …>`).join(" / ")

/** 工具交付 — THREE calibers, THREE source labels (2.4.4 wiring).
 *  `sent` is our own config flag (发出), `observed` is the HOST's `codemode` field on
 *  its execute events (实测, collected by v2-probe, rendered per tool as
 *  direct/catalog/unknown), and `inferred` is the assembled-request surface reading
 *  (推断). An unreadable observed value prints `unknown` — never `direct`, because
 *  "nowhere to read" is not "a measured no" (the same red line as `counters_note`). */
export function toolDeliveryBits(line: Record<string, unknown>): string[] {
  const bits: string[] = []
  // A row from a build that recorded none of these fields renders NOTHING: an absent
  // measurement is not this build's measurement, and narrating it would invent a verdict.
  if (
    line.tools_codemode === undefined &&
    line.delivery === undefined &&
    line.delivery_tools === undefined &&
    line.tools_in_request === undefined
  ) {
    return bits
  }
  const sent = String(line.tools_codemode ?? "").trim()
  if (sent) bits.push(`工具交付·发出(sent)=${sent}（我们发的 options.codemode 标记，不是宿主结果）`)
  const observed = String(line.delivery ?? "").trim()
  const tools = String(line.delivery_tools ?? "").trim()
  const nameless = num(line.delivery_nameless)
  // Nameless execute events are a number of their own (`delivery_nameless`), never a `?`
  // row in the per-tool table — a phantom name would claim a tool that does not exist.
  const namelessClause = nameless ? ` · ${nameless} 次 execute 事件没带工具名（单独计数，不进逐工具表；这也不是「宿主没发事件」）` : ""
  if (observed && observed !== "unobserved") {
    bits.push(`工具交付·宿主投递(observed)=${observed}${tools ? `（逐工具：${tools}；unknown=宿主事件没带 codemode 字段）` : ""}${namelessClause}`)
  } else if (observed === "unobserved") {
    // `unobserved` is the probe's word for 「两个 execute 钩子都没落到东西」 — not a fifth
    // delivery state, so it prints as unknown plus its reason.
    bits.push(`工具交付·宿主投递(observed)=unknown（探针没收到任何带工具名的 execute 事件——是「没有地方去读」，别读成 direct 或 catalog）${namelessClause}`)
  } else {
    bits.push(`工具交付·宿主投递(observed)=unknown（这一行没有宿主 codemode 实测读数——启动行写于任何 execute 事件之前，别读成 direct 或 catalog）${namelessClause}`)
  }
  const inferred = String(line.tools_in_request ?? "").trim()
  if (inferred === "unobserved") bits.push("工具交付·请求内可见(inferred)=unobserved（本进程没见到任何组装请求；三态里这不等于 catalog-only）")
  else if (inferred === "tm-in-request") bits.push("工具交付·请求内可见(inferred)=tm-in-request（组装请求的工具面出现过 tm_* 名——请求面推断，不是宿主声明）")
  else if (inferred) bits.push(`工具交付·请求内可见(inferred)=${inferred}（请求面推断，不是宿主声明）`)
  return bits
}

/** The 2.4.4 transport-seam section, read off the newest row that carries the fields
 *  — same one-section-from-one-row rule as the computer-use and hostns sections (the
 *  same fact repeated on every boot row is noise; the newest row describes now). */
export function httpObservationLines(line: Record<string, unknown>): string[] {
  if (line.http_hook_registered === undefined) return []
  if (!line.http_hook_registered) {
    const reason = String(line.http_register_error ?? "").trim()
    return [
      reason
        ? `没接上：宿主拒绝了注册或注册直接抛出（宿主给出的读数：${reason}）——传输层证据缺席记在能力行 missing，不影响其余治理层`
        : line.http_seam_present
          ? "没接上：session 域有 hook() 但注册未落定或被拒——判据是能力行与 http_register_error"
          : "没接上：这个宿主的 session 域没有 hook()（2.4.4 之前的宿主停在这里）——能力行=missing，别读成「没有模型请求」",
    ]
  }
  const fired = Number(line.http_hook_fired ?? 0)
  if (!fired) {
    // 「本窗口」, not 「本进程」: this row is a reading off the trajectory window tm_stats can
    // see, and a 0 here only says no row in it recorded a firing.
    return ["已注册，本窗口内 0 次触发：宿主还没把一次模型 HTTP 请求经过插件。0 是「没等到」，不是「缝坏了」，也不是「没有请求」——能力行给的是 not-seen"]
  }
  const keys = String(line.http_event_keys ?? "").trim()
  const bits = [
    `触发 ${fired} 次（去重；同事件重放跳过 ${line.http_replays_skipped ?? 0}）`,
    `作用域 ours=${line.http_scoped_ours ?? 0} · foreign=${line.http_scoped_foreign ?? 0}（只计数，一次副作用都不产生）· unknown=${line.http_scoped_unknown ?? 0}（unknown ≠ ours）`,
    `带 sessionID ${line.http_has_session_field ?? 0}/${line.http_scoped_ours ?? 0} 次`,
    `宿主先写 response ${line.http_response_initially_set ?? 0} 次（本层从不写 event.response，这条是基线证据）`,
  ]
  if (Number(line.http_shape_mismatch)) bits.push(`非对象事件 ${line.http_shape_mismatch} 次（形状信号）`)
  if (Number(line.http_threw)) bits.push(`⚠ 观测内异常放行 ${line.http_threw} 次`)
  if (keys) bits.push(`键名计数（只名字，无值）：${keys}`)
  return [`传输层观测（只读，无接管）：${bits.join(" · ")}`]
}

/** The computeruse MCP auto-update rows (`event: "mcp_auto"`, step `v2-mcp`).
 *
 *  One bullet per row — a window can carry one per plugin boot, and each boot's
 *  verdict is its own fact.  The empty case is a SENTENCE, never a zero: the
 *  causes the old sentence listed (mcpAuto=off / no ctx.mcp / already-checked)
 *  each EMIT their own row, so they can never produce an empty window — the real
 *  reasons are the three this sentence now names. */
export function mcpAutoLines(rows: readonly Record<string, unknown>[]): string[] {
  if (!rows.length) {
    return ["本窗口没有 mcp_auto 行 —— 可能的原因：旧构建没有此功能（从未写行）、轨迹写入失败、或行落在统计窗口边界之外；不是「检测过且无变化」"]
  }
  return rows.map((l) => {
    const reason = String(l.reason ?? "?")
    const local = String(l.found_local ?? "") || "—"
    const remote = String(l.found_remote ?? "") || "—"
    const from = String(l.from_version ?? "") || "—"
    const to = String(l.to_version ?? "") || "—"
    // switched means the config was WRITTEN — whether the running process
    // actually turned over is a separate fact the row carries (reload_failed /
    // the no-seam error).  Printing "set+reload 各一次" for either would
    // overstate what happened.
    const errText = String(l.error ?? "")
    const switchedNote = !l.switched
      ? "未切换"
      : l.reload_failed
        ? "配置已写入（reload 失败，待重启生效）"
        : errText.includes("no mcp.reload seam")
          ? "配置已写入（无 reload 缝，待重启）"
          : "已切换（set+reload 各一次）"
    const bits = [
      `${String(l.server ?? "?")}: ${reason}`,
      `本地最新 ${local}`,
      `远端最新 ${remote}`,
      `${from} → ${to}`,
      switchedNote,
    ]
    if (reason === "updated") bits.push("哈希校验通过")
    else if (reason === "hash-mismatch") bits.push("⚠ 哈希校验未通过（保留原条目）")
    if (l.threw) bits.push("⚠ 检测内异常（保留原条目）")
    if (l.error) bits.push(String(l.error))
    return bits.join(" · ")
  })
}

/** The sub-agent cap's EXCLUDED running rows, appended to its own line.
 *
 *  Why this exists: the running side of the cap used to count forever, so a row the
 *  host never settles (an adopted row, an envelope never read) locked every dispatch
 *  once the ceiling was reached.  The rows are now excluded — and an exclusion that is
 *  not printed is an under-count nobody can see, i.e. the ceiling quietly behaving
 *  looser than the number in the config file. */
function capExcludedLine(line: Record<string, unknown>): string {
  const stale = Number(line.subagent_cap_running_stale ?? 0)
  const adopted = Number(line.subagent_cap_running_adopted ?? 0)
  if (!stale && !adopted) return ""
  const bits = [
    stale ? `超窗运行中 ${stale} 个未计入（无结算观察，久等不来）` : "",
    adopted ? `接管行 ${adopted} 个未计入（会话树重建，不是本进程观测）` : "",
  ]
  return ` · 计数排除：${bits.filter(Boolean).join(" · ")}`
}

/** Markdown, in the shapes the host renders fastest (tables, not prose). */
export function renderStats(
  stats: TmStats,
  opts: { runDirs: number; roots: string[]; matrix?: CapabilityRow[]; now?: number },
): string {
  const now = opts.now ?? Date.now()
  const head: string[] = []
  head.push(
    `**口径**：统计自本插件保留的 trajectory（每次插件进程一个 run 目录，TTL 到期即清），` +
      `token 为 CJK 感知估算值，时间来自事件时间戳——是量级，不是账单。`,
  )
  // The observability layer reports on ITSELF here, because the two failure faces are
  // otherwise indistinguishable from a quiet host: `probe_summary_failed` (the probe could not
  // turn its report into a summary — the row was still written, with `unobserved` in the
  // affected fields, see `probe_partial_fields`) and `surface_row_failed` (the whole surface
  // row could only be written in a degraded shape). A NON-zero number means the rows in this
  // window are thinner than they look; it does NOT mean the host stopped calling us, and an
  // absent row is still a different fact from a failed one.
  head.push(
    `观测自身：` +
      `${stats.boot.some((l) => Number(l.probe_summary_failed ?? 0) > 0) ? "⚠ " : ""}` +
      `probe_summary_failed = 汇总构建抛出（该行的相关字段是 unobserved，不是 0 次） · surface_row_failed = 快照行降级写入（只带兜底字段）。两者为 0 才是「本窗口没有降级行」；别把降级行读成「宿主没调用」。`,
  )
  head.push(
    `窗口：${stats.window.runs} 个 run（本次读取 ${opts.runDirs} 个）· ${stats.window.events} 条事件 · ` +
      `墙钟 ${stats.window.wallMs ? secs(stats.window.wallMs) : "—"}（末次事件距今 ${
        stats.window.to ? secs(Math.max(0, now - stats.window.to)) : "—"
      }）`,
  )

  const out: string[] = [head.join("\n")]

  out.push("", "### 令牌经济（卸载 = 没进上下文的部分）", "", "| 工具 | 调用 | 结果 | 卸载 | 原始 token | 省下 token（估算） |", "|---|---:|---:|---:|---:|---:|")
  let savedTotal = 0
  for (const t of stats.tools) {
    savedTotal += t.savedTokens
    out.push(
      `| \`${t.tool}\` | ${t.calls} | ${t.results} | ${t.offloaded} | ${t.tokens.toLocaleString("en-US")} | ${
        t.savedTokens ? t.savedTokens.toLocaleString("en-US") : "—"
      } |`,
    )
  }
  out.push(`| **合计** |  |  |  |  | **${savedTotal.toLocaleString("en-US")}** |`)

  // 缓存命中。 口径先写：各 provider 对 cache.read / cache.write 的定义不同
  // （自动前缀缓存 vs 显式断点），跨 provider 平均出来的百分比没有意义，而这正是
  // 这一行最容易被误读的地方。 没有样本时说的是「没有行」，不是「0%」。
  const c = stats.cache
  out.push(
    "",
    "### 缓存命中（cache.read / (read + write + input)）",
    "",
    "口径：各 provider 对 cache.read / cache.write 的定义不同（自动前缀缓存 vs 显式断点），跨 provider 不可直接比较——这个数字只用于同一会话 / 同一 provider 的前后对比。",
  )
  if (c.samples) {
    const denom = c.read + c.write + c.input
    const rate = denom > 0 ? `${((c.read / denom) * 100).toFixed(1)}%` : "—（三值全 0）"
    out.push(
      "",
      "| 指标 | 值 |",
      "|---|---|",
      `| 命中率 | **${rate}** |`,
      `| 原始值 | cache.read ${c.read.toLocaleString("en-US")} · cache.write ${c.write.toLocaleString("en-US")} · input ${c.input.toLocaleString("en-US")} |`,
      `| 样本 | ${c.samples} 行 \`v2-cache\`${c.unavailable ? ` · 另有 ${c.unavailable} 行 provider 未报 cache（算不出来，未计入）` : ""} |`,
    )
  } else {
    out.push(
      "",
      c.unavailable
        ? `没有 v2-cache 行（不是 0% 命中）—— 本窗口 ${c.unavailable} 行读数里 provider 都没报 cache，命中率算不出来。`
        : "没有 v2-cache 行（不是 0% 命中）—— 本窗口里没有一次请求读到 usage。",
    )
  }

  const d = stats.dispatch
  out.push(
    "",
    "### 并行度（Team 的存在理由）",
    "",
    "| 指标 | 值 |",
    "|---|---|",
    `| 子代理结算 / 失败 / 取消（派活走宿主 task） | ${d.settled} / ${d.failed} / ${d.cancelled}${d.starts ? ` · 旧版 tm_dispatch 派发 ${d.starts}` : ""} |`,
    `| 单个子代理耗时（最长 / 合计=串行代价） | ${d.maxMs ? secs(d.maxMs) : "—"} / ${d.sumMs ? secs(d.sumMs) : "—"} |`,
    `| **重叠省下**（串行 − 实际墙钟） | ${d.overlapSavedMs ? `**${secs(d.overlapSavedMs)}**` : "—（只看到一个子代理，或它们本就串行）"} |`,
    `| 由宿主会话树接管 / 认领宿主 task 子会话 | ${d.adopted} / ${d.claims} |`,
    `| lead 在 tm_join 里干等 | ${d.waitMs ? `${secs(d.waitMs)}（${d.waits} 次等待${d.repeatWaits ? ` · 其中 ${d.repeatWaits} 次是连续等待——等待期间你没有产出` : ""}）` : "—"} |`,
  )

  const b = stats.boot
  if (b.length) {
    out.push("", "### 启动与人格（哪一半在跑、它说自己缺什么）", "")
    for (const line of bootSnapshots(b)) {
      const s = String(line.step_id ?? "?")
      const api = line.api === 2 ? "v2" : line.api === 1 ? "v1" : String(line.api ?? "?")
      // The native-offload counters are rendered here too: they are written on the
      // same snapshot, and a fact that is recorded but never printed is the exact
      // defect this section was added to remove.
      const offBits = [
        line.native_offload_active === undefined ? "" : `原生工具治理 ${line.native_offload_active ? "开" : "关（见上方原因）"}`,
        line.native_seen !== undefined ? `原生调用 ${line.native_seen} 次` : "",
        // #23: the denominator. `原生调用` counts only tools on the governed list,
        // so without these two the sentence "most of Team's calls are JIT-governed"
        // would be measured against a number that already excluded what it might miss.
        line.native_ours !== undefined ? `本会话族共 ${line.native_ours} 次调用` : "",
        line.native_unmatched ? `其中不在治理面 ${line.native_unmatched} 次（没碰，也不算治理过）` : "",
        line.native_offloaded !== undefined ? `卸载 ${line.native_offloaded} 次` : "",
        // P2: the payloads that were deliberately NOT hidden because tm_fetch had
        // just served them.  Printed for the same reason the rest of this block
        // exists — a counter nobody can read is a counter that can rot silently.
        line.native_fetch_passthrough ? `其中 ${line.native_fetch_passthrough} 次是刚取回的载荷直通（不二次隐藏）` : "",
        // Recognised is not the same as rewritten: this is the number that says
        // "we can read this host's envelope format", and its being 0 while
        // sub-agents clearly ran says the opposite.
        // FIX-3 boundary, stated because it is invisible from the counter alone:
        // `parseHostEnvelope` now requires the WHOLE text to be one envelope, so an envelope
        // wrapped in prose is NOT rewritten by `v2-offload` (it prints under
        // `completion_quoted` above). 未重写 = 方向保守：多花 token，不删内容。
        line.native_envelopes !== undefined ? `认出的子代理信封 ${line.native_envelopes} 个` : "",
        line.native_tokens_saved !== undefined && Number(line.native_tokens_saved) > 0 ? `省 ${line.native_tokens_saved} token` : "",
        // Which session seam actually fired, and did the host's completion envelope
        // settle anything. Both counters print even when zero: "the host never fired it"
        // and "we never looked" have to stay distinguishable.
        // FOUR settle readings, four sentences, never merged into one 「没结算」:
        // ① nothing reached us at all (the seam is armed, wait); ② an envelope on the list
        // was recognised (settled, or not yet — look at `state`); ③ a tag carrying `state=`
        // and a `ses_…` id that is NOT on the list (the host renamed again — the silence
        // that shipped the 2.4.4 defect); ④ text that DID arrive and we declined to treat
        // as a delivery, in one of ITS three own buckets, each named separately so a reader
        // knows which next move applies: a roster tag whose attribute quoting the grammar does
        // not accept (`completion_malformed`), an envelope merely QUOTED inside prose
        // (`completion_quoted`), or a part explicitly marked `synthetic:false` whose whole text
        // is an envelope (`completion_typed_refused` — a typed message, never an injection).
        // ① and ④ must never print alike: the first next move is to wait, the second is to
        // check the name list / quoting rules / who wrote the part.
        line.completion_context_fired !== undefined
          ? `完成注入监听：session.context 触发 ${line.completion_context_fired} 次（${line.completion_skipped ?? 0} 次因无待结算子代理而跳过）· 认出信封 ${line.completion_envelopes ?? 0} 个 → 结算 ${line.completion_settled ?? 0} 个` +
            (!Number(line.completion_context_fired)
              ? "（这条缝一次都没响：宿主没把请求历史经过插件，别把 0 当成没有子代理）"
              : Number(line.completion_envelopes ?? 0) > 0
                ? Number(line.completion_settled ?? 0) > 0
                  ? "（名单内的写法认到了，且已结算）"
                  : "（认得信封但一个都没结算——state 还没走到 completed，或正文属于已知的子会话之外；不是「没交付」）"
                : Number(line.completion_unmatched_tag ?? 0) || Number(line.completion_malformed ?? 0) || Number(line.completion_quoted ?? 0) || Number(line.completion_typed_refused ?? 0)
                  ? ""
                  : "（宿主这一轮没有注入完成信封——0 是「没注入」，不是「子代理没交付」）") +
            (Number(line.completion_unmatched_tag ?? 0)
              ? ` · ⚠ 读到 ${line.completion_unmatched_tag} 个带 \`state=\` 与 \`ses_…\` 而不在名单里的标签：宿主可能又改信封名了（名单只在 \`HOST_COMPLETION_TAGS\` 定义一次，本层不改它）——认不出 ≠ 没交付`
              : "") +
            (Number(line.completion_malformed ?? 0)
              ? ` · ⚠ ${line.completion_malformed} 段落在 \`completion_malformed\`：标签名在名单内而属性引号不合本层语法。这是「注入了但我们没认它的语法」，不是「宿主没注入」——下一步查语法规则，等下一次触发不会自己变好`
              : "") +
            (Number(line.completion_quoted ?? 0)
              ? ` · ${line.completion_quoted} 段落在 \`completion_quoted\`：信封被前后说明包着（引用式文本），按引用计数、没当交付，也**没有重写**（方向保守：宁可多花 token，不删用户内容）`
              : "") +
            (Number(line.completion_typed_refused ?? 0)
              ? ` · ${line.completion_typed_refused} 段落在 \`completion_typed_refused\`：part 明确标了 \`synthetic:false\`（打字/非注入来源）而整段就是信封——看到了但故意不当交付，这类文本属于会话本身，重写它会动用户写下的东西。要查的是「谁写了这个 part」，不是「宿主又改了注入格式」`
              : "")
          : "",
      ].filter(Boolean)
      // Each row carries WHEN that process booted and which run it was, because without
      // it a reader cannot tell the current build from an older one in the same window —
      // and the model filling that gap invents an ordering (it did: "配置 A（较新）").
      const stamp = `${String(line.ts ?? "?").slice(0, 16).replace("T", " ")} · run ${String(line.run_id ?? "?").replace(/^r-/, "").slice(0, 15)}`
      if (s === "v2-agents") {
        const vis = agentVisibilityLine(line)
        out.push(
          `- \`${s}\` · ${stamp} · 人格 **${api}** · 默认角色 ${line.agents_default ?? "?"} · 归一化完成${line.agents_unmapped ? ` · 无 v2 对应的动作：${line.agents_unmapped}` : ""}`,
        )
        if (vis) out.push(`  - ${vis}`)
        continue
      }
      // Which BUILD, beside which personality: the boot row carries the plugin
      // package's own version. `unknown` prints as-is (a failed manifest read is a
      // measured fact, not something to hide), and a row written before the field
      // existed says 未记录 instead of silently reading as the current install.
      const ver = typeof line.plugin_version === "string" ? line.plugin_version.trim() : ""
      const versionBit = !ver
        ? "插件版本 未记录"
        : ver === "unknown"
          ? "插件版本 unknown（读或解析包清单失败）"
          : `插件版本 **${ver}**`
      const bits = [
        `人格 **${api}**`,
        versionBit,
        // A3: label WHERE the counters on this row were read. The shutdown row is the
        // final total, a surface row a value-in-progress, and the attach row has none —
        // three different readings of the same absent field, so the row says which.
        countersSourceLine(line),
        line.tools_registered !== undefined ? `工具 ${line.tools_registered}/${line.tools_total}` : "",
        line.tools_v1_only ? `v1 独有 \`${line.tools_v1_only}\`` : "",
        line.request_hooks ? `请求层 ${line.request_hooks} 钩子` : "",
        line.subagent_background ? `子代理 ${line.subagent_background}` : "",
        line.guard_hooks ? `门禁 ${line.guard_hooks} 钩子` : "",
        line.guard_shell_coarse === undefined ? "" : `shell 粗粒度 ask ${line.guard_shell_coarse ? "开" : "关"}`,
        line.agents_default ? `默认角色 ${line.agents_default}` : "",
        line.guard_seen !== undefined ? `门禁看到 ${line.guard_seen} 次评估（${line.guard_actions || "无动作"}）` : "",
        line.guard_shell_matched !== undefined ? `其中 shell 命中分类器 ${line.guard_shell_matched} 次` : "",
        line.subagent_forced !== undefined ? `子代理强制后台 ${line.subagent_forced}/${line.subagent_seen}` : "",
        line.subagent_forced_foreground !== undefined
          ? `子代理强制同步 ${line.subagent_forced_foreground} 次`
          : "",
        line.subagent_refused_nested !== undefined
          ? `子代理拒绝嵌套 ${line.subagent_refused_nested} 次`
          : "",
        line.subagent_no_agent_skipped !== undefined
          ? `子代理无名跳过 ${line.subagent_no_agent_skipped} 次`
          : "",
        line.subagent_threw !== undefined ? `子代理门禁抛错 ${line.subagent_threw} 次` : "",
        line.subagent_cap_limit === undefined || line.subagent_cap_limit === null
          ? ""
          : Number(line.subagent_cap_limit) > 0
            ? `子代理并发上限 ${line.subagent_cap_limit}（拒绝 ${line.subagent_cap_denied ?? 0} 次 · 在飞峰值 ${line.subagent_cap_pending_max ?? 0} · TTL 回收 ${line.subagent_cap_ttl_released ?? 0}${capExcludedLine(line)}）`
            : `子代理并发不限（subagentConcurrency=0）`,
        line.tools_removed ? `本轮从请求里删掉：${line.tools_removed}` : "",
        line.note_pushed === undefined ? "" : `黑板注记 ${line.note_pushed ? "已送达" : "未触发"}`,
        // #22: the isolation counts are the proof that "we only touch Team" is a
        // measured property, not a claim. `未判定` is never folded into 我们 — a
        // host that stopped shipping `agent` on its events must show up as a number.
        line.scope_ours !== undefined
          ? `作用域：我们 ${line.scope_ours} · 他人 ${line.scope_foreign} · 未判定 ${line.scope_unknown}`
          : "",
        line.guard_foreign_skipped ? `门禁为非 Team 会话让路 ${line.guard_foreign_skipped} 次` : "",
        // 工具交付, three labelled calibers (sent / observed / inferred) in ONE place —
        // a boot line that printed only the sent flag would claim a delivery mode the
        // host never gave, and a row without the host's `codemode` reading must print
        // unknown, not a default (see `toolDeliveryBits`).
        ...toolDeliveryBits(line),
        line.native_capped !== undefined ? `快照按寻址预算截断 ${line.native_capped} 次（不是卸载：ref 留在上下文里）` : "",
        line.native_report_capped !== undefined ? `报告型输出保留表格截断散文 ${line.native_report_capped} 次（表格整份留下，句柄装全文）` : "",
        // The collect side's own coverage. `seen > 0` with `registered = 0` is the tm_join
        // gap STILL OPEN, and it must not be readable as "no background child ran this
        // process" — that is the exact silence this feature exists to remove.
        line.host_subagent_seen !== undefined
          ? `宿主 subagent 确认 ${line.host_subagent_seen} 次 → tm_join 登记 ${line.host_children_registered ?? 0} 个` +
            // The run id is part of the sentence, not decoration: one CLI invocation boots
            // more than one server process, each with its own counters, and a 0 from the
            // sibling reads as "nothing was dispatched" unless the row says whose it is.
            `（run ${String(line.run_id ?? "?").replace(/^r-/, "").slice(0, 15)}）` +
            (Number(line.host_children_unpaired) > 0 ? `（${line.host_children_unpaired} 个没配到派发行）` : "") +
            (Number(line.host_children_settled_at_once) > 0 ? `；${line.host_children_settled_at_once} 次是同步子代理（结果本身就是正文，无需登记）` : "") +
            (Number(line.host_subagent_seen) > 0 && !Number(line.host_children_registered)
              ? " —— 看到了却一个都没登记：认领没生效，不要读成「这一轮没有后台子代理」"
              : "") +
            // A zero on a non-final row is a moment, not a fact about the run: three CLI
            // runs on 2.0.20 wrote no shutdown row at all, so the surface row is often the
            // only reading there is — and "nothing was dispatched" must never be printed
            // from a snapshot taken before anybody answered.
            (Number(line.host_subagent_seen) === 0 && String(line.counters_at ?? "") !== "shutdown"
              ? " —— 0 且来源不是终值行：只说明写下这一行时本进程没听到 subagent 确认，不说明没有派发"
              : "")
          : "",
        // Did the session-read seam answer? `sessionID` is the shape the host's own code
        // uses; `(none)` after a real lookup attempt means the bridge is wrong again, not
        // that the host lacks the method.
        line.session_get_attempts !== undefined
          ? `会话读取缝：查 ${line.session_get_attempts} 次 → 成功 ${line.session_get_resolved} 次（生效形状 ${line.session_get_shape ?? "(none)"}）` +
            (Number(line.session_context_ok) > 0 ? ` · context 返回 ${line.session_context_ok} 次，键=${line.session_context_keys}` : " · context 未成功") +
            (line.session_get_error ? ` · 最后一次错误：${String(line.session_get_error).slice(0, 90)}` : "")
          : "",
        // #33 — the STOP seam, printed separately from the read seam because the two fail
        // for different reasons and the user's question ("can the lead kill it?") has only
        // this row as an answer. `tried=0` is not evidence the host lacks it, so that case
        // says nobody asked, rather than reading as a defect.
        line.stop_tried !== undefined
          ? `中断缝：试 ${line.stop_tried} 次 → 宿主确认停止 ${line.stop_confirmed ?? 0} · idle no-op ${line.stop_refused ?? 0} · 未回布尔 ${line.stop_unknown ?? 0}` +
            (line.stop_keys ? ` · 键=${line.stop_keys}` : "") +
            (line.stop_error ? ` · 最后一次错误：${String(line.stop_error).slice(0, 90)}` : "") +
            (Number(line.stop_tried) === 0 ? "（本进程没人用过 cancel:true，这一行还证明不了宿主真能停）" : "")
          : "",
      ].filter(Boolean)
      out.push(`- \`${s}\` · ${stamp} · ${bits.join(" · ")}`)
      // The attach-time row says out loud the counters were not wired yet; that note is
      // the only thing standing between a missing `guard_seen` and a reader who takes it
      // for "never fired", so it is printed verbatim and never folded into a 0.
      if (line.counters_note) out.push(`  - ${line.counters_note}`)
      if (line.scope_unknown !== undefined && Number(line.scope_unknown) > 0) {
        out.push(
          `  - 未判定 ${line.scope_unknown} 次：宿主事件里没带 agent。这些调用我们一律没碰（隔离优先于覆盖率），` +
            `所以它们也没被 JIT 治理——不是"治理过了"，是"没资格治理"。`,
        )
      }
      // A2: generic rows (v2-boot / v2-surface / v2-shutdown) go through the SAME
      // three-state definition as the v2-agents row instead of pasting 配置里缺角色 —
      // that phrase was a conclusion about files drawn from a snapshot which is blind
      // before the config directory merges.  A legacy row that only carries
      // `agents_missing` still prints, but as what that field actually measured.
      const genericVis = agentVisibilityLine(line)
      if (genericVis) out.push(`  - ${genericVis}`)
      if (line.tools_missing) out.push(`  - 未出现在宿主表面：${line.tools_missing}`)
      // The probe is the only place the host's own surface is recorded rather than
      // described, so it prints separately: a 60-name tool list would bury the
      // twelve lines above it that say what WE did.
      const probe = [
        line.probe_tool_count !== undefined ? `宿主工具面 ${line.probe_tool_count} 个（含 browser ${line.probe_browser_tools ? String(line.probe_browser_tools).split(" ").filter(Boolean).length : 0} 个）` : "",
        line.probe_agents ? `观测到角色 ${line.probe_agents}` : "",
        line.probe_executed ? `execute.before 见到：${line.probe_executed}` : "",
        line.probe_executed_after ? `execute.after 见到：${line.probe_executed_after}` : "",
        line.probe_evaluations !== undefined ? `permission.evaluate ${line.probe_evaluations} 次（动作：${line.probe_actions || "无"}）` : "",
        line.probe_url_resources !== undefined ? `其中资源里带 URL 的 ${line.probe_url_resources} 次` : "",
        line.probe_ctx_domains ? `ctx 给了：${line.probe_ctx_domains}` : "",
        line.probe_messages !== undefined
          ? `请求里消息数 ${line.probe_messages} · 注入的完成信封 ${line.probe_task_envelopes ?? 0} 个（匹配器认的写法：${ENVELOPE_TAG_HINT}${line.probe_envelope_tags ? ` · 实测 tag：${line.probe_envelope_tags}` : ""}${line.probe_envelope_forms ? ` · 实测 form：${line.probe_envelope_forms}` : ""} · 最长 ${line.probe_max_envelope_chars ?? 0} 字符）`
          : "",
        line.probe_hooks_missing ? `挂不上的钩子：${line.probe_hooks_missing}` : "",
      ].filter(Boolean)
      const allBits = [...offBits, ...probe]
      if (allBits.length) out.push(`  - 原生面与探针 · ${allBits.join(" · ")}`)
      if (line.probe_browser_tools && line.probe_browser_tools !== "") out.push(`  - 原生浏览器工具名：${String(line.probe_browser_tools).split(" ").filter(Boolean).map((n) => `\`${n}\``).join(" ")}`)
      if (line.note) out.push(`  - ${line.note}`)
    }
    // The computer-use section reads the newest row that carries the three
    // counters.  It is one section, not one per boot row: the same fact repeated
    // four times is noise, and the newest row is the one that describes now.
    const cuRow = bootSnapshots(b).find(
      (l) => l && (l.computeruse_tools !== undefined || l.computeruse_deny_leak !== undefined || l.computeruse_absent !== undefined),
    )
    const cuLines = cuRow ? computerUseLines(cuRow) : []
    if (cuLines.length) out.push("", "### 计算机使用（可选 MCP · server 名 computeruse）", "", ...cuLines.map((t) => `- ${t}`))
    // The host's own namespaced built-in tools get their own section for the same
    // reason computer-use does: the deny is NOT in the permission table, so nothing
    // else on the page would say whether the rule ever fired.
    const hnRow = bootSnapshots(b).find((l) => l && l.hostns_seen !== undefined)
    const hnLines = hnRow ? hostNamespaceLines(hnRow) : []
    if (hnLines.length) out.push("", "### 宿主命名空间工具（automation_* / opencode_*）", "", ...hnLines.map((t) => `- ${t}`))
    // The nested-CLI refusal gets its own section for the same reason: whether a Team
    // session could still start `opencode` / `claude` is a measurement, and its row must
    // distinguish "nothing to judge" from "blocked zero times" from "nowhere to block".
    // Row pick mirrors the HTTP section: newest row that carries the counters, else the
    // newest row that carries at least the seam verdict (the boot row) — because the boot
    // row deliberately does NOT carry the counters (a `seen:0` there would shadow them).
    const cliRows = bootSnapshots(b).filter(
      (l) => l && (l.cli_guard_seen !== undefined || l.cli_guard_seam !== undefined),
    )
    const cliTs = (l: Record<string, unknown>): number => {
      const t = Date.parse(String(l.ts ?? ""))
      return Number.isFinite(t) ? t : -1
    }
    const cliOrdered = [...cliRows].sort((x, y) => cliTs(y) - cliTs(x))
    const cliRow = cliOrdered.find((l) => l.cli_guard_seen !== undefined) ?? cliOrdered[0]
    const cliLines = cliRow ? nestedCliGuardLines(cliRow) : []
    if (cliLines.length)
      out.push("", "### 会话内 CLI 拦截（宿主 shell create.before）", "", ...cliLines.map((t) => `- ${t}`))
    // The 2.4.4 transport observation gets its own section for the same reason: it is
    // the only place that answers "does this host route model HTTP requests past
    // plugins at all", and the answer must distinguish missing / not-seen / fired.
    // WHICH row it reads is load-bearing (Major 4): `bootSnapshots` ranks `v2-boot` first,
    // and the boot row spreads `httpObserveFields` at a moment when `http_hook_fired` is
    // structurally 0 — a plain `find` therefore could only ever print the not-seen
    // sentence, making the one state it exists to distinguish (「触发了 N 次」) unreachable.
    // Chosen fix: the ROW PICK, not the field split — the boot row has to stay a complete
    // registration verdict, because that is the row that proves a refusal on a host that
    // never fires. Among rows carrying the fields: the NEWEST one that records a firing,
    // else the newest one. Newest-first by `ts` rather than `bootSnapshots`' prio order,
    // so a previous process's count is never printed beside this window's reading.
    const httpRows = bootSnapshots(b).filter((l) => l && l.http_hook_registered !== undefined)
    const httpTs = (l: Record<string, unknown>): number => {
      const t = Date.parse(String(l.ts ?? ""))
      return Number.isFinite(t) ? t : -1
    }
    const httpOrdered = [...httpRows].sort((x, y) => httpTs(y) - httpTs(x))
    const httpRow = httpOrdered.find((l) => Number(l.http_hook_fired) > 0) ?? httpOrdered[0]
    const httpLines = httpRow ? httpObservationLines(httpRow) : []
    if (httpLines.length) out.push("", "### 传输层观测（2.4.4 的模型 HTTP 请求钩子 · 只读，不应答）", "", ...httpLines.map((t) => `- ${t}`))
    // computeruse MCP auto-update gets its own section for the same reason: nobody
    // else on the page answers "did the check run, what did it find, was anything
    // switched" — and "no row" must read as "the check never ran", never as a zero.
    const mcpRows = b.filter((l) => l && (l.event === "mcp_auto" || l.step_id === "v2-mcp"))
    out.push("", "### computeruse MCP 自动更新（mcpAuto）", "", ...mcpAutoLines(mcpRows).map((t) => `- ${t}`))
  }

  const g = stats.governance
  out.push(
    "",
    "### 治理面",
    "",
    "| 指标 | 值 |",
    "|---|---|",
    `| web URL 缓存命中（省下的抓取） | ${g.webCacheHits} |`,
    `| bash 超时夹顶 | ${g.clampedTimeouts} 次 · 省 ${g.clampSavedMs ? secs(g.clampSavedMs) : "—"} |`,
    `| 卸载降级（存储写失败→截断） | ${g.offloadDegraded} |`,
  )

  if (opts.matrix?.length) {
    out.push("", "### 宿主能力矩阵（升级后先看这张表）", "", renderCapabilityMatrix(opts.matrix))
  }
  if (opts.roots.length) {
    out.push("", `数据目录：${opts.roots.map((r) => `\`${r}\``).join(" · ")}`)
  }
  return out.join("\n")
}

/** One row of the current run's offload index (`index.jsonl`). */
export interface OffloadRow {
  ref: string
  /** `<stepId>/<file>.md`, relative to the run's steps dir. */
  file: string
  preview: string
  tokens: number
  expire_at: number
}

export function parseOffloadIndex(text: string): OffloadRow[] {
  const rows: OffloadRow[] = []
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue
    try {
      const e = JSON.parse(line) as OffloadRow
      if (e && typeof e.ref === "string") rows.push(e)
    } catch {
      /* torn tail line */
    }
  }
  return rows
}

/** One governed call, newest-first, for the "what actually came back" recap. */
export interface RecentCall {
  ts: string
  tool: string
  stepId: string
  tokens: number
  offloaded: boolean
  ref?: string
  /** tokens that DID reach the context window (an offloaded call's preview) */
  previewTokens?: number
  /** absolute path of the payload file — the only place a human can read it */
  file?: string
  preview?: string
  /** the preview that rode a NON-offloaded result is the whole result */
}

/** Newest-first over `event:"result"` lines; `index` resolves refs to files. */
export function recentCalls(
  events: readonly TrajEvent[],
  limit: number,
  index: readonly OffloadRow[],
  stepsRoot: string,
): RecentCall[] {
  const byRef = new Map<string, OffloadRow>()
  for (const row of index) byRef.set(row.ref, row)
  const out: RecentCall[] = []
  for (let i = events.length - 1; i >= 0 && out.length < limit; i--) {
    const e = events[i]
    if (!e || e.event !== "result") continue
    const ref = typeof e.ref === "string" ? e.ref : undefined
    const row = ref ? byRef.get(ref) : undefined
    const call: RecentCall = {
      ts: String(e.ts ?? ""),
      tool: String(e.tool ?? "?"),
      stepId: String(e.step_id ?? "?"),
      tokens: num(e.tokens),
      offloaded: e.offloaded === true,
    }
    if (ref) call.ref = ref
    const pt = num(e.preview_tokens)
    if (pt) call.previewTokens = pt
    if (row) {
      call.file = path.join(stepsRoot, row.file)
      call.preview = row.preview.replace(/\s+/g, " ").trim().slice(0, 160)
    }
    out.push(call)
  }
  return out
}

/** The recap the UI cannot give: every card a plugin tool renders is a one-line
 *  row (the desktop's ToolRegistry holds only its own built-in names), so the
 *  payload paths and previews have to be said out loud in the reply. */
export function renderRecent(calls: readonly RecentCall[]): string[] {
  if (!calls.length) return ["", "### 最近调用", "", "（这段时间里没有受治理的工具结果落盘。）"]
  const out: string[] = [
    "",
    "### 最近调用（宿主不给插件工具卡片开详情——全文在下面这些文件里）",
    "",
    "| 时间 | 工具 | step | token | 细节在哪 |",
    "|---|---|---|---:|---|",
  ]
  for (const c of calls) {
    const hhmm = c.ts.length >= 16 ? c.ts.slice(11, 19) : c.ts || "—"
    const detail = !c.offloaded
      ? "结果未超限，全文就在模型上下文里"
      : c.ref
        ? `句柄 \`tm_fetch {ref:"${c.ref}"}\`${c.file ? ` · 文件 \`${c.file}\`` : " · 载荷不在本 run"}（${c.previewTokens ?? "?"} token 预览已进上下文）`
        : "已卸载（本条事件没带句柄）"
    out.push(`| ${hhmm} | \`${c.tool}\` | ${c.stepId} | ${c.tokens.toLocaleString("en-US")} | ${detail} |`)
    if (c.offloaded && c.preview) out.push(`| | | | | 预览：${c.preview} |`)
  }
  return out
}

export interface StatsDeps {
  store: RunStore
  /** Live host-capability matrix (index.ts owns the probe). */
  capabilities?: () => CapabilityRow[]
  /** Injected for tests; defaults to reading the real trajectory store. */
  readEvents?: (runs: readonly RunFile[]) => TrajEvent[]
}

export function buildStatsTool(deps: StatsDeps): ToolDefinition {
  const tool = "tm_stats"
  const readDefault = (runs: readonly RunFile[]): TrajEvent[] => {
    const all: TrajEvent[] = []
    for (const r of runs) {
      try {
        all.push(...parseTrajectoryJsonl(fs.readFileSync(r.file, "utf8")))
      } catch {
        /* one unreadable run must not blank the whole report */
      }
    }
    return all
  }
  return {
    description: `Read the plugin's OWN trajectory back as numbers: what it saved and where it broke.
- The throughput argument in one call — tokens kept out of the context window by offloading, and seconds saved by dispatch overlap (serial cost minus the wall-clock the children actually used), plus governance counts (clamped bash timeouts, web-cache hits, offload degradation).
- It also renders the HOST CAPABILITY MATRIX: every OpenCode surface this plugin leans on, marked 已验证 / 存在未用 / 待观察 / 缺失.  After an OpenCode upgrade, call this FIRST — a missing row names the feature that silently went away.
- { runs: 10 } recent run dirs (default 10, max 50); { capabilities: false } to skip the matrix.  Read-only over files this plugin wrote: no network, no shell, no secrets (the trajectory never records command text or values).
- { recent: 20 } appends a call-by-call recap — the host renders a plugin tool as a one-line card nobody can open, so this is where an offloaded result's handle AND its payload file path are named out loud.  When the user asks "what did that tool actually return", call this and paste the table.`,
    args: {
      runs: { descriptor: "runs: number (optional, how many recent run dirs to read; default 10, max 50)" },
      capabilities: { descriptor: "capabilities: false to omit the host-capability matrix" },
      recent: { descriptor: "recent: number (optional, 1..50 — append a newest-first recap of governed calls with their handle refs and payload paths)" },
    },
    // tm_stats reads the plugin's OWN trajectory files and nothing per-session,
    // so it takes no execute ctx (the other tools' `ctx` is for ask/scope/lead-lock).
    execute: async (rawArgs): Promise<ToolResult> => {
      try {
        const args = (rawArgs ?? {}) as Record<string, unknown>
        const limit = Math.max(1, Math.min(50, Math.round(num(args.runs)) || 10))
        const runs = listTrajectoryRuns(deps.store.trajectoryRoot, limit)
        if (!runs.length) {
          return toToolResult(
            tmError(
              tool,
              "execute",
              `trajectory 目录为空（${deps.store.trajectoryRoot}）——本插件还没跑过任何受治理工具，没有可统计的东西。`,
            ),
          )
        }
        const events = (deps.readEvents ?? readDefault)(runs)
        const stats = summarizeEvents(events)
        const wantMatrix = !(args.capabilities === false || args.capabilities === "false")
        let lines = renderStats(stats, {
          runDirs: runs.length,
          roots: [deps.store.trajectoryRoot],
          matrix: wantMatrix ? (deps.capabilities?.() ?? []) : [],
        })
        const recentLimit = Math.max(0, Math.min(50, Math.round(num(args.recent)) || 0))
        if (recentLimit) {
          let rows: OffloadRow[] = []
          try {
            rows = parseOffloadIndex(fs.readFileSync(deps.store.indexFile(), "utf8"))
          } catch {
            /* no offloads yet — the recap says so rather than failing */
          }
          lines += "\n" + renderRecent(recentCalls(events, recentLimit, rows, deps.store.stepsRoot())).join("\n")
        }
        // Measured on this host: the chat bubble renders GFM tables, but a code fence
        // shows literally and a plugin tool's card is not expandable. So the table is
        // only useful to the user once the agent relays it into its reply UNFENCED.
        // Saying nothing here is how "the renderer is broken" gets blamed on the tool.
        lines += `\n（要把这张表给用户看：写进回复正文，别包进 \`\`\` 围栏——围栏里的表格必然显示原文；`
          + `工具卡片本身不可展开，Markdown 是否渲染我们没测过，所以正文才是你该控制的那一块。）`
        // Deliberately NOT offloaded: the point of this tool is the table the
        // user (or the lead) reads whole; it is bounded by construction (one
        // row per tool, per degraded seam, per capability).
        return toToolResult(lines)
      } catch (err) {
        const e = err as { message?: unknown }
        return toToolResult(tmError(tool, "execute", `tm_stats 失败：${String(e?.message ?? err).slice(0, 160)}`))
      }
    },
  }
}
