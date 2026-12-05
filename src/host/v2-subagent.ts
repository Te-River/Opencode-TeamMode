/**
 * The v2 host's own sub-agents, made collectable by `tm_join` (decision 4, 2026-09-26).
 *
 * What was broken: on v2 every dispatch goes through the host's `subagent` tool (v1's
 * `tm_dispatch` is gone and the plugin forces `background:true`), so the child session
 * was never entered into `tm_join`'s registry.  `tm_join` then answered 没有待收集的派发
 * about work that was running on screen, a wait could never end, and the lead had to
 * re-read the round from the injected message like a person paging through mail.  The
 * event feed added in 1.7.x made this worse in the specific way goal #6 refuses: the
 * dispatcher ignores a session id it has no record of, so a settled child produced
 * silence that read as "nothing to report".
 *
 * Why these two hooks and not a session query: the v2 plugin ctx has no
 * `session.children` and our `ctx.session.get` bridge has never resolved a shape on a
 * live host, so a tree walk is not available.  What IS available is measured, from the
 * user's own desktop session (`docs/research/host-subagent-injection.md`):
 *
 *   execute.before  subagent {agent, background, description, prompt}
 *   execute.after   result.metadata = {sessionID:"ses_…", status:"running", truncated:false}
 *                   result text     "The subagent is working in the background
 *                                    (sessionID: ses_…). You will be notified…"
 *   later, as a message the plugin never sees as a tool result:
 *                   metadata {source:"subagent", childID:"ses_…", agent, state}
 *                   text     the host's completion envelope.  MEASURED spellings so far:
 *                            `<task id=…>` (the v1 personality),
 *                            `<subagent sessionID=… state=… description=…>` (2.0.16–2.3.x),
 *                            `<background-result kind="subagent" sessionID=… state="completed" description=…>`
 *                            (2.4.4, observed verbatim in a live parent session 2026-12-05, and
 *                            the injection a user cancel answers with is `state="interrupted"` —
 *                            a word this layer passes through UNFILTERED, because deciding which
 *                            state settles a row is `tm_join`'s job and nobody else's).
 *                            The list AND the two rules that decide whether a part IS an injection
 *                            — position ("somebody quoting one") and the `synthetic` marker
 *                            ("somebody pasted one") — live in ONE place: HOST_COMPLETION_TAGS /
 *                            hostEnvelopesOf / injectionMarkOf, composed by
 *                            `partInjectionReading` in `src/task-offload.ts`.  An envelope this
 *                            roster does not name is counted (`report.unmatchedTag`), never
 *                            settled; a perfect envelope the record marks `synthetic: false` is
 *                            counted (`report.typedRefused`), never settled.
 *
 * So the before hook supplies who and what-for, the after hook supplies the child's id,
 * and the pairing is per CALLER session — a lead that fires three dispatches in one round
 * gets three pending rows and pairs them oldest-first as the acks come back.
 *
 * The reply BODY is deliberately not promised: it reaches the parent as an injected
 * message, not through this seam, so a registered child reports where its answer comes
 * from instead of pretending we can fetch it.  Claiming to hold a report we never read
 * is the defect this product exists to refuse.
 *
 * Privacy: the trajectory records the child id and the agent name only — never the
 * description or the prompt (R6 binds a diagnostic as much as a guard).
 */

import { hostCompletionHeadOf, malformedCompletionHeadIn, partInjectionReading, SESSION_ID_SRC, unmatchedCompletionTagIn } from "../task-offload.js"
import type { V2Registration } from "./v2-types.js"
import type { TeamScope } from "./v2-scope.js"

/** A dispatch we saw being made, waiting for its ack. */
export interface PendingDispatch {
  agent: string
  label: string
  at: number
  /** The host's own tool-call id (`execute.before` carries `id`), when present.  It is
   *  what makes the pairing survive a replayed `execute.after`: the same call cannot
   *  hand its slot back twice. */
  callId?: string
  /** The cap admission this call took, so its slot can be released BY ID instead of
   *  "the first slot this caller holds" (0 = the cap took no slot, or not paired). */
  admissionId?: number
}

/** What `tm_join` needs to open a row for a child it did not dispatch itself. */
export interface HostChildInput {
  sessionID: string
  parentSessionID: string
  agent: string
  label: string
  /** The cap admission that admitted this dispatch (see PendingDispatch.admissionId). */
  admissionId?: number
}

/** How many unclaimed acks one caller may have in flight before we stop guessing which
 *  `description` belongs to which child.  Past this the child is registered with a
 *  generic label rather than a possibly-wrong one. */
export const PENDING_PER_CALLER = 8

/** Read the dispatch out of the tool input (the host's `execute.before` field is
 *  `input`, and it IS the argument object).  Returns null for anything that is not a
 *  recognisable `subagent` call — a non-object input is left alone, never invented. */
export function pendingDispatchOf(raw: unknown, at: number = Date.now()): PendingDispatch | null {
  if (!raw || typeof raw !== "object") return null
  const a = raw as Record<string, unknown>
  const agent = typeof a.agent === "string" ? a.agent.trim().toLowerCase() : ""
  if (!agent) return null
  const desc = typeof a.description === "string" ? a.description.trim() : ""
  return { agent, label: (desc || "host subagent").slice(0, 40), at }
}

/** The ack sentence's child id, read through `SESSION_ID_SRC` — the ONE session-id grammar this
 *  package has (exported by `src/task-offload.ts`, used by the envelope head reader and by the
 *  background-ack scanner in `src/tm/dispatch.ts`).  A private `ses_[A-Za-z0-9]+` here was the
 *  other half of the underscore-id fork: the envelope settled the child while this reader refused
 *  to name it, so the row never existed to settle. */
const ACK_ID_RE = new RegExp(`sessionID:\\s*(${SESSION_ID_SRC})`)

/** The child's session id, from the two places the host puts it (measured).  A
 *  synchronous child DOES have a `metadata.sessionID` — the host always sets
 *  `{sessionID, status}` — but its `status` is already `completed` and its content IS the
 *  reply, so there is nothing to
 *  collect and null is the correct answer, not a failure. */
export function hostChildIdOf(result: unknown): string | null {
  const r = result as Record<string, unknown> | null | undefined
  if (!r || typeof r !== "object") return null
  const meta = r.metadata as Record<string, unknown> | undefined
  const fromMeta = typeof meta?.sessionID === "string" ? (meta.sessionID as string).trim() : ""
  if (fromMeta) return fromMeta
  // The ack sentence, as a fallback: metadata is the host's own field and the text is
  // what the model reads, so a shape change in one of the two still leaves a path.
  const parts = Array.isArray(r.content) ? (r.content as Array<Record<string, unknown>>) : []
  for (const p of parts) {
    if (typeof p?.text !== "string") continue
    const m = ACK_ID_RE.exec(p.text)
    if (m) return m[1]
  }
  const flat = typeof r.output === "string" ? ACK_ID_RE.exec(r.output) : null
  return flat ? flat[1] : null
}

/** True when the ack says the child is still open — i.e. worth registering.  Read from
 *  the host's own code (2.0.18): the `subagent` result always carries
 *  `metadata:{sessionID, status}`, and a SYNCHRONOUS child arrives with
 *  `status:"completed"` and the body itself, so there is nothing left to collect.  A
 *  `status` we do not recognise registers anyway, because a missed child costs the lead a
 *  whole round while a spurious row only costs a line in a table. */
export function hostChildIsOpen(result: unknown): boolean {
  const meta = (result as { metadata?: { status?: unknown } } | null)?.metadata
  return String(meta?.status ?? "running").toLowerCase() !== "completed"
}

export interface SubagentRegistryReport {
  /** `subagent` calls seen on a Team session */
  seen: number
  /** children actually opened in tm_join's registry */
  registered: number
  /** acks that carried no child id at all */
  noChildId: number
  /** acks that arrived with the child ALREADY completed — a synchronous `subagent` call,
   *  whose result is the body itself, so there is nothing for tm_join to collect */
  settledAtOnce: number
  /** acks that arrived with nothing pending to pair them with */
  unpaired: number
  /** children registered with a generic label because the caller had >PENDING_PER_CALLER
   *  in flight, so pairing would have been a guess */
  labelGuessed: number
  /** `execute.after` events carrying a call id we had already processed — a host that
   *  replays hooks in-process.  Counted because a replay that released a slot would
   *  silently loosen the ceiling. */
  replayed: number
}

export interface V2SubagentRegistry {
  registrations: Promise<V2Registration>[]
  report: SubagentRegistryReport
  active: boolean
}

/** The host's own completion envelope, in every spelling it has used. Returns the child
 *  id and the state the host asserted, or null when the carrier is not an injection it may act on.
 *  Accepts a PART OBJECT (`{text, synthetic}`) or a bare string; both go through
 *  `partInjectionReading` (`src/task-offload.ts`) — the one gate — so the settle side and the body
 *  side can never split their verdict the way two matchers once did.
 *  The tag names are NOT listed here: they come from `HOST_COMPLETION_TAGS` through that gate,
 *  because a second regex in this file is what let 2.4.4's `background-result` go unrecognised —
 *  `completion_envelopes:0` / `completion_settled:0` beside a child that had already finished,
 *  i.e. a settled sub-agent reported as 运行中.
 *  Attribute order, `sessionID` vs `id`, and a present or absent closing tag are all tolerated;
 *  a part that merely QUOTES or paraphrases an envelope is not, and so is a part the record marks
 *  `synthetic: false` — a person pasting the protocol is exactly the case the plan-B third lock
 *  was written against, and it is refused even when the envelope is textually perfect.
 *  A missing marker is NOT a verdict: the position rule alone decides, which is what keeps real
 *  injections settling on a history seam that dropped the field.  `state` is lower-cased here and
 *  NOT filtered — which states settle a row is `tm_join`'s decision, and `settle()` implements
 *  it through `historyStateOf`, the one vocabulary this package has.
 *  A null is not a diagnosis: the scan separates FOUR reasons — `typedRefused` (marked as typed),
 *  `quoted` (a valid head inside prose), `unmatchedTag` (a tag off the roster), `malformedHead`
 *  (a roster tag whose attribute quoting the grammar does not read). */
export function completionFromText(source: unknown): { sessionID: string; state: string } | null {
  const all = partInjectionReading(source).envelopes
  const last = all && all.length ? all[all.length - 1] : null
  // The LAST envelope of a part wins: a child woken and re-injected leaves the older verdict
  // behind it, and "later evidence wins" is the rule the transcript scan already applies.
  return last ? { sessionID: last.sessionID, state: last.state.toLowerCase() } : null
}

/** The text carriers a hook payload holds, kept as the OBJECTS that carry them — the marker
 *  lives next to the text, so flattening to strings would throw away the one field that tells
 *  the host's injection from a user's paste.  Names only are ever reported; the text itself is
 *  read to find an envelope and is not stored. */
function carrierParts(payload: unknown): unknown[] {
  const p = payload as Record<string, unknown> | null | undefined
  if (!p || typeof p !== "object") return []
  const out: unknown[] = []
  const push = (v: unknown) => {
    const rec = v as { text?: unknown } | null | undefined
    if (typeof rec?.text === "string" && rec.text) out.push(rec)
  }
  push(p)
  for (const key of ["parts", "messages"]) {
    const arr = p[key]
    if (!Array.isArray(arr)) continue
    for (const item of arr) {
      const rec = item as Record<string, unknown>
      push(rec)
      // A v2 message is `{info, parts[]}` and a provider message is `{role, content[]}`;
      // the envelope can ride either, and reading only one of them is how this watcher
      // fired on every hook and settled nothing (caught by the suite, not by the host).
      for (const listKey of ["parts", "content"]) {
        const list = rec?.[listKey]
        if (!Array.isArray(list)) continue
        for (const c of list) push(c)
      }
    }
  }
  return out
}

export interface CompletionWatchReport {
  /** times the seam fired on a Team session */
  contextFired: number
  promptFired: number
  /** envelopes recognised */
  seen: number
  /** children actually settled through this path */
  settled: number
  /** scans skipped because nothing was open (the cheap path) */
  skipped: number
  /** parts that contain a roster-tagged envelope but are NOT one (prose quoting or
   *  paraphrasing the wrapper — a lead's own brief carries verbatim samples).  Counted because
   *  refusing to settle on a quotation must not read as "the host never injected": the first
   *  means a report is on its way, the second means nobody is coming. */
  quoted: number
  /** parts that OPEN with a completion-shaped wrapper whose tag is outside
   *  `HOST_COMPLETION_TAGS` (it carries `state=` and a `ses_…` id).  Counted, NEVER settled:
   *  an unknown tag is the fourth rename, and without this field the next one is again a quiet
   *  `seen:0 / settled:0` beside a child the user can see finishing. */
  unmatchedTag: number
  /** parts that open with a tag ON the roster whose attribute syntax this package does not read
   *  (`sessionID='ses_x'`, `state=completed`).  The third refusal, and the one that used to be
   *  invisible: the strict head reader answers null, so it fell outside `quoted` AND outside
   *  `unmatchedTag` and printed as the same zero as "the host injected nothing".  Counted only —
   *  a quoting change tells us the wrapper is unparseable, not how the child ended. */
  malformedHead: number
  /** parts the record marks `synthetic: false` whose text IS a complete envelope — i.e. a person
   *  pasted the protocol into the conversation.  Refused on purpose (the plan-B third lock, pointed
   *  at the settle direction this time), and counted SEPARATELY from `quoted`: "we saw an envelope
   *  and deliberately did not use it" is not the same fact as "the host injected nothing", and the
   *  lead's next move differs — the paste means somebody is testing or quoting the format, while a
   *  zero means a report may still be coming. */
  typedRefused: number
}

/**
 * The settle path for a child the plugin never created (#31, 2026-09-26).
 *
 * A live 2.0.18 round proved the two obvious paths do not work: the host does NOT forward a
 * child session's `session.idle` to a plugin subscriber, and the parent-idle presumption
 * cannot fire mid-turn because the parent is by definition busy while it works. So a
 * background child whose full report had ALREADY been injected stayed 运行中 — goal #6's
 * overstated claim wearing the opposite face.
 *
 * A second round then proved a hook can exist and still be the wrong one: `session.prompt`
 * fired 0 times and `session.model.request` fired 6 but carried no messages at all (the
 * message list is assembled separately from that payload). The seam that DOES carry the
 * parent's history is `session.hook("context")` — the same one the request trim and the
 * probe read, and the one whose `messages` the probe counted at 8 in that round.
 *
 * So: watch `context`, and only when something is actually open. The scan is O(messages)
 * per request, which is a real cost on a long-lived lead session, so an idle registry skips
 * it entirely and the skip is counted — "we did not look because there was nothing to look
 * for" stays distinguishable from "we looked and saw nothing".
 *
 * `session.prompt` is kept registered and counted as well: it costs nothing, and if a future
 * host routes the injection through it, the counter is where we would learn that.
 */
export function applyV2CompletionWatch(
  ctx: unknown,
  deps: {
    /** Settle the named child if this process knows it. Returns false when the id is not
     *  registered (somebody else's session, or already settled) — never an error. */
    settle: (sessionID: string, state: string) => boolean
    /** Anything still open? When this says no, the scan is skipped. */
    hasOpen?: () => boolean
    scope?: TeamScope
  },
): { registrations: Promise<V2Registration>[]; report: CompletionWatchReport; active: boolean } {
  const report: CompletionWatchReport = {
    contextFired: 0,
    promptFired: 0,
    seen: 0,
    settled: 0,
    skipped: 0,
    quoted: 0,
    unmatchedTag: 0,
    malformedHead: 0,
    typedRefused: 0,
  }
  const session = (ctx as { session?: { hook?: unknown } } | null | undefined)?.session
  const hook = session?.hook
  if (typeof hook !== "function") return { registrations: [], report, active: false }
  const reg = hook as (n: string, cb: (e: unknown) => void) => Promise<V2Registration>

  const scan = (which: "context" | "prompt") => (raw: unknown) => {
    try {
      const event = raw as { sessionID?: unknown; agent?: unknown }
      if (deps.scope && deps.scope.count(deps.scope.decide(event)) !== "ours") return
      if (which === "context") report.contextFired++
      else report.promptFired++
      if (deps.hasOpen && !deps.hasOpen()) {
        report.skipped++
        return
      }
      for (const carrier of carrierParts(raw)) {
        // The reading IS the one gate (`partInjectionReading`: marker, then position — see
        // `src/task-offload.ts`), taken first so a typed paste never reaches the settle call at all.
        const reading = partInjectionReading(carrier)
        if (reading.mark === "typed") {
          // The record says a person typed this.  Whether it LOOKS like an envelope is the separate
          // fact worth keeping: a perfect pasted envelope is exactly what the guard exists for,
          // while a typed part with no envelope in it is nobody's business and is not counted.
          if (reading.shaped) report.typedRefused++
          continue
        }
        const c = completionFromText(carrier)
        if (c) {
          report.seen++
          if (deps.settle(c.sessionID, c.state)) report.settled++
          continue
        }
        // Nothing settled.  Which refusal was it?  THREE different facts about the host that used
        // to collapse into one zero: a known tag sitting inside prose is the lead quoting the
        // protocol back (rightly refused); a tag outside the roster is the host having RENAMED its
        // wrapper (a report exists and we cannot read it); a roster tag whose attributes are not
        // double-quoted is the host having changed its QUOTING (the same words may now mean
        // nothing).  All three are counts only — `settle()` is the sole place a state moves a row,
        // and it decides through `historyStateOf`, the one vocabulary.
        if (hostCompletionHeadOf(reading.text)) report.quoted++
        else if (unmatchedCompletionTagIn(reading.text)) report.unmatchedTag++
        else if (malformedCompletionHeadIn(reading.text)) report.malformedHead++
      }
    } catch {
      /* a diagnostic may never block a request */
    }
  }

  return {
    registrations: [reg("context", scan("context")), reg("prompt", scan("prompt"))],
    report,
    active: true,
  }
}

export function applyV2SubagentRegistry(
  ctx: unknown,
  deps: {
    /** Open a row in tm_join's registry.  Returns false when the child is already known
     *  (a plugin reload replays hooks) or the id is the caller's own session. */
    register: (child: HostChildInput) => boolean
    /** A dispatch that produced NO child row still has to give its concurrency
     *  slot back — otherwise the cap counts phantom in-flight work and tightens
     *  itself until the TTL saves it.  `why` says which case it was, and
     *  `admissionId` names the EXACT slot (see `PendingDispatch.admissionId`). */
    onCallEnd?: (callerSessionID: string, why: "no-child" | "settled-at-once" | "unusable-child", admissionId?: number) => void
    /** Pair this call with one of the caller's cap admissions, returning its id.
     *  Called from `execute.before`, i.e. after `permission.evaluate` admitted it. */
    pairAdmission?: (callerSessionID: string) => number
    scope?: TeamScope
    now?: () => number
  },
): V2SubagentRegistry {
  const report: SubagentRegistryReport = { seen: 0, registered: 0, noChildId: 0, settledAtOnce: 0, unpaired: 0, labelGuessed: 0, replayed: 0 }
  const hook = (ctx as { tool?: { hook?: unknown } } | null | undefined)?.tool?.hook
  if (typeof hook !== "function") return { registrations: [], report, active: false }
  const now = deps.now ?? (() => Date.now())
  const pending = new Map<string, PendingDispatch[]>()
  const reg = hook as (n: string, cb: (e: unknown) => void) => Promise<V2Registration>
  // Bounded memory of processed call ids: the host re-runs hooks in-process, and a
  // replayed `execute.after` must not hand back a second slot.
  const seenCalls = new Set<string>()
  const seenOrder: string[] = []

  const ours = (event: { agent?: unknown; sessionID?: unknown }): boolean => {
    if (!deps.scope) return true
    if (deps.scope.count(deps.scope.decide(event)) !== "ours") return false
    deps.scope.learn(event.agent, event.sessionID)
    return true
  }

  const before = reg("execute.before", (raw) => {
    // The host's own field name is `input` — read out of 2.0.18:
    //   e.trigger("tool","execute.before",{tool,sessionID,agent,messageID,id,input:m})
    // Reading `args` here was the live-round failure: the stash silently stayed empty,
    // so every ack arrived unpaired and the child was registered under a generic label
    // instead of the role and task it was dispatched for.
    const event = raw as { tool?: string; sessionID?: unknown; id?: unknown; input?: unknown }
    try {
      if (String(event?.tool ?? "") !== "subagent") return
      if (!ours(event)) return
      const p = pendingDispatchOf(event?.input, now())
      if (!p) return
      const caller = String(event.sessionID ?? "").trim()
      if (!caller) return
      p.callId = typeof event.id === "string" && event.id ? event.id : undefined
      // Pair with the admission this call already took at permission.evaluate, so the
      // release site can name a slot instead of guessing one.
      try {
        p.admissionId = deps.pairAdmission?.(caller) ?? 0
      } catch {
        p.admissionId = 0
      }
      const list = pending.get(caller) ?? []
      list.push(p)
      // Bounded, oldest-first: an unbounded map is how a long-lived lead process grows,
      // and past the cap the pairing stops being a fact.
      if (list.length > PENDING_PER_CALLER) list.splice(0, list.length - PENDING_PER_CALLER)
      pending.set(caller, list)
    } catch {
      /* a diagnostic may never break a dispatch */
    }
  })

  const after = reg("execute.after", (raw) => {
    const event = raw as { tool?: string; sessionID?: unknown; id?: unknown; result?: unknown }
    try {
      if (String(event?.tool ?? "") !== "subagent") return
      if (!ours(event)) return
      const callId = typeof event.id === "string" ? event.id : ""
      if (callId) {
        if (seenCalls.has(callId)) {
          report.replayed++
          return
        }
        seenCalls.add(callId)
        seenOrder.push(callId)
        if (seenOrder.length > PENDING_PER_CALLER * 4) seenCalls.delete(seenOrder.shift() as string)
      }
      report.seen++
      const caller = String(event.sessionID ?? "").trim()
      // Pop the pairing entry ONCE per call, before any branch: every way this call can
      // end has to give its slot back, and the entry carries the admission id.
      const list = pending.get(caller) ?? []
      let idx = callId ? list.findIndex((x) => x.callId === callId) : -1
      if (idx < 0 && list.length) idx = 0
      const p = idx >= 0 ? list.splice(idx, 1)[0] : undefined
      if (list.length) pending.set(caller, list)
      else pending.delete(caller)
      const admissionId = p?.admissionId ?? 0
      const endCall = (why: "no-child" | "settled-at-once" | "unusable-child"): void => {
        try {
          deps.onCallEnd?.(caller, why, admissionId)
        } catch {
          /* a slot release may never break a dispatch */
        }
      }
      const child = hostChildIdOf(event?.result)
      if (!child) {
        report.noChildId++
        endCall("no-child")
        return
      }
      if (!caller || caller === child) {
        // A child whose id IS the caller is unusable as a row — and the CALL still
        // ended, so the slot goes back here.  Returning without releasing (the old
        // behaviour) left it to the TTL on every such ack.
        endCall("unusable-child")
        return
      }
      if (!hostChildIsOpen(event?.result)) {
        report.settledAtOnce++   // a synchronous child: its result IS the reply
        endCall("settled-at-once")
        return
      }
      if (list.length >= PENDING_PER_CALLER) report.labelGuessed++
      if (!p) report.unpaired++
      const opened = deps.register({
        sessionID: child,
        parentSessionID: caller,
        agent: p?.agent ?? "subagent",
        // An unpaired ack still deserves a row: the child exists and the user can see
        // it.  What we do not do is invent a task name for it.
        label: p?.label ?? "宿主子代理（未配到派发）",
        admissionId: admissionId || undefined,
      })
      if (opened) report.registered++
    } catch {
      /* never throw into the host's hook */
    }
  })

  return { registrations: [before, after], report, active: true }
}
