import type { V2Registration } from "./v2-types.js"
import type { TeamScope } from "./v2-scope.js"

/**
 * Host 2.4.4 `session.hook("http.request")` — the OBSERVATION-ONLY layer the ADR
 * of 2026-12-05 (candidate 2) decided on.
 *
 * The changelog says a plugin "can now set event.response to answer model HTTP
 * requests directly". This layer never does. Answering or rewriting the transport
 * would burn the three settled principles the ADR names: the prefix-cache 口径
 * (a rewrite at the HTTP layer is worse than the prune layer 1.9.10 deleted),
 * Team-scope isolation (the seam fires for EVERY session's model request, and the
 * event's scoping fields are undocumented), and retry ownership (the host's own
 * 「尝试 N」 ladder wins; a parallel plugin retry double-bills). What the seam IS
 * worth is evidence: whether it fires at all, what its event actually carries, and
 * whether a session field can be attributed — the three questions a future takeover
 * ADR would need answered. So this file records NAMES, COUNTS and BOOLEANS only.
 *
 * Non-negotiables, each pinned by the delivery harness:
 *  - no assignment to the event anywhere: `event.response` is compared against
 *    undefined and never written; the harness fires a synthetic event carrying a
 *    pre-set `response` and asserts same-reference, same-content after.
 *  - Team-scoped (#22): a `foreign` or `unknown` verdict is counted in its own
 *    bucket and nothing else happens — no key names, no field tallies. `unknown`
 *    is NOT ours.
 *  - the callback never throws into the host: every path sits in a try/catch whose
 *    only effect is `threw++`.
 *  - replay idempotency (the host re-fires hooks in-process, same v2-tail
 *    discipline): an already-seen event object is counted once in
 *    `replaysSkipped`, so `fired` counts distinct events.
 *  - R6 binds diagnostics: header values, bodies, URLs, paths and env never reach
 *    the record — only key NAMES and counts. And a NAME is bounded too (see
 *    `HTTP_KEY_MAX_CHARS`), because nothing guarantees the host puts a short identifier
 *    in a key position: an unbounded name is a leak surface wearing a counter.
 *
 * A registration failure is a host fact, not a crash: `seamPresent` says whether
 * the ctx even has `session.hook`, `registerError` carries the host's own (sliced)
 * message — and is NEVER left empty when the host threw without one, because an empty
 * `registerError` reads as "registration just hasn't settled yet" over a real refusal —
 * and v2.ts turns those into the capability row's `missing` vs `not-seen`
 * distinction — never into a counter that silently stays zero.
 */

export interface HttpObserveReport {
  /** `ctx.session.hook` is a function — the seam could be attempted at all. */
  seamPresent: boolean
  /** `hook("http.request", cb)` RESOLVED. Only true after the host took it. */
  registered: boolean
  /** Rejection/sync-throw message, sliced — names the refusal, carries no payload.
   *  A throw that carries NO message still gets a sentence (`NO_MESSAGE_THROW`), so an
   *  empty string here means "nothing was thrown", never "we could not read it". */
  registerError: string
  /** distinct event objects the callback saw (replays excluded; non-objects excluded). */
  fired: number
  /** an event object the host fired at us TWICE (in-process replay) — counted, not re-tallied. */
  replaysSkipped: number
  /** key NAMES of ours-scoped events, tally per name. Values are never read, and a name
   *  longer than `HTTP_KEY_MAX_CHARS` is stored truncated with an elision marker. */
  eventKeys: Map<string, number>
  /** distinct names beyond `HTTP_KEY_MAX_NAMES` — dropped from the tally, COUNTED here so
   *  "the list is short" and "the list was capped" are not the same reading. */
  eventKeysOverflow: number
  /** ours-scoped events carrying a non-empty `sessionID` string — the scoping question (b). */
  hasSessionField: number
  /** ours-scoped events where `response` was ALREADY set before us. Counted, value untouched. */
  responseInitiallySet: number
  /** the host called us with something that is not a plain object — the shape signal. */
  shapeMismatch: number
  scopedOurs: number
  scopedForeign: number
  scopedUnknown: number
  /** a throw inside our own analysis: swallowed, counted, the host call proceeds. */
  threw: number
}

export interface HttpObserver {
  registrations: V2Registration[]
  report: HttpObserveReport
  /** Exported so a test/harness can drive the callback without a live host. */
  fireEvent: (event: unknown) => void
}

/** Bounding constants for what a key NAME may cost. `registerError` has always sliced to
 *  80; the tally below is the same class of data (text the host wrote) and had no bound at
 *  all, which is the leak surface R6 says a diagnostic does not get. */
const HTTP_KEY_MAX_CHARS = 64
const HTTP_KEY_MAX_NAMES = 32
/** Hard ceiling on the rendered `http_event_keys` field — the trajectory line and every
 *  later context read carry this string, so it is bounded at the source, not at the view. */
const HTTP_KEYS_FIELD_MAX_CHARS = 400
/** What a throw with no message says. Not `""`: an empty `registerError` is the evidence
 *  v2.ts reads as "registration has not settled", and a real refusal would be laundered
 *  into a timing story — the exact overstated claim this package exists to refuse.
 *  Exported because v2.ts prints the same sentence; one definition, not two literals. */
export const NO_MESSAGE_THROW = "宿主抛错且无消息"

export async function applyV2HttpObserve(
  ctx: unknown,
  opts: { scope?: TeamScope } = {},
): Promise<HttpObserver> {
  const report: HttpObserveReport = {
    seamPresent: false,
    registered: false,
    registerError: "",
    fired: 0,
    replaysSkipped: 0,
    eventKeys: new Map<string, number>(),
    eventKeysOverflow: 0,
    hasSessionField: 0,
    responseInitiallySet: 0,
    shapeMismatch: 0,
    scopedOurs: 0,
    scopedForeign: 0,
    scopedUnknown: 0,
    threw: 0,
  }
  const registrations: V2Registration[] = []
  const seenEvents = new WeakSet<object>()

  const fireEvent = (raw: unknown): void => {
    try {
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        // A non-object can carry no scope, so it is counted in the shape bucket only.
        report.shapeMismatch++
        return
      }
      const event = raw as Record<string, unknown>
      if (seenEvents.has(event)) {
        report.replaysSkipped++
        return
      }
      seenEvents.add(event)
      report.fired++
      // Scope first, exactly as every other layer: without a `scope` (test seam)
      // everything is treated as ours; with one, foreign and unknown are counted in
      // their own buckets and NOTHING else is recorded for them.
      const verdict = opts.scope ? opts.scope.count(opts.scope.decide(event)) : "ours"
      if (verdict === "foreign") {
        report.scopedForeign++
        return
      }
      if (verdict === "unknown") {
        report.scopedUnknown++
        return
      }
      report.scopedOurs++
      // Bounded on BOTH axes. A key NAME is host text, and the host does not promise a
      // short identifier in a key position — an unbounded tally is the leak surface R6
      // forbids even in a diagnostic (`registerError` has sliced to 80 all along; this is
      // the same class of data). Over-long names are stored truncated WITH an elision
      // marker, so two different long names cannot silently merge into one inflated count,
      // and names past the cap are counted in `eventKeysOverflow` rather than dropped.
      for (const rawKey of Object.keys(event)) {
        const key = rawKey.length > HTTP_KEY_MAX_CHARS ? `${rawKey.slice(0, HTTP_KEY_MAX_CHARS - 1)}…` : rawKey
        const hit = report.eventKeys.get(key)
        if (hit === undefined && report.eventKeys.size >= HTTP_KEY_MAX_NAMES) {
          report.eventKeysOverflow++
          continue
        }
        report.eventKeys.set(key, (hit ?? 0) + 1)
      }
      if (typeof event.sessionID === "string" && event.sessionID) report.hasSessionField++
      // The presence test reads the property the way the host itself would; there is
      // no write to `event` anywhere in this file — that is the ADR's red line, and
      // the harness asserts reference/content identity across the call.
      if (event.response !== undefined && event.response !== null) report.responseInitiallySet++
    } catch {
      report.threw++
    }
  }

  const sessionDomain = (ctx as { session?: { hook?: unknown } } | null | undefined)?.session
  report.seamPresent = typeof sessionDomain?.hook === "function"
  if (report.seamPresent) {
    try {
      const reg = (await (
        sessionDomain as { hook: (name: string, cb: (e: unknown) => void) => unknown }
      ).hook("http.request", fireEvent)) as V2Registration | undefined
      registrations.push({
        dispose: async () => {
          try {
            await reg?.dispose?.()
          } catch {
            /* a host that already tore down its registry has nothing left to free */
          }
        },
      })
      report.registered = true
    } catch (err) {
      // Never an empty string: `registerError === ""` is the evidence v2.ts reads as
      // "registered, nothing wrong", and a host that throws `new Error()` with no message
      // would then land on the capability row's `declared` wording ("注册尚未落定") — a real
      // refusal rewritten as a timing story. A non-Error throw (`throw undefined`, a bare
      // object) is the same case: `String()` of it would print "undefined"/"[object Object]"
      // and read like a message nobody was given. So: the host's own text when there is
      // text, the marker when there is none.
      const message = (err as { message?: unknown } | null | undefined)?.message
      const text = typeof message === "string" ? message : typeof err === "string" ? err : ""
      report.registerError = (text.trim() || NO_MESSAGE_THROW).slice(0, 80)
    }
  }

  return { registrations, report, fireEvent }
}

/** The `v2-boot` / `v2-surface` / `v2-shutdown` fields, ADR §5 口径. The fields are
 *  written even when the seam is absent: a row that omits them reads as "old build",
 *  not as "this host has no seam", and that distinction is the point of the row.
 *  EXACTLY these thirteen fields ride every row (pinned) — so the two key-name bounds
 *  are folded INTO `http_event_keys` as markers instead of adding a field: the rendered
 *  string states how many names it left out, on both axes. */
export function httpObserveFields(r: HttpObserveReport): Record<string, string | number | boolean> {
  const sorted = [...r.eventKeys.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  const labels: string[] = []
  let used = 0
  let omitted = r.eventKeysOverflow
  for (const [key, count] of sorted) {
    const label = `${key}=${count}`
    if (used + label.length + 1 > HTTP_KEYS_FIELD_MAX_CHARS) {
      omitted += 1
      continue
    }
    used += label.length + 1
    labels.push(label)
  }
  if (omitted) labels.push(`+${omitted} 个键名未列出`)
  return {
    http_hook_registered: r.registered,
    http_seam_present: r.seamPresent,
    http_register_error: r.registerError,
    http_hook_fired: r.fired,
    // Bounded at the source: this string is written to the trajectory and then read into
    // context, so an unbounded one is not a diagnostic, it is a payload.
    http_event_keys: labels.join(" ").slice(0, HTTP_KEYS_FIELD_MAX_CHARS + 64),
    http_has_session_field: r.hasSessionField,
    http_response_initially_set: r.responseInitiallySet,
    http_shape_mismatch: r.shapeMismatch,
    http_scoped_ours: r.scopedOurs,
    http_scoped_foreign: r.scopedForeign,
    http_scoped_unknown: r.scopedUnknown,
    http_replays_skipped: r.replaysSkipped,
    http_threw: r.threw,
  }
}
