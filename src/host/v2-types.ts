/**
 * Hand-written structural types for the OpenCode v2 plugin surface.
 *
 * We deliberately do NOT import `@opencode/plugin`: it is a separate package
 * from the v1 SDK, and a v2 SDK that becomes a runtime dependency would break
 * the dual-personality export for every v1 user who cannot resolve it.  The
 * shapes below cover only the members this plugin actually touches, and they
 * are transcribed from `@opencode/plugin@2.0.16/dist/promise/*.d.ts` plus two
 * live-host probes (2026-09-25) — the probe is what proves `hook()` returns a
 * disposable registration and that `execute.before` can really deny.
 *
 * Kept intentionally loose (`unknown` where we only pass values through): a
 * type that is wider than the host's never fails a build, and every field we
 * READ is read defensively because the host makes no stability promise.
 */

export interface V2Registration {
  readonly dispose: () => Promise<void>
}

/** `Hooks<Spec>` in the SDK: register by name, get a disposable back. */
export type V2Hooks<Spec> = <Name extends keyof Spec>(
  name: Name,
  callback: (input: Spec[Name]) => Promise<void> | void,
) => Promise<V2Registration>

/** `Transform<Input>` in the SDK: mutate an in-memory editor. */
export type V2Transform<Input> = (
  callback: (input: Input) => void,
) => Promise<V2Registration>

// ---------- tools ----------

export interface V2TextContent {
  type: "text"
  text: string
}

export interface V2FileContent {
  type: "file"
  uri: string
  mime: string
  name?: string
}

export type V2Content = V2TextContent | V2FileContent

/**
 * `Tool.Result`.  A live probe measured the host's own rejection of the v1
 * shape: returning `{output: "<text>"}` with no declared `output` schema came
 * back as "Tool result declared output without an output schema" for all three
 * probe tools — so this plugin's v2 adapters return `content` instead.
 */
export interface V2ToolResult {
  content?: string | ReadonlyArray<V2Content>
  metadata?: Record<string, unknown>
}

export interface V2ToolContext {
  readonly sessionID: string
  readonly agent: string
  readonly messageID?: string
  readonly id?: string
  readonly signal?: AbortSignal
  readonly progress?: (update: unknown) => Promise<void>
}

export interface V2ToolInfo {
  readonly name: string
  readonly description: string
  /** A JSON Schema object; the host also accepts zod/StandardSchema. */
  readonly input: unknown
  readonly execute: (
    args: Record<string, unknown>,
    context: V2ToolContext,
  ) => Promise<V2ToolResult>
  readonly options?: {
    readonly namespace?: string
    readonly permission?: string
    /**
     * Read from the 2.0.16 binary, NOT from the SDK types (which have no such
     * word): host-built tools carry `options:{codemode:false}` and a tool whose
     * codemode is not false is offered only through the Code Mode catalog, where
     * its description is cut to the first line.  This is why a live Team session
     * showed six tools and zero `tm_*` even though registration succeeded.
     */
    readonly codemode?: boolean
  }
}

export interface V2ToolEditor {
  list(): ReadonlyArray<V2ToolInfo & { id?: string }>
  get(id: string): (V2ToolInfo & { id?: string }) | undefined
  add(tool: V2ToolInfo): void
  update?(id: string, update: (tool: V2ToolInfo) => void): void
  remove?(id: string): void
  namespace?(namespace: unknown): void
}

export interface V2ToolExecuteBefore {
  readonly tool: string
  readonly sessionID: string
  readonly agent?: string
  input: unknown
}

export interface V2ToolExecuteAfter {
  readonly tool: string
  readonly sessionID: string
  readonly agent?: string
  readonly status: "completed" | "error"
  readonly result?: unknown
  readonly error?: unknown
}

export interface V2ToolHooks {
  readonly "execute.before": V2ToolExecuteBefore
  readonly "execute.after": V2ToolExecuteAfter
}

export interface V2ToolDomain {
  readonly transform: V2Transform<V2ToolEditor>
  readonly list: () => Promise<ReadonlyArray<V2ToolInfo & { id?: string }>>
  readonly hook: V2Hooks<V2ToolHooks>
  readonly reload?: () => Promise<void>
}

// ---------- agents (config-declared; the plugin may only normalize) ----------

export interface V2PermissionRule {
  readonly action: string
  readonly resource: string
  readonly effect: "allow" | "deny" | "ask"
}

export interface V2AgentInfo {
  id?: string
  name?: string
  description?: string
  /** v2's spelling of v1's `prompt`. */
  system?: string
  mode?: "subagent" | "primary" | "all"
  hidden?: boolean
  color?: string
  permissions?: V2PermissionRule[]
  [key: string]: unknown
}

export interface V2AgentEditor {
  list(): ReadonlyArray<V2AgentInfo>
  get(id: string): V2AgentInfo | undefined
  // `default(id)` is DELETED on purpose: probed on a live 2.1.4 host (2026-10-25),
  // the ctx `agent` domain is `get / list / transform / reload` and
  // `typeof ctx.agent.default === "undefined"`.  On 2.0.16 it existed and was a
  // no-op anyway.  The only mechanism for the default agent is the installer's
  // `default_agent` key in the global opencode.jsonc — do NOT call this.
  update(id: string, update: (agent: V2AgentInfo) => void): void
  remove(id: string): void
}

export interface V2AgentDomain {
  readonly transform: V2Transform<V2AgentEditor>
  readonly list?: () => Promise<ReadonlyArray<V2AgentInfo>>
}

// ---------- permissions ----------

/**
 * `PermissionEvaluation` — `effect` is the mutable decision.  A live probe saw
 * the host itself produce `effect:"ask"` (for an out-of-workspace
 * `external_directory` read) and publish `permission.asked` afterwards, so an
 * `ask` written here is honored by a real dialog.  Observed `action` values:
 * `shell` / `read` / `edit` / `external_directory`, with `resources` carrying
 * the concrete command line or path.
 */
export interface V2PermissionEvaluation {
  readonly sessionID: string
  readonly agent?: string
  readonly action: string
  readonly resources: ReadonlyArray<string>
  readonly metadata?: Record<string, unknown>
  effect: "allow" | "deny" | "ask"
  message?: string
}

export interface V2PermissionDomain {
  readonly hook: V2Hooks<{ evaluate: V2PermissionEvaluation }>
  readonly list?: (input?: unknown) => Promise<unknown>
  readonly get?: (input?: unknown) => Promise<unknown>
  readonly reply?: (input?: unknown) => Promise<unknown>
}

// ---------- session ----------

export interface V2SessionContext {
  readonly agent?: string
  /** The session this request belongs to; absent on the compaction variant only. */
  readonly sessionID?: string
  readonly system: unknown[]
  readonly messages: unknown[]
  readonly tools: Record<string, { description: string; input: unknown }>
  options: Record<string, unknown>
}

/**
 * 2.4.4's `http.request` session-hook event (changelog 2026-12-03, #67635). There is
 * NO shape document — docs/plugins does not list the hook — so every member is
 * optional and the object stays open. The only consumer is the observation layer,
 * and a guessed concrete shape would turn a host field-rename into a build error
 * instead of an observed key-name count. `response` is declared mutable because the
 * changelog makes it settable BY a plugin; this package never assigns it
 * (ADR 2026-12-05 candidate 2: observation only, a takeover needs a new ADR).
 */
export interface V2HttpRequestEvent {
  readonly agent?: string
  readonly sessionID?: string
  response?: unknown
  readonly [key: string]: unknown
}

export interface V2SessionHooks {
  readonly context: V2SessionContext
  readonly compaction: V2SessionContext & { result?: unknown }
  /** New on 2.4.4. Declared so `session.hook("http.request", …)` typechecks; the
   *  registrant is `v2-http-observe.ts` and it only reads key names and counts. */
  readonly "http.request": V2HttpRequestEvent
  /*
   * There is deliberately NO `prompt` point here.  The 2.0.16 binary read that
   * produced this declaration found `.hook("prompt")` ZERO times; that evidence
   * is superseded on 2.4.5, whose OFFICIAL docs say the `prompt` hook exists,
   * is MUTABLE, and fires for REAL user prompts — synthetic messages, shell,
   * compaction and move do NOT fire it (docs read 2026-12-05; this environment
   * has not yet measured it on a live 2.4.5 turn, so the declaration stays out).
   *
   * What v2 actually offers for the injected sub-agent reply is a DURABLE EVENT,
   * `session.synthetic`, whose schema carries `{sessionID, text, description?,
   * metadata?}` — observable through `ctx.event`, never rewritable.  That asymmetry
   * is the real limit on Plan B here: a plugin can measure and account for an
   * oversized child reply, and can keep its child session on the compaction
   * survival list so it stays reachable, but it cannot swap the body before it
   * lands the way v1's `chat.message` allowed.  Anything that reads a `prompt`
   * hook as the v2 answer is wrong — and reading it before a real-turn check
   * would build on a documented-but-unmeasured seam.
   *
   * CORRECTION 2026-10-21: this paragraph is about the HOOK surface, which indeed
   * has no prompt point.  The METHOD surface is richer than we declared — the
   * session domain exposes callable `prompt`/`synthetic`/`wait` and more (probe in
   * V2SessionDomain).  "A plugin has no seam to retry a failed request" was
   * therefore too strong: a plugin cannot INTERCEPT the model's own retry, but it
   * CAN re-drive execution via `session.synthetic({sessionID, text, resume:true})`,
   * and the retry governor's ③ re-drive does exactly that.
   */
}

export interface V2SessionDomain {
  readonly hook: V2Hooks<V2SessionHooks>
  /**
   * Measured on 2.0.23 (zero-token probe): `compact({})` fails with
   * `Missing key at ["sessionID"]` and a bogus id with `Session.NotFoundError`, so the
   * seam is real and its required key is known. The handler behind it is
   * `a.compact({sessionID, id, delivery})` and a duplicate input id surfaces as
   * `Session.CompactionConflictError`.
   *
   * DECLARED, NOT CALLED: 1.7.0 drove this seam from a 75% usage trigger of our own; that
   * automatic compaction was removed in 1.7.1 (the host owns when a session is
   * summarized). The declaration stays because it records what the host offers, and a
   * future layer would otherwise have to re-probe it — but nothing in this package calls
   * it, so there is no admission rule to state here.
   */
  readonly compact?: (input: { sessionID: string; id?: string; delivery?: string }) => Promise<unknown>
  /**
   * Measured 2026-10-21 on host 2.1.2 (zero-token sandbox probe): the plugin ctx session
   * domain really exposes list/create/get/remove/switchAgent/switchModel/prompt/generate/
   * command/compact/synthetic/interrupt/update/move/wait/context — all functions.
   * `synthetic({})` fails with `Missing key at ["sessionID"]` and a bogus id with
   * `Session.NotFoundError`, so the seam dispatches to the session store.  The host's own
   * API text: "Durably admit synthetic session input and schedule execution unless resume
   * is false" — the retry layer's ③ re-drive uses exactly this.  `prompt` exists too and
   * the retry layer deliberately does NOT use it: synthetic input is the designed
   * non-user channel; a plugin writing a user-role message would impersonate the user.
   */
  readonly synthetic?: (input: { sessionID: string; text: string; description?: string; metadata?: Record<string, unknown>; delivery?: string; resume?: boolean }) => Promise<unknown>
  /**
   * Keyed session instructions — `ctx.session.instructions.entry.put/list/remove`,
   * new on host 2.2.0 (ABSENT on 2.1.x, where `ctx.session.instructions` is
   * `undefined`).  The host's own changelog: an entry is "added as a small update at
   * the next step" — it does not break the prompt cache, survives compaction and
   * rewind, and does not start an extra turn.  That is exactly the three properties
   * `dynamicTail` could not get on 2.1.x, which is why `sessionInstructions` prefers
   * this seam and falls back to `event.system` when the domain is missing.
   *
   * Declared from the official route inventory
   * (`/api/experimental/session/{sessionID}/instructions/entries`, experimental) and
   * the zero-token probe of 2.2.0; only `put`/`remove` are required for the seam to
   * count as present — `list` is optional because nothing here depends on it.
   */
  readonly instructions?: V2SessionInstructionsDomain
  readonly prompt?: (input: Record<string, unknown>) => Promise<unknown>
  readonly wait?: (input: { sessionID: string }) => Promise<unknown>
  readonly [key: string]: unknown
}

export interface V2InstructionEntryInfo {
  readonly sessionID?: string
  readonly key: string
  readonly value?: string
  readonly time?: unknown
}

export interface V2SessionInstructionsDomain {
  readonly entry: {
    readonly put: (input: { sessionID: string; key: string; value: string }) => Promise<unknown>
    readonly remove: (input: { sessionID: string; key: string }) => Promise<unknown>
    readonly list?: (input: { sessionID: string }) => Promise<unknown>
  }
}

/**
 * `ctx.model.list({})` measured on 2.0.23: `{location, data: […]}` where an item carries
 * `id, modelID, providerID, name, package, settings, capabilities, variants, time, cost,
 * status, enabled, limit{context,output}`. The `limit.context` is the denominator the
 * desktop's own usage meter reads, so the percent we compute means the same percent.
 */
export interface V2ModelDomain {
  readonly list?: (options: unknown) => Promise<unknown>
  readonly default?: (options?: unknown) => Promise<unknown>
  readonly [key: string]: unknown
}

// ---------- shell / storage / events ----------

export interface V2ShellCreateBefore {
  command: string
  cwd: string
  timeout: number
  shell: string
  env: Record<string, string | undefined>
}

export interface V2ShellDomain {
  readonly hook: V2Hooks<{ "create.before": V2ShellCreateBefore }>
}

export interface V2StorageDomain {
  readonly get: (key: string) => Promise<unknown>
  readonly set: (key: string, value: unknown) => Promise<void>
  readonly remove: (key: string) => Promise<void>
  readonly scan: (options: unknown) => Promise<unknown>
}

export interface V2Event {
  readonly type?: string
  readonly data?: unknown
}

// ---------- mcp (measured on the 2.7.0 sandbox, 2027-01-01) ----------

/**
 * The editor handed to a `ctx.mcp.transform` callback: `{list, get, set, update,
 * remove}`.  `set` + `get` are the reliable pair; `update(name, fn)` was
 * measured NOT to take effect, so nothing in this repo calls it — it stays in
 * the shape because the host hands it to us.  Every member is optional: this
 * is a measurement, not a contract, and a host that drops one must read as
 * absent rather than throw.
 */
export interface MCPEditor {
  readonly list?: () => unknown
  readonly get?: (name: string) => unknown
  readonly set?: (name: string, config: unknown) => unknown
  readonly update?: (name: string, fn: (config: unknown) => unknown) => unknown
  readonly remove?: (name: string) => unknown
  readonly [key: string]: unknown
}

/**
 * `ctx.mcp` measured on the 2.7.0 sandbox: `{list, transform, reload}`.
 * `list()` → `{location, data:[{name, status:{status}}]}`; `transform(cb)` →
 * Promise — the callback runs AFTER setup returns and EVERY `reload()` replays
 * the registered callbacks; `reload()` → Promise.
 */
export interface MCPContext {
  readonly list?: (options?: unknown) => Promise<unknown>
  readonly transform?: (cb: (editor: MCPEditor) => unknown) => Promise<unknown>
  readonly reload?: () => Promise<unknown>
  readonly [key: string]: unknown
}

// ---------- the context handed to setup() ----------

export interface V2Context {
  readonly location?: {
    readonly directory?: string
    readonly project?: { readonly directory?: string; readonly id?: string }
  }
  readonly options?: Record<string, unknown>
  readonly tool: V2ToolDomain
  readonly agent?: V2AgentDomain
  readonly permission?: V2PermissionDomain
  readonly session?: V2SessionDomain
  readonly model?: V2ModelDomain
  readonly shell?: V2ShellDomain
  readonly storage?: V2StorageDomain
  readonly mcp?: MCPContext
  readonly event?: { readonly subscribe: () => AsyncIterable<V2Event> }
  readonly [key: string]: unknown
}

export type V2Cleanup = () => Promise<void> | void

export interface V2Plugin {
  readonly id: string
  readonly setup: (ctx: V2Context) => Promise<V2Cleanup | void> | V2Cleanup | void
}
