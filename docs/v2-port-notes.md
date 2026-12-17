# The v2 port, in full — evidence, history and the reasoning behind each rule

> **STATUS: dated evidence — entries are neither deleted nor rewritten.** Every section
> below records what was measured, on which host build, on which date. Tool names in those
> entries (`tm_read` / `tm_grep` / `tm_bash` / `tm_pty` / `tm_ptc_run` / `tm_dispatch` /
> `tm_browser`), version numbers, and claims that a later entry falsified are the RECORD of
> that measurement, not the current contract — read them as history and go to `AGENTS.md`
> for the rule in force. New evidence is written as a NEW dated entry; it does not edit an
> old one, because the audit trail (what we believed, and what changed our mind) is the
> whole value of this file. Same rule for `docs/research/*.md`.
>
> **状态：这是带日期的证据文件——条目不删、不改。** 下面每一节记的是"哪一天、在哪个宿主
> 版本上量到了什么"。旧条目里的工具名（`tm_read` / `tm_grep` / `tm_bash` / `tm_pty` /
> `tm_ptc_run` / `tm_dispatch` / `tm_browser`）、版本号、以及后来被推翻的说法，都是那次测量
> 的**记录**，不是当前的约定——当历史读，当前规则看 `AGENTS.md`。新证据一律**追加新的日期
> 条目**，不回头改旧条目，因为"我们当时信了什么、后来被什么推翻"正是这个文件的全部价值。
> `docs/research/*.md` 同此规则。

Index of the dated entries (newest last; content untouched):

- `## The v2 delta (2026-09-25, in force)` — the rules carried over from AGENTS.md
- `### 2026-09-26 (later the same day)` — that BODY sentence was our decode miss
- `### 2026-09-28` — the stop seam, and why `false` is an answer
- `### 2026-09-30` — the same seam missed 2.0.20's MESSAGE shape; both are normalised now
- `### 2026-10-06` — the 1.7.0 cut: four measurements that shaped it
- `### 2026-10-07` — the 1.7.1 cut: the 75% trigger is gone, and why the readers stayed
- `### 2026-10-07` — the agent ID is the FILE NAME, and a case-only difference is not cosmetic
- `### 2026-10-18` — the request-layer `temperature` fill is gone
- `### 2026-10-21` — host 2.1.x: where its release notes actually live, and the #57260 renames
- `### 2026-10-21` — the plugin ctx's session METHODS surface is richer than we declared

AGENTS.md keeps the **rules** and points here for the **evidence and the story**: what was
measured, on which host build, which claim was later falsified and by what, and why a
decision was taken the way it was. This split exists because AGENTS.md is loaded into every
session — prose there is paid for per request — while this file costs nothing until someone
reads it, which is the same rule the prompts follow (see "subtraction philosophy" in
AGENTS.md).

Nothing was rewritten when it moved here: the section below is byte-exact from AGENTS.md as
of 2026-09-26. New findings append to the section that owns them, with a date and the
evidence tag (`[B]` binary read, `[L]` live host, `[R]` our own measured code, `[D]` docs).
Related: `docs/research/plugin-loader-contract.md` (how the host loads a plugin),
`docs/research/host-subagent-injection.md` (the background child's three moments),
`docs/research/v2-builtin-tools.md`, `docs/research/browser-pane.md`,
`docs/research/agent-data-exchange.md`, and `docs/installation-v2.md` for the install flow.

## The v2 delta (2026-09-25, in force)


The goals above were written against OpenCode 1.18.x. These are the places where
the 2.x port changes the business claim rather than the implementation — read
this before treating any sentence above as platform-neutral.

- **Everything the plugin changes is Team-scoped (user requirement, 2026-09-25).**
  Every v2 hook fires for EVERY session on the host, so `src/host/v2-scope.ts` is the
  one answer each layer asks before it writes: the per-role tool trim, `temperature`
  0.2, the board note, the compaction survival list, the native-result offload, the
  R6/egress permission strictening, and the forced `background: true` all no-op for
  `build`, `plan`, or any agent that is not one of our six — those modes must look
  exactly like a freshly installed OpenCode. A session also becomes "ours" when one of
  our own tools serves it (`bindV2Tool`'s `onCall` → `learn`), because the host does not
  promise `agent` on every event. The third verdict, `unknown`, is deliberately NOT
  treated as ours: isolation outranks coverage, so an unresolved call is left completely
  alone — and it is COUNTED (`scope_unknown`) and printed by `tm_stats` with the sentence
  "没资格治理", because a governance layer that silently stopped applying after a host
  upgrade is the overstated claim this product exists to refuse. The consequence is said
  out loud in the boot notes rather than hidden: outside Team the red lines we inject
  (metadata/private addresses, R6 classification) do NOT apply either — that floor is the
  host's or the user's own config's job. (v1 cannot be scoped this way: its `config` hook
  and bash escalation sit in the FROZEN personality.)
- **Goal 1's injection is gone on v2.** `AgentEditor` has no `add`, and
  `ctx.command.transform.add` was measured NOT to reach the UI, so the six roles
  and the six `/team-*` commands are config files —
  `~/.config/opencode/agents/*.md` and `commands/*.md`, written by the installer
  and projected from `dist/` by `scripts/gen-v2-config.mjs` — never hand-copied,
  or the prompts drift. The
  plugin still owns the permission matrix (it merges its triples onto whatever
  the config declares) and still ATTEMPTS the Team-default promotion on every boot
  -- but `editor.default("team")` is measurably a no-op against a live host (see
  the v2-default-agent gap below), so the requirement is satisfied by the
  INSTALLER writing `default_agent: "team"`, not by this call.
- **Goal 5's "ask the user" does not exist on v2.** A plugin cannot raise the
  host's official dialog (live-probed: declaring `options.permission` on our own
  tool triggered no evaluation and no prompt). Governed calls therefore **fail
  closed** with a v2-worded refusal instead of asking, and the only dialog left
  is one the host raises on its own (`effect:"ask"` from a permission rule or
  `permission.hook("evaluate")`). Anything that reads the v1 ask path as a model
  for v2 is wrong.
- **Goal 4 is now the hard floor, and it has to cover the host's own tools.**
  `tool.hook("execute.after")` takes a mutable `result` (docs example reassigns
  it; a live probe confirmed the write lands), so offload + ≤120-token preview +
  HMAC handle must extend to native `read`/`grep`/`shell`/`webfetch`. A promise
  that only holds while the model happens to pick `tm_*` is not a promise.
  **Both halves are now in:** `src/host/v2-session.ts` removes every tool a role
  is denied from the assembled request (and the whole `browser_*` catalog where
  `tm_browser` is denied), restores the 0.2 temperature, carries the resolved
  board root to the lead, and starts the blackboard sweeper v2 silently lacked;
  `src/host/v2-offload.ts` governs the NATIVE results through
  `tool.hook("execute.after")` — measured on a live host: native `shell` 12 902
  tokens arriving as a 78-token preview, `execute` 15 000 as 58.
  **The governed name list is now every tool a Team role can call** (user
  requirement #2: coverage may not depend on which tool the model picked):
  `read grep glob shell bash webfetch websearch execute edit write patch question
  subagent` plus the whole `browser_*` namespace matched BY PREFIX, because the host
  has 45 of them and a 45-name list goes stale on the 46th without notice. Safety did
  not move with the names — the decision to rewrite is per payload (an unrecognised
  shape is left byte-exact), which is what the closed name list was really protecting.
  And coverage is now a NUMBER: the report separates `ours` (every call resolved to a
  Team session), `seen` (on the governed surface), `unmatched` (ours, but a tool we do
  not touch) and `offloaded`; `tm_stats` prints them, so "most calls are JIT-governed"
  can be checked and can also admit what it missed.
- **Done (1.7.0 line): `tm_read` / `tm_grep` / `tm_bash` retired on v2 only.**
  The ordering AGENTS.md demanded held: governance moved down FIRST
  (`permission.hook("evaluate")` for the address + R6 red lines,
  `execute.after` for the offload), and only then did the aliases go.  Where the
  third piece of v1's P2 went: the host has its own `external_directory`
  permission action, observed live answering `effect:"ask"` with a real
  `permission.asked` behind it — so the native ladder is scoped by a dialog
  rather than by our hard throw, which is stricter, not looser.  The retirement
  has TWO halves and both are pinned by `test-v2-adapter` group 3: the trio is
  not registered and gets no permission triples (`V1_ONLY_TOOLS`, now also the
  `mergeTriples` reclaim set, so a stale `tm_read` rule from an earlier boot is
  collected), AND v1's matrix denies native `read`/grep/glob for every role —
  projecting those denies would have left a v2 role with NO file access at all,
  which is why `V2_LADDER_ACTIONS` exempts them in both the triple translation
  and `toolsToRemove()`.  v1 keeps all three because it cannot rewrite a tool
  result at all.  The two personalities now ship different tool surfaces, and
  the prompt fork is real: `V2_TEXT` in `gen-v2-config.mjs` rewrites every
  sentence that named the trio or called the shell `bash` (a key that stops
  matching throws the build), which is why the v2 config files say `read` /
  `grep` / `shell`.
- **The bloat number, and what it is NOT.** Summing the thirteen `tm_*`
  definitions through our own `estimateTokens` gives **9 528 tokens**
  (descriptions 6 639 + schemas 2 889) — that is the size of OUR definition set,
  measured offline against `dist/`. **It is not a per-request cost, and a live
  2.0.16 session says so:** the `team` agent's assembled request carried
  **6 tools** (`edit`/`question`/`shell`/`subagent`/`write`/`execute`) and
  **zero `tm_*`**, while the model's 61 calls in that session went to
  `shell`(42)/`execute`(14)/`edit`(4)/`write`(1). So either plugin tools are
  delivered only through the Code Mode catalog (the way `browser_*` is) or the v2
  **RESOLVED (2026-09-25, read out of the 2.0.16 binary): the catalog explanation is
  the right one, and it is our own doing.** Visibility is decided by
  `options.codemode` — a tool whose value is not `false` is offered ONLY inside the
  Code Mode catalog, where the host keeps `≤120 chars` of the description's FIRST
  line under a ~2 000-token budget. `bindV2Tool` never sent `options`, so every
  `tm_*` we register was catalog-only from the start: the tools WERE live (callable
  from inside `execute`), and almost none of the governance text written for them
  ever reached the model. `TM_V2_CODEMODE=direct` now sends the flag, and the cost is
  MEASURED per role through our own `estimateTokens` (definitions + schemas, after
  the request-layer trim): architect / implementer / reviewer **2 660** tokens,
  tester **5 448**, researcher **7 113**, team **8 515** — i.e. direct delivery is
  affordable for the three build-class roles and expensive for the two network roles
  plus the lead, where `tm_browser` alone contributes 2 788. **DECIDED (user,
  2026-09-25): slim first, then default to direct.** `tm_browser`'s description went
  from a narrative of every lesson to what the model cannot recover from a result —
  729 tokens (its parameter table is the other 1 337, and those descriptors are
  per-parameter truth, not prose), and with `tm_pty` retired too the measured cost is
  now **2 660 for architect/implementer/reviewer, 4 726 tester, 6 391 researcher,
  7 366 lead**, which is what `direct` was supposed to buy per request. **FALSIFIED
  2026-09-26 by the user's own desktop session**: with `options.codemode:false` sent for
  all ten tools, 2.0.16 still delivered every `tm_*` inside the host's Code Mode catalog
  ("They cannot be called directly…"), and the model's own callable list was the nine
  native tools. So the flag changes what WE send and nothing else, the default now sends
  nothing (`TM_V2_CODEMODE=direct` is an opt-in experiment for a build that honours it),
  and the outcome is an OBSERVATION — `tools_in_request`, derived from whether a `tm_*`
  name ever appears in an assembled request's own tool map — printed by `tm_stats` beside
  the sent flag. The token figures above stand as measurements of OUR definition set;
  what turned out to be fiction was the claim that the model receives them.
  The history did not disappear — it stayed in AGENTS.md and CHANGELOG.md
  where it costs nothing per request, which is the rule this repo applies to prompts
  generally (see the subtraction philosophy).
  What the live session DID confirm: the per-role trim works (the native
  read/grep/glob/list/webfetch/websearch/skill/patch the matrix denies were
  gone from the request).
- **Goal 4 gains a third outcome besides "in context" and "offloaded": CAPPED.** A
  live session caught the generic offload eating a report: a `tm_stats` answer called
  through Code Mode arrived as the `execute` result at 2 917 tokens and came back as an
  80-token preview, so the lead spent the round paging a table back in and the user got
  prose about numbers. Two payloads are structurally unreadable once previewed — a
  browser snapshot (its `[ref=…]` lines ARE the next click's arguments) and a report
  (a table with a row missing is not a smaller table, it is a broken one) — so
  `capKeepingAddressing()` and `capKeepingTables()` keep the structural lines and drop
  the prose instead, up to `budget × 4`, and say how much did not fit. `reportCapped` /
  `capped` / `offloaded` are three separate counters in `tm_stats`, because they answer
  three different questions about what entered the context.
- **The two personalities now ship different tool surfaces, and the prompt fork
  has a home.** `V1_ONLY_TOOLS` (in `v2-permissions.ts`) is the single source for
  what v2 does not register; `v2.ts` skips those when registering and
  `gen-v2-config.mjs` drops their permission triples, because an `allow` for an
  action the host never heard of claims a capability that does not exist. The
  sentences that name them are rewritten by the `V2_TEXT` table in the same
  generator -- exact strings, and **it throws if a key stops matching**, so
  editing a prompt without updating the table fails the build instead of
  silently shipping a v2 model a rule about a tool it cannot call. The lead's delegation
  section is the SECOND instance of that bug class and is forked the same way: on v2
  the host's tool is `subagent` (measured -- `execute.before {tool:"subagent"}` and
  `permission.evaluate {action:"subagent"}`), background needs no operator flag
  because the plugin forces it, so both the "pick a synchronous `task`" rule and the
  `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true` sentence are v1 text that would
  have a v2 lead checking a switch that does not exist.  This is the
  mechanism the `tm_read`/`tm_grep`/`tm_bash` retirement (done, 1.7.0 line) and
  the v2-only `tm_ledger` (also done — the generator throws on a key that stops
  matching, which is what keeps a v2 prompt from naming a tool v2 does not have).
- **`tm_browser` is probe-gated, not decided.** The host ships 45 `browser_*`
  tools and a `browser` deny rule with `resource:"*"` removes the whole catalog,
  so the shape worth testing is "thin door over the host's own panel" via
  `ctx.rpc("experimental.browser")` — whether a plugin can drive that
  user-visible panel has never been verified live. If it cannot, playwright-core
  stays and the tax is real. What is already known as lost either way: no
  subresource policy on the native side, no headless ("screenshots require a
  focused visible tab"), and no per-target consent.
- **`tm_search` survives because native `websearch` needs a key.** All four
  providers (Exa / Firecrawl / Parallel / Tavily) require an API key or
  `/connect`, while the governed front's whole premise is zero-key and
  CN-reachable. **The hole this section recorded is now closed:** native
  `webfetch` had no egress red line, so a Build-class agent could fetch
  `169.254.169.254` past `checkWebUrl` -- `src/host/v2-guard.ts` now asks the
  address question at `permission.hook("evaluate")` regardless of R6 (metadata /
  link-local / reserved = deny with no consent path, IPv4-mapped and DNS64
  carriers unwrapped first, private = the host's own ask, env-file URL = deny),
  and it only ever gets STRICTER than whatever the host or a user rule already
  chose. The same hook carries R6's per-command classification, and it is now IN
  CHARGE: a live `--standalone` run recorded `{action:"shell", resourceCount:1}`
  reaching `permission.evaluate` for a real `git status --short`, which is the
  proof the coarse config-level `shell -> ask` was being kept for. So the blanket
  escalation is the FALLBACK, reached either by `TM_R6_FINE_ASK=off` or by the host
  not exposing `permission.hook` at all — and the boot note names WHICH of the two
  applies, because two causes sharing one message is how a fallback gets mistaken
  for a setting. The hook keeps counting what it sees (`shellMatched`) so the
  classifier's own hit rate stays measurable rather than assumed.
- **What the Team agent is actually OFFERED on v2 (measured, not documented).**
  Six tools in the request: `edit execute question shell subagent write`. That list
  is the ground truth for three otherwise-guessed things. ① `read`, `grep`, `glob`,
  `webfetch`, `websearch`, `skill`, `patch` are absent **because our own matrix
  denies them and the request layer deletes denied tools** — the host has those
  actions (it names them in `permission.evaluate` and in our triples), so retiring
  `tm_read`/`tm_grep` is a permission flip plus governance, not a search for a
  missing tool; and inside `execute` (Code Mode) the native names genuinely do not
  exist — `tools.read`/`tools.shell`/`tools.webfetch` return `Unknown tool` while
  `typeof` reports `"function"` for all three, so a probe that trusts `typeof` gets
  a false positive. **[2026-12-17 correction: that observation is 2.0.23's and
  holds for hosts ≤ 2.5. Host 2.6.0's release notes say offered direct tools can
  be called via `tools.<name>(...)`, and its source `codemode/tool.ts`
  DirectOffers/offers lets `execute` call offered direct tools and catalog
  tools; see the 2026-12-17 section at the end of this file.]** ② `todowrite` is gone, and the LEDGER rule now has a home anyway:
  `tm_ledger` keeps the lead's list in the host's own `ctx.storage`, and
  `tm_join`'s goal tripwire reads it (an empty list answers `ledger_empty`, never a
  silent pass).
  Measured facts about that domain (live 2.0.16 probe, `docs/research/agent-data-exchange.md`): it is shared across sessions, agents AND projects — the only namespace is the plugin id — which is why the session id is part of the key and a call without one is refused; and it has no TTL and no quota, which is why `LEDGER_MAX_ITEMS` (default 200, `TM_LEDGER_MAX_ITEMS`) REFUSES rather than truncating — silently dropping the oldest asks would be the same overstated claim wearing a new uniform. ③ `execute.after` sees a native `shell` result with keys
  `content / metadata / output`, which is the precondition for putting JIT offload
  over the native tools (#5) — without that observation the retirement of
  `tm_bash` would have been an assumption.
- **Goal 5 is REPLACED on v2: no domain gate at all, address red line only.** The
  user's instruction (2026-09-25) is that nothing on the network may be blocked
  except sensitive and internal addresses. On v1 the 22-host seed list was livable
  because the plugin could raise the host's official per-request dialog; on v2 it
  cannot raise one, so an allowlist became a set of pages nobody can approve -- a
  gate with no door. v2 therefore resolves its tool config from a COPY of the env
  with `TM_WEBFETCH_ALLOWED_DOMAINS` defaulting to `"*"` (an explicit user value
  always wins; `createTmTools` gained an `env` option precisely so v1 keeps its
  shipped default in the same process). What still holds, hardest: `checkWebUrl`'s
  address policy -- link-local/metadata/reserved ranges are a deny no config can
  open, and private space (loopback, RFC1918, CGNAT, `.localhost`) stays refused
  through our tools, which have no dialog to ask with. Verified against the built
  runtime: `https://example.com` (in no seed) returns the page, while
  `169.254.169.254`, `192.168.1.1` and `localhost:3000` are refused before any
  request. The refusal wording is pinned too: a v2 refusal may not promise "只能逐次
  经用户批准" without also saying the host cannot open that dialog.
  **What this does NOT buy: per-target visibility inside the native browser.** The
  Team's direct surface is six tools (`edit execute question shell subagent write`),
  so `tools.browser.*` output reaches context ONLY as the aggregate return of one
  Code Mode program -- which is why `execute` is on the governed-tool list:
  measured live, a 15,000-token program return arrived as `offloaded:true /
  preview_tokens:58` + a `tm_fetch` handle. Governing the native browser means
  governing that door.
- **Goal 6 gains one more instance.** `inputSchemaFor` now reports `source`,
  because a table *derived by regex from a descriptor string* and a table
  *translated by zod* are both `exact` but are not the same claim — the boot log
  names which tools got which.
- **The "all agents 0.2" invariant cannot live in agent config on v2**
  (`temperature` is a documented legacy field and the runner "preserves these
  values but does not yet send them with model requests"); it must go through
  `session.hook("context").options`. Background subagents, by contrast, are
  native on v2 (`subagent {background:true}`, default nesting depth one = T3's
  "only the lead dispatches" for free), so the
  `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS` env hack in the installers is
  v1-only and must fork rather than delete.
- **The installer's v2 job is TWO things, and the plugin half of it is one config
  key.** Reverse-engineered from the host binary and confirmed on live 2.0.16/2.0.18
  (`docs/research/plugin-loader-contract.md` is the evidence page): the key is
  **`plugins` (plural)** — a 2.x host never reads the 1.18.x singular `plugin` key, which
  is why an install that wrote there looked complete and did nothing; an entry is
  **installed by the host itself at startup** (`Bun.add` inside `PluginModule.load`, then
  `msg="loading plugin" id=… entrypoint=file:///…/.cache/opencode/npm/<pkg>@latest/<ts>/
  node_modules/<pkg>/dist/index.js`), so `opencode plugin add` is a convenience that
  writes the same key and v1's cache-purge / npm-re-resolve machinery is obsolete; a
  **directory** target resolves only as `<dir>/index` (hence the root `index.js` this
  package ships) and an unresolvable one is dropped with **no message at all**, so the
  only proof of an install is that log line or our own `v2-boot` row; and
  `plugin add` **refuses a path** ("Plugin target must be an npm registry package or Git
  package specifier"), which is why local mode is a config edit. The second measured fact
  is the one that bites: `opencode.json` and `opencode.jsonc` are **both parsed and
  merged** while the host's dedupe matches only an identical string, so the same plugin
  under two spellings or in both files **loads twice** (two personalities, the same hooks
  bound twice) — which is exactly what the old 1.18.x "migrate `.json` forward to `.jsonc`"
  rule produced, so that migration is gone and the installers now write one entry into
  the `.jsonc` (user requirement: keep the file previous installs used) and RECLAIM their
  own entry from the legacy `.json`. Both front-ends call one
  `scripts/lib/config-surgery.cjs` so they cannot drift, and it matches Team entries
  case- and hyphen-insensitively because a working tree is `Opencode-TeamMode`. What
  nothing else can do remains: write `agents/*.md`, `commands/*.md`, and `default_agent`
  (which must come last — a default naming a missing agent makes the host fall back to
  `build` silently).
- **The host's own background children are collectable (`babfcb8`).** On v2 every
  dispatch IS the host's `subagent` tool, and `tm_join` had no record of them, so it
  answered 没有待收集的派发 about work the user could watch on screen and a bounded wait
  could never end. `src/host/v2-subagent.ts` pairs the two seams the user's own exported
  session shows (`docs/research/host-subagent-injection.md`): `execute.before` carries
  `{agent, background, description}` and `execute.after` carries
  `result.metadata.sessionID` + `status:"running"`, with the ack sentence as a second
  source since no field shape survives an upgrade unchanged. Two honesty rules come with
  it: the child's BODY is the host's injected message, which v2 never hands a plugin
  before persisting, so a host child with nothing readable says where the text actually
  arrives instead of printing a reply we never read; and settle provenance is printed —
  the child's own `session.idle` is `event`, while "its parent went idle so the host has
  collected it" is labelled 推定 (the timestamps prove the ordering, once). A synchronous
  child has no id and registers nothing, which is the correct answer, not a failure.


### 2026-09-26 (later the same day) — that BODY sentence was our decode miss `[L]`

The paragraph above says the child's body is something v2 never hands a plugin. It is true of
the INJECTION (there is still no v2 equivalent of `chat.message`, so the message cannot be
rewritten before it persists) and false of the BODY, which is readable: `ctx.session.context
({sessionID})` answers with an array of flat `{id, time:{created}, text, type}` items, measured
against a real background child (`array(5)`, first item `type:"user"`). The bridge had been
calling that seam all along and handing the array to `lastAssistantMessage`, which returns no
text for a shape it does not recognise — so the call SUCCEEDED, the report was discarded, and the
user-visible sentence blamed the host. Flat items are normalised at the seam now
(`normaliseContextMessages`, no invented `time.completed`), the reply credits
`正文来源=ctx.session.context`, and the trajectory writes `child_body` / `child_body_missing`
with the seam name only.

Two adjacent findings from the same zero-token probe (`--standalone --model nope/nope`, a plugin
that only inspects its own ctx): the plugin ctx carries `permission.list/get/reply` and
`experimental.terminal.read`, all decoding `{sessionID}`; and `ctx.rpc` is a function of arity 1
whose convention has NOT been read. `permission.reply` remains uncalled by design — answering a
dialog for the user is self-allowing. Recorded in `docs/research/host-http-api.md` §4/§6.


### 2026-09-28 — the stop seam, and why `false` is an answer `[D]` `[R]`

The user's complaint was "the background child cannot be stopped by the lead". The diagnosis was
not a missing feature: `tm_join` has had `cancel: true` (and `ids`) since it was written against
v1's `client.session.abort`. What was missing is that the v2 bridge (`v2-session-client.ts`)
wrapped `create/get/messages/context` and never wrapped a stop, so every cancel on 2.x fell into
the `no abort seam` branch and printed 宿主无 abort 接口，未取消 — an honest sentence about our
bridge that left the user with no way out. The host HAS the seam: `[D]` the v2 API page's
`session.interrupt`, and the downloaded `/v2/openapi.json` spells the whole contract —

```
POST /api/session/{sessionID}/interrupt      (sessionID pattern ^ses; optional ?resume=true|false)
  200 SessionInterruptResponse
      "Interrupt active execution owned by this OpenCode process. Returns interrupted=true when
       an active execution was interrupted and false for the idle no-op. When resume=true,
       execution resumes pending steering input and next-in-line control items (manual
       compaction, moves) while queued prompts remain parked."
  400 InvalidRequestErrorEncoded   401 UnauthorizedErrorEncoded
  404 SessionNotFoundErrorEncoded
```

Three things were read out of that text and shaped the implementation.

- `interrupted:false` is a SUCCESS response meaning "nothing was running". `[R]` It is therefore
  neither 已停止 nor a failure: our registry row was stale. That single sentence is why the fix is
  five verdicts (`stopped/idle/unknown/no-seam/threw`) instead of a boolean, and why an `idle`
  child settles to `state:"idle"` while everything else goes to `error` with the host's own words
  in `r.error`. Collapsing them would be goal #6's exact failure mode — one success word for five
  different facts.
- The `{path:{id}}` fallback that the read methods carry was NOT extended here. `[R]` A wrong key
  on `context` yields an empty read; a wrong key on a STOP can interrupt whichever session the
  host resolved instead. So `interrupt` sends the flat `{sessionID}` — the shape every other
  `te`-wrapped ctx method decodes (measured for `create/get/context`) — and nothing else.
- `resume=true` is deliberately never sent. `[D]` It continues pending steering input, which is
  the opposite intent of a caller who just asked to cancel; a caller who wants that has the host's
  own UI.

The probe that was NOT done, and the claim that therefore does not exist: no live 2.0.x host was
reachable from the sandbox where this was written, so `interrupted:true` for a real background
child is the API page's promise, not our measurement. That is why the capability row starts
`declared`, why `ok` requires `confirmed > 0`, and why `tm_stats`'s stop row appends 本进程没人用
过 cancel:true，这一行还证明不了宿主真能停 when the counter is zero. The first live round that
stops a child is the evidence; until then the fake-ctx test proves only that the call leaves us
with the CHILD's id and that the verdicts stay distinct on the way back.

The frozen-personality half came out of the same file: v1's `abort` branch stays first and
byte-exact (`aborted on request`), and `test-v2-adapter.mjs` group 14 asserts
`interruptReached === 0` on a client that has both seams. That ordering is the guard — a test that
only checked "cancel works on v2" would still pass if v1 had silently been rerouted.

### 2026-09-30 — the same seam missed 2.0.20's MESSAGE shape; both are normalised now `[L][D][R]`

Today's full-suite run on OpenCode 2.0.20 exported the symptom rather than a hypothesis: a child's
trajectory row read `child_body_missing child=ses_f0e3bf4c0ffe… via="ctx.session.context"`, and
`正文来源=ctx.session.context` — the sentence the entry above advertises — printed for nobody, not
once. The name-level probe (`TM_V2_PROBE`) recorded the reason in the same breath: the items this
host answers with are `{keys:["content","id","metadata","role"], content:["array(1)"]}`.

That is the shape the published contract describes (`GET /api/session/{sessionID}/context` →
`{data: Session.Message.Info[]}`, `Session.Message.Assistant = {id ^msg_, metadata,
time:{created, streamed?, completed?}, type:"assistant", agent, model, content:(Text|Reasoning|Tool)[],
snapshot}`) — with one documented-vs-observed difference a plugin cannot afford to read as a version
number: the contract puts the discriminator on `type`, this host's plugin ctx puts it on `role`, and
carries no `time` at all. The 2026-09-26 normaliser treated any item that already had `content` as
"already message-shaped" and passed it through; `lastAssistantMessage` then found neither `parts`
nor a top-level `text` and returned no text. The seam answered, the body was dropped a second time,
and the reply blamed the host — the same failure shape one host build later, which is why the fix
goes at the seam and not into the collect path.

What `normaliseContextMessages` (`src/host/v2-session-client.ts`) does now, by SHAPE and never by a
host-version test:
 · `content[]` → renamed to `parts[]`; `info.role` is read from `role` OR `type`, and only when the
   value is one of the contract's message kinds (`user assistant system synthetic skill shell
   compaction idle`). An unrecognised value leaves the role OFF instead of guessing one, because a
   guessed role is how a user turn ships as the child's report;
 · flat `{type:"text", text}` items (2.0.18) → the rule that already shipped, unchanged;
 · v1's `[{info,parts[]}]` → passed through untouched, same object identity;
 · `time` is COPIED when the host wrote it and never invented — 2.0.20's ctx gives no `time`, so a
   body with no completion time still settles nothing, and tm_join's settle source stays
   `event` / `injection` / 推定, printed as such;
 · `reasoning` and `tool` parts are kept exactly as the host wrote them and are never counted as
   the reply; several `text` parts are joined in order.

The three conclusions are still three. `contextShapeEvidence` reports names and counts only (the R6
口径 binds a diagnostic) and tm_join's row now carries it: a real body logs `child_body`; a seam
that answered with nothing readable logs `child_body_missing` with
`shape=items=1 keys=[id+role+metadata+content] content=0 kinds=[] text=0`; a seam that never
answered logs `no-context-method` / `no-session-domain` / `context-threw`. `正文来源=` is printed
only when text was actually delivered, so normalisation cannot launder a miss into a read — pinned
by `test-v2-adapter.mjs` group 14, which drives both the 2.0.20 item and an empty `content[]`
through a booted personality and reads the trajectory rows back off disk.

Adjacent and still unread: `Session.Message.Assistant.snapshot {start,end,files}` and
`Text.state?: ProviderState` are in the contract and are not consumed here — nothing needs
them yet, and since the probe records key names only, the next reader must re-measure rather than
trust this paragraph.

### 2026-10-06 — the 1.7.0 cut: four measurements that shaped it `[L][R][D]`

The v1 personality was deleted outright for the 1.7.0 line (`src/host/v1.ts`, `src/tm/ptc/`,
`src/tm/ptc.ts`, `src/tm/pty.ts`, `src/tool-coerce.ts`, `src/approval-gate.ts`,
`src/host-hooks.ts`, `src/tm/bash-timeout.ts`), and four live/measured facts decided how the
survivors were written. Each is recorded here so the next reader does not re-derive it.

- **`permission.evaluate` DOES fire for the file tools, not just `shell`.** A live session's
  guard tally read `guard_actions: read=152 grep=86 edit=246 external_directory=38` — so the
  R6 env-file path face (`pathGuard`, #44) can deny `read` / `write` / `edit` / `glob` /
  `grep` on an env-file path, and the earlier assumption that only the shell command line
  reached this hook was wrong. `[L]`
- **`envProtect: "off"` does NOT lift the env-file PATH red line — and until 2026-11-04 it did**
  (dated finding behind the `65f738f` fix). The `off` short-circuit existed on `pathGuard` /
  `applyV2EnvFileInputGuard` / `classifyPathFields` since `c75c26f5`/`d6138370`/`392bdf5f`
  (2026-10-06 / 09-13), while `webGuard` (arity 1, no mode parameter) and the browser gate kept
  denying — the same red line answered four ways, so AGENTS.md's "stay refused under every setting"
  was false at the symptom layer. `2469ab4` aligned the exported facade to that same wrong behavior
  (blame, not origin). `65f738f` closed it with resolution (a): `off` now governs ONLY the
  fine-grained ask face + extra-deny. Pinned by `test-envprotect` group 8 (246 assertions; fixing
  3 of the 4 faces fails the GROUP — the assertions grade consistency, not one site) and by the
  flipped pins in `test-v2-adapter` (off→deny family + `pathGuard` off shape, `_mode` arity). `[L]`
- **Context usage lives ONLY in the `session.usage.updated` event.** `session.hook("context")`
  hands over the assembled messages, and those messages carry no token counts: a second turn
  that DID contain an assistant message still logged `source=no_usage messages=3`. The
  denominator is `ctx.model.list()`'s `limit.context`; the numerator is the event. This is
  why `v2-compaction.ts` taps the event feed rather than reading the request payload. `[L]`
- **win32 `statSync` is case-insensitive on the identity, `realpathSync` is not on the
  spelling.** For the same file, `statSync` returns the SAME `dev`+`ino` for both casings,
  while `realpathSync` echoes back the casing it was handed. So the generator's
  "did we generate this file" check uses `statSync`'s `dev`+`ino` (a rename leftover like the
  old `agents/team.md` is recognised), and a file it cannot identify is **left alone** rather
  than deleted. `[R]`
- **A plugin cannot name a config-file role.** `ctx.agent.list()` shows only the 7 built-ins,
  and `agent.get({agentID:"team"})` answers `Agent not found: team` — the config directory's
  roles are not visible to the plugin. Since the desktop picker renders `Agent.Info.name` and
  a config role's name is its id verbatim (`Config.Agent` has no `name` key), the only lever
  was the id: the lead role is `Team`. Identity comparisons go through `src/identity.ts`
  (case-insensitive), so `team` / `Team` / `TEAM` are all the lead and an existing install or
  in-flight session is not broken. `agents_default` in the trajectory keeps the lower-case
  value — that field is a measurement, not a label. `[L][R]`
- **The self-built browser is gone; the host's own is the only one** (user decision
  2026-10-06, commit `d668817`, a breaking change, −6 337 lines). `src/tm/browser.ts`
  (playwright/cdp engines, profile isolation, pid ledger, `browsers.jsonl` orphan
  reaper, subresource gate, `allow_host`, the per-caller lease table),
  `src/tm/serp-loop.ts` and `test-browser.mjs` were deleted, along with every
  `TM_BROWSER_*` knob and `tm_join`'s browser-lease tripwire (a lease warning with no
  leases left can never fire). What stays is the **enforcement for the native path**:
  `src/host/v2-browser-gate.ts` polices the host's `browser_*` catalog at
  `execute.before` (URL and address red lines, env-file paths, a leak-detected
  fallback that replaces the page with the refusal). The test suite count drops
  9 → 8; `test-v2-adapter` still pins the native snapshot's addressability and the
  gate's teeth. Known cost, accepted: on CLI / standalone there is now no browser at
  all, and the prompts require the agent to report that gap rather than simulate it.
  `[L]`
- **The native-path enforcement above was deleted on 2026-11-07** (user decision: "delete all our
  protections for the built-in browser"). `src/host/v2-browser-gate.ts` and `src/tm/serp-loop.ts`
  were removed whole: the host's `browser_*` catalog now passes URL, address, and env-file
  judgement to nothing in the plugin — metadata / private ranges / `file://` are reachable through
  it by the three roles still granted the catalog (Lead, Researcher, Tester; matrix + request-layer
  visibility unchanged, and that is what "all protections" scoped out, not the tm_* egress red
  lines, which stay enforced). The gate-teeth groups left `test-v2-adapter` with it; nothing on
  the native browser path is plugin-governed anymore except the snapshot cap in `v2-offload`.
  `[L]` — the removal is a measurement in `git diff HEAD` of the deleting round, reviewed 3-dimensionally.
- **Native browser calling convention, which differs from the deleted tool.**
  `browser_evaluate` takes `{tabID, script}` where `script` is an **expression** (not
  a function source) and the return value must be a scalar you `JSON.stringify`
  yourself; snapshot addressable tokens read `@e8 [link]` (not the deleted tool's
  `[uid=eN]`). `[L]`
- **Plugin options on 2.x are the `{package, options}` object shape.** The 1.x tuple
  `["spec", {…}]` is rejected with `path=$.plugins.1 kind=invalid`; the object form is
  delivered. Measured 2026-10-06. `[L]`
- **The host's config has NO session layer.** `opencode.ai/v2/docs/config` is
  authoritative: global `~/.config/opencode/opencode.json(c)`, project
  `<dir>/opencode.json(c)` or `<dir>/.opencode/opencode.json(c)`, merged
  farthest→closest with every `.opencode/` dir overriding every direct config — and
  no per-session layer. So a layered `team-mode` config can only be global + project.
  `[L]`

- **The env-FILE red line leaked on `grep` until #58** (measured on 2.0.24). `pathGuard` reads
  `permission.evaluate`'s `resources`, and the host's `grep` reports the **pattern**, not the
  search path, as its resource (the tools page says so verbatim). So `read .env` was denied while
  `grep SECRET .env` returned `SECRET_TOKEN=abc123`. The check now also runs on
  `tool.hook("execute.before")`, the only seam that sees the whole input, over the path-bearing
  fields per tool — and the field names were read out of the host binary rather than guessed
  (`read`/`write`/`edit` → `filePath`; `glob` → `pattern`; `grep` → `path`/`include`).
  `grep`'s own pattern is deliberately NOT judged: it is a regex, and `isEnvFilePath` would
  misfire on a search for the text `.env`. Residual boundary, stated rather than papered over: a
  `grep` that passes only a pattern and no `path`/`include` cannot be judged at this seam.
  `[L]`

- **`tools_in_request` was unobservable in a CLI run** (measured on 2.0.24): it was written only
  on `v2-shutdown`, and a CLI process never reaches dispose. It now rides the throttled
  `v2-surface` row too, which is the row a CLI run actually writes. `[L]`

- **The context-hook part inventory on 2.0.24** (measured 2026-10-06, three real turns with a
  probe plugin on `session.hook("context")`, plus a read-only scan of the host binary's
  `LLM.Content` union). Message shape is `{id, role, metadata, content:[…]}`; the part types
  that actually appeared, with their key names: `text` → `type,text,providerMetadata`;
  `reasoning` → `type,text,providerMetadata`; `tool-call` → `type,id,name,input,
  providerExecuted,providerMetadata`; `tool-result` → `type,id,name,namespace,result,
  providerExecuted,cache,metadata,providerMetadata`; `media` → `type,media,filename,metadata`.
  The binary's union also names `compaction` and `effort`, which were never observed in a turn.
  This is why the prune layer's first version was inert: it accepted only `type:"text"`, and the
  bulk of a real request is `tool-result`/`tool-call`. `[L]`

### 2026-10-07 — the 1.7.1 cut: the 75% trigger is gone, and why the readers stayed `[L][R][D]`

**Decision (user, 2026-10-07).** The early-compaction trigger shipped in 1.7.0 was removed
outright: the host owns when a conversation is summarized, and a plugin that summarizes a live
session on its own takes a context-losing action the user did not ask for. This is a
`[D]`+product decision, not a measurement — recorded here because the *other* two facts below
are measurements, and a future reader will otherwise look for a falsified claim that does not
exist.

**What was removed.** `src/host/v2-compaction.ts` (the whole layer: `applyV2EarlyCompaction`,
`resolveCompactConfig`, `CompactReport`, the `session.hook("context")` registration and the
`observeUsage` tap), the `onUsage` option on `applyV2EventFeed`, the `compact` input and the
`ctx.session.compact` capability row in `v2-capabilities.ts`, the `compact_*` counters on both
the `v2-surface` and `v2-shutdown` rows, the `v2-compact` trajectory line, the three
file-overridable registry keys (`compactTrigger` / `compactAtPercent` / `compactMinMs`), and
the `compact` seam on the test fake. An operator's `team-mode.jsonc` that still names those
keys now collects them as UNKNOWN keys (a boot warning), which is the honest outcome: a knob
whose feature is gone must not keep reading as if it did something. `[R]`

**What was kept, and it is not sentiment.** The four pure usage readers (`readUsedTokens` /
`readModelKey` / `lastUsageOf` / `percentOf`) moved to `src/host/v2-usage.ts` because
`src/host/v2-prune.ts` still computes ITS OWN threshold from the same formula and the same
`ctx.model.list()` → `limit.context` denominator. Copying them into the prune layer instead
would have left two definitions of "how full is this window" free to drift, and the evidence
below is the reason each branch of those readers exists. `[R]`

**The evidence that shaped them (unchanged, re-stated so it is not lost with the module).**
- Context usage lives ONLY in the `session.usage.updated` event. `session.hook("context")`
  hands over the assembled messages and those messages carry no token counts: a second turn
  that DID contain an assistant message still logged `source=no_usage messages=3` (run
  `r-20261005-235343-114738`). The denominator is `ctx.model.list()`'s `limit.context`; the
  numerator is the event. `[L]`
- The readers therefore accept every location the host has actually used (`tokens` /
  `metadata.tokens` / `info.tokens` / `usage`) and return `null` — never `0` — when they
  find none, because "we did not find them" and "usage is zero" must not collapse into one
  number. A model the catalog does not describe gets `percentOf` = 0, never a guessed window. `[R]`

**What 1.7.1 does NOT change.** The host's own compaction is still supported, not intercepted:
`TM_COMPACTION_CONTEXT` (the survival list on `session.hook("compaction")`) and
`TM_COMPACTION_AUTOCONTINUE` are untouched, `compaction_lines` still rides `tm_stats`, and the
`ctx.session.compact` seam stays declared in `src/host/v2-types.ts` with a "DECLARED, NOT
CALLED" note — a future layer would otherwise have to re-probe a seam the 2.0.23 probe already
settled. Context Pruning (`TM_PRUNE`, default 70%) is a different mechanism: it rewrites settled
message BODIES into pointers inside an outgoing request and never asks the host to summarize
anything. `[R]`

### 2026-10-07 — the agent ID is the FILE NAME, and a case-only difference is not cosmetic `[L][R]`

**Measured on 2.0.24 / 2026-10-07 (this machine).** The global config directory held
`agents/team.md` — lowercase, left over from the pre-1.7 naming — while the generator had been
"writing" `agents/Team.md` on every install since. The host was asked directly:

- `opencode-cli run --standalone --agent Team --model nope/nope "x"` → `Agent not found: "Team"`
- `opencode-cli run --standalone --agent team --model nope/nope "x"` → resolves (fails only on
  the fake model: `Model unavailable: nope/nope`)
- `opencode-cli api get /api/agent?directory=…` → `{"id":"team","name":"team",…}` for the lead

So the on-disk spelling IS the registered id, and the installer's own
`default_agent: "Team"` named an agent that did not exist. Per the agents doc the fallback for
an unresolvable default is `build` — silent, which is exactly the failure the installer's
"write `default_agent` LAST, and read it back" rule exists to prevent; the read-back cannot see
it, because the key IS on disk and the ID is what is wrong. `[L]`

**Why every install failed to fix it.** `writeFileSync(<dir>/Team.md)` on a case-insensitive,
case-PRESERVING filesystem opens the existing `team.md` and leaves that name alone — and the
reclaim pass deliberately refused to delete the case-only entry (deleting it would delete the
file just written: the #47/#48 guard). Nothing in the pipeline could ever change the spelling.
The fix is an explicit two-step rename (`team.md` → temp → `Team.md`; a case-only `rename` on
win32 is itself a no-op), performed ONLY on an entry the identity verdict has already PROVEN is
the same file as a target, with a restore path if the second step throws. `[R]`

**The lesson, stated in the general form.** "Is the tool loaded" and "is the file on disk" were
both yes here — the two checks the installer prints. What no check covered was *which id the
host derives from it*, and that is the difference between Team being the default and a silent
`build`. A verifiable claim has to name the artefact the host actually keys on (the FILE NAME),
not the one we wrote (the path we computed). `[R]`

### 2026-10-18 — the request-layer `temperature` fill is gone, because a field we added broke other models `[L][R]`

Since the v2 port the request layer wrote `temperature: 0.2` into every Team request that
carried none (`v2-session.ts`, gated on `event.options.temperature === undefined` so a user's
model variant always outranked us). The reason was determinism — the reply skeleton and the
routing table both depend on the model following format, and 0.2 was our one lever on that.

**What we had not accounted for: the field is not universally accepted.** Some providers reject
`temperature` outright, and a request that carries it fails at the provider rather than at our
gate. Because we wrote the field whenever the host left it absent, we converted a request that
would have worked into one that could not — for those models the plugin was the outage. `[L]`

So the whole surface is removed rather than defaulted: the request-layer write, the
`options.temperature` plugin option and its boot field (`request_temperature`), the capability
row that reported it, the `温度 …` line in `tm_stats`, the six `temperature: 0.2` entries in
`src/agents.ts` (which never reached the runner anyway — the generator does not emit the field
into `agents/*.md`, so they were a claim with no mechanism behind it), the `temperature?:
number` on `AgentConfig`, and the v1-only `agentTemperature` key. A `team-mode.jsonc` that
*uncomments* `agentTemperature` is now reported as an unknown key (warned, never applied) — the
registry is the only source of known keys — while the auto-created inert template keeps it as a
comment line, so an existing install sees nothing change until someone edits that line.

**The regression test runs the other way now.** `test-v2-adapter.mjs` no longer asserts 0.2
lands on the request; it asserts we write **no** `temperature` at all, and separately that a
temperature already on the request is never touched. A test that asserted the old behaviour
would have failed the fix; a test that only asserted absence would not catch us re-adding the
overwrite path. `[R]`

**The lesson, in the general form.** Adding a field to somebody else's request is not a
no-op because it is "only a default". The host assembled a request that worked; our fill made
it a request some providers refuse. A plugin that improves determinism on one model can
therefore remove compatibility on another, and the compatibility cost is invisible in our own
logs — it shows up as somebody else's API error. `[R]`

### 2026-10-21 — host 2.1.x: where its release notes actually live, and the #57260 contract renames that bind our seams `[D][L]`

**Where to look.** The desktop shipped 2.1.2 (`opencode-cli.version` = `2.1.2`; boot log
`msg="cli starting" version=2.1.2 channel=latest`). `api.github.com/repos/sst/opencode/releases/latest`
answers **v1.19.3** — the 2.x desktop line is not published as a GitHub release of that repo,
so `/releases/latest` (which also skips prereleases) is the wrong source and a search there
finds nothing. The authoritative notes are `https://opencode.ai/changelog`. `[D]`

**v2.1.0 is a BREAKING contract release (#57260)** — "intentional changes to public SDK, HTTP
message/event, and plugin contracts". The renames that touch our readers: tool parts lose
separate `providerState`/`providerResultState` — call and result data share `tool.native`
(success/failure events shallow-merge native into the call's native, result wins on duplicate
keys); `SessionCompactionResult.providerState` → `native`; compaction `recent` →
`metadata.keepID` reference; event names `session.tool.called` / `session.tool.success` /
`session.tool.failed` / `session.step.ended` / `session.step.failed` /
`session.compaction.started|ended`; `Credential.Key.configuration` removed (writes use
`metadata`). Our seams named in the risk list: `v2-offload.ts` (native-result shape measured as
`{content, metadata, output}` on 2.0.16), `v2-subagent.ts` (`result.metadata.sessionID` off the
ack), `v2-prune.ts` (parts-by-shape), `v2-events.ts` (whitelisted event NAMES — a renamed event
arrives as unrecognised and is counted, never forwarded on a guess), `v2-session.ts`
(compaction hook `output.context`). The design law caps the blast radius: an unrecognized shape
is left alone and COUNTED (`unknownParts`, `unmatched`, `scope_unknown`), so the expected failure
mode on a drifted field is silent degradation visible in `tm_stats`, not corruption.
Post-install checks owed on 2.1.2: the `v2-boot` row, a native `shell`/`read` result actually
offloading (`native:shell offloaded:true`), a background child settling via injection, and the
`v2-surface` counters' `unmatched`/`unknownParts` deltas. `[D]`

**v2.1.2 (#57146, #57589) adds `retryAfterMs` to structured session errors** and fixes retry
timing being dropped from quota/rate-limit/provider-internal errors. Our retry governor
(`v2-retry.ts`) parses `Retry-After` out of the error TEXT only — the structured field is a
follow-up read point (the 1.7.8 ladder is fixed 5s/10s/20s per the user's ask regardless, so
this is an enrichment, not a break). Also relevant: #54276 fixed Code Mode async jobs
interleaving (our `execute` programs), and #57416 keeps locations loaded while long tools run
(the new HTTP ladder's worst case is ~115 s single-URL, ~165 s across redirect hops).
v2.1.0's `experimental.todo` (a TUI `todowrite`) is config-gated and off by default —
`tm_ledger` remains our lead's ledger. `[D]`

**Live evidence, same day `[L]`:** this session ran on 2.1.2 with the installed 1.7.7 plugin —
three forced-background `subagent` dispatches each settled and their full bodies were collected
(the completion envelope injection path works on 2.1.2), and the boot probe against the real
config shows `loading plugin … @te-river/opencode-team-mode@latest` from the host cache with the
`[team-mode] v2 人格已启动` note and no load failure.

**The reload path is broken on 2.1.2 `[L]`:** `opencode-cli reload` dies with
`ServiceUnavailableError: TypeError: o is not a function. (In 'o()', 'o' is an instance of Object)`
inside `ServerProcess.start` (exit 1); from another cwd the same trace shows
`at Worktree.refresh`. The control that localizes it: `reload --standalone` in a fully
redirected sandbox with an EMPTY config answers `Configuration reloaded` exit 0, while
service-attach reload crashes even with an empty `OPENCODE_CONFIG_DIR` and a healthy
`service status` — so the bug is the background-service attach / worktree-refresh path in the
host binary, not config content and not plugins (plugin code never runs in the CLI process).
The desktop UI surfaces the same TypeError on its plugin-update toast, and
`opencode plugin update <pkg>` reports "Plugin is not configured" for a globally configured
plugin (both with and without the `@latest` suffix). Upstream issue filed as
anomalyco/opencode#57719; our docs/installers now tell users to restart the app instead.
**The official restart command — verified 2026-10-21 `[L][B]`:** `opencode service restart`
("Restart the background server") stops and re-ensures the managed server
(`restart = Ct.stop({pty:"handoff"}) + Ct.ensure(...)` in the binary); a sandbox lifecycle
(`service set port 45279` → `start` → `status` → `restart` → `stop`, all exit 0) shows the
restart really swaps the process (pid 18980 → 17860, same URL), and the sandbox `start` failing
with "port 45278 already in use" proves the managed service IS the desktop's embedded server.
It is now the documented activation path in `docs/installation-v2.md` and the installers;
**Measured 2026-10-22 `[L]`: the open session SURVIVES a restart.** Two
`opencode service restart` runs during a live 2.1.2 session: the conversation history came
back intact, the desktop reconnected to the new server, and the session continued — only the
IN-FLIGHT tool call was aborted (`Tool execution interrupted`) and had to be re-issued. The
user separately reported (2026-10-22) that OpenCode now recovers sessions after a restart,
which matches this measurement. So restart is the safe mid-session activation path: budget for
one lost tool call, not for a lost conversation.

### 2026-10-21 — the plugin ctx's session METHODS surface is richer than we declared: `synthetic` is callable, and it is the retry seam `[L][B]`

Two earlier claims — "there is no seam to retry a failed request" (the retry module header) and
"deliberately NO prompt point" (`v2-types.ts`) — were about the HOOK surface, and for hooks they
stand: `session.hook("prompt")` fires 0 on 2.0.x. The METHOD surface was never enumerated:
`V2SessionDomain` carried an index signature plus three declared members, and nobody had asked
the host what else it exposes. A zero-token sandbox probe (throwaway plugin under
`OPENCODE_CONFIG_DIR/plugins`, `run --standalone --model nope/nope`, a bogus sessionID so no
real session is touched) answers on 2.1.2 `[L]`:

```
keys: hook list create get remove switchAgent switchModel prompt generate command
      compact synthetic interrupt update move wait context
typeof synthetic / prompt / wait / generate = "function"
synthetic({})                                        → threw: Missing key at ["sessionID"]
synthetic({sessionID:"ses_probe_nonexistent"})       → threw: Session.NotFoundError
```

The decode errors ARE the proof of dispatch — the call reaches the host's validator and its
session store, not a stub. The binary agrees `[B]`: the plugin bridge maps the domain literally
(`synthetic: t(P["session.synthetic"], e.session.synthetic)`), and the HTTP-API text for the
same route reads "Durably admit synthetic session input and **schedule execution unless resume
is false**", schema `{id?, text, description?, metadata?, delivery?, resume?}`.

What this changes: the retry governor no longer only *tells* the model what wait it owes —
③ this release performs the wait itself. The layer schedules
`ctx.session.synthetic({sessionID, text:"[Team 自动重试 N] …", resume:true})` at each ladder
rung — one re-drive per rung within `retryMaxRetries`, never for a session the scope has not
seen, cancelled the moment `session.retry.scheduled` shows the host retrying or the session
assembles a request on its own. A hard quota is re-driven only at a provider-stated retry time,
because waiting is the one thing that cannot help an exhausted allocation otherwise. What stays
true: a plugin still cannot INTERCEPT the model's own retry — it can only re-drive execution at
seams the host itself admits. `prompt` exists too and is deliberately unused: a plugin writing
a user-role message would impersonate the user, where synthetic input is the designed non-user
channel.

## 2026-11-19 · 预览上限默认 80 → 120

`previewMaxTokens` 的默认值在 2026-11-19 从 80 提到 120（单一真源 `src/tm/config-layers.ts`）。
本文件更早处出现的 `≤80-token` 字样（如 :178 那次"表格被压成预览"的事故记录）是**当时的实测**，
不回写；当前默认以上述注册表为准。

## 2026-12-05 · host 2.4.4：完成信封改名、命名空间工具的两个 seam、`ctx.agent.default` 与 AgentDraft

**完成信封改名，且旧 matcher 的失败是静默的 `[L]`.** 2.4.4 父会话里收到的注入标签逐字为
`<background-result kind="subagent" sessionID="ses_…" state="completed" description="…">`。
历史扫描（`src/host/v2-subagent.ts`）与正文解析（`src/task-offload.ts`）当时各自只认 `task` /
`subagent`，于是 `completion_envelopes:0` / `completion_settled:0` / `native_envelopes:0` 落在一个
已经结束的子会话旁边——一个读起来像"没派发/没有大结果"的零。现在三种写法（`task` / `subagent` /
`background-result`）**必须同时被结算与取正文两路接受**，标签名单唯一真源是
`HOST_COMPLETION_TAGS`，两路共用 `partInjectionReading` 一个门；会话 id 文法唯一真源是
`SESSION_ID_SRC`，本轮放宽到允许内部下划线——旧的窄类把 `ses_child_9` 截成 `ses_child`，
会生成一条幻影子会话行。结算语义同理收成 `historyStateOf` 一处：`completed|succeeded|done` 才算
结算，`state="interrupted"` 与未识别状态归 `error`（2.4.4 上 `interrupted` 曾被读成已结算）。
part 标记三态由 `injectionMarkOf` 判定：`host|typed|unknown`，`typed`（`synthetic:false`）不结算
也不取正文，`unknown` 仍按位置判据接受。`quoted` / `malformed` / `typed_refused` / `unmatched_tag`
四格各自计数——"我们拒绝了"和"宿主没注入"不是同一个下一步。ACK 没有第二道 synthetic 门：
裁决先验是 `claimNamedChild` 的 `session.get → parentID === caller`（本轮实测
`session_get_shape="sessionID"`、`resolved=1`）；残留风险如实保留——一个**真实已结算**子会话的
ACK 被人粘贴进历史，仍会把它复活成 `running` 候选。

**命名空间工具：`browser` 是唯一有具名 action 的，`automation_*` 根本不进 `permission.evaluate` `[L]`.**
同一轮（`r-20261205-004056-a85e5a`）的 `v2-surface` 行：
permission.evaluate 的 action 集合是 `browser edit external_directory glob grep read shell
subagent opencode_list_mcp_events`（外加本轮其它 action），`execute.before` 的实际工具名是
`automation_list opencode_list_mcp_events opencode_worktree_list browser_tabs_* tm_* …`。三个事实：
① `automation_*` 从未出现在 evaluate，而 `browser` 出现了——所以 `browser` 保留具名 action，
`automation` 不写三元组（给宿主从不 evaluate 的 action 写 allow/deny 是声称不存在的治理）；
② `opencode_*` 在**同一个宿主构建里不一致**：`opencode_list_mcp_events` 被 evaluate，
兄弟 `opencode_worktree_list` 没有——靠 action 名治理不了；③ `browse_*`（MCP 工具）是逐工具 evaluate 的，
而宿主内建的 45 个 `browser_*` 工具共用 `browser` 一个 action（`execute.before` 里见到的是
`browser_tabs_*` 等工具名）——所以治理按工具名，不按 action；`generate_image` / `generate_video` /
`opencode_session_move` 两个 seam 都没出现（该轮没调用）——未观测的名字**不凭记忆写规则**。结论：门禁只能落在
`execute.before`，按工具名的动词形状 + 角色判定（读放行、写仅领队、未识别形状放行并计数
`hostns_unshaped`）；`generate_*` 暂不设规则，等下一个有直接证据的宿主。

**`ctx.agent.default` 与 AgentDraft——"存在且不抛"不等于"生效" `[L]`.** 2.4.4 运行时
`ctx.agent` 的 own props 恰为 `get, list, reload, transform`，`typeof ctx.agent.default ===
"undefined"`（2.1.4 的旧结论对运行时仍然成立）。`default(id)` 住在 `ctx.agent.transform` 回调收到的
**AgentDraft** 上（own props `default, get, list, remove, update`），本轮实测它存在且调用不抛。
但三条零 token 的症状层读取都取不到"它真的改了默认角色"的证据：二进制里 `default_agent` 是配置键，
`agent.default` 落在 108 MB 运行时区，都不构成 arrival 证据——所以文档写成两句（运行时没有 /
AgentDraft 上有但生效未证实），代码继续不调用它，默认角色仍由安装器最后写 `default_agent`。

**ctx 形状 `[L]`.** 2.4.4 顶层 26 个域；`experimental` = `artifact, automation, generate, push,
terminal`（`experimental.automation` = `create/list/delete`，2.4.1 起 Effect/Promise 插件可用）。
`session.children` **不存在**；`session.get` 的会话记录**没有 `agent` 字段**——因此
`applyV2NonLeadBackgroundDeny` 的角色回退只能靠事件/已学角色，一个叫不出角色的调用计
`noAgentSkipped` 并原样放行，`scope_unknown` 会真实出现，而不是 bug。

**二进制扫描 `[B]`.** `default_agent` 在宿主二进制里 5 处命中（配置键）；`agent.default` 命中落在
108 MB 运行时区；`AgentDraft` **0 命中**——这是类型名在打包时被擦除，**不构成"宿主没有这个类型"的
证据**，只能证明"别拿类型名当扫描依据"。

**两个观测面的边界 `[L]`.** `delivery` 是 `direct|catalog|unknown` 三态，缺失 `codemode` 字段记
`unknown`，绝不渲染成 `direct`；`probe_envelope_tags` 记录探针实际见到的标签名。
`session.hook("http.request")`（2.4.4）本轮只做观测（ADR 候选 2）：只记名字/计数/布尔，全仓
**不写 `event.response`**——回答或改写模型 HTTP 会踩前缀缓存、Team 隔离与重试归属三条已定原则。

**症状层需要重装 + restart，role 文件重生成不承载代码 `[L]`.** 2.4.4 上
`opencode-cli run --standalone --model nope/nope` 仍不落会话（本轮实测：沙箱 store 与真实 store
没有同名会话），可继续作零 token 取证。但门禁/观测代码住在 `dist/` 的已安装副本里：
`node scripts/gen-v2-config.mjs` 只在 prompt 或权限三元组变更时需要；让代码生效必须更新安装副本
（`scripts/install.ps1`）并 `opencode service restart`。把 `agents/*.md` 重生成当"部署"是错的，
把 `dist/` 重建当"到达"也是错的——arrival 的判据仍是宿主自己的 log 行或新 `v2-boot` 轨迹行。

## 2026-12-05 · 2.x 插件**能**注册 agent：官方契约 + 2.4.5 沙箱实测（推翻"不能创建"）

**旧断言是错的，但按本文件头部的规则不回头改写日期条目 `[L]`.** 官方插件文档
`https://opencode.ai/docs/build/plugins/server` 原文：**"Register a new agent with
`editor.update`. If the ID already exists, it edits that agent. Otherwise, it creates one…"**，
以及 **"Register a transform to inspect, create, update, remove, or select the default
agent."**；接口签名是 `interface AgentEditor { list(); get(id); default(id); update(id, fn);
remove(id) }`——`update` 本身就是 upsert，"没有 `add`"不等于"不能创建"。本仓此前多处（含
AGENTS.md 的旧句、本文件 2026-09-25 那节 :71、`docs/research/host-subagent-injection.md:15`）把这两件事读反了；本轮只改
**当前规则**的措辞，旧条目（含被原样移入本文件的 2026-09-25 快照）按文件头部的规则保留原样，
作为"当时信了什么"的记录。

**2.4.5 零 token 沙箱实测：创建 → 读回 → 删除全部成功 `[L]`.** 在 `setup` 里
`ctx.agent.transform(e => e.update("probe-created-245", …))` 之后，
`ctx.agent.get({agentID:"probe-created-245"})` **返回了被创建的 agent**
（`{id,name,request:{…},description,mode:"primary",hidden:false,permissions:[…]}`）；
`editor.remove("probe-created-245")` 也成功。命令侧同类：`ctx.command.transform` 存在。

**同一轮读到的会话面 `[L]`.** `ctx.session.list` 返回 `{data,cursor}`，且会话记录**没有
`parent` 字段**（父链只能经 `session.get` 或事件取得）；`ctx.session.wait({sessionID})` 存在，
传一个假 id 报 `Session.NotFoundError`——decode/存储错误正是"调用确实到达宿主"的证据。

**仍未证实的两件事——在真机验证之前，文件才是契约 `[L]`.** ① 插件运行时注册的 agent
**能否活过配置目录合并、进入真实请求的 agent 清单**：`nope/nope` 沙箱不装配请求，没有观测口径；
② `editor.default(id)` 调用不抛，但"是否真的改了默认角色"仍无症状层证据。所以本包继续用
`scripts/gen-v2-config.mjs` 生成 `agents/*.md` / `commands/*.md`：权限矩阵在文件里是显式、
可评审的，而运行时注册的 agent 默认 `permissions` 是放宽的——不写 permissions 就等于静默的
安全回退。

## 2026-12-05 — 2.4.5 复核（怀疑式翻新）

> 本节是**新增的日期条目**，不回头改上面的旧条目（文件头部的规则）。来源标记沿用
> `[B]` 二进制读取 / `[L]` 实机（沙箱或真实会话）/ `[R]` 本仓代码 / `[D]` 官方文档。
> 本轮全部是 `[L]` + `[D]`，没有新的 `[B]`。

**一句话：** 2.4.5 推翻了四条旧记录（权限 action 名、`.opencode/plugins` 发现、「插件不能弹窗」、
`prompt` hook 0 次），并补齐了三条已测量但尚未落到规则里的事实（`session.list`/`wait` 形状、
`read` 的附件口径、完成信封的三种写法）。**旧条目保留原样**，这里是它们之后的翻新。

### 1. 权限 action 名：`write` 工具上报的是 `edit` `[L]`

真实会话的轨迹行是 `guard_actions … edit=18`，整行**没有 `write` 键**；同一会话的 `probe_actions`
也只有 `edit`。官方 2.4.5 的 action 表（`read / edit / glob / grep / shell / subagent / skill /
question / webfetch / websearch / external_directory / <server>_<tool> / opencode_*_mcp_resource /
execute`）同样没有 `write` 和 `patch`。

结论：`v2-permissions.ts` 里 `write` 与 `apply_patch→patch` 的 triple **从未命中，是死规则**；
`pathGuard` 的 `write` 分支同理（`write` 根本不会以 action 名到达）。这是文档记录，代码修复
另包；在修复落地前，任何"我们 deny 了 write"的说法都是过度声称。

### 2. `.opencode/plugins/` 自动发现：2.4.5 实测生效 `[L]` + `[D]`

把 `discover-probe.js` 放进 `<workspace>/.opencode/plugins/`，2.4.5 的 boot 日志出现
`loading plugin id=…discover-probe.js entrypoint=…`，插件**执行并写了自己的日志文件**。
官方 `https://opencode.ai/v2/docs/plugins/` 也写明 `.opencode/plugins/` 会被自动发现。

因此 `docs/research/agent-data-exchange.md:112` 记的「放进 `<workspace>/.opencode/plugins/*.mjs`
没有被加载（2.0.16，三轮无一条日志）」**只是那个 build/布局的结果，不是契约**；本文件与
`docs/research/plugin-loader-contract.md` 里描述 `config.plugins` 的条目只覆盖那一条路径，
不构成对目录发现的否定（loader 页 §8 已加注）。

### 3. `ctx.permission.assert` 存在："插件不能弹窗"过宽 `[L]` + `[D]`

`ctx.permission.assert` 在 2.4.5 沙箱里 `typeof === "function"`；官方文档称它在 ask 时可向用户
弹窗。沙箱里对一个**没有匹配 action** 的调用，`assert` **没有返回**（疑似在原地等待应答）——
这正是"它能到达对话框"的反面证据，但还不是症状层证据。

所以措辞改成三句话：① 2.x 的 **ToolContext 没有 `ask`**（这条仍是硬事实，`askFnOf` 照旧报
unavailable）；② 插件侧的同意面**可能**是 `ctx.permission.assert`；③ 弹窗行为**待真实回合验证**，
在此之前受治理调用继续 fail-closed。旧句"v2 gives a plugin no dialog to raise"按此收窄，
不再是"任何形式的同意面都不存在"。

### 4. `session.hook("prompt")`：旧断言是 2.0.16 的 `[D]` + `[L]`

官方 2.4.5 文档说 `prompt` hook **可变**，且对**真实用户 prompt** 触发；`synthetic` / shell /
compaction / move 不触发。我们 `2026-09-28` 那节写的 `session.prompt fired 0` 是 **2.0.16 的
测量**，2.4.5 未复测——它可以继续作为"当时那个宿主不路由"的记录，**不能再被引用为"宿主不提供
prompt 钩子"**。`session.model.request` 的"6 次但无消息列表"同样只属于那次测量。

### 5. `ctx.session.list` / `wait` 的形状 `[L]`

沙箱插件读回：`ctx.session.list` 返回 **`{data, cursor}`**；会话记录的键是
`cost, id, location, model, projectID, time, tokens`——**没有父字段**。`ctx.session.wait({sessionID})`
存在；传一个假 id 报 `Session.NotFoundError`（decode/存储错误 = 调用确实到达宿主）。
后果：父链只能经 `session.get` 或事件取得，`tm_join` 不得从 list 记录推断父子关系。

### 6. `read` 的边界：工具层与模型层要分开报 `[D]` + `[L]`

官方 `https://opencode.ai/v2/docs/tools/`（2.4.5）：文本分页 2 000 行 / 50 KiB；附件只接受
PNG / JPEG / GIF / WebP / PDF（≤20 MiB）；其他二进制失败；**PDF 还要求模型本身支持**。
今日实测：模型对 PDF 报 `this model does not support pdf input`——这是**模型能力拒绝**，不是
`read` 拒绝。两个失败面必须分开写，否则下一次会把"换模型"误诊成"工具坏了"。

### 7. 完成信封：三种写法 + 单源（已落地）`[R]`

`task` / `subagent` / `background-result` 三种写法由 `HOST_COMPLETION_TAGS`（`src/task-offload.ts`）
一处识别，`SESSION_ID_SRC` 是唯一的 session-id 文法；`write` 没有 action（与 §1 同一事实）。
`2026-09-25` 那节记录的 `task_envelopes: 0` 教训仍然成立：**一个匹配器认出 0 条，不等于宿主
没有信封**，所以 `native_envelopes`（认出）与 `native_offloaded`（改写）必须分开计数。

### 待探针（15 条）与验证配方

> ID 沿用 lead 探针台账的编号。本轮只拿到编号清单，问题按本文件已记录的证据面归位；
> 若与台账原文有出入，以台账为准。**纪律：** 先沙箱（`nope/nope`，`HOME`/`USERPROFILE`/`TMP`/
> `TEMP`/`OPENCODE_CONFIG_DIR` 全部重定向 + `TM_STORE_RECLAIM=off`）；沙箱装不了请求、模型与
> 真实 prompt，所以带"真机"的条目必须逐次经用户批准、并声明会落一条会话；R6 口径照旧——只记
> 名字/计数/布尔/长度，不落值、路径或命令行。

| ID | 问题 | 验证配方 |
|---|---|---|
| A10 | `ctx.permission.assert` 真实语义：弹窗？返回值？超时？ | 沙箱已证"存在 + 无匹配 action 时阻塞"；真实回合对一个 `ask` action 调用它，记录对话框、返回值与耗时。未过验证前文档只写"存在" |
| A12 | 每个内置工具在 `permission.evaluate` 上报的 action 名（`write→edit` 之外的 `apply_patch` / `edit` / MCP 工具） | 真机一轮 `TM_V2_PROBE` JSONL + 轨迹 `guard_actions`，逐工具触发一次；或对 2.4.5 二进制窗口扫描 tool→action 映射 |
| A13 | `ctx.session.wait({sessionID})`：何时 resolve、有无超时参数、能否等子会话 | 沙箱插件对自身与假 id 调 `wait`（假 id 已得 `Session.NotFoundError`）；父子腿需真机 |
| A20 | `ctx.session.list` 的 cursor 语义与覆盖范围（含不含子会话） | 沙箱插件调 `list()` / `list({cursor})`，只记键名、条数、cursor 是否推进；不落记录内容 |
| A21 | `session.hook("prompt")` 在 2.4.5 的触发与可变性 | 真机一条用户 prompt（需批准），hook 只记 `fired`、parts 数、改写是否生效；`nope/nope` 不装配 prompt，测不了 |
| A22 | `AgentDraft.default(id)` 是否到达症状层 | 沙箱只证"不抛"；真机看 desktop picker + `default_agent` 文件读回（HTTP 需 `service.json` 凭据，属越界，不碰） |
| B3 | `.opencode/plugins/` 的发现边界：裸 `.js`/`.mjs`/`.ts`、包目录、workspace vs 全局 config | 沙箱 boot × 4 布局，一次只变一个变量，grep `loading plugin` 行；2.4.5 已验证裸 `.js` 一例 |
| B4 | 2.4.5 完成信封的实际写法与合成标记 | 真机一次 `background:true` 子代理；或读回一个已存在的父会话 `ctx.session.context`，按 `HOST_COMPLETION_TAGS` 统计命中（不落正文） |
| B7 | `session.hook("context")` 的 denied-tool 删除在 2.4.5 仍生效 | 真机 `TM_V2_PROBE` 看 `tools_in_request` 名单；沙箱不装配请求，只能 fake-ctx 回放 |
| B8 | `tool.execute.after` 仍对原生工具触发（offload 覆盖） | 真机一次大文件 `read` / `shell`，看轨迹 `native:` 行与 `probe_target`；2.0.16 的 `native_tokens_saved` 只作历史 |
| B13 | `session.hook("compaction")` 仍被调用（保命清单） | 真机触发宿主压缩（最贵）；或先查 2.4.5 是否仍暴露 `ctx.session.compact`，沙箱调它观察 hook 是否 fire |
| B14 | 2.4.5 的事件流名字集合（`session.idle` 等是否改名） | 沙箱插件订阅 `ctx.event.subscribe()`，打印 type 名与计数 30 秒（失败前的事件很少）；真实回合补全 |
| B19 | keyed session instructions（`ctx.session.instructions.entry.put/list/remove`）在 2.4.5 可用且可读回 | 沙箱插件 put → list → remove，只记键名、字节数、是否抛；零 token |
| C8 | `read` 附件口径：PNG/JPEG/GIF/WebP 通过、PDF 取决于模型、其他二进制报错 | 官方 `[D]` 已定工具层；真机各读一次小 PNG 与 PDF，分别记录工具层与模型层的错误文本 |
| C10 | `ctx.storage` 与 `ctx.rpc`（goal）在 2.4.5 的命名空间与能力 | 沙箱插件 `Object.keys` 两个域 + 一次 set/get + `ctx.rpc(opencode.goal)` 的 `get`，只记键名与是否抛，不落值 |

## 2026-12-10 — host 2.5.1：`read` 开始接受音频/视频（Gemini 原生 API 限定）

- **宿主**：`opencode-cli.version = 2.5.1`（mtime 2026-12-10 03:34）。
- **官方 changelog v2.4.6（Dec 8）原文**：`Audio and video file reading — Read supported audio and
  video files directly with the read tool on Gemini native APIs (generate-content and
  interactions), with dedicated rolling media budgets and compaction size estimates. #68384 #68388`
- **2.5.1 实测**（真实 `read`，仓库内临时 3,244 B 正弦 WAV、内容可解码）：工具层返回
  `Audio read successfully`；紧接着模型层报
  `ERROR: Cannot read "…tone.wav" (this model does not support audio input). Inform the user.`
  ⇒ **工具接受音频，能否"听"取决于模型是否支持音频输入**——与 PDF 完全同一模式。
- **两条路径不要混**：`read`（工具）与"提示词附件"是分开的。`/docs/attachments#Formats` 仍是
  文本 / 目录 / PNG/JPEG/GIF/WebP / PDF，并明说
  `AVIF, BMP, audio, video, and other binary prompt attachments are not included in the model request.`
- **同轮记录的 v2.5.0 / 2.5.1 无关变化**：远程 MCP 共享单连接（`pool: false` 可退）、Copilot Auto 三档、
  Home 跨服务器按标题搜索、blob hash 迁移在下次启动重试、Windows `.cmd`/`.bat` 参数含换行时跨平台修复、
  撤销回退位置修正。

## 2026-12-17 — host 2.6.0 探针坐实的四件事实（含提示词/文档同步）

- **`opencode_session_*` 是扁平名。** 2.6.0 的会话工具名是扁平拼写
  （`opencode_session_create` / `_prompt` / `_rename` / `_move`；源码
  `tool/runtime.ts` 的 `effectiveName`，另见二进制字符串
  `Deprecated: opencode.session.create and opencode.session.prompt are now always available in local sessions.`）。
  `v2-hostns-gate.ts` 因此把 `prompt` / `rename` 加进 `WRITE_SEGMENTS`——此前
  `opencode_session_prompt` / `opencode_session_rename` 落到 `unshaped` 而放行了专家角色。
- **`subagent_depth` 默认 1 → 2（二进制）。** 内置 `general` 自己也能派子代理，而
  `general` 是 foreign 会话、我们的 scope 层看不见。`applyV2BackgroundForce` 的嵌套封口
  因此从黑名单改成**白名单**：非领队 ours（brainstorm）的 `subagent` 目标只放行六个专家
  （architect / implementer / reviewer / tester / researcher / computerUser，强制
  `background:false`），其余目标（team / brainstorm / general / explore / 未知 / 空）一律
  抛错拒绝（`refusedNested`）。
- **`claude/openai-context-caps` 已进 `ctx.model.list()` 的 `limit.context`。**
- **HKLM Policies 层与我们 `CONFIG_KEYS` 零交集**：它不进我们的三层层叠
  （global < project < system）。
- **Console workspace 配置是已知盲区（不修，只记）**：2.6.0 的 Console workspace 可下发
  `model` / `default_agent` / `compaction` / `tool_output` / `media` / `warming` / `agents`
  （远端 allow/request 规则被剥离）；`src/host/v2-default-agent.ts` 的 `agents_default`
  只读磁盘 `opencode.json(c)`，Console 下发的 `default_agent` 对它不可见。
- **`tools.shell()` 不再返回 `shellID` / `pid`；前台 `shell` 约 10 分钟后转后台**
  （2.6.0；`shared.ts` 的时限措辞按版本限定）。
- 同期探针记录到 `experimental.step` 存在（签名未在本轮复核，先记其存在）。
