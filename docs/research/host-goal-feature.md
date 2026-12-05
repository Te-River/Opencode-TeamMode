# The host's own goal feature (`opencode.goal`) — evidence trail

> **Dated evidence file.** Every line below is what was observed on the host build named here,
> and entries are **not deleted or rewritten** when a later host changes the fact — new
> evidence appends as a new dated section. This page is the source the `tm_goal` bridge was
> written against; the rule in force lives in `AGENTS.md`, the install surface in
> `docs/installation-v2.md`.

Read-only investigation on **OpenCode host 2.2.1** (desktop, Windows). Nothing here
modifies the host, its binary, the user's `~/.config/opencode`, or the SQLite DB.
Every claim states how it was observed.

## 1. The feature exists as a plugin, not a tool

The host ships a built-in plugin `opencode.goal`. Two independent observations:

- **RPC registration in the binary** (windowed read of the executable around the
  plugin machinery): the server side registers exactly ONE method —
  `rpc.register(jee, { get: ... })`. There is no `set` / `pause` / `resume` / `clear`
  method.
- **No model-facing tool.** `ctx.tool.list()` on a live 2.2.1 session lists
  `patch / edit / glob / grep / session_rename / session_move / worktree_* / models /
  list_mcp_resources / read_mcp_resource / question / read / shell / skill / subagent /
  webfetch / websearch / write` — no goal tool. So a model can only reach the feature
  through a plugin, and a plugin can only reach it through the RPC (read) or the
  user-facing command (write).

## 2. The RPC definition and the read seam

The portable definition a plugin hands to `ctx.rpc` (this is what
`HOST_GOAL_RPC_DEFINITION` in `src/tm/goal.ts` carries):

```json
{
  "id": "opencode.goal",
  "methods": {
    "get": {
      "input": { "type": "object", "properties": { "sessionID": { "type": "string" } }, "required": ["sessionID"] },
      "output": {}
    }
  },
  "events": {
    "changed": {
      "schema": { "type": "object", "properties": { "sessionID": { "type": "string" }, "goal": {} }, "required": ["sessionID", "goal"] }
    }
  }
}
```

- `ctx.rpc` on the v2 plugin ctx is a **function of length 1** — a client FACTORY, not a
  client. `ctx.rpc(definition)` returns the per-plugin client; `.get({sessionID})` is the
  only method it carries.
- **Live-verified in a zero-token sandbox**: `ctx.rpc({...}).get({sessionID})` returned
  `null` cleanly for a session with no goal. A non-null answer is the goal object (below).

## 3. The state shape

Read out of the host's SQLite `kv` table for a live session (read-only query; no writes):

```json
{
  "id": "...",
  "objective": "...",
  "status": "active",            // "active" | "paused" | "complete"
  "reason": "...",               // present once paused/complete for a reason
  "rounds": 0,
  "maxRounds": 50,
  "stalls": 0,
  "boot": "...",
  "updatedAt": 1760000000000
}
```

Storage key: **`plugin:<utf16hex("opencode.goal")>:session:<sessionID>`** — i.e. the
goal plugin's OWN namespace, keyed by session. Our `ctx.storage` is namespaced the same
way for us (`plugin:<utf16hex(our id)>:...`), so **we cannot read that row**, and
per-plugin namespacing is the reason. That is why the RPC is the only read seam; a
storage read is not merely inconvenient, it is impossible by construction.

## 4. Objective cap (4000) — measured, not borrowed

Read out of `opencode-cli.exe` (goal module, host 2.2.1, read-only windowed scan):

- the constant is `var xy=4000, …`;
- the `/goal` command refuses past it with the host's own sentence
  **`A goal objective is limited to ${xy} characters (got ${C.length}).`**

So 4000 is **the host's** number, not our memory store's coincidentally-equal cap, and
`tm_goal` refuses a 4001-character objective **before** any read RPC or command is issued
(the host would otherwise spend a turn saying the same thing).

Related parsing detail, from the same module: `/goal <text>` treats a trimmed, lowercased
`pause` / `resume` / `clear` (and empty text = status) as a SUBCOMMAND. An objective spelled
exactly like one of those three words would therefore run that subcommand instead of setting
a goal, so `tm_goal { action:"set" }` refuses those three words.

**The quote step.** Before any of that, the host's `OL()` strips ONE matching quote pair:
`^(["'\u201C\u2018])([\s\S]*)(["'\u201D\u2019])$` → the inner text. Two consequences:

- `"clear"`, `“pause”` and `'resume'` are the SAME subcommands as the bare words — so a
  guard comparing the raw objective would let `set { objective: '"clear"' }` clear the
  user's goal. `src/tm/goal.ts` therefore compares the HOST-PARSED value
  (`hostGoalParseTarget`, the same regex) while still sending the user's original text
  verbatim; the refusal stays at `phase=args`, before any read or command call.
- the opening and closing classes DIFFER in the host's regex, so it does not require the
  two quotes to belong to one family (`“x'` is stripped too). The helper mirrors that
  exact shape rather than a tidier "same-family pair", because any mismatch one way lets a
  spelling through that the host still reduces to a subcommand, and any the other way
  rejects text the host would have accepted.
- an objective that is ONLY a quote pair parses to the empty text (= the status
  subcommand), so it is refused as an empty objective.


## 5. Writing is a COMMAND, not an RPC
The host registers a user-facing slash command `goal`:

```
/goal <objective> | pause | resume | clear
```

A plugin reaches it as `ctx.session.command({ sessionID, name: "goal", text })`.

**Fire-and-forget was measured, not assumed.** In the sandbox, a non-awaited
`ctx.session.command({sessionID, name:"goal", text:"PROBE_GOAL_FIRE_AND_FORGET"})`
produced, without anybody awaiting it:

- a goal row `{status:"active", objective:"PROBE_GOAL_FIRE_AND_FORGET", maxRounds:50, ...}`;
- a persisted kickoff message in the session: `"A goal is now active for this session…"`
  with metadata `{source:"goal", goalID}`.

That kickoff message is the host STARTING A TURN. The practical consequence: a tool that
`await`s this call parks the caller for the length of a run the caller does not own, so
`tm_goal` fires it and attaches a rejection handler instead of awaiting it. `tm_goal`'s
own reply therefore says **submitted**, and tells the caller to re-read `status` on the
next turn — the host's `"active"` is the proof, not our call returning.

## 6. Restart behaviour (why a goal can come back paused)

A host boot scans stored goals and pauses any goal that was `active` when the process
died, with `reason` ≈ `"The server restarted while the goal was active"`. So `paused`
after a restart is HOST behaviour, not a failure of the caller — worth knowing before
anybody "fixes" it by resuming in a loop.

## 7. What this means for the plugin

| question | answer |
|---|---|
| can we read the goal? | yes — `ctx.rpc` → `opencode.goal.get({sessionID})` |
| can we read it another way? | no — the state lives in another plugin's storage namespace |
| can we write it by RPC? | no — only `get` is registered |
| how do we write it? | `session.command({sessionID, name:"goal", text})`, **never awaited** |
| what does "submitted" prove? | that the command reached the host; NOT that a goal is active |
| how is "active" proven? | a later `tm_goal { action:"status" }` answering `status:"active"` |
| is there a goal tool? | no — hence `tm_goal` |

Implementation: `src/tm/goal.ts`; wiring from the live ctx: `buildGoalDeps` in
`src/host/v2.ts`; tests: `test-v2-adapter.mjs` group `4b`.

## 2026-11-01 · re-verification on host 2.2.5 (binary + zero-token probe)

Read out of the shipped binary (`opencode-cli.exe`, ~259 MB), and confirmed with a
throwaway plugin booted under `--model nope/nope` (no session, no request):

```js
Goal.State = { id, objective, status: ["active","paused","complete"], reason,
               rounds, maxRounds, stalls, boot, updatedAt }
rpc = { id:"opencode.goal", methods:{ get }, events:{ changed } }
rpc.register(Wse, { get })
write: storage.set/remove → events.emit("changed", { sessionID, goal })
Usage: "/goal <objective> | pause | resume | clear"   ·   objective cap 4000 · maxRounds 50
reviewer verdict = ["done","continue","blocked","paused","wait"] + reason + next_step
```

| claim | status on 2.2.5 |
|---|---|
| exactly one RPC method, `get` | **still true** — and still no write RPC |
| the only write path is `/goal` | **still true**; the usage string names the three subcommands we already refuse to send as text |
| `status` ∈ active/paused/complete | **still true** (unknown values are passed through verbatim) |
| `stalls` / `boot` fields | **still true** — `parseGoalState` already keeps both; `stalls` is printed, `boot` is parsed but not rendered |
| `ctx.rpc({id})` with only an id | **REFUSED** — `Object.entries requires that input parameter not be null or undefined`; the full `{id, methods, events}` definition is required |
| `ctx.session.get` shape | flat `{sessionID}` works; `{path:{id}}` fails `Missing key at ["sessionID"]` |
| **`events.changed`** | **NEW to us** — the host emits it on every write, and `client.events.on("changed", cb)` is a real subscription (`for await` loop, returns an abort function). `tm_goal` still pulls only. |
| docs coverage | `https://opencode.ai/v2/docs/goal` and `/v2/docs/commands/goal` both **404** — the feature remains binary-only |

Consequence taken: a goal ends **two** ways — the user, or the host's reviewer reading
the model's last message. The lead prompt now says so ("a goal dies two ways"), and
`status` renders `complete` as "宿主不再推进 … 这不等于验收". The `clear`/`pause` reply
carries the same warning.

Still open (not built): subscribing to `changed` so a rewrite reaches the lead without a
poll; rendering `boot`.

## 2026-11-08 · re-verification on host 2.2.6 (binary + zero-token probe)

Same method, newer host (`opencode v2.2.6`): a throwaway plugin declared
`get/set/clear/pause/resume` on the `opencode.goal` client and called each one under
`--model nope/nope` (no session, no request), plus a windowed read of the shipped
binary:

```
get    = ok:null
set    = reject: Unknown RPC method: opencode.goal.set
clear  = reject: Unknown RPC method: opencode.goal.clear
pause  = reject: Unknown RPC method: opencode.goal.pause
resume = reject: Unknown RPC method: opencode.goal.resume
storage("plugin:<utf16hex('opencode.goal')>:session:<sid>") = undefined
```

Binary (read-only window at the goal-plugin registration): `ZZ({id:"opencode.goal",
methods:{get:{…}}, events:{changed:{…}}})` and `rpc.register(Nfe,{get:…})` — **still
exactly one method**. The write path remains the host's own command
(`usage: /goal <objective> | pause | resume | clear`), and `ctx.session` on 2.2.6
exposes no goal-shaped key (`hook list create get remove switchAgent switchModel
prompt generate command compact synthetic interrupt update move wait context
instructions`).

| claim | status on 2.2.6 |
|---|---|
| no write RPC (`set`/`clear`/`pause`/`resume` absent) | **still true** |
| goal state unreadable through `ctx.storage` | **still true** (`undefined`) |
| only write path = the `/goal` command via `ctx.session.command` | **still true** (both halves exist on 2.2.6) |
| `events.changed` registered | **still true** in the registration shape |
| `tm_goal` needs a code change for 2.2.6 | **no** — its seam set is identical |

The two "still open" items of the 2.2.5 section were closed by TeamMode 1.9.7
(`watchGoalChanges` subscribes to `changed`; `status` renders `boot`), so nothing in
this file is pending on the plugin side — only the host's missing write RPC remains,
and that is the host's call.

## 2026-11-12 · re-verification on host 2.2.7 (docs face + read-only binary scan)

Docs face (all four pages read live today, not the older local research):
- `/docs/build/plugins/server` (64 325 chars): 24 ctx domains, **no `ctx.goal`**, 0 goal hits.
- Host event bus (`openapi.json`, 31 001 lines): **no `goal.*` event**; goal's `changed` rides the
  plugin RPC event surface, not the bus.
- New dedicated RPC page `/docs/build/plugins/rpc`: `Rpc.define` / `ctx.rpc.register` /
  `events.emit|on|subscribe` — the same shape reverse-engineered here; method calls are awaited
  request/response, but **no goal write method is announced**.
- RPC page, verbatim: **"Event subscriptions are live only, so disconnected subscribers miss
  events."** → `watchGoalChanges` missing `changed` across a reload/disconnect is by host design;
  the next-turn `status` pull fallback is REQUIRED, not redundant (official justification).

Binary (read-only windowed `indexOf` scan of `opencode-cli.exe`, 265 672 584 bytes, v2.2.7;
no opencode process, no session): 3 occurrences of `opencode.goal`, 2 registration-shaped.
- off=183416269: `ZZ({id:"opencode.goal",methods:{get:{input:…,output:…}},events:{changed:{schema:…}}})`
  — **still exactly one method (`get`)**.
- off=183937744: `rpc.register(upe,{get:…})` registers only `get`; the write path
  (`GoalPlugin.write`) is internal `storage.set` + `events.emit("changed")`, driven by the
  `/goal` command (`Usage: /goal <objective> | pause | resume | clear`), NOT an RPC method.
- `Goal.State` now also carries a `stalls` field (`parseGoalState` passes unknown fields through — no impact).

| claim | status on 2.2.7 |
|---|---|
| no write RPC (`set`/`clear`/`pause`/`resume` absent) | **still true — measured, not extrapolated** |
| only write path = the `/goal` command via `ctx.session.command` | **still true** |
| `events.changed` registered (live-only) | **still true** |
| `tm_goal` needs a code change for 2.2.7 | **no** — its seam set is identical |

Upgrades the 2.2.6 extrapolation to a measured fact. No new seam; the current bridge
(get RPC + fire-and-forget `/goal` + `changed` subscription + pull fallback) remains the right shape.

## 2026-11-19 · re-verification on host 2.3.2 (binary + zero-token probe + SDK type diff)

Desktop install on this machine: `OpenCode.exe` **2.3.2.0**, `opencode-cli.exe` **2.3.2**
(259 702 664 B, 2026-11-18). Note the PATH build is a DIFFERENT one:
`C:\Users\<user>\.bun\bin\opencode.exe` reports **2.3.0**, so "the OpenCode I ran" needs naming.

Zero-token sandbox probe (throwaway DIRECTORY plugin, `run --standalone --model nope/nope`;
no session, no request, no tokens). The client declared `get/set/update/pause/resume/clear/remove`
and every one was actually invoked — the declaration alone proves nothing, because
`ctx.rpc(def)` always exposes the names the caller wrote:

```
get     = ok:null
set     = reject:Unknown RPC method: opencode.goal.set
update  = reject:Unknown RPC method: opencode.goal.update
pause   = reject:Unknown RPC method: opencode.goal.pause
resume  = reject:Unknown RPC method: opencode.goal.resume
clear   = reject:Unknown RPC method: opencode.goal.clear
remove  = reject:Unknown RPC method: opencode.goal.remove
ctx.storage("plugin:<utf16hex('opencode.goal')>:session:<sid>") = undefined
tool.list() = 21 ids, none goal-shaped
```

Binary (read-only windowed scan; 3 `opencode.goal` hits, same count as 2.2.7):

```js
qpe=gee({id:"opencode.goal",methods:{get:{input:…,output:…}},events:{changed:{schema:…}}});
e.rpc.register(qpe,{get:(G)=>a(G.sessionID).pipe(…)})
GoalPlugin.write = storage.set/remove → events.emit("changed")
Usage: /goal <objective> | pause | resume | clear    · eS=4000 · MJ=50
```

| claim | status on 2.3.2 |
|---|---|
| exactly one RPC method, `get`; no write method | **still true — measured by invocation, not extrapolated** |
| the only write path is `/goal` via `ctx.session.command` | **still true** |
| `events.changed` still registered | **still true** |
| goal state still unreadable through `ctx.storage` | **still true** (`undefined`) |
| `tm_goal` needs a code change for 2.3.2 | **no** — its seam set is identical |

SDK face (`@opencode/plugin` 2.2.7 vs 2.3.2, full `dist/promise/*.d.ts` diff, cross-checked
against a live `Object.keys(ctx)` dump — the two agree exactly):

- **No new ctx domain.** 26 domains, same names and order in both versions:
  `app location options agent aisdk command credential event experimental integration mcp
  model generate permission plugin provider reference rpc session shell skill storage tool
  vcs websearch worktree`. `ctx.agent` still has no `default`.
- Added at method level: `session`'s `fork` hook (`{sessionID}`); `SessionIdleBackground` gains
  `{kind:"codemode", jobID}`; request `messages` become `Message & {metadata?}` (read-only, never
  sent to the model); `ToolContext.signal: AbortSignal` (reading it opts into a cooperative stop).
- Shrunk: `experimental.generate` becomes `Omit<…, "video">` (video is server-only now).
- `permission` / `rpc` / `agent` / `command` / `storage` / `event` signatures unchanged; `gui/` and
  `tui/` ship the same file set (comment wording only).
- Docs: `/docs/build/plugins/server` is 65 599 chars with **zero** `goal` hits; `openapi.json` is
  31 468 lines / `paths[142]` / 32 tags and carries no goal route.

## 2026-12-05 — re-verification on host 2.4.5 (zero-token read + read-only binary scan)

- **Still supported, still read-only.** `tm_goal {action:"status"}` on 2.4.5 answers
  `当前会话没有宿主目标（opencode.goal 返回 null）` — that is the *real null* branch (the seam resolved), not the
  `phase=client` / `phase=execute` absences, so the built-in `opencode.goal` plugin is still registered.
- **Read-only windowed scan of the 2.4.5 CLI** (261.8 MB, 33 × 8 MiB windows, `indexOf` only):
  `A goal is now active for this session` ×1 (the sentence `/goal` emits), `opencode.goal` ×3,
  `maxRounds` ×27, and `session.goal` ×**0** → there is still **no write RPC**; the user-facing command
  remains the only way to set/pause/resume/clear.
- **Changelog**: 2.4.3 / 2.4.4 / 2.4.5 carry no goal entry (2.4.1 fixed a cache-cost regression in long
  goal sessions), which is consistent with "the interface did not move".
- **Not re-verified**: an actual `set` — that starts the host's own goal reviewer and its continuation
  turns, so it needs the user's explicit approval; `tm_goal` still reports 已提交, never 已生效, and only
  the next turn's `get` (host `status:"active"`) counts as proof.

