/**
 * Plan B — the host's own background sub-agent, with our context governance.
 *
 * WHY THIS FILE EXISTS
 * The built-in `task { background: true }` is the only sub-agent path the
 * desktop can SHOW: its card links to the live child session, and on completion
 * the host wakes the parent by prompting it with a synthetic text part holding
 * the child's FULL reply (`TaskTool.injectBackgroundResult` → `renderOutput` →
 * `ops.prompt({parts:[{type:"text", synthetic:true, text}]})`, read out of the
 * desktop binary). Nothing a plugin returns can ever be that card — the
 * renderer's registry holds only its own tool names.
 *
 * So we take the other half of the deal: the injection is a message arriving at
 * the parent session, and `chat.message` hands plugins that message's `parts`
 * array BEFORE the host persists them (the binary keeps iterating the same
 * `resolvedParts` after the trigger). We swap an oversized body for a preview
 * and a pointer, and the parent gets visibility + wake from the host while the
 * full text stays out of the context window.
 *
 * WHAT THIS MUST NEVER DO
 * Rewrite something the user typed. Three independent locks, all required:
 *   1. `part.synthetic === true` — a typed message is never synthetic;
 *   2. the text must match the host's own `<task id="…" state="completed">`
 *      envelope exactly, `<task_result>` included;
 *   3. the body must exceed the same text-tier offload threshold every other
 *      governed result passes.
 * Miss any one and the part is left byte-for-byte alone: a false negative costs
 * a big message, a false positive silently deletes someone's content.
 *
 * NO DISK WRITE. The full text already lives in the child session — copying it
 * into our store would put the user's most private payload (this is how the
 * feature gets used) on disk for no gain. The pointer says: `tm_join {ids:[…]}`
 * to pull it deliberately, or open the card.
 */

import { buildPreview } from "./tm/preview.js"
import { estimateTokens } from "./tm/config.js"

/** The v1 body nesting (`renderOutput()` wraps the reply in `<task_result>`, and puts the
 *  one-line summary in `<summary>`).  The OPENING tag is NOT matched here: `TASK_ENVELOPE_RE`
 *  below builds it from the one attribute grammar, so an envelope cannot be recognised by one
 *  reader and rejected by another because of a space or an attribute order. */
const RESULT_RE = /<task_result>([\s\S]*)<\/task_result>/
const SUMMARY_RE = /<summary>([\s\S]*?)<\/summary>/

export interface TaskEnvelope {
  /** The child session the host spawned. */
  sessionId: string
  summary: string
  body: string
}

/** Parse the host's completed-task envelope; null when it is anything else.
 *
 *  The shape this recognises is the one v1's `renderOutput()` actually wrote — a `task` tag,
 *  `state="completed"`, and the reply NESTED in `<task_result>`:
 *  `parseTaskEnvelope('<task id="ses_c1" state="completed"><summary>s</summary><task_result>body</task_result></task>')`
 *  → `{sessionId:"ses_c1", summary:"s", body:"body"}` (pinned by test-hosthooks §9 and
 *  test-v2-adapter §7d4; a flat `<task …>x</task>` has no nesting to unwrap, so it falls through
 *  to the raw-body branch of `parseHostEnvelope` instead — recognised, settled, and delivered).
 *
 *  The id class is deliberately WIDER than the head reader's `ses_…` rule: the pinned behaviour
 *  below recognises `id="s"` as an envelope (test-hosthooks §9 logs it as a `passthrough`), and a
 *  child id that is not a session is still the host's own wrapper, not a quotation. */
export function parseTaskEnvelope(text: unknown): TaskEnvelope | null {
  if (typeof text !== "string") return null
  const t = text.trim()
  const env = TASK_ENVELOPE_RE.exec(t)
  if (!env) return null
  const named = attrsNamed(env[1] ?? "")
  if ((named.get("state") ?? "").trim() !== "completed") return null
  const sessionId = (named.get("id") ?? named.get("sessionid") ?? "").trim()
  if (!sessionId) return null
  const inner = env[2] ?? ""
  const res = RESULT_RE.exec(inner)
  if (!res) return null
  // The host joins its envelope lines with "\n", so the captured body carries
  // the wrapper's newlines — they are not part of the reply.
  const body = (res[1] ?? "").trim()
  if (!body) return null
  return {
    sessionId,
    summary: (SUMMARY_RE.exec(inner)?.[1] ?? "").trim(),
    body,
  }
}

/** The replacement: same envelope, same summary, preview + a way to the whole. */
export function renderOffloadedTask(env: TaskEnvelope, preview: string, tokens: number): string {
  return [
    `<task id="${env.sessionId}" state="completed">`,
    ...(env.summary ? [`<summary>${env.summary}</summary>`] : []),
    `<task_result tokens="${tokens}" delivered="preview-only">`,
    preview,
    ``,
    `[TeamMode 上下文治理] 这条后台子任务的完整回复（约 ${tokens} token）没有进入本会话——`,
    `它一个字都没丢，就在子会话 ${env.sessionId} 里。需要时二选一：`,
    `① tm_join { ids: ["${env.sessionId}"] } 取回（可加 includeText:false 只看状态）；`,
    `② 在 UI 里点开这张 task 卡片，直接看那个子会话。`,
    `只要上面这段就够回答的问题，不要为此多花一次往返。`,
    `</task_result>`,
    `</task>`,
  ].join("\n")
}

/* --------------------------------------------------------------------------
 * THE ONE TAG LIST. Three spellings, every one measured rather than inferred:
 *   `task`              the v1 personality's `renderOutput()`:
 *                       `<task id="…" state="completed">…<task_result>…</task_result></task>`
 *                       — the body is NESTED, so it stays parseTaskEnvelope's business.
 *   `subagent`          host 2.0.16–2.3.x, read out of the host's own result mapping
 *                       (read-only; nothing here assumes a doc said it):
 *                       synchronous tool result -> `<subagent sessionID="X" state="completed">{output}</subagent>`
 *                       background completion   -> `<subagent sessionID="X" state="{status}" description="D">{text}</subagent>`
 *   `background-result` host 2.4.4 — the injection a live parent session received
 *                       verbatim on 2026-12-05, attribute order as written by the host:
 *                       `<background-result kind="subagent" sessionID="ses_…" state="completed" description="…">…</background-result>`
 *
 * Nothing else in this package may write its own envelope regex. Two matchers each
 * hard-coding their own tag names is exactly what cost the 2.4.4 round: the history
 * scan (`src/host/v2-subagent.ts`) and this parser both knew only `task`/`subagent`,
 * so `completion_envelopes:0` / `completion_settled:0` / `native_envelopes:0` printed
 * beside a child that had already finished — a zero that read as "nothing was big
 * enough" or "nothing was dispatched" when the truth was "the matcher cannot see this
 * host's format". The fail-loud rule applied to our own telemetry.
 *
 * The OTHER question this file answers alone is "is this text the injection, or somebody
 * quoting one" (`hostEnvelopesOf`): the settle side and the body side used to answer it
 * separately, and a scan that matched mid-prose settled a still-running child on a verbatim
 * sample from the lead's own brief. `unmatchedCompletionTagIn` is the same single-source rule
 * pointed the other way — it counts a wrapper name this roster does not know instead of
 * letting the next rename print as another zero.
 * ------------------------------------------------------------------------ */

/** Single source of truth for the completion-injection tag names. */
export const HOST_COMPLETION_TAGS = ["task", "subagent", "background-result"] as const
export type HostCompletionTag = (typeof HOST_COMPLETION_TAGS)[number]

/** The attribute grammar, written ONCE: double-quoted `k="v"` pairs in ANY order. A quoted
 *  value may contain `>` (`description="a > b"`) because the scan consumes quoted pairs
 *  instead of hunting for the next `>`. Both head readers splice this string — the roster
 *  reader and the roster-agnostic one — so the grammar cannot drift between them.
 *
 *  DOUBLE quotes only, and that boundary is deliberate (pinned by test-v2-adapter §7d4 ③): a
 *  single-quoted or unquoted attribute is refused by EVERY reader in this file at once — head,
 *  injection, whole-string task pattern — so the settle side and the body side can never split
 *  their verdict on it.  The refusal is not invisible either: `malformedCompletionHeadIn` below
 *  recognises that shape and the completion scan counts it (`malformedHead`), which keeps it
 *  distinct from "the host renamed the tag" (`unmatchedTag`), "somebody quoted it in prose"
 *  (`quoted`) and "there was no envelope at all". */
const ATTRS_SRC = '((?:\\s+[A-Za-z_][A-Za-z0-9_-]*="[^"]*")*)'
/** `<tag k="v" …>` for a tag ON the roster. Deliberately NOT anchored: `hostCompletionHeadOf`
 *  answers "is there a head in here, and where" (`start` says which), and the callers decide
 *  whether the position makes it an injection. */
const HEAD_RE = new RegExp(`<(${HOST_COMPLETION_TAGS.join("|")})${ATTRS_SRC}\\s*>`)
/** The SAME grammar for a tag OUTSIDE the roster, anchored at the start of the text: a part
 *  that OPENS with an unknown tag carrying `state=` and a `ses_…` id is a host injection under
 *  a name we do not know. Anchored on purpose — a sample quoted mid-prose is not evidence that
 *  the host renamed anything. */
const ANY_HEAD_RE = new RegExp(`^<([A-Za-z][A-Za-z0-9-]*)${ATTRS_SRC}\\s*>`)
/** ANY_HEAD_RE's sibling for the v1 generation only: the WHOLE string must be one `task`
 *  envelope.  The attribute grammar is spliced from the same source, so attribute ORDER and runs
 *  of whitespace are not a second contract — that is what made this parser recognise a shape the
 *  head reader rejected (and vice versa) whenever the host changed a space.  Only the tag is
 *  pinned here, because only `task` nests its reply in `<task_result>`; the closing tag is
 *  required, since this is the nested-body reader and not a general scanner. */
const TASK_ENVELOPE_RE = new RegExp(`^<task${ATTRS_SRC}\\s*>([\\s\\S]*)</task>$`)
const ATTR_RE = /([A-Za-z_][A-Za-z0-9_-]*)="([^"]*)"/g
/** THE session-id grammar, in ONE place.  The class the host mints is `ses_` + the id alphabet,
 *  which INCLUDES an underscore in the middle (`ses_child_9`, `ses_body_inj` — real titles and
 *  every fixture in this repo use that shape).  It is exported as a SOURCE string because two
 *  readers embed it in a larger pattern (the background-ACK sentence, the ack fallback in
 *  `src/host/v2-subagent.ts`) while the envelope readers need it anchored: a second literal class
 *  is exactly the fork this file exists to kill — an underscore-carrying child settled from its
 *  completion envelope while its ACK was never claimed, because the two regexes disagreed about
 *  what an id is. */
export const SESSION_ID_SRC = "ses_[A-Za-z0-9][A-Za-z0-9_]*"
/** The anchored form of the same source, for validating a value that stands alone. */
const SESSION_ID_RE = new RegExp(`^${SESSION_ID_SRC}$`)

/** The attribute map of a tag head, keys lower-cased: 2.4.4 writes `sessionID`, the v1 `task`
 *  spelling writes `id`, and `State`/`state` must not be two different facts. */
function attrsNamed(attrs: string): Map<string, string> {
  const named = new Map<string, string>()
  for (const a of attrs.matchAll(ATTR_RE)) named.set((a[1] ?? "").toLowerCase(), a[2] ?? "")
  return named
}

export interface HostCompletionHead {
  tag: HostCompletionTag
  /** the child session — the pointer every consumer must carry through a rewrite */
  sessionID: string
  /** the host's own word, NOT lower-cased and NOT filtered: which states settle a row
   *  or may be rewritten is each caller's decision, and both callers predate this file */
  state: string
  description: string
  /** the opening tag's attribute text, verbatim (leading space included) so a rewrite
   *  reproduces the host's wrapper instead of normalising it */
  attrs: string
  /** index just past the opening tag — where the body starts */
  bodyStart: number
  /** index in `text` where the opening tag starts.  0 is necessary but NOT sufficient for
   *  "this text IS the injection": text may still follow the closing tag, which is what
   *  `hostEnvelopesOf` decides — the one predicate every consumer shares. */
  start: number
}

/** Read the FIRST completion-envelope head in `text`. Null when there is no head, when
 *  it carries no `ses_…` id under `sessionID` OR `id`, or when it carries no `state`.
 *  The closing tag is deliberately NOT a match condition: whether the host happened to
 *  close the wrapper is not evidence about the child, and 2.4.4's spelling must not be
 *  judged by a string the older hosts wrote. */
export function hostCompletionHeadOf(text: string): HostCompletionHead | null {
  const m = HEAD_RE.exec(text)
  if (!m) return null
  const named = attrsNamed(m[2] ?? "")
  const sessionID = (named.get("sessionid") ?? named.get("id") ?? "").trim()
  if (!SESSION_ID_RE.test(sessionID)) return null
  const state = (named.get("state") ?? "").trim()
  if (!state) return null
  return {
    tag: m[1] as HostCompletionTag,
    sessionID,
    state,
    description: (named.get("description") ?? "").trim(),
    attrs: m[2] ?? "",
    bodyStart: m.index + m[0].length,
    start: m.index,
  }
}

/** One completion envelope read out of a text that IS the host's injection. */
export interface HostInjection {
  sessionID: string
  /** the host's own word, verbatim: NOT lower-cased and NOT filtered — deciding which state
   *  settles a row is `tm_join`'s job (`historyStateOf`), and rewriting `interrupted` into a
   *  generic failure here would be the same overstatement wearing another face. */
  state: string
  tag: HostCompletionTag
  description: string
  /** the reply text: the nested `<task_result>` body for the v1 `task` spelling, the raw span
   *  otherwise.  When `closed` is false this is the text the wrapper never got to finish —
   *  readable for offload, never acceptable as a delivery (the flag is what says so). */
  body: string
  /** false when the closing tag is missing (a body cut off by a cap). */
  closed: boolean
  /** the opening tag's attributes, verbatim, so a rewrite reproduces the host's wrapper */
  attrs: string
}

/** Every completion envelope in `text`, in the order they appear — or **null** when the text is
 *  not a sequence of envelopes.  That null is the whole point of this function:
 *
 *  POSITION ONLY. It cannot tell the host's injection from a message a person typed that happens
 *  to BE a perfect envelope — that distinction is `partInjectionReading`'s marker gate, and every
 *  consumer must go through it rather than calling this directly.
 *
 *  The host injects its envelope as a part of its own, and a part that merely CONTAINS one is
 *  somebody quoting one.  A lead's brief carries verbatim samples (`<background-result …
 *  sessionID="ses_…" state="completed" …>`) to explain the protocol; matching inside that prose
 *  settled a still-running child and handed the quotation back as its delivery.  So each span
 *  must start at offset 0 of what is left, and whatever follows a closing tag must be whitespace
 *  or another envelope — nothing else.  Several envelopes in one part stay legal (a child woken
 *  and re-injected produces exactly that, and "the later one wins" is the collect rule the
 *  transcript scan already implements).
 *
 *  An unclosed final wrapper is accepted as the injection's END (a host truncated by a cap is
 *  still the host's own assertion) and reports `closed:false`, so the two consumers can differ
 *  by a flag instead of by a second regex. */
export function hostEnvelopesOf(text: unknown): HostInjection[] | null {
  if (typeof text !== "string") return null
  const out: HostInjection[] = []
  let rest = text.trim()
  for (;;) {
    if (!rest) return out.length ? out : null
    const head = hostCompletionHeadOf(rest)
    if (!head || head.start !== 0) return null
    const close = `</${head.tag}>`
    const end = rest.indexOf(close, head.bodyStart)
    if (end < 0) {
      out.push({
        sessionID: head.sessionID,
        state: head.state,
        tag: head.tag,
        description: head.description,
        body: rest.slice(head.bodyStart).trim(),
        closed: false,
        attrs: head.attrs,
      })
      return out
    }
    // The v1 `task` spelling nests the reply in `<task_result>`; that shape belongs to
    // `parseTaskEnvelope` (the one parser), so ask it instead of re-deriving the nesting.
    const v1 = head.tag === "task" ? parseTaskEnvelope(rest.slice(0, end + close.length)) : null
    out.push({
      sessionID: head.sessionID,
      state: head.state,
      tag: head.tag,
      description: head.description,
      body: (v1 ? v1.body : rest.slice(head.bodyStart, end)).trim(),
      closed: true,
      attrs: head.attrs,
    })
    rest = rest.slice(end + close.length).replace(/^\s+/, "")
  }
}

/** Whether a text part may be read as the host's own injection, from the marker the host (or the
 *  history seam) left on it.  This is the plan-B third lock, in the collect direction: v1's
 *  `createTaskOffload` refuses to rewrite a part unless `part.synthetic === true` ("a typed
 *  message is never synthetic"), and a settle that accepts what a person pasted is the same
 *  overstatement facing the other way — the lead would read pasted text as a delivered report.
 *
 *  THREE states, deliberately not two:
 *    · `host`    the part says it is synthetic — the host wrote it;
 *    · `typed`   the part says `synthetic: false` — a person wrote it, refuse even when the
 *                envelope is textually perfect;
 *    · `unknown` the seam carried no such field (a bare string, or a host whose message shape
 *                does not keep it) → the POSITION rule alone decides, which is what keeps real
 *                injections settling on the seams that lost the flag.
 *  A non-boolean value (`"true"`, `0`) is `unknown`, not a verdict: this product does not turn a
 *  type it did not receive into a claim about who typed what. */
export type InjectionMark = "host" | "typed" | "unknown"

/** THE synthetic-marker judgment — the only place in this package that reads `part.synthetic`. */
export function injectionMarkOf(source: unknown): InjectionMark {
  if (typeof source === "string") return "unknown"
  const flag = (source as { synthetic?: unknown } | null | undefined)?.synthetic
  if (flag === true) return "host"
  if (flag === false) return "typed"
  return "unknown"
}

export interface PartInjectionReading {
  mark: InjectionMark
  /** what this part MAY be read as, after the marker gate: null for a `typed` part. */
  envelopes: HostInjection[] | null
  /** the same shape read BEFORE the gate — for COUNTING a refusal, never for acting on it. */
  shaped: HostInjection[] | null
  /** the text the reading was taken from (names/counts only downstream) */
  text: string
}

/** The ONE gate every consumer of a completion envelope goes through: a part (or a bare string)
 *  in, the envelopes it may be acted on plus the reason it was refused if it was not.  The
 *  settle side (`src/host/v2-subagent.ts`) and the body side (`src/tm/dispatch.ts`) call THIS and
 *  nothing else, so a verdict cannot come from the marker on one path and from position on the
 *  other — the split this file's whole existence is against. */
export function partInjectionReading(source: unknown): PartInjectionReading {
  const text = typeof source === "string" ? source : String((source as { text?: unknown } | null | undefined)?.text ?? "")
  const mark = injectionMarkOf(source)
  const shaped = hostEnvelopesOf(text)
  return { mark, shaped, envelopes: mark === "typed" ? null : shaped, text }
}

/** The loose counterpart of `ATTRS_SRC`: the same `k=v` pairs, in ANY quoting.  It exists for ONE
 *  purpose — to tell "a part that LOOKS like the host's envelope but whose attribute syntax this
 *  package does not read" apart from "a part with no envelope in it", so that refusal has a name
 *  instead of printing as the same zero. */
const LOOSE_PAIR_SRC = '[A-Za-z_][A-Za-z0-9_-]*\\s*=\\s*(?:"[^"]*"|\'[^\']*\'|[^\\s"\'>]+)'
const MALFORMED_HEAD_RE = new RegExp(`^<(${HOST_COMPLETION_TAGS.join("|")})(?:\\s+${LOOSE_PAIR_SRC})*\\s*>`)
const LOOSE_ATTR_RE = new RegExp(`(${LOOSE_PAIR_SRC})`, "g")

/** The name of a ROSTER tag that opens `text` in an attribute syntax the strict grammar refuses
 *  (single-quoted or unquoted values), provided the tag still carries a `ses_…` session id and a
 *  `state`.  Null for anything else — including a part the strict head reader DOES read, which is
 *  the normal case and never a refusal.
 *
 *  Why this is a separate fact from the other two refusals (`src/host/v2-subagent.ts` counts all
 *  three, and they are three different next moves):
 *    · `quoted`       a valid head sits INSIDE prose → somebody is repeating the protocol;
 *    · `unmatchedTag` the part opens with a tag NOT on `HOST_COMPLETION_TAGS` → the host renamed;
 *    · `malformed`    the part opens with a ROSTER tag whose attributes we cannot parse → the host
 *                     changed the QUOTING, so the same three words may now mean nothing to us.
 *  Never settled, never a body: an unparseable attribute list tells us nothing about the child.
 *  The id and `state` checks run through the SAME grammar as every other reader (`SESSION_ID_SRC`),
 *  so a shape refused here is refused on the settle side and the body side too — no new fork. */
export function malformedCompletionHeadIn(text: unknown): string | null {
  if (typeof text !== "string") return null
  const t = text.trim()
  if (hostCompletionHeadOf(t)) return null
  const m = MALFORMED_HEAD_RE.exec(t)
  if (!m) return null
  const loose = new Map<string, string>()
  for (const pair of t.matchAll(LOOSE_ATTR_RE)) {
    const raw = pair[1] ?? ""
    const eq = raw.indexOf("=")
    if (eq <= 0) continue
    const value = raw.slice(eq + 1).trim()
    loose.set(raw.slice(0, eq).trim().toLowerCase(), value.length > 1 ? value.replace(/^(['"])([\s\S]*)\1$/, "$2").trim() : value)
  }
  const sessionID = (loose.get("sessionid") ?? loose.get("id") ?? "").trim()
  if (!SESSION_ID_RE.test(sessionID)) return null
  return (loose.get("state") ?? "").trim() ? (m[1] ?? "") : null
}

/** The name of a completion-shaped injection tag that is NOT on `HOST_COMPLETION_TAGS`, or null.
 *  Counting this is the difference between two sentences the lead must not receive as one:
 *  "the host never injected a report" (nothing to wait for) and "the host renamed the wrapper
 *  and we refuse to guess" (a report exists and nobody is reading it). Never settles anything:
 *  an unrecognised tag carries no promise about what its `state` means.  The id rule is the same
 *  `SESSION_ID_RE` the head reader uses, so a rename cannot be recognised by one side and
 *  dismissed as "not a session" by the other. */
export function unmatchedCompletionTagIn(text: unknown): string | null {
  if (typeof text !== "string") return null
  const m = ANY_HEAD_RE.exec(text.trim())
  if (!m) return null
  const tag = m[1] ?? ""
  if (!tag || (HOST_COMPLETION_TAGS as readonly string[]).includes(tag)) return null
  const named = attrsNamed(m[2] ?? "")
  const sessionID = (named.get("sessionid") ?? named.get("id") ?? "").trim()
  if (!SESSION_ID_RE.test(sessionID)) return null
  return (named.get("state") ?? "").trim() ? tag : null
}

export interface HostEnvelope {
  sessionId: string
  state: string
  description: string
  body: string
  /** HOW the body nests, not who wrote it: `v1-task` = taken out of a `<task_result>` wrapper,
   *  `v2-subagent` = the raw span after the head.  The generation lives in `tag` — two values
   *  here is what keeps `probe_envelope_forms` comparable across hosts. */
  form: "v1-task" | "v2-subagent"
  /** the host's own tag name, reproduced verbatim by the rewrite */
  tag: HostCompletionTag
  /** the opening tag's attributes, verbatim, so `kind="subagent"` survives too */
  attrs: string
}

/** Recognise any host spelling.  Returns null for anything else, including an
 *  envelope whose state is not `completed` — an interrupted or failed child has
 *  nothing to offload, and rewriting it would hide why it failed (standing decision:
 *  `state="error"` bodies are never rewritten).
 *
 *  `null` is deliberately NOT a diagnosis: it says only "this is not text I may rewrite".
 *  Why it was refused has three separate names, counted by the completion scan
 *  (`src/host/v2-subagent.ts`) through the readers next to this one — `quoted` (a valid head
 *  sitting inside prose, i.e. the lead repeating the protocol), `unmatchedTag` (a tag outside
 *  `HOST_COMPLETION_TAGS`, i.e. a host rename), `malformedHead` (a roster tag whose attributes
 *  are not double-quoted, i.e. a quoting change).  Folding those three into one zero is what
 *  made the 2.4.4 round read as "nothing was dispatched". */
export function parseHostEnvelope(text: unknown): HostEnvelope | null {
  if (typeof text !== "string") return null
  const t = text.trim()
  const head = hostCompletionHeadOf(t)
  const v1 = parseTaskEnvelope(t)
  if (v1) {
    return {
      sessionId: v1.sessionId,
      state: "completed",
      description: "",
      body: v1.body,
      form: "v1-task",
      tag: "task",
      // parseTaskEnvelope accepts an id the head scanner may reject (`id="s"`), so the
      // attribute text is rebuilt only from what was actually verified.
      attrs: head?.tag === "task" ? head.attrs : ` id="${v1.sessionId}" state="completed"`,
    }
  }
  // What reaches here is a part that IS one envelope and nothing else (`hostEnvelopesOf` is the
  // ONE predicate: the head sits at offset 0 and no prose sits before or after it), which is what
  // keeps a message that merely QUOTES an envelope from having its prose swapped for a preview.
  // Requiring exactly one envelope is deliberate: rewriting a part that carries two would drop
  // one, and a false negative here only costs tokens.  An UNCLOSED wrapper is still offloaded —
  // the text stays retrievable from the child session — the documented divergence from the collect
  // side, carried by `closed`.
  //
  // EVERY roster tag may take this branch, `task` included: a `task` envelope whose reply is not
  // nested in `<task_result>` has a flat body exactly like the v2 spellings, and refusing it here
  // was the "head recognises it, the body side does not" split this file exists to prevent.
  // Sample inputs (all three settle AND deliver AND offload):
  //   parseHostEnvelope('<task id="ses_tk1" state="completed">x</task>')
  //     -> { form:"v2-subagent", tag:"task", body:"x" }                 (flat, no nesting)
  //   parseHostEnvelope('<task id="ses_tk1" state="completed"><task_result>x</task_result></task>')
  //     -> { form:"v1-task",     tag:"task", body:"x" }                 (v1's real shape)
  const all = hostEnvelopesOf(t)
  const inj = all && all.length === 1 ? all[0] : null
  if (!inj || inj.state !== "completed") return null
  if (!inj.body) return null
  return {
    sessionId: inj.sessionID,
    state: inj.state,
    description: inj.description,
    body: inj.body,
    // `form` says how the BODY nests, `tag` says which generation wrote it: keeping the vocabulary
    // at two values is what makes `probe_envelope_forms` comparable across hosts, while
    // `probe_envelope_tags` is where a new spelling shows up first.
    form: "v2-subagent",
    tag: inj.tag,
    attrs: inj.attrs,
  }
}

/** The replacement: SAME tag, SAME attributes, preview + a pointer in place of the
 *  body.  The envelope is what the host and the UI key on, so it is reproduced rather
 *  than replaced by our own object — and the sessionID inside it is the handle the lead
 *  fetches the whole reply back with, which is why the attribute text is verbatim. */
export function renderOffloadedSubagent(env: HostEnvelope, preview: string, tokens: number): string {
  const attrs = env.attrs || ` sessionID="${env.sessionId}" state="${env.state}"`
  return [
    `<${env.tag}${attrs}>`,
    preview,
    ``,
    `[TeamMode 上下文治理] 这条子代理回复的全文（约 ${tokens} token）没有进入本会话——`,
    `一个字都没丢，就在子会话 ${env.sessionId} 里。需要时二选一：`,
    `① tm_join { ids: ["${env.sessionId}"] }；② 在界面里点开这张子代理卡片直接看那个会话。`,
    `只要上面那段预览就够回答的问题，不要为此再花一次往返。`,
    `</${env.tag}>`,
  ].join(`
`)
}

export interface TaskOffloadDeps {
  /** TM_TASK_OFFLOAD — off restores the host's verbatim injection. */
  enabled: boolean
  /** Same text-tier threshold every other governed result obeys. */
  thresholdTokens: number
  previewLines: number
  previewMaxTokens: number
  /** Observability: the hook reports EVERY envelope it recognises, not only
   *  the ones it rewrites. A counter that moves only on a rewrite cannot tell
   *  "the channel is alive and nothing was big enough" apart from "the host
   *  stopped routing injections through chat.message" — and the second case is
   *  exactly what a future OpenCode upgrade would do silently. */
  log?: (event: Record<string, unknown>) => void
}

export function createTaskOffload(deps: TaskOffloadDeps) {
  return (
    input: { sessionID?: string },
    output: { message?: { role?: unknown }; parts?: Array<Record<string, unknown>> },
  ): void => {
    try {
      if (!deps.enabled) return
      // A user-role message is what the injection is; never touch an assistant
      // part, and never touch anything that is not a synthetic text part.
      if (output?.message?.role !== "user") return
      const parts = Array.isArray(output.parts) ? output.parts : []
      for (const part of parts) {
        // The third lock, read through the ONE marker judgment (`injectionMarkOf`): `host` is
        // exactly `synthetic === true`, so a typed message and a message whose seam carried no
        // marker are both left byte-exact, as before — behaviour unchanged, source unified.
        if (!part || part.type !== "text" || injectionMarkOf(part) !== "host") continue
        const env = parseTaskEnvelope(part.text)
        if (!env) continue
        const tokens = estimateTokens(env.body)
        const offload = tokens >= deps.thresholdTokens
        deps.log?.({
          tool: "task_offload",
          step_id: "chat.message",
          event: "envelope",
          action: offload ? "offloaded" : "passthrough",
          session_id: input?.sessionID ?? "",
          child: env.sessionId,
          tokens,
          threshold: deps.thresholdTokens,
        })
        if (!offload) continue
        const preview = buildPreview(env.body, "text", {
          lines: deps.previewLines,
          maxTokens: deps.previewMaxTokens,
        })
        part.text = renderOffloadedTask(env, preview, tokens)
      }
    } catch {
      // A governance hook that throws would eat the message. Fail open, always.
    }
  }
}
