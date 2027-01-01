/**
 * v2 adapter — the personality that speaks to an OpenCode 2.x host.
 *
 * Runs against the BUILT output like every other suite, against the fake v2
 * context in scripts/lib/fake-ctx.mjs.  Store roots are fresh mkdtemp dirs, so
 * nothing here touches the user's real ~/.opencode-team or any repo .git, and no
 * network call is expected to succeed — the one web assertion checks the
 * OPPOSITE: that a governed call refuses when the host offers no dialog.
 *
 * Coverage — each group exists because a live host probe measured the failure:
 *   1. registration: the nine tm_* v2 still ships land on the tool surface,
 *      tm_dispatch and the four retired names do not, and each carries a real
 *      description + a JSON Schema
 *   2. the result shape: no bare `output` anywhere (the host answers that with
 *      "Tool result declared output without an output schema")
 *   3. the retirement: tm_read/tm_grep/tm_bash are gone AND the native file tools
 *      are not denied alongside them — the ladder has to arrive, not just shift
 *   4. consent: with no ask bridge an off-allowlist fetch FAILS CLOSED and the
 *      refusal names the v2 reason rather than 旧版协议
 *   5. permissions: the v1 flat map becomes {action,resource,effect} triples,
 *      a user's unrelated rule survives, and booting twice changes nothing more
 *   6. the gaps are SAID — a config that lacks our roles is logged, because a
 *      v2 plugin cannot create an agent and silence looks like no plugin at all
 *   7. teardown disposes every registration
 */

import assert from "node:assert"
import crypto from "node:crypto"
import * as fs from "node:fs"
import * as os from "node:os"
import * as path from "node:path"
import { execFileSync } from "node:child_process"
import { fileURLToPath, pathToFileURL } from "node:url"

import plugin from "./dist/index.js"
import { agents } from "./dist/agents.js"
import { normalizeAgentName } from "./dist/identity.js"
import { commands } from "./dist/commands.js"
import { applyV2Probe, probeSummary } from "./dist/host/v2-probe.js"
import { makeFakeCtx, withCapturedConsole } from "./scripts/lib/fake-ctx.mjs"

const mktmp = (name) => fs.mkdtempSync(path.join(os.tmpdir(), `tm-v2-${name}-`))
const made = []
function workspace(name) {
  const dir = mktmp(name)
  made.push(dir)
  return dir
}

const TM_NAMES = [
  "tm_read", "tm_grep", "tm_bash", "tm_fetch", "tm_memory", "tm_search",
  "tm_webfetch", "tm_ptc_run", "tm_join", "tm_pty", "tm_stats",
  "tm_board_write",
]
/** v1's roster minus what v2 deliberately does not register. */
// v2 registers nine of the twelve: ptc_run left for the host's Code Mode,
// read/grep/bash left because the governed native tools replaced them (the
// offload layer is what made that possible, so the order matters), and tm_pty
// left because the v2 plugin ctx has no pty domain to call at all.
const V2_RETIRED = ["tm_ptc_run", "tm_read", "tm_grep", "tm_bash", "tm_pty"]
/** v2 adds what v1 never had: the LEDGER's home (a v2 host has no `todowrite`
 *  for the mandate to attach to) and the bridge to the HOST's own goal feature
 *  (`opencode.goal` read through its RPC, written through the `/goal` command).
 *  v1 registers neither — the v2 personality is what hands in `ledgerStore` and
 *  `goalDeps` (see src/tm/index.ts). */
const V2_ONLY_TOOLS = ["tm_ledger", "tm_goal"]
const V2_NAMES = [...TM_NAMES.filter((n) => !V2_RETIRED.includes(n)), ...V2_ONLY_TOOLS]
const CTX = { sessionID: "ses_v2", agent: "team", messageID: "msg_1", id: "call_1" }
const textOf = (res) =>
  (res?.content ?? []).filter((c) => c?.type === "text").map((c) => c.text).join("\n")

// ── 1-5: one full boot, then inspect it ─────────────────────────────────────
const ws = workspace("boot")
// #38: the runtime default-agent check reads the GLOBAL config dir.  Point it at
// an empty temp dir so the suite never reads the developer's real
// ~/.config/opencode (hermetic — and no warning from a real config leaks into
// these assertions).  The dedicated group below overrides it per case.
process.env.OPENCODE_CONFIG_DIR = workspace("cfg")
// The global config file is the ONLY config source now.  These helpers write it
// for the cases that used to set a `TM_*` env var.
const CFG_FILE = () => path.join(process.env.OPENCODE_CONFIG_DIR, "team-mode.jsonc")
const writeCfg = (obj) => fs.writeFileSync(CFG_FILE(), JSON.stringify(obj))
const clearCfg = () => fs.rmSync(CFG_FILE(), { force: true })
fs.writeFileSync(path.join(ws, "sample.txt"), "hello from the v2 adapter test\nsecond line with NEEDLE\n")

const allAgents = Object.keys(agents).map((id) => ({ id, name: id, permissions: [] }))
allAgents[0].permissions = [
  // an action our matrix does not mention at all — a user's own MCP tool
  { action: "my_mcp_thing", resource: "*", effect: "allow" },
  // an action our matrix DENIES for this role: the whitelist must win, or the
  // "no network for architect/implementer/reviewer/tester" promise is a
  // suggestion a stray config line can break.
  { action: "websearch", resource: "*", effect: "allow" },
]

const fake = makeFakeCtx({ directory: ws, agents: allAgents })
const { value: cleanup, warns, errors } = await withCapturedConsole(() => plugin.setup(fake.ctx))

assert.equal(errors.length, 0, `setup must not throw into the host: ${errors.join(" | ")}`)
assert.equal(typeof cleanup, "function", "setup hands the host an awaitable cleanup")

const byName = Object.fromEntries(fake.tools.list().map((t) => [t.id ?? t.name, t]))
const registered = Object.keys(byName)

console.log("1. registration")
for (const name of V2_NAMES) {
  assert.ok(registered.includes(name), `${name} is registered on the v2 tool surface`)
}
assert.ok(!registered.includes("tm_dispatch"), "tm_dispatch stays unregistered on v2 too")
assert.ok(
  !registered.includes("tm_ptc_run"),
  "tm_ptc_run is NOT registered on v2 — the host's own execute (Code Mode) covers it, and v1 keeps the tool",
)
for (const gone of ["tm_read", "tm_grep", "tm_bash"]) {
  assert.ok(
    !registered.includes(gone),
    `${gone} is retired on v2: the native tool plus the execute.after offload govern the same job, and v1 keeps the alias`,
  )
}
assert.equal(
  registered.filter((n) => n.startsWith("tm_")).length,
  V2_NAMES.length,
  `exactly the nine governed tools v2 ships arrive (got ${registered.filter((n) => n.startsWith("tm_")).join(",")})`,
)
for (const name of V2_NAMES) {
  assert.ok(String(byName[name].description ?? "").length > 40, `${name} carries a real description`)
  assert.equal(byName[name].input?.type, "object", `${name}'s input is a JSON Schema object`)
}
assert.ok(
  Object.keys(byName.tm_webfetch.input.properties ?? {}).includes("url"),
  "tm_webfetch's parameter names survive the zod→JSON Schema translation",
)

// tm_join / tm_pty / tm_stats build their args WITHOUT zod, so their shape
// arrives as `{ key: { descriptor: "name: type (guidance)" } }`.  Handing that
// to z.object() throws `undefined is not an object (evaluating 'schema._zod.def')`
// — measured live, where all three reached the model as a permissive
// `{additionalProperties:true}` with no parameter guidance at all.  The
// descriptor branch has to recover names AND types, because a schema that says
// "string" for an enum parameter is the same guidance-free shape in disguise.
for (const name of ["tm_join", "tm_stats", "tm_ledger", "tm_goal"]) {
  const input = byName[name].input
  assert.notEqual(input.additionalProperties, true, `${name} is not the permissive fallback`)
  assert.ok(Object.keys(input.properties ?? {}).length >= 3, `${name} carries properties`)
}
assert.equal(byName.tm_join.input.properties.ids.type, "array", "tm_join.ids reads `string[]` as an array")
assert.equal(
  byName.tm_join.input.properties.ids.items?.type,
  "string",
  "tm_join.ids says of what",
)
assert.equal(byName.tm_join.input.properties.waitMs.type, "number", "tm_join.waitMs reads as a number")
assert.equal(byName.tm_join.input.properties.cancel.type, "boolean", "tm_join.cancel reads as a boolean")
assert.ok(
  !registered.includes("tm_pty"),
  "tm_pty is NOT registered on v2: client.pty does not exist here, so the tool could only ever answer that its own seam is missing",
)
assert.equal(byName.tm_stats.input.properties.runs.type, "number", "tm_stats.runs reads as a number")
for (const name of ["tm_join", "tm_stats", "tm_ledger"]) {
  const first = Object.values(byName[name].input.properties ?? {})[0]
  assert.ok(String(first?.description ?? "").length > 10, `${name} keeps the guidance text, not just names`)
}

// A `number|string` head is a TYPE UNION, not a value enum.  The host's own
// JSON-Schema→validator conversion (`fromJsonSchemaDocument`) turns
// `type:["number","string"]` into a union of the two, so a string id passes;
// read as an enum it would have produced `enum:["number","string"]` — two
// literal strings, the opposite of the descriptor's promise.  Live symptom:
// `tm_ledger { action:"done", id:"#21" }` was rejected with "id must be a
// number" while the descriptor said 编号 or 片段.
const ledgerId = byName.tm_ledger.input.properties.id
assert.ok(
  Array.isArray(ledgerId.type) && ledgerId.type.includes("number") && ledgerId.type.includes("string"),
  `tm_ledger.id accepts a string as well as a number (got ${JSON.stringify(ledgerId.type)})`,
)
assert.equal(ledgerId.enum, undefined, "tm_ledger.id is a type union, not a value enum")

// `tm_ledger`'s action is the SHIPPED quoted spelling: the descriptor reader takes
// its first token and therefore emits a bare `{"type":"string"}`.  That is the
// surface the tool shipped with, not a regression — the runtime lowercases an
// action ("Done" / "Status" are accepted by the tool), so a closed enum here would
// turn a previously-accepted call into a HOST schema rejection.  Pin the permissive
// shape so nobody "fixes" it back into a narrowing.
assert.equal(
  byName.tm_ledger.input.properties.action.type,
  "string",
  `tm_ledger.action stays the permissive string the tool shipped with (got ${JSON.stringify(byName.tm_ledger.input.properties.action)})`,
)
assert.equal(
  byName.tm_ledger.input.properties.action.enum,
  undefined,
  "…and carries no enum, because the runtime accepts any spelling of the five actions",
)
assert.deepEqual(
  byName.tm_goal.input.properties.action.enum,
  ["status", "set", "pause", "resume", "clear"],
  `tm_goal.action derives a real enum (got ${JSON.stringify(byName.tm_goal.input.properties.action)})`,
)
assert.equal(byName.tm_goal.input.properties.replace.type, "boolean", "tm_goal.replace reads as a boolean, not a string")

// The union branch must not swallow a VALUE enum: a head whose members are not
// all type keywords stays an enum of literals, and a union that collapses to one
// JSON Schema type stays a plain string type.
const { inputSchemaFor } = await import("./dist/host/v2-tool.js")
const descriptorCases = [
  ["mode", "mode: lines|structure (structure = TOC; try it first)", { type: "string", enum: ["lines", "structure"] }],
  ["scope", "scope: project|global|session (optional, default project)", { type: "string", enum: ["project", "global", "session"] }],
  [
    "engine",
    "engine: auto|bing|bing-int|stackoverflow (optional, default auto)",
    { type: "string", enum: ["auto", "bing", "bing-int", "stackoverflow"] },
  ],
  ["id", 'id: number|string (改状态用：清单编号，或者能唯一对上的一条的片段)', { type: ["number", "string"] }],
  ["n", "n: int|integer (both spell the same JSON Schema type)", { type: "number" }],
]
for (const [key, descriptor, expected] of descriptorCases) {
  const { schema } = await inputSchemaFor({ [key]: { descriptor } })
  const prop = schema.properties[key]
  assert.deepEqual(prop.type, expected.type, `${key}: ${descriptor} → type ${JSON.stringify(expected.type)}`)
  if (expected.enum) assert.deepEqual(prop.enum, expected.enum, `${key} stays a value enum`)
  else assert.equal(prop.enum, undefined, `${key} is a type union, not a value enum`)
}
assert.match(
  warns.join("\n"),
  /描述符/,
  "the boot log names which schemas were DERIVED from descriptors (exact≠zod-grade)",
)
console.log(`   OK (${registered.length} tools, parameter surfaces translated)`)

console.log("1b. the default slot belongs to the INSTALLER, not the plugin")
// Probed on a live 2.1.4 host (2026-10-25): the plugin ctx `agent` domain is
// `get / list / transform / reload` — `typeof ctx.agent.default === "undefined"`.
// The old `editor.default("Team")` could only throw into its own catch and then
// publish `called-unverified`: a verdict nobody had measured.  The fake KEEPS the
// method on purpose and counts calls, so a regression cannot hide behind a missing
// function.
const readDeathRows = (root) =>
  fs
    .readdirSync(path.join(root, "runs"))
    .flatMap((run) =>
      fs
        .readFileSync(path.join(root, "runs", run, "steps.jsonl"), "utf8")
        .split(/\r?\n/)
        .filter(Boolean)
        .map((l) => {
          try {
            return JSON.parse(l)
          } catch {
            return null
          }
        })
        .filter(Boolean),
    )
{
  const f = makeFakeCtx({ directory: workspace("def-call"), agents: allAgents })
  let calls = 0
  const vanilla = f.agents.default
  f.agents.default = (id) => {
    calls++
    return vanilla.call(f.agents, id)
  }
  const b = await withCapturedConsole(() => plugin.setup(f.ctx))
  assert.equal(calls, 0, "editor.default is never called — 2.1.4 has no such method (and on 2.0.16 it was a no-op)")
  assert.equal(f.agents.__default, undefined, "…so the editor's default slot stays exactly as the host left it")
  await b.value?.()
}
{
  const optedOut = makeFakeCtx({ directory: workspace("def-optout"), agents: allAgents, options: { defaultAgent: false } })
  let calls = 0
  optedOut.agents.default = () => {
    calls++
  }
  const oo = await withCapturedConsole(() => plugin.setup(optedOut.ctx))
  assert.equal(calls, 0, "defaultAgent:false keeps its documented meaning (skip the check/report) and no longer implies a promotion")
  assert.ok(
    !(oo.warns ?? []).some((w) => /默认角色|Team 不是默认/.test(w)),
    "…and it is silent about the default instead of reporting a promotion it never attempted",
  )
  await oo.value?.()
}
{
  // The verdict now comes from the ONLY working mechanism: the installer's
  // `default_agent` in the global opencode.jsonc.  Four readings, each named — so
  // "the plugin cannot set it" arrives as a measurement, not a comment.
  const root = workspace("def-installer")
  const cfgDir = path.join(root, "cfg")
  const tjRoot = path.join(root, "tj")
  fs.mkdirSync(path.join(cfgDir, "agents"), { recursive: true })
  fs.writeFileSync(path.join(cfgDir, "agents", "Team.md"), "---\n---\n", "utf8")
  fs.writeFileSync(path.join(cfgDir, "agents", "architect.md"), "---\n---\n", "utf8")
  const prev = process.env.OPENCODE_CONFIG_DIR
  process.env.OPENCODE_CONFIG_DIR = cfgDir
  writeCfg({ trajectoryDir: tjRoot, dynamicTail: "off" })
  const bootWith = async (json) => {
    const file = path.join(cfgDir, "opencode.jsonc")
    if (json === null) fs.rmSync(file, { force: true })
    else fs.writeFileSync(file, json, "utf8")
    const dir = workspace("def-case")
    const f = makeFakeCtx({ directory: dir, agents: allAgents })
    const b = await withCapturedConsole(() => plugin.setup(f.ctx))
    await b.value?.()
    // Each boot gets its own run dir and readdir order is not chronological, so the
    // row is matched by THIS boot's workspace rather than "last v2-boot row".
    const row = readDeathRows(tjRoot)
      .filter((e) => e.step_id === "v2-boot" && path.basename(String(e.directory ?? "")) === path.basename(dir))
      .pop()
    return { row, warns: (b.warns ?? []).join(" ") }
  }
  try {
    const team = await bootWith('{ "default_agent": "Team" }')
    assert.equal(team.row?.agents_default, "installer:Team", "default_agent=Team (role file present) reads as installer:Team")
    assert.ok(!/Team 不是默认/.test(team.warns), "…and no note contradicts a confirmed default")
    const other = await bootWith('{ "default_agent": "architect" }')
    assert.equal(other.row?.agents_default, "installer:other", "another role reads as installer:other")
    assert.ok(
      /default_agent="architect"/.test(other.warns) && /agent\.default/.test(other.warns),
      `the note names the role AND the missing 2.1.x seam: ${other.warns}`,
    )
    const missing = await bootWith('{ "theme": "dark" }')
    assert.equal(missing.row?.agents_default, "missing", "no default_agent key reads as missing")
    const none = await bootWith(null)
    assert.equal(none.row?.agents_default, "no-config", "no config file reads as no-config, never a guess")
    assert.ok(/default_agent/.test(none.warns), "and the note still names the mechanism that decides it")
  } finally {
    process.env.OPENCODE_CONFIG_DIR = prev
    fs.rmSync(path.join(cfgDir, "opencode.jsonc"), { force: true })
    clearCfg()
  }
}
{
  // Regression for the 2.1.4 domain SHAPE itself: `default` is ABSENT, not a stub.
  // Boot must not throw, and its rows must still be written.
  const root = workspace("def-nomethod")
  const tjRoot = path.join(root, "tj")
  writeCfg({ trajectoryDir: tjRoot, dynamicTail: "off" })
  const nmDir = workspace("def-nomethod-ws")
  const f = makeFakeCtx({ directory: nmDir, agents: allAgents })
  delete f.agents.default
  assert.equal(typeof f.agents.default, "undefined", "the fake now mirrors 2.1.4: no agent.default at all")
  const b = await withCapturedConsole(() => plugin.setup(f.ctx))
  assert.equal((b.errors ?? []).length, 0, `boot does not throw without agent.default: ${(b.errors ?? []).join(" | ")}`)
  await b.value?.()
  const boot = readDeathRows(tjRoot)
    .filter((e) => e.step_id === "v2-boot" && path.basename(String(e.directory ?? "")) === path.basename(String(nmDir)))
    .pop()
  assert.ok(boot, "the boot row is still written")
  assert.ok(
    ["installer:Team", "installer:other", "missing", "no-config", "unreadable"].includes(String(boot.agents_default)),
    `agents_default stays one of the installer verdicts (got ${boot.agents_default})`,
  )
  clearCfg()
}

console.log("1c. the boot row names the BUILD, not just the personality")
// "用 status 看版本" had no answer: the boot row said which personality ran and
// never which build.  The value is read from the package manifest at boot, so the
// assertion reads the SAME manifest rather than hard-coding a version — a bump
// must not turn a real assertion into a chore.
{
  const root = workspace("boot-version")
  const tjRoot = path.join(root, "tj")
  writeCfg({ trajectoryDir: tjRoot, dynamicTail: "off" })
  try {
    const dir = workspace("boot-version-ws")
    const f = makeFakeCtx({ directory: dir, agents: allAgents })
    const b = await withCapturedConsole(() => plugin.setup(f.ctx))
    await b.value?.()
    const boot = readDeathRows(tjRoot)
      .filter((e) => e.step_id === "v2-boot" && path.basename(String(e.directory ?? "")) === path.basename(dir))
      .pop()
    assert.ok(boot, "the boot row is written")
    const manifest = JSON.parse(fs.readFileSync(new URL("./package.json", import.meta.url), "utf8"))
    const expected = typeof manifest.version === "string" && manifest.version ? manifest.version : "unknown"
    assert.equal(
      boot.plugin_version,
      expected,
      `the boot row carries the package version (${expected}), so "which build" has an answer`,
    )
    assert.ok(
      !String(boot.plugin_version).includes("/"),
      "…and it is the version string, never the path it was read from",
    )
    console.log("   OK (version comes from the package manifest at boot; unknown on any failure)")
  } finally {
    clearCfg()
  }
}

// How our tools reach the model AT ALL.  The 2.0.16 binary decides it with
// `options.codemode`: not-false means "catalog only", where the host keeps the
// first line of the description (≤120 chars).  That is the real explanation for a
// live session showing six tools and zero tm_* after a clean registration — and the
// reason a knob exists: the other half of the trade is that direct definitions ride
// every request.  Both sides are pinned so nobody has to guess which world they are in.
assert.equal(
  byName.tm_join.options?.codemode,
  undefined,
  "by default we send nothing: on 2.0.16 the host keeps tm_* in the Code Mode catalog even WITH options.codemode:false (measured in a live session — the model's callable list was the nine native tools), so the flag is opt-in and the outcome is read from tools_in_request, not from what we sent",
)
{
  const direct = makeFakeCtx({ directory: ws, agents: [] })
  // v2CodeMode is a config key now: write it into the global file.
  const cfgFile = path.join(process.env.OPENCODE_CONFIG_DIR, "team-mode.jsonc")
  fs.writeFileSync(cfgFile, `{ "v2CodeMode": "direct" }`)
  const dr = await withCapturedConsole(() => plugin.setup(direct.ctx))
  const dt = Object.fromEntries(direct.tools.list().map((t) => [t.id ?? t.name, t]))
  assert.equal(dt.tm_join?.options?.codemode, false, "v2CodeMode=direct still sends codemode:false, for a host that honours it")
  assert.ok(
    (dr.warns ?? []).some((w) => /tm_stats 的 tools_in_request|Code Mode 目录/.test(w)),
    "and the boot note says the outcome is verified, not promised",
  )
  // 2.4.4: the DIRECT branch must carry the same sent-vs-observed split (this is the pin that
  // proves the two calibers are two words even when we asked for direct).
  {
    const dnote = (dr.warns ?? []).find((w) => /options\.codemode/.test(w)) ?? ""
    assert.ok(/发出/.test(dnote), "the direct branch labels itself as the SENT side")
    assert.ok(/宿主投递\(observed\)/.test(dnote) && /请求内可见\(inferred\)/.test(dnote), "…and points at both measured calibers instead of asserting a mode")
    assert.ok(!/一定会|必然/.test(dnote), "…and promises nothing about what the host does with the flag")
  }
  /* ① The DEFAULT note must name both MEASURED calibers — the host's own `codemode` reading
        (observed) and the request-surface reading (inferred) — and must state that an unseen
        request surface draws no conclusion. These are the semantic anchors of the 2.4.4 rewrite. */
  const defaultNote = (warns ?? []).join("\n")
  assert.ok(
    /宿主投递\(observed\)/.test(defaultNote) && /请求内可见\(inferred\)/.test(defaultNote) && /unobserved=没见到组装请求/.test(defaultNote),
    `the default boot names both measured calibers and says an un-seen request surface concludes nothing: ${defaultNote.slice(0, 200)}`,
  )
  /* ② …and the delivery sentence may NOT state a mode as an established outcome of the flag we
        send. The banned wording is the RETIRED sentence itself (that is what makes this a
        judgment rather than a formality), plus the promise forms that claim takes. Scoped to the
        codemode sentence, because 一定 is an ordinary Chinese word elsewhere in the boot notes. */
  const deliveryNotes = (warns ?? []).filter((w) => /options\.codemode|投递/.test(w))
  assert.ok(deliveryNotes.length >= 1, "there IS a delivery note to judge (an empty selection would pass ② by accident)")
  const OVERSTATE_DELIVERY = /宿主把它们放进 Code Mode 目录|一定会?以? ?direct|必然|即以 direct 投递|就是 catalog-only/
  for (const note of deliveryNotes) {
    assert.ok(!OVERSTATE_DELIVERY.test(note), `the delivery sentence states no host outcome as settled fact: ${note.slice(0, 160)}`)
  }
  assert.ok(
    OVERSTATE_DELIVERY.test("tm_* 未带 options.codemode=false：宿主把它们放进 Code Mode 目录，模型看到的只有描述首行（≤120 字）"),
    "the ban predicate rejects the retired sentence it was written against — counter-example, so ② bites",
  )
  assert.ok(
    OVERSTATE_DELIVERY.test("发了 options.codemode=false，宿主一定会以 direct 投递"),
    "…and it rejects the promise form too",
  )
  /* ③ the sent side is labelled as ours, never as the host's answer. */
  for (const note of deliveryNotes) {
    assert.ok(/发出/.test(note), `the delivery sentence marks which side it describes: ${note.slice(0, 120)}`)
  }
  fs.rmSync(cfgFile, { force: true })
  await dr.value?.()
}
// …and the claim is only made when it can be OBSERVED.  A live 2.0.16 standalone
// boot showed the editor holding 7 agents with build and plan present and NONE of
// ours — the transform receives the agent set from before the config directory
// merges — while `--agent Team` was nonetheless executing as Team.  "get() found
// nothing" is not evidence the host lacks the role, and it is certainly not evidence
// a promotion landed.  On 2.1.4 there is no promotion to land at all, so what this
// pins is: no call, and no all-clear printed from an observation we do not have.
{
  const builtinOnly = makeFakeCtx({
    directory: ws,
    agents: [{ id: "build", name: "build" }, { id: "plan", name: "plan" }],
  })
  let calls = 0
  builtinOnly.agents.default = () => {
    calls++
  }
  const b = await withCapturedConsole(() => plugin.setup(builtinOnly.ctx))
  assert.equal(calls, 0, "no editor.default call against a host whose editor lacks our roles either")
  assert.equal(builtinOnly.agents.__default, undefined, "…so the slot is never touched")
  const line = (b.warns ?? []).join(" ") + (b.errors ?? []).join(" ")
  assert.ok(!/无法核验/.test(line), "the retired `called-unverified` wording is gone")
  assert.ok(/default_agent/.test(line) && /agent\.default/.test(line), `…and the installer key plus the missing seam are named: ${line}`)
  assert.ok(!/Team 已经是默认/.test(line), "no all-clear is printed for a default the plugin never measured")
  await b.value?.()
}

console.log("2. the v2 result shape")
// Driven by tm_join, not by tm_read: the file trio is retired on this
// personality, so the shape claim has to ride a tool v2 actually registers.
const joinRes = await byName.tm_join.execute({}, CTX)
assert.ok(!("output" in joinRes), "no bare `output` key — the host rejects it without an output schema")
assert.ok(Array.isArray(joinRes.content) && joinRes.content[0].type === "text", "text arrives as a content part")
assert.ok(textOf(joinRes).length > 0, "and the answer is the text of a content part, not a field beside it")
console.log("   OK (content parts, attachments ride as file entries)")

console.log("3. the retirement: the ladder moves to the native tools, both halves at once")
// Deleting the aliases is the easy half.  v1's matrix DENIES native
// read/grep/glob for every role (they were the shadow of tm_read), so if the
// translation projected those denies, a v2 role would end up with NO file access
// at all — a retirement that strands the user rather than shifting the door.
// Both layers have to agree, and both are pinned here.
const teamLadder = fake.agents.get("Team").permissions.filter((p) => ["read", "grep", "glob"].includes(p.action))
assert.deepEqual(teamLadder.map((p) => p.action), [], "no deny for read/grep/glob is projected into the v2 config")
for (const gone of ["tm_read", "tm_grep", "tm_bash"]) {
  assert.equal(
    fake.agents.get("Team").permissions.filter((p) => p.action === gone).length,
    0,
    `${gone} has no permission triple either — a rule for an action the host never registers claims a capability that does not exist`,
  )
}
// The governance that made this legal has to be ATTACHED, not intended: the
// offload reads the native results, so without it the retirement would just stop
// governing file output.
assert.ok(
  fake.hookNames().includes("tool.execute.after"),
  "tool.execute.after is registered — the layer that governs native read/grep/shell results",
)
const offloadTools = fake.hook("tool.execute.after").handlers?.length ?? 0
assert.ok(offloadTools > 0, `the offload handler count is observable (${offloadTools})`)
console.log("   OK (aliases gone, native ladder left in place, governance attached)")

console.log("3b. tm_ledger — the LEDGER rule gets a home when the host has no todowrite")
// The lead's prompt mandates the list BEFORE the work; v2 gives a plugin no
// `todowrite` and no `session.todo` to read, so the mandate had no landing spot
// and tm_join's goal check had nothing to check.  ctx.storage is the host's own
// domain (the boot self-check proves a write comes back), which beats a session
// list left lying in a temp directory.
const led = byName.tm_ledger
const LED_KEY = "team-mode/ledger/ses_v2"
const add1 = await led.execute({ action: "add", text: "把 v2 的 LEDGER 落到 ctx.storage" }, CTX)
assert.match(textOf(add1), /#1 /, "the reply names the id it minted, so a later round can address it")
assert.match(textOf(add1), /已写入 ctx\.storage/, "goal #6: the answer says the write REACHED the host, not that it was noted somewhere")
const afterAdd = await fake.ctx.storage.get(LED_KEY)
assert.equal(afterAdd?.items?.length, 1, "the item is really in the host's storage under this session")
const addDup = await led.execute({ action: "add", text: "把 v2 的 LEDGER 落到 ctx.storage。" }, CTX)
assert.match(textOf(addDup), /已经在清单上/, "the same ask arriving twice is one item, not two the lead has to close twice")
assert.equal((await fake.ctx.storage.get(LED_KEY)).items.length, 1, "and no second line was written")
await led.execute({ action: "add", text: "补 v2 单独的安装文档" }, CTX)
const amb = await led.execute({ action: "done", id: "v2" }, CTX)
assert.match(textOf(amb), /匹配到 2 条/, "an id that matches two items is refused with the candidates named — a list tool that guesses destroys its own point")
assert.ok(!/已写入/.test(textOf(amb)), "and nothing was claimed to be saved on the way to that refusal")
const blk = await led.execute({ action: "blocked", id: 2, note: "等用户拍板文档要不要中英双语" }, CTX)
assert.match(textOf(blk), /#2 → blocked.*等用户拍板/s, "blocked is a state with the reason attached, not an exit")
const list = await led.execute({ action: "list" }, CTX)
assert.match(textOf(list), /未完成 2/, "list counts what is still open")
assert.match(textOf(list), /\[!\] #2/, "and renders the blocked mark rather than folding it into 未开始")
const { ledgerGoalLine, normalizeLedger, openItems } = await import("./dist/tm/ledger.js")
const stored = normalizeLedger(await fake.ctx.storage.get(LED_KEY))
const goalLine = ledgerGoalLine(stored)
assert.ok(goalLine && /目标未达成/.test(goalLine) && /卡住/.test(goalLine), "the tripwire line the settled round rides")
assert.equal(openItems(stored).length, 2, "the ledger survives a storage round-trip through the same parser tm_join uses")
const done1 = await led.execute({ action: "done", id: 1, note: "这一条就是它自己" }, CTX)
assert.match(textOf(done1), /#1 → done/, "…and an exact id does land")
assert.equal(ledgerGoalLine(normalizeLedger(await fake.ctx.storage.get(LED_KEY))).match(/还有 (\d+) 项/u)[1], "1", "the count moves with the list, it is not a constant the tool repeats")
const notLead = await led.execute({ action: "list" }, { ...CTX, agent: "researcher" })
assert.match(textOf(notLead), /领队/, "the list is the lead's instrument; a specialist answers in STATUS instead")
// ctx.storage has no TTL and no quota (measured on a live 2.0.16), so a list that
// only grows is a leak.  The FIRST answer was a 200-item cap that simply refused,
// and a live lead hit it on a long project and started parking decisions in project
// memory instead (the user's verdict: 「太小了这个容量」).  So the cap moved to 1000
// AND the overflow ARCHIVES finished items instead of refusing on contact.
{
  const arch = makeFakeCtx({ directory: ws, agents: [] })
  const cfgFile = path.join(process.env.OPENCODE_CONFIG_DIR, "team-mode.jsonc")
  fs.writeFileSync(cfgFile, `{ "ledgerMaxItems": 10 }`)
  await arch.ctx.storage.set("team-mode/ledger/ses_arch", {
    sessionID: "ses_arch",
    updated: Date.now(),
    items: Array.from({ length: 10 }, (_, i) => ({ id: i + 1, text: `已完成 ${i}`, status: "done", at: 1000 + i })),
  })
  const ac = await withCapturedConsole(() => plugin.setup(arch.ctx))
  const atools = Object.fromEntries(arch.tools.list().map((t) => [t.id ?? t.name, t]))
  const ACTX = { ...CTX, sessionID: "ses_arch" }
  const over = await atools.tm_ledger.execute({ action: "add", text: "第 11 条" }, ACTX)
  assert.match(textOf(over), /已记 #11 /, "the 11th ask is RECORDED — crossing the cap is no longer a wall")
  // Over the cap, finished items leave as a BODY: ids 1..9 move, the newest done
  // (#10) stays as this round's context, and the new #11 is untouched.
  assert.match(textOf(over), /已归档 9 条已完成条目（归档共 9 条）/, "the reply says exactly how much moved and how big the bin is now")
  assert.equal((await arch.ctx.storage.get("team-mode/ledger/ses_arch")).items.length, 2, "the stored list really shrank — the note is not cosmetic")
  const bin = await arch.ctx.storage.get("team-mode/ledger-archive/ses_arch")
  assert.equal(bin?.items?.length, 9, "the finished items MOVED to their own storage key, they were not deleted")
  assert.deepEqual(bin.items.map((i) => i.id).sort((a, b) => a - b), [1, 2, 3, 4, 5, 6, 7, 8, 9], "oldest-first, no gaps")
  const afterList = await atools.tm_ledger.execute({ action: "list" }, ACTX)
  assert.match(textOf(afterList), /归档：9 条已完成（team-mode\/ledger-archive）/, "list reports the bin by count")
  assert.ok(!/已完成 0/.test(textOf(afterList)), "…and never pastes the archive body back into the list")
  // Second overflow on the SAME session: the bin is MERGED, and ids never repeat.
  await atools.tm_ledger.execute({ action: "done", id: 11 }, ACTX)
  for (let i = 0; i < 9; i++) {
    await atools.tm_ledger.execute({ action: "add", text: `第二批 ${i}` }, ACTX)
  }
  const bin2 = await arch.ctx.storage.get("team-mode/ledger-archive/ses_arch")
  const ids = bin2.items.map((i) => i.id)
  assert.equal(new Set(ids).size, ids.length, "a second archive pass appends to the same bin without duplicating an id")
  assert.ok(bin2.items.length > 9, `the bin accumulated across two overflows (${bin2.items.length})`)
  fs.rmSync(cfgFile, { force: true })
  await ac.value?.()
}
{
  // Nothing is `done` → the archive cannot make room, so the REFUSAL survives — but
  // it now names the knob, both counts, and the two exits out.
  const capped = makeFakeCtx({ directory: ws, agents: [] })
  const cfgFile = path.join(process.env.OPENCODE_CONFIG_DIR, "team-mode.jsonc")
  fs.writeFileSync(cfgFile, `{ "ledgerMaxItems": 12 }`)
  await capped.ctx.storage.set("team-mode/ledger/ses_cap", {
    sessionID: "ses_cap",
    updated: Date.now(),
    items: Array.from({ length: 12 }, (_, i) => ({ id: i + 1, text: `还没做完 ${i}`, status: "open", at: Date.now() })),
  })
  const cc = await withCapturedConsole(() => plugin.setup(capped.ctx))
  const ctools = Object.fromEntries(capped.tools.list().map((t) => [t.id ?? t.name, t]))
  const over = await ctools.tm_ledger.execute({ action: "add", text: "再来一条" }, { ...CTX, sessionID: "ses_cap" })
  assert.match(textOf(over), /超过上限 12/, "the ceiling still bites when the archive has nothing to take")
  assert.match(textOf(over), /ledgerMaxItems=12/, "…and names the knob rather than an anonymous limit")
  assert.match(textOf(over), /清单 12 条 \+ 这次 1 条 = 13 条/, "…with both counts, so the lead can see how far over it is")
  assert.match(textOf(over), /归档 0 条/, "…and the archive size, which is why nothing could move")
  assert.match(textOf(over), /调大 team-mode\.jsonc 里的 ledgerMaxItems/, "exit 1: raise the knob")
  assert.equal((await capped.ctx.storage.get("team-mode/ledger/ses_cap")).items.length, 12, "nothing was appended to the stored list")
  assert.equal(await capped.ctx.storage.get("team-mode/ledger-archive/ses_cap"), undefined, "and a refused add writes no empty bin")
  fs.rmSync(cfgFile, { force: true })
  await cc.value?.()
}
{
  // The id high-water mark: archiving every finished item empties the list, and the
  // next add must NOT re-mint an id the bin already holds (the merge would drop it).
  const { addItem, archiveDoneItems } = await import("./dist/tm/ledger.js")
  const seeded = { sessionID: "s", items: [
    { id: 1, text: "旧的 a", status: "done", at: 1 },
    { id: 2, text: "旧的 b", status: "done", at: 2 },
  ], updated: 1 }
  const emptied = archiveDoneItems(seeded, null, 0, 3)
  assert.equal(emptied.ledger.items.length, 0, "archiving to target 0 empties the list")
  const next = addItem(emptied.ledger, "新的一条", 4)
  assert.equal(next.item.id, 3, "the id continues past the archive instead of colliding with it")
}
{
  // The default is the user-facing capacity claim, so it is asserted, not assumed.
  const { CONFIG_KEYS } = await import("./dist/tm/config-layers.js")
  const key = CONFIG_KEYS.find((k) => k.key === "ledgerMaxItems")
  assert.equal(key?.default, 1000, "ledgerMaxItems defaults to 1000 (the 200 wall is what the user called too small)")
  assert.equal(key?.min, 10, "min is unchanged")
  assert.equal(key?.max, 100_000, "max is unchanged")
  assert.match(key?.doc ?? "", /归档/, "the doc says what happens at the cap, so a user reading the template is not surprised")
}
{
  const bad = makeFakeCtx({ directory: ws, agents: [] })
  bad.ctx.storage.set = async () => {
    throw new Error("quota")
  }
  const b = await withCapturedConsole(() => plugin.setup(bad.ctx))
  const badTools = Object.fromEntries(bad.tools.list().map((t) => [t.id ?? t.name, t]))
  const failed = await badTools.tm_ledger.execute({ action: "add", text: "一条写不进去的要求" }, { ...CTX, sessionID: "ses_bad" })
  assert.match(textOf(failed), /没写进/, "a store that refuses the write is reported as a failure")
  assert.ok(!/已写入/.test(textOf(failed)), "and it never says 已写入 on the same breath")
  assert.equal(await bad.ctx.storage.get("team-mode/ledger/ses_bad"), undefined, "nothing reached storage, which is what the sentence claims")
  await b.value?.()
}
// The other half of the seam: tm_join's goal tripwire has to read the SAME store,
// because "所有子代理已结算" says nothing about the user's goal.  Pinned textually —
// a second source of truth for the list would make the warning lie.
const dispatchSrc = fs.readFileSync(fileURLToPath(new URL("./src/tm/dispatch.ts", import.meta.url)), "utf8")
assert.ok(/deps\.ledgerStore/.test(dispatchSrc), "tm_join consults the ledger store")
assert.ok(/ledger_empty/.test(dispatchSrc), "and an empty ledger is its own answer, not a silent pass")
console.log("   OK (host-backed list, ids that cannot be guessed, a write that says whether it landed)")

console.log("4. the v2 network policy: nothing gated by domain, everything gated by address")
// The user's instruction for v2 (2026-09-25): do not block network access at all
// EXCEPT sensitive and internal addresses.  On v1 the 22-host seed list was bearable
// because the plugin could raise the host's official per-request dialog; on v2 it
// cannot, so an allowlist became a set of pages nobody can approve — a gate with no
// door.  Hence the default flips to "*" for THIS personality only (v1 keeps its
// shipped default; the fork goes through createTmTools' `env`, never by mutating
// process.env).  What must still hold, and hold hardest, is the address policy.
const pub = await byName.tm_webfetch.execute({ url: "https://example.com/" }, CTX)
const pubText = textOf(pub)
// Judged on the ERROR PHASE, not a substring: example.com's own copy reads
// "…without needing permission", so content matching would make a passing fetch
// look like a refusal.
assert.ok(!/phase=permission/.test(pubText), "a public host outside every seed is NOT refused by policy")
// The regex must honor the message it carries (B2): a DNS / timeout / general
// network failure of example.com is ACCEPTED here — the point is that the
// request was actually attempted past every gate, not that the remote answers.
// Gate-class refusals are still rejected, by the phase=permission line above.
assert.match(
  pubText,
  /Example Domain|正文|http|超时|timeout|DNS|ENOTFOUND|EAI_AGAIN|ECONN|ETIMEDOUT|socket|网络|fetch failed|抓取失败/i,
  "…and is actually fetched (DNS/网络错误可以，门禁错误不行)",
)
for (const [url, why] of [
  ["http://169.254.169.254/latest/meta-data/", "元数据"],
  ["http://192.168.1.1/", "私网"],
]) {
  const r = textOf(await byName.tm_webfetch.execute({ url }, CTX))
  assert.match(r, new RegExp(why), `${url} is still refused as ${why}`)
  assert.ok(!/正文|<html/i.test(r), `${url} was refused before anything was fetched`)
  // Goal 6, applied to the refusal itself: on v2 there is no ask bridge, so a
  // sentence promising "只能逐次经用户批准" would send the agent waiting for a dialog
  // that can never open.  The v2 wording names the absence.
  // A gate with no reachable exit is the same defect as a lie. Either the refusal
  // prints what the operator can do (private space: two env exits), or it says in
  // words that NOTHING can open it (the metadata range — an address class, not a
  // whitelist). What is not allowed is a sentence that leaves the reader waiting.
  assert.match(r, /privateSpace|webfetchAllowedDomains|不可批准|没有"看起来对不对/, `${url}: the refusal names an exit, or says nothing can`)
  if (/用户批准|逐次经/.test(r) && !/不给插件弹出确认窗|无法弹出/.test(r)) {
    assert.fail(`${url}: the refusal promises user approval without saying v2 cannot open that dialog`)
  }
}
// Loopback left that list on purpose. It reaches only a service the user started
// on their own machine, and the browser/fetch runs as them — and on v2 a plugin
// cannot raise a dialog, so "needs approval" was really "always refused": a local
// dev server was unreachable through every governed tool. RFC1918/ULA/CGNAT/fe80
// stay gated above, because those reach OTHER machines.
{
  const lb = textOf(await byName.tm_webfetch.execute({ url: "http://localhost:3000/" }, CTX))
  assert.ok(!/回环/.test(lb), "loopback is not gate-refused — any failure here is the connection, not our policy")
  assert.ok(!/privateSpace/.test(lb), "…and it is not told to go open a gate that no longer applies to it")
}
console.log("   OK (public hosts unpoliced by default, metadata and private space refused with a real exit or an honest dead end, loopback served, no promise of a dialog that cannot open)")

console.log("4b. tm_goal — the HOST's own goal feature: read through its RPC, written through /goal")
// Host 2.2.1 ships a built-in plugin `opencode.goal` that registers exactly ONE
// method (`get({sessionID})` → the goal or null).  The state itself lives in that
// plugin's own storage namespace, which `ctx.storage` cannot read (per-plugin
// namespacing), so the RPC is the only read seam a plugin has — and there is NO
// write method at all.  Writing is the user-facing `/goal` command, reached as
// `session.command({sessionID, name:"goal", text})`, and that call runs a whole
// host turn: it must be fire-and-forget, and the reply may say "submitted" but
// never "active" (product goal #6).
{
  const goalState = (over = {}) => ({
    id: "goal_1",
    objective: "把 v2 的 goal 接缝接到 tm_goal 上",
    status: "active",
    rounds: 3,
    maxRounds: 50,
    updatedAt: 1_700_000_000_000,
    ...over,
  })
  const bootGoal = async ({ rpc = null, command, sessions = {} } = {}) => {
    const f = makeFakeCtx({
      directory: workspace("goal"),
      agents: [],
      rpcData: rpc,
      sessionData: { sessions, ...(command === undefined ? {} : { command }) },
    })
    const booted = await withCapturedConsole(() => plugin.setup(f.ctx))
    const t = Object.fromEntries(f.tools.list().map((x) => [x.id ?? x.name, x]))
    return { f, tool: t.tm_goal, cleanup: booted.value }
  }
  const GSTX = { sessionID: "ses_goal", agent: "team" }

  // (a) status with a goal: every field the host stores is reported, and the RPC
  // was asked for by the portable definition (id + the one method it registers).
  const a = await bootGoal({ rpc: { get: () => goalState() }, command: "ok", sessions: { ses_goal: {} } })
  const st = textOf(await a.tool.execute({ action: "status" }, GSTX))
  assert.match(st, /opencode\.goal/, "the reply names the seam it read, so the value is checkable")
  assert.match(st, /active —— 进行中/, "active is unmistakable — it is the state where the HOST keeps spending turns")
  assert.match(st, /轮次：3 \/ 50/, "rounds/maxRounds ride along: they are how a stalled goal is spotted")
  assert.match(st, /把 v2 的 goal 接缝接到 tm_goal 上/, "the objective is the contract, so it is shown verbatim")
  assert.equal(a.f.rpcDefs[0]?.id, "opencode.goal", "the client factory is asked for the host's own goal plugin")
  assert.deepEqual(
    a.f.rpcDefs[0]?.methods?.get?.input?.required,
    ["sessionID"],
    "and the get method declares its one required key — a definition the host can decode",
  )

  // (b) null is an ANSWER, not a failure — and a top-level session says so without
  // pretending it looked somewhere it did not.
  const b = await bootGoal({ rpc: { get: () => null }, command: "ok", sessions: { ses_goal: {} } })
  const bText = textOf(await b.tool.execute({ action: "status" }, GSTX))
  assert.match(bText, /当前会话没有宿主目标（opencode\.goal 返回 null）/, "null is reported as null")
  assert.match(
    bText,
    /没有读出父会话字段/,
    "a `session.get` object with no parent field is reported as NOT READ, not as 'this is a top-level session'",
  )
  assert.match(bText, /可能是顶层会话，也可能是宿主的字段形状变了/, "…and the uncertainty is spelled out, because three spellings were tried")

  // (c) a child session reports the PARENT's goal: that is the contract the line
  // of work inherits, and a child that said "no goal" would hide it.
  const c = await bootGoal({
    rpc: { get: (args) => (args.sessionID === "ses_parent" ? goalState({ objective: "父会话的目标" }) : null) },
    command: "ok",
    sessions: { ses_child: { parentID: "ses_parent" }, ses_parent: {} },
  })
  const cText = textOf(await c.tool.execute({ action: "status" }, { ...GSTX, sessionID: "ses_child" }))
  assert.match(cText, /当前会话没有目标；下面是父会话 ses_parent 的目标/, "the walk is announced, not disguised as this session's goal")
  assert.match(cText, /父会话的目标/, "…and the parent's objective is what is rendered")

  // (d) a THROW is not "no goal": the goal may exist and we could not see it.
  const d = await bootGoal({ rpc: { get: () => new Error("goal kv unreadable") }, command: "ok", sessions: { ses_goal: {} } })
  const dText = textOf(await d.tool.execute({ action: "status" }, GSTX))
  assert.match(dText, /phase=execute/, "a get() throw is an execution failure")
  assert.match(dText, /goal kv unreadable/, "…carrying the host's own message")
  assert.match(dText, /不是"当前会话没有目标"/, "…and saying out loud that this is NOT an empty answer")

  // (e) set over an active goal without replace is a conflict, and NOTHING is sent.
  const e = await bootGoal({ rpc: { get: () => goalState() }, command: "ok", sessions: { ses_goal: {} } })
  const eText = textOf(await e.tool.execute({ action: "set", objective: "新的目标" }, GSTX))
  assert.match(eText, /已经有宿主目标/, "the existing goal is named instead of being silently replaced")
  assert.match(eText, /replace:true/, "…and the flag is the only way through")
  assert.equal(e.f.commandCalls.length, 0, "a refused set submits no command at all")

  // (f) set WITH replace fires the host's own command with the raw objective, and
  // the reply is submitted-not-active.
  const f = await bootGoal({ rpc: { get: () => goalState() }, command: "accepted", sessions: { ses_goal: {} } })
  const fText = textOf(await f.tool.execute({ action: "set", objective: " 持续跑到测试全绿 ", replace: true }, { ...GSTX, agent: "Team" }))
  assert.deepEqual(
    f.f.commandCalls[0],
    { sessionID: "ses_goal", name: "goal", text: "持续跑到测试全绿" },
    "the command is the host's own /goal with the objective as its text",
  )
  assert.match(fText, /已把 set 请求提交给宿主的 \/goal 命令/, "the wording is SUBMITTED")
  assert.match(fText, /这是"已提交"，不是"已生效"/, "never ACTIVE — the host runs that turn, not us")
  assert.match(fText, /action:"status"\s*\}\s*复核/, "…and the next turn is told how to verify")
  assert.ok(!/目标已生效/.test(fText), "no claim that the goal is in force")

  // (g) a COMPLETE goal needs no consent: there is nothing to protect.
  const g = await bootGoal({ rpc: { get: () => goalState({ status: "complete" }) }, command: "accepted", sessions: { ses_goal: {} } })
  await g.tool.execute({ action: "set", objective: "做完之后的下一个目标" }, GSTX)
  assert.equal(g.f.commandCalls.length, 1, "a finished goal can be replaced without replace:true")

  // (h) pause / resume / clear send exactly that word.
  const h = await bootGoal({ rpc: { get: () => goalState() }, command: "accepted", sessions: { ses_goal: {} } })
  for (const action of ["pause", "resume", "clear"]) {
    await h.tool.execute({ action }, GSTX)
  }
  assert.deepEqual(
    h.f.commandCalls.map((x) => x.text),
    ["pause", "resume", "clear"],
    "one host command per action, with the documented text",
  )
  assert.ok(h.f.commandCalls.every((x) => x.name === "goal"), "all three go through the host's /goal command")

  // (i) no goal → no command: a pause that cannot apply must not fire a call that
  // will only error inside the host's own turn.
  const i = await bootGoal({ rpc: { get: () => null }, command: "accepted", sessions: { ses_goal: {} } })
  assert.match(textOf(await i.tool.execute({ action: "pause" }, GSTX)), /没有可暂停的宿主目标/, "the absence is the whole answer")
  assert.equal(i.f.commandCalls.length, 0, "and nothing was submitted")

  // (j) the host's 4000-char cap is enforced BEFORE any call, so a turn is not spent
  // learning a limit we can check locally.
  const j = await bootGoal({ rpc: { get: () => null }, command: "accepted", sessions: { ses_goal: {} } })
  const jText = textOf(await j.tool.execute({ action: "set", objective: "长".repeat(4001) }, GSTX))
  assert.match(jText, /超过宿主上限 4000/, "over the cap is an argument error")
  assert.equal(j.f.commandCalls.length, 0, "…raised before the command seam was touched")
  assert.equal(j.f.rpcGetCalls.length, 0, "…and before the read RPC: the cap is the host's own, not something to discover by calling")

  // (k) writing is the lead's; reading is everyone's.
  const k = await bootGoal({ rpc: { get: () => goalState() }, command: "accepted", sessions: { ses_goal: {} } })
  const kText = textOf(await k.tool.execute({ action: "clear" }, { ...GSTX, agent: "researcher" }))
  assert.match(kText, /只有领队/, "a specialist cannot move the user's goal")
  assert.equal(k.f.commandCalls.length, 0, "…and no command left the process")
  assert.ok(/opencode\.goal/.test(textOf(await k.tool.execute({ action: "status" }, { ...GSTX, agent: "researcher" }))), "but the READ stays open to a specialist")

  // (l) a host with no command seam fails closed — it does not claim to have
  // submitted anything.
  const l = await bootGoal({ rpc: { get: () => null }, sessions: { ses_goal: {} } })
  const lText = textOf(await l.tool.execute({ action: "clear" }, GSTX))
  assert.match(lText, /phase=client/, "no seam is a client-phase refusal")
  assert.match(lText, /session\.command/, "…naming the missing seam")
  assert.ok(!/已提供|已提交/.test(lText), "and never claims a submission that did not happen")

  // (m) no read seam at all: the tool says THIS HOST CANNOT READ, never "no goal".
  const m = await bootGoal({ sessions: { ses_goal: {} } })
  const mText = textOf(await m.tool.execute({ action: "status" }, GSTX))
  assert.match(mText, /opencode\.goal 的读取接缝/, "the missing seam is named")
  assert.ok(!/没有宿主目标/.test(mText), "a missing seam is NOT an empty answer")

  // (n) FIRE-AND-FORGET: a command that never settles must not park the caller's
  // turn.  This is the property a `await ctx.session.command(...)` would break.
  const n = await bootGoal({
    rpc: { get: () => goalState() },
    command: () => new Promise(() => {}),
    sessions: { ses_goal: {} },
  })
  const nText = textOf(await n.tool.execute({ action: "clear" }, GSTX))
  assert.match(nText, /已把 clear 请求提交给宿主的 \/goal 命令/, "the tool answers without waiting for the host's turn")
  assert.equal(n.f.commandCalls.length, 1, "…and the command really was fired")

  // (o) with no read seam the write still goes out, but the reply says it cannot be
  // verified — the honest middle, neither "done" nor "failed".
  const o = await bootGoal({ command: "accepted", sessions: { ses_goal: {} } })
  const oText = textOf(await o.tool.execute({ action: "pause" }, GSTX))
  assert.match(oText, /无法复核/, "submitted but unverifiable is stated")
  assert.equal(o.f.commandCalls.length, 1, "the command is still delivered")

  // (p) a parent whose READ fails is not a parent with no goal.  The old wording
  // counted the hop before knowing the answer and printed 都没有目标 over a throw —
  // a fact nobody measured, and the one the lead would act on.
  const p = await bootGoal({
    rpc: {
      get: (args) => (args.sessionID === "ses_parent" ? new Error("parent kv down") : null),
    },
    command: "accepted",
    sessions: { ses_child: { parentID: "ses_parent" }, ses_parent: {} },
  })
  const pText = textOf(await p.tool.execute({ action: "status" }, { ...GSTX, sessionID: "ses_child" }))
  assert.match(pText, /parent kv down/, "the parent's read failure carries the host's own message")
  assert.match(pText, /没能读到，不能算作"没有目标"/, "…and it is filed as a failed read, separately")
  assert.ok(!/都没有目标/.test(pText), "the reply does NOT claim the parent has no goal")

  // (q) the replace gate fails CLOSED: an unrecognised status (which
  // `parseGoalState` passes through verbatim by design) must not be overwritten
  // without the user's agreement.
  const q = await bootGoal({
    rpc: { get: () => goalState({ status: "waiting" }) },
    command: "accepted",
    sessions: { ses_goal: {} },
  })
  const qText = textOf(await q.tool.execute({ action: "set", objective: "新的目标" }, GSTX))
  assert.match(qText, /已经有宿主目标（status: waiting）/, "an unknown status is named, not silently replaced")
  assert.equal(q.f.commandCalls.length, 0, "…and no command was fired")
  await q.tool.execute({ action: "set", objective: "新的目标", replace: true }, GSTX)
  assert.equal(q.f.commandCalls.length, 1, "an explicit replace:true still goes through")

  // (r) `/goal clear` IS the clear subcommand: an objective spelled exactly like one
  // would clear the user's goal instead of setting one, so it is refused before the
  // command seam is touched (quoting is not a fix — the host strips the quotes).
  const r = await bootGoal({ rpc: { get: () => null }, command: "accepted", sessions: { ses_goal: {} } })
  // The host's `OL()` strips ONE leading quote (from `"`, `'`, U+201C, U+2018) and one
  // trailing quote (from `"`, `'`, U+201D, U+2019) BEFORE it dispatches the command, so
  // a quoted subcommand word is the same subcommand there.  The guard has to reduce the
  // objective the same way — the comment said so while the code did not.
  const subcommandSpellings = ["clear", "Pause", " RESUME ", '"clear"', "\u201Cpause\u201D", "'resume'"]
  for (const word of subcommandSpellings) {
    const rText = textOf(await r.tool.execute({ action: "set", objective: word }, GSTX))
    assert.match(rText, /phase=args/, `objective ${JSON.stringify(word)} is refused before any call`)
    assert.match(rText, /子命令执行/, `objective ${JSON.stringify(word)} is refused as a subcommand word`)
  }
  assert.equal(
    r.f.commandCalls.length,
    0,
    "none of the plain or quoted subcommand spellings ever reached /goal",
  )
  assert.equal(r.f.rpcGetCalls.length, 0, "…and none of them even read the goal first")

  // A quotes-only objective parses to the empty text = the `status` subcommand, so it
  // is refused as empty rather than sent as a "set" that would only print the goal.
  const emptyQuoted = textOf(await r.tool.execute({ action: "set", objective: '""' }, GSTX))
  assert.match(emptyQuoted, /phase=args/, "a quotes-only objective is an argument error")
  assert.equal(r.f.commandCalls.length, 0, "…and fires nothing")

  // A quoted objective that is NOT a subcommand is legitimate: it goes out VERBATIM —
  // quotes and all — because rewriting the user's words is not ours to do.
  const rOk = textOf(await r.tool.execute({ action: "set", objective: '"fix the failing test"' }, GSTX))
  assert.match(rOk, /已把 set 请求提交/, "a quoted objective is still a normal set")
  assert.equal(r.f.commandCalls.length, 1, "…and it does reach the host")
  assert.equal(
    r.f.commandCalls[0].text,
    '"fix the failing test"',
    "the ORIGINAL text is sent — the host does the unquoting, not us",
  )

  // (s) a REJECTED command promise reaches the observer with the exact input and
  // never throws back into the tool (the reply already said submitted-not-verified).
  {
    const { buildGoalTool } = await import("./dist/tm/goal.js")
    const seen = []
    const direct = buildGoalTool({
      rpc: () => ({ get: async () => goalState() }),
      command: () => Promise.reject(new Error("host turn died")),
      onCommandRejected: (input, err) => seen.push({ input, message: String(err?.message ?? err) }),
    })
    // The RAW definition (no v2 binding), so the reply is `{output}` rather than
    // content parts — read it directly instead of through textOf.
    const directOut = await direct.execute({ action: "clear" }, { sessionID: "ses_direct", agent: "team" })
    const directReply = typeof directOut === "string" ? directOut : String(directOut?.output ?? "")
    assert.match(directReply, /已把 clear 请求提交/, "the caller is still told the command was submitted")
    await new Promise((r2) => setImmediate(r2))
    assert.equal(seen.length, 1, "the rejection reached the observer exactly once")
    assert.deepEqual(seen[0].input, { sessionID: "ses_direct", name: "goal", text: "clear" }, "with the exact seam input")
    assert.equal(seen[0].message, "host turn died", "and the host's own error")
  }
}
console.log("   OK (RPC read + parent walk, throw ≠ empty, replace needs consent, /goal fire-and-forget, submitted ≠ active)")

console.log("4b2. the host's goal `changed` event becomes ONE deferred note per REAL transition")
{
  const G = await import("./dist/tm/goal.js")
  const notes = []
  let emit = null
  const abort = G.watchGoalChanges(
    { subscribe: (cb) => { emit = cb; return () => "aborted" } },
    (c) => notes.push(c),
  )
  assert.equal(typeof abort, "function", "watchGoalChanges hands back the host's abort")
  emit({ sessionID: "ses_gw", goal: null })
  assert.equal(notes.length, 0, "the first sighting of 'no goal' is not a transition")
  emit({ sessionID: "ses_gw", goal: { objective: "ship it", status: "active", rounds: 1 } })
  emit({ sessionID: "ses_gw", goal: { objective: "ship it", status: "active", rounds: 1 } })
  assert.equal(notes.length, 1, "our own write echoes the same state back — deduped, not announced twice")
  assert.equal(notes[0].to, "active", "the note names the new status")
  emit({ sessionID: "ses_gw", goal: { objective: "ship it", status: "complete", rounds: 2, reason: "looks done" } })
  assert.equal(notes.length, 2, "a real transition is announced once")
  assert.match(notes[1].note, /complete/, "…and names the status")
  assert.match(notes[1].note, /不是你的验收/, "…and says the host's verdict is not acceptance")
  assert.equal(G.watchGoalChanges({}, () => {}), undefined, "no seam → no watcher (and no throw)")
  console.log("   OK (dedupe by state, both directions announced, missing seam is a no-op)")
}

console.log("4b3. `clear`/`pause` refuse while the LEDGER still has open items")
{
  const { buildGoalTool } = await import("./dist/tm/goal.js")
  const GOAL = { objective: "ship it", status: "active", rounds: 1 }
  const fired = []
  const mk = (items) =>
    buildGoalTool({
      rpc: () => ({ get: async () => GOAL }),
      command: (input) => { fired.push(input.text); return Promise.resolve() },
      loadLedger: async () => ({ items }),
    })
  const textOf = (r) => (typeof r === "string" ? r : String(r?.output ?? ""))

  const open = mk([{ id: 12, state: "open" }, { id: 15, state: "doing" }, { id: 16, state: "done" }])
  const refused = textOf(await open.execute({ action: "clear" }, { sessionID: "ses_gate", agent: "team" }))
  assert.match(refused, /账本还有 2 项未完成/, "the refusal counts OPEN items, not all of them")
  assert.match(refused, /#12/, "…and names them")
  assert.ok(!/#16/.test(refused), "a finished item is not named")
  assert.equal(fired.length, 0, "and NOTHING was submitted to the host")

  const empty = mk([{ id: 12, state: "done" }])
  const allowed = textOf(await empty.execute({ action: "clear" }, { sessionID: "ses_gate2", agent: "team" }))
  assert.match(allowed, /已把 clear 请求提交/, "with a clear ledger the command goes through")
  assert.equal(fired.length, 1, "exactly one command fired")

  const blind = buildGoalTool({
    rpc: () => ({ get: async () => GOAL }),
    command: () => { fired.push("blind"); return Promise.resolve() },
  })
  const blindText = textOf(await blind.execute({ action: "pause" }, { sessionID: "ses_gate3", agent: "team" }))
  assert.match(blindText, /读不到账本/, "no ledger reader is SAID out loud — never passed off as an empty ledger")
  console.log("   OK (open items block clear, finished ones do not, and an unreadable ledger is announced)")
}

console.log("4c. a REJECTED /goal command leaves exactly ONE trajectory row — the seam and the host's error, never the objective (R6)")
{
  // `session.command` runs a whole host turn AFTER tm_goal has answered, so a
  // rejection has nowhere else to land: without this row a submit that died would
  // leave no trace at all, and the reply's "已提交" would be the only surviving
  // record of a turn nobody can check.  The row is written by src/tm/index.ts's
  // `onCommandRejected` wrapper — this group is the only place it is read back.
  const { createTmTools } = await import("./dist/tm/index.js")
  const tjRoot = mktmp("goal-reject")
  const MARKER = "UNIQUE_OBJECTIVE_MARKER"
  writeCfg({ trajectoryDir: tjRoot })
  try {
    const rt = await createTmTools(
      { directory: workspace("goal-reject"), project: "", $: undefined },
      {
        goalDeps: {
          // No goal on the session, so `set` reaches the command seam; the write
          // itself rejects, which is the case under test.
          rpc: () => ({ get: async () => null }),
          command: () => Promise.reject(new Error("host down")),
        },
      },
    )
    const res = await rt.tools.tm_goal.execute(
      { action: "set", objective: MARKER },
      { sessionID: "ses_goal_reject", agent: "Team" },
    )
    const reply = textOf(res) || String(res?.output ?? "")
    assert.match(reply, /已把 set 请求提交/, "the tool answers submitted-not-verified — the rejection lands after it answered")
    // The rejection is a microtask on a promise the tool deliberately never awaits.
    await new Promise((r) => setImmediate(r))
    await rt.dispose()

    const raw = fs
      .readdirSync(path.join(tjRoot, "runs"))
      .map((run) => fs.readFileSync(path.join(tjRoot, "runs", run, "steps.jsonl"), "utf8"))
      .join("\n")
    const rows = raw
      .split(/\r?\n/)
      .filter(Boolean)
      .map((l) => {
        try {
          return JSON.parse(l)
        } catch {
          return null
        }
      })
      .filter(Boolean)
    const rejected = rows.filter((r) => r.tool === "tm_goal" && r.event === "command_rejected")
    assert.equal(rejected.length, 1, `exactly one command_rejected row is written (got ${rejected.length})`)
    const row = rejected[0]
    assert.equal(row.seam, "ctx.session.command", "the row names the seam that failed")
    assert.equal(row.name, "goal", "…and the /goal subcommand it was fired as")
    assert.equal(row.error, "host down", "…with the host's own error")
    assert.ok(!("text" in row) && !("objective" in row), "no objective/text FIELD at all — not even an empty one")
    assert.ok(!JSON.stringify(row).includes(MARKER), "the objective TEXT is nowhere in the row (R6 binds our own diagnostics)")
    assert.ok(!raw.includes(MARKER), "…nor anywhere else in the audit trail")
  } finally {
    clearCfg()
  }
}
console.log("   OK (a rejected host command is one row: seam + subcommand + host error; the objective never rides the trail)")


console.log("5. permission triples, user rules, idempotency")
const team = fake.agents.get("Team")
const find = (a) => team.permissions.filter((p) => p.action === a)
assert.ok(find("tm_join").some((p) => p.effect === "allow" && p.resource === "*"), "the whitelist reaches v2 as triples")
assert.ok(find("shell").some((p) => p.effect === "allow"), "v1 `bash` is emitted under v2's action name `shell`")
assert.equal(find("bash").length, 0, "no v1-only action name is left behind as a phantom rule")
assert.ok(find("subagent").some((p) => p.effect === "allow"), "the lead's delegation grant reaches v2 as `subagent`")
assert.equal(agents.brainstorm.permission.task, "allow", "brainstorm carries `task` — the ONE specialist allowed one nested dispatch level")
assert.ok(
  fake.agents.get("brainstorm").permissions.some((p) => p.action === "subagent" && p.effect === "allow"),
  "brainstorm's nested-dispatch grant reaches v2 as `subagent: allow`",
)
for (const role of ["architect", "implementer", "reviewer", "tester", "researcher", "computerUser"]) {
  assert.equal(agents[role].permission.task, "deny", `${role} keeps the T3 task deny`)
  assert.ok(
    fake.agents.get(role).permissions.some((p) => p.action === "subagent" && p.effect === "deny"),
    `${role}: the no-delegation deny survives the translation (depth stops at brainstorm's children)`,
  )
}
assert.ok(find("websearch").some((p) => p.effect === agents.Team.permission.websearch), "the matrix decides a network action, not a stray config line (the user's value is replaced by what our whitelist says)")
// The host's 45 browser tools share ONE permission action (`browser`) and never
// appear in the direct tool surface, so the request-layer `browser_*` deletion
// alone left a role that is DENIED the native browser able to browse from inside
// `execute` — the goal-5 promise broken by an implementation detail nobody had
// read.  The matrix now names the `browser` action directly.
assert.ok(
  fake.agents.get("architect").permissions.some((p) => p.action === "browser" && p.effect === "deny" && p.resource === "*"),
  "a role without the native browser is denied the host's `browser` action too, not just our door",
)
assert.equal(
  find("browser").length,
  0,
  "and the lead, which carries the native browser, gets no blanket browser deny (that would deny itself)",
)
// tm_ledger exists ONLY on this personality (v1 has the host's todowrite), so it is in
// no v1 permission map — which meant nothing named it, and an unruled action is the
// host's default rather than our stated rule. The lead's list is the lead's.
assert.ok(
  fake.agents.get("Team").permissions.some((p) => p.action === "tm_ledger" && p.effect === "allow"),
  "the lead is explicitly allowed its own ledger tool",
)
assert.ok(
  ["architect", "implementer", "reviewer", "tester", "researcher", "computerUser", "brainstorm"].every((role) =>
    fake.agents.get(role).permissions.some((p) => p.action === "tm_ledger" && p.effect === "deny")),
  "every specialist is explicitly denied tm_ledger — the runtime onlyAgent gate now has a rule the user can read (that gate is UNREACHABLE on the real host: the request layer removes tm_ledger from every non-lead surface, so it is unit-covered only — see group 7g)",
)
assert.ok(
  find("my_mcp_thing").some((p) => p.effect === "allow" && p.resource === "*"),
  "an action the matrix never mentions — a user's own MCP tool — passes through untouched",
)
assert.ok(
  warns.some((w) => /没有对应动作/.test(w)),
  "keys with no v2 counterpart (list/todowrite/lsp) are reported, not silently emitted as dead rules",
)
const before = JSON.stringify(team.permissions)
const reboot = await withCapturedConsole(() => plugin.setup(fake.ctx))
assert.equal(JSON.stringify(fake.agents.get("Team").permissions), before, "booting again on an already-normalized config adds no duplicate (the host DOES reload plugins)")
await reboot.value?.()

const wsR6 = workspace("r6")
const r6Fake = makeFakeCtx({ directory: wsR6, options: { envProtect: true }, agents: allAgents.map((a) => ({ ...a, permissions: [] })) })
clearCfg()
const r6 = await withCapturedConsole(() => plugin.setup(r6Fake.ctx))
const r6Team = r6Fake.agents.get("Team")
// The classifier is in charge by default now (a live host proved
// permission.evaluate fires for shell), so the config must NOT blanket-ask every
// command — that would mask the very hook the evidence was gathered for.
assert.ok(
  !r6Team.permissions.some((p) => p.action === "shell" && p.effect === "ask"),
  "R6 on + the evaluate hook installed → no blanket `ask` on shell; the per-command classifier decides",
)
assert.ok(
  !r6.warns.some((w) => /每条命令都问/.test(w)),
  "and the coarse-escalation note is not printed when nothing was escalated",
)
await r6.value?.()

writeCfg({ r6FineAsk: "off" })
const r6Coarse = await withCapturedConsole(() => plugin.setup(r6Fake.ctx))
clearCfg()
assert.ok(
  r6Fake.agents.get("Team").permissions.some((p) => p.action === "shell" && p.effect === "ask"),
  "r6FineAsk=off is the explicit way back: shell escalates to `ask` and the host opens its dialog",
)
assert.ok(
  r6Coarse.warns.some((w) => /每条命令都问/.test(w) && /off/.test(w)),
  "and the note names the knob as the cause, not the host",
)
await r6Coarse.value?.()

const noHook = makeFakeCtx({ directory: wsR6, options: { envProtect: true }, agents: allAgents.map((a) => ({ ...a, permissions: [] })) })
delete noHook.ctx.permission
const r6NoHook = await withCapturedConsole(() => plugin.setup(noHook.ctx))
assert.ok(
  noHook.agents.get("Team").permissions.some((p) => p.action === "shell" && p.effect === "ask"),
  "a host with no permission.hook falls back to coarse REGARDLESS of the knob — fail-closed",
)
assert.ok(
  r6NoHook.warns.some((w) => /没给 permission.hook/.test(w)),
  "and says WHICH reason applies, because two causes with one message is how a fallback gets mistaken for a setting",
)
await r6NoHook.value?.()

// R6 is ARMED BY DEFAULT (task #56).  The old form made it opt-IN through the
// plugin option `envProtect`, and docs/installation-v2.md never mentioned the
// option — so a default install read `.env` in plaintext while AGENTS.md called
// that rule "hard".  Two switches turn it off, and only those two.
{
  const wsR6d = workspace("r6-default")
  const mkR6 = (options) => makeFakeCtx({ directory: wsR6d, options, agents: allAgents.map((a) => ({ ...a, permissions: [] })) })
  const fireEnvRead = async (fake) => {
    const ev = { sessionID: "ses_r6d", agent: "team", action: "read", resources: ["src/.env"], effect: "allow" }
    for (const h of fake.hook("permission.evaluate").handlers ?? []) await h(ev)
    return ev
  }
  clearCfg()
  // (a) no plugin option at all → R6 is ON, and a native read of .env is denied
  const dflt = mkR6(undefined)
  const dfltBoot = await withCapturedConsole(() => plugin.setup(dflt.ctx))
  assert.equal(
    (await fireEnvRead(dflt)).effect,
    "deny",
    "default (no plugin option): a native read of .env is denied — R6 is armed, not opt-in",
  )
  await dfltBoot.value?.()
  // (b) envProtect:false is the explicit off switch — off now means R6's FINE
  // ask face only; the env-file path red line has no consent path to switch off.
  const offOpt = mkR6({ envProtect: false })
  const offBoot = await withCapturedConsole(() => plugin.setup(offOpt.ctx))
  assert.equal(
    (await fireEnvRead(offOpt)).effect,
    "deny",
    "envProtect:false no longer lifts the env-file path red line — a .env read stays denied under off, which switches the fine ask face only",
  )
  await offBoot.value?.()
  // (c) envProtect:off in the file is the other off switch — same narrowed meaning
  writeCfg({ envProtect: "off" })
  const offEnv = mkR6(undefined)
  const offEnvBoot = await withCapturedConsole(() => plugin.setup(offEnv.ctx))
  assert.equal(
    (await fireEnvRead(offEnv)).effect,
    "deny",
    "envProtect=off in the config file no longer lifts the env-file path red line either — both off switches mean the fine ask face only",
  )
  await offEnvBoot.value?.()
  clearCfg()
}

const shape = JSON.parse(before)
assert.equal(
  shape.filter((p) => p.action === "tm_join").length,
  1,
  "applying the matrix twice does not duplicate a rule",
)
assert.ok(
  shape.every((p) => ["allow", "deny", "ask"].includes(p.effect)),
  "no rule carries an effect the host cannot parse",
)
console.log("   OK (names mapped, dead keys reported, ask escalation honest, idempotent)")

console.log("5b. the permission ACTION merge — one triple per action, strictest effect wins (2.4.5 measured)")
{
  const { triplesFromAgentPermission } = await import("./dist/host/v2-permissions.js")
  const project = (permission, agentName) =>
    triplesFromAgentPermission(permission, agentName ? { agentName } : {})

  // (a) DEAD RULES AT ZERO.  A `write` TOOL call reaches permission.evaluate as
  // action `edit` (2.4.5 real session: `guard_actions … edit=18`, never `write`),
  // and the official action table has no `write`/`patch` either — a triple under
  // those names is a rule the host never evaluates.  Both matrix keys must
  // collapse onto ONE `edit` triple; two would leave the outcome to rule order.
  for (const id of Object.keys(agents)) {
    const { triples } = project(agents[id].permission, id)
    assert.equal(
      triples.filter((t) => t.action === "write").length,
      0,
      `${id}: no triple under the dead action name \`write\``,
    )
    assert.equal(
      triples.filter((t) => t.action === "patch").length,
      0,
      `${id}: no triple under the dead action name \`patch\``,
    )
    const edits = triples.filter((t) => t.action === "edit")
    assert.equal(
      edits.length,
      1,
      `${id}: exactly ONE \`edit\` triple (write + apply_patch both collapse here)`,
    )
    // (c) THE REGRESSION PIN.  An `apply_patch` back in NEVER_ALLOWED would put a
    // `deny` under the SAME action as the grant -> merge -> `edit: deny`, and the
    // three roles that carry the file tool would lose it with no symptom.  The
    // NEVER_ALLOWED array is module-private, so the observable effect is pinned
    // instead of the array: the exported matrix must carry NO apply_patch key, and
    // the merged edit effect must equal the matrix's own edit grant.
    assert.ok(
      !("apply_patch" in agents[id].permission),
      `${id}: the matrix carries NO apply_patch key — re-adding it to NEVER_ALLOWED would merge into edit:deny`,
    )
    assert.equal(
      edits[0].effect,
      agents[id].permission.edit,
      `${id}: the merged \`edit\` effect mirrors the matrix's own grant (${agents[id].permission.edit})`,
    )
  }
  // The same facts through the LIVE boot merge, not only the pure projection.
  for (const id of Object.keys(agents)) {
    const booted = fake.agents.get(id).permissions
    const edits = booted.filter((p) => p.action === "edit")
    assert.equal(edits.length, 1, `${id}: the booted config has exactly one edit rule`)
    assert.equal(edits[0].effect, agents[id].permission.edit, `${id}: …and the boot kept the matrix's effect`)
    assert.ok(
      !booted.some((p) => p.action === "write" || p.action === "patch"),
      `${id}: the booted config carries no dead action`,
    )
  }

  // (b) STRICTER COLLISION WINS.  Pure table: declaration order must NOT decide,
  // deny > ask > allow, and an agreeing collision is not a conflict.
  const only = (permission) => {
    const { triples } = project(permission)
    assert.equal(triples.length, 1, `one triple for ${JSON.stringify(permission)}`)
    return triples[0]
  }
  assert.equal(only({ edit: "allow", write: "allow" }).effect, "allow", "agreement: allow")
  assert.equal(only({ edit: "allow", write: "deny" }).effect, "deny", "allow + deny = deny")
  assert.equal(
    only({ write: "deny", edit: "allow" }).effect,
    "deny",
    "…the same when the keys are declared in the other order",
  )
  assert.equal(only({ edit: "ask", write: "allow" }).effect, "ask", "ask + allow = ask")
  assert.equal(only({ edit: "deny", write: "ask" }).effect, "deny", "deny + ask = deny")
  assert.equal(
    only({ apply_patch: "allow", edit: "allow" }).action,
    "edit",
    "apply_patch rides the same mapping — never a `patch` action",
  )

  const conflictOf = (permission) => project(permission).conflicts
  assert.deepEqual(
    conflictOf({ edit: "allow", write: "deny" }),
    [{ action: "edit", effects: ["allow", "deny"], kept: "deny" }],
    "the collision is RETURNED (action, both effects in declaration order, kept effect)",
  )
  assert.deepEqual(
    conflictOf({ write: "deny", edit: "allow" }),
    [{ action: "edit", effects: ["deny", "allow"], kept: "deny" }],
    "…and only the effects array follows declaration order, never the verdict",
  )
  assert.deepEqual(conflictOf({ edit: "allow", write: "allow" }), [], "an agreeing collision is not a conflict")
  assert.deepEqual(conflictOf(agents.Team.permission), [], "the shipped lead matrix has NO collision at all")

  // (d) THE BOOT ROW.  `agents_merged_conflicts` rides the `v2-agents`
  // personality row written inside the transform callback (NOT `v2-boot`), so a
  // real collision is synthesized by temp-flipping the exported lead matrix's
  // `write` key and read back from a fresh trajectory root; finally restores it.
  {
    const root = workspace("perm-conflict")
    const tjRoot = path.join(root, "tj")
    writeCfg({ trajectoryDir: tjRoot, dynamicTail: "off" })
    const savedWrite = agents.Team.permission.write
    const isolated = allAgents.map((a) => ({ ...a, permissions: [] }))
    try {
      agents.Team.permission.write = "deny"
      const dir = workspace("perm-conflict-ws")
      const f = makeFakeCtx({ directory: dir, agents: isolated })
      const b = await withCapturedConsole(() => plugin.setup(f.ctx))
      assert.equal((b.errors ?? []).length, 0, `a colliding matrix still boots: ${(b.errors ?? []).join(" | ")}`)
      const row = readDeathRows(tjRoot).filter((e) => e.step_id === "v2-agents").pop()
      assert.ok(row, "the boot-time `v2-agents` row is written")
      assert.equal(
        row.agents_merged_conflicts,
        "edit:allow+deny=>deny",
        `the boot row NAMES the collision instead of letting key order decide (got ${JSON.stringify(row.agents_merged_conflicts)})`,
      )
      const merged = f.agents.get("Team").permissions.filter((p) => p.action === "edit")
      assert.equal(merged.length, 1, "the merged matrix still carries exactly one edit triple")
      assert.equal(merged[0].effect, "deny", "…with the stricter effect kept")
      await b.value?.()
    } finally {
      agents.Team.permission.write = savedWrite
      clearCfg()
    }
  }

  // (e) THE GENERATED ROLE FILES.  gen-v2-config projects the same triples into
  // `agents/*.md`; a dead action or a second edit there is a rule the installer
  // ships to the user.  Fresh temp dir, the same script group 8 runs.
  {
    const genRoot5 = workspace("perm-gen")
    const genScript = fileURLToPath(new URL("./scripts/gen-v2-config.mjs", import.meta.url))
    execFileSync(process.execPath, [genScript, "--dir", genRoot5], { encoding: "utf8" })
    for (const id of Object.keys(agents)) {
      const md = fs.readFileSync(path.join(genRoot5, "agents", `${id}.md`), "utf8")
      const countAction = (name) =>
        (md.match(new RegExp(`^\\s+- action: ${JSON.stringify(name)}$`, "gm")) ?? []).length
      assert.equal(countAction("write"), 0, `${id}.md carries no \`write\` action`)
      assert.equal(countAction("patch"), 0, `${id}.md carries no \`patch\` action`)
      assert.equal(countAction("edit"), 1, `${id}.md carries exactly one \`edit\` action`)
      const editEffect = md.match(/- action: "edit"\s*\n\s+resource: "\*"\s*\n\s+effect: "(\w+)"/)?.[1]
      assert.equal(
        editEffect,
        agents[id].permission.edit,
        `${id}.md keeps the matrix's edit effect (${agents[id].permission.edit})`,
      )
    }
  }
}
console.log("   OK (no dead write/patch action on any role or generated file; one edit each, effect = the matrix's grant; stricter collision wins in both declaration orders; the boot row names the real collision)")

console.log("6. the gaps are said out loud")
const bare = makeFakeCtx({ directory: ws, agents: [] })
const second = await withCapturedConsole(() => plugin.setup(bare.ctx))
assert.equal(typeof second.value, "function", "a config with no roles still boots (tools are ours to register)")
assert.ok(
  second.warns.some((w) => /本进程无法区分|editor 快照里看不到|角色集还没观察/.test(w)),
  `the role gap is logged WITH the observation that decides it, not swallowed: ${second.warns.join(" | ")}`,
)
// A2.  The old line said `配置里缺角色：<six ids>` straight from
// ctx.agent.transform — a snapshot that is blind by construction, because the
// config directory has not merged when the callback runs.  Measured on 2.0.20 all
// every role file exists and the host runs them, so that sentence was a false
// assertion about files.  It must not come back laundered as a fact either way:
// a real gap and a blind snapshot are two different claims.
assert.ok(
  !second.warns.some((w) => /配置里缺角色/.test(w)),
  "A2: no boot line may assert files are missing from an editor snapshot that is blind by construction",
)
assert.ok(
  second.warns.some((w) => Object.keys(agents).every((id) => w.includes(id))),
  "the log names all eight roles the installer must provide",
)
// This used to assert the OPPOSITE — that the promotion is withheld when
// editor.get('team') finds nothing.  Both halves are gone: on 2.1.4 the plugin has
// no `agent.default` to call at all, and on 2.0.16 the call landed on an editor that
// cannot see the config-directory roles anyway.  What must hold now: no call, and a
// note that names the installer key AND the missing seam.
assert.equal(
  bare.agents.__default,
  undefined,
  "no editor.default call is attempted against an editor that has not merged the config roles",
)
assert.ok(
  !second.warns.some((w) => /无法核验/.test(w)),
  "the retired `called-unverified` wording is gone from the boot log",
)
assert.ok(
  second.warns.some((w) => /default_agent/.test(w) && /agent\.default/.test(w)),
  `…and the note names the installer key and the missing 2.1.x seam: ${second.warns.join(" | ")}`,
)
console.log("   OK (a v2 plugin cannot create agents, so it says which are missing)")
await second.value?.()

console.log("7. the request layer — the whitelist decides what the model SEES")
// The synthetic surface is the v2 reality: the native catalog plus the nine
// tm_* this personality registers.  tm_read/tm_grep/tm_bash/tm_ptc_run are not
// listed because a v2 host has no such tool to offer — asserting against them
// would be asserting against a v1 surface.
const SURFACE = [
  "read", "grep", "glob", "list", "edit", "write", "patch", "shell", "webfetch", "websearch",
  "skill", "question", "todowrite", "subagent", "browser_navigate", "browser_tabs_list",
  "tm_fetch", "tm_memory", "tm_board_write", "tm_stats", "tm_join", "tm_ledger", "tm_goal",
  "tm_search", "tm_webfetch",
]
const event = (agent, options = {}) => ({
  agent,
  // The request layer keys per session (the board note and the survival list are
  // session-scoped), so a synthetic event carries one.
  sessionID: `ses_req_${agent}`,
  system: [],
  messages: [],
  options,
  tools: Object.fromEntries(SURFACE.map((n) => [n, { description: "d", input: {} }])),
})

const arch = event("architect")
await fake.hook("session.context").fire(arch)
const archLeft = Object.keys(arch.tools)
{
  const bs = event("brainstorm")
  await fake.hook("session.context").fire(bs)
  assert.ok(
    Object.keys(bs.tools).includes("subagent"),
    "brainstorm keeps the dispatch lever for ONE nested level (the other six lose it below)",
  )
}
for (const gone of [
  "list", "edit", "write", "shell", "webfetch", "websearch", "question",
  // `todowrite` is deliberately NOT in this list any more: the matrix no longer
  // names a built-in this host does not register (the retired name would be a
  // phantom rule), and the lead's ledger monopoly is held by the `tm_ledger`
  // deny asserted in group 4, not by a deny on a tool that does not exist.
  "subagent", "browser_navigate", "browser_tabs_list",
  "tm_webfetch", "tm_search", "tm_join", "tm_ledger",
]) {
  assert.ok(!archLeft.includes(gone), `architect is not even OFFERED ${gone} (v1 left its description in every request)`)
}
// The other half of the retirement: `shell` is denied above (architect owns no
// command channel on either personality) while read/grep/glob are NOT — that is
// where a v2 role reads a file now, and its output is governed by
// `tool.execute.after` rather than by which tool it used.
for (const keep of ["read", "grep", "glob", "tm_fetch", "tm_memory", "tm_board_write", "tm_stats"]) {
  assert.ok(archLeft.includes(keep), `architect keeps its ${keep} — the v2 file ladder`)
}
assert.ok(
  archLeft.includes("tm_goal"),
  "a specialist KEEPS tm_goal — reading the host goal is open to every role; only the WRITE is the lead's (gated inside the tool)",
)
assert.equal(
  arch.options.temperature,
  undefined,
  "we write NO temperature onto the request — some providers reject the field outright, so the model's own default governs",
)
assert.ok(
  !arch.system.some((p) => String(p?.text ?? "").includes("## Team Blackboard")),
  "the resolved board root goes to the lead only, exactly as v1 appends it",
)

const lead = event("team")
await fake.hook("session.context").fire(lead)
const leadLeft = Object.keys(lead.tools)
assert.ok(leadLeft.includes("subagent"), "the lead keeps the dispatch lever")
assert.ok(leadLeft.includes("tm_ledger"), "the lead keeps the list it is mandated to keep — v2 has no todowrite to lean on")
assert.ok(leadLeft.includes("question"), "and the blocking-question grant its prompt mandate needs (the ledger grant lives in the tm_ledger triple, group 4)")
assert.ok(leadLeft.includes("browser_navigate"), "a network role keeps the host's browser catalog")
assert.ok(leadLeft.includes("tm_webfetch"), "granted with an ask-map, so still offered")
assert.ok(leadLeft.includes("read") && leadLeft.includes("shell"), "the lead reads and runs through the native tools — its v1 aliases are retired, not missed")

const preset = event("tester", { temperature: 0.7 })
await fake.hook("session.context").fire(preset)
assert.equal(preset.options.temperature, 0.7, "a temperature already on the request is left byte-exact — we never touch it")
assert.ok(Object.keys(preset.tools).includes("browser_navigate"), "the tester keeps the browser for UI verification")
assert.ok(!Object.keys(preset.tools).includes("tm_search"), "…but not the open web")

const comp = event("team")
await fake.hook("session.compaction").fire(comp)
assert.equal(comp.system.length, 6, "the must-survive list is pushed onto the summary request")
await fake.hook("session.compaction").fire(comp)
assert.equal(comp.system.length, 6, "and re-firing does not duplicate it (the hook runs before every request)")
// This fake has been booted TWICE on purpose (the idempotence group above), which
// is what the live host does when it reloads a plugin in-process — so two
// handlers are attached to session.context right now, and the note guard is the
// only thing standing between that and a note repeated every round.
const reloaded = event("team")
await fake.hook("session.context").fire(reloaded)
assert.equal(
  reloaded.system.filter((p) => String(p?.text ?? "").includes("## Team Blackboard")).length,
  1,
  "two registered handlers ran over one request and the board note still landed exactly once",
)
console.log("   OK (surface trimmed per role, no temperature written, board root and survival list on the request)")

// 7f. `tools_removed` names what it says (task #56).  The old field counted only
// what THIS layer deleted from `event.tools`, and on a live host that is 0 because
// the permission layer already excluded the denied names before the request
// reached us — so every surface row read `tools_removed:""` while the boot row's
// `request_removed_plan` said `team=7`.  It now reports the PLAN (the whitelist's
// effect on the request), aligned with `request_removed_plan`, so the field is
// never a misleading empty string.
{
  const tjRoot = mktmp("tools-removed")
  writeCfg({ trajectoryDir: tjRoot })
  const f = makeFakeCtx({ directory: workspace("tools-removed"), agents: allAgents })
  const boot = await withCapturedConsole(() => plugin.setup(f.ctx))
  try {
    // Simulate the LIVE host: the permission layer has already excluded the denied
    // names, so `event.tools` carries none of them and our own delete loop cuts 0 —
    // which is exactly the case where the old field read as an empty string.
    await f.hook("session.context").fire({ agent: "team", sessionID: "ses_tr", system: [], messages: [], options: {}, tools: {} })
    await boot.value()
    const rows = fs
      .readdirSync(path.join(tjRoot, "runs"))
      .flatMap((run) =>
        fs
          .readFileSync(path.join(tjRoot, "runs", run, "steps.jsonl"), "utf8")
          .split(/\r?\n/)
          .filter(Boolean)
          .map((l) => {
            try {
              return JSON.parse(l)
            } catch {
              return null
            }
          })
          .filter(Boolean),
      )
    const shutdown = rows.find((e) => e.step_id === "v2-shutdown")
    assert.ok(shutdown, "the shutdown row is written at teardown")
    assert.match(
      String(shutdown.tools_removed),
      /team=\d+/,
      "tools_removed reports the PLAN (non-empty), not the hook's own 0 cut",
    )
    assert.notEqual(String(shutdown.tools_removed), "", "…and is never the misleading empty string the old field always was")
  } finally {
    clearCfg()
  }
}

// 7g. tm_ledger's runtime `onlyAgent` gate is a SECOND lock, and on the real host
// it is UNREACHABLE (task #57).  The request layer already removes `tm_ledger`
// from every non-lead surface — `toolsToRemove` pushes it whenever the matrix
// denies `tm_join`, which every specialist's does — and the v2 permission layer
// adds an explicit `tm_ledger: deny` triple for them (group 4).  So a specialist
// never sees the tool, and the host answers `Unknown tool` if one is
// hallucinated; the gate only fires in a unit test that calls `execute` directly
// (group 26c).  This group pins the surface exclusion for every specialist,
// so the "unreachable" claim is a measurement rather than a comment.
{
  for (const role of Object.keys(agents).filter((id) => id.toLowerCase() !== "team")) {
    const e = event(role)
    await fake.hook("session.context").fire(e)
    assert.ok(
      !Object.keys(e.tools).includes("tm_ledger"),
      `${role} is not even OFFERED tm_ledger — the runtime onlyAgent gate is unreachable on the real host`,
    )
  }
}
console.log("   OK (tm_ledger excluded from every specialist surface; the runtime onlyAgent gate is a documented second lock, unit-covered in group 26c)")

console.log("7b. the permission guard — the red line below the allowlist, on the HOST's own web path")
const { webGuard, shellGuard, needsCoarseShellAsk } = await import("./dist/host/v2-guard.js")

const meta = webGuard(["http://169.254.169.254/latest/meta-data/iam/"])
assert.equal(meta?.effect, "deny", "native webfetch to the cloud metadata endpoint is DENIED, not asked")
assert.ok(!meta?.message?.includes("批准"), "and the message offers no consent path — a credential leak is never consentable")
assert.equal(
  webGuard(["http://[::ffff:169.254.169.254]/x"]).effect,
  "deny",
  "the IPv4-mapped carrier is unwrapped before the policy reads it (changing notation is not a way around)",
)
// Loopback is its own egress level now, so the guard does not touch it: the only
// thing that could open a gate here was a dialog v2 cannot raise, and a gate with
// no reachable exit is the same defect as a lie. RFC1918 still gets the ask.
assert.equal(webGuard(["http://127.0.0.1:9/"]), null, "loopback is left alone — it is the user's own machine, not private space")
assert.equal(webGuard(["http://10.1.2.3/"]).effect, "ask", "RFC1918 still goes to the operator, not silently past the gate")
assert.equal(webGuard(["https://example.com/docs"]), null, "a public host is untouched")
assert.equal(webGuard(["https://example.com/.env"]).effect, "deny", "the remote env-file red line rides along")

assert.equal(shellGuard("npm test", "off"), null, "R6 off classifies nothing")
assert.equal(shellGuard("Get-ChildItem env:PATH", "audit")?.why, "r6-env", "the env face is recognised per command line")
assert.equal(shellGuard("rm -rf build", "audit")?.why, "r2-danger", "and so is the R2 danger face")
assert.equal(shellGuard("npm test", "audit"), null, "an ordinary command gets no verdict — the guard is a floor, not a tax")

const ev = { sessionID: "ses_1", agent: "team", action: "webfetch", resources: ["http://169.254.169.254/"], effect: "allow" }
await fake.hook("permission.evaluate").fire(ev)
assert.equal(ev.effect, "deny", "the hook is wired and flips the host's own decision")
assert.ok(/元数据|保留/.test(String(ev.message)), "with a message naming the rule the agent can read back")
const loose = { sessionID: "ses_1", agent: "team", action: "webfetch", resources: ["http://127.0.0.1:9/"], effect: "deny" }
await fake.hook("permission.evaluate").fire(loose)
assert.equal(loose.effect, "deny", "the guard only ever gets STRICTER — a user rule that already denied is not softened to ask")
const plain = { sessionID: "ses_1", agent: "team", action: "webfetch", resources: ["https://example.com/"], effect: "allow" }
await fake.hook("permission.evaluate").fire(plain)
assert.equal(plain.effect, "allow", "a public fetch is left exactly as the host decided")

// The live probe settled this: `{action:"shell", resourceCount:1}` reached
// permission.evaluate for a real command, so the classifier is the DEFAULT and the
// every-command config ask is the fallback.  A default that flipped because nobody
// remembered why it was conservative is worse than the conservative default, so the
// reason is pinned in both directions.
assert.equal(needsCoarseShellAsk({}, true), false, "hook installed → the per-command classifier decides, no blanket config ask")
assert.equal(needsCoarseShellAsk({ r6FineAsk: "off" }, true), true, "r6FineAsk=off is the explicit way back to coarse")
assert.equal(needsCoarseShellAsk({ r6FineAsk: "0" }, true), true, "and the 0/false/no spellings mean the same")
assert.equal(needsCoarseShellAsk({ r6FineAsk: "on" }, false), true, "no hook → nothing to hand it to, so coarse regardless of the knob")
assert.equal(needsCoarseShellAsk({ r6FineAsk: "garbage" }, true), false, "an unparseable value keeps the supported configuration rather than silently degrading")
console.log("   OK (metadata denied-not-asked, notation carriers unwrapped, never loosens, classifier-in-charge by default)")

console.log("7c. sub-agent dispatch background branches by caller: lead forced true, brainstorm forced false")
const bg = { tool: "subagent", sessionID: "ses_1", agent: "team", input: { agent: "researcher", prompt: "x" } }
await fake.hook("tool.execute.before").fire(bg)
assert.equal(bg.input.background, true, "an omitted background becomes true for the lead — a foreground child blocks it for its whole run")
const bgFalse = { tool: "subagent", sessionID: "ses_1", agent: "team", input: { agent: "tester", background: false } }
await fake.hook("tool.execute.before").fire(bgFalse)
assert.equal(bgFalse.input.background, true, "even an explicit false from the lead is overridden — v2 needs no env flag for this")
const bgStr = { tool: "subagent", sessionID: "ses_1", agent: "team", input: { agent: "reviewer", background: "True" } }
await fake.hook("tool.execute.before").fire(bgStr)
assert.strictEqual(bgStr.input.background, true, "the string form becomes the real boolean, not a truthy string")
const bgSpec = { tool: "subagent", sessionID: "ses_1", agent: "brainstorm", input: { agent: "architect", prompt: "x" } }
await fake.hook("tool.execute.before").fire(bgSpec)
assert.strictEqual(bgSpec.input.background, false, "brainstorm's nested dispatch is forced synchronous — a child's background wake-up has no receiver")
const bgSpecTrue = { tool: "subagent", sessionID: "ses_1", agent: "brainstorm", input: { agent: "architect", prompt: "x", background: true } }
await fake.hook("tool.execute.before").fire(bgSpecTrue)
assert.strictEqual(bgSpecTrue.input.background, false, "even an explicit true from a non-lead specialist is rewritten to false")
const bgRefused = { tool: "subagent", sessionID: "ses_1", agent: "brainstorm", input: { agent: "Team", prompt: "x" } }
let bgRefusedMsg = ""
try { await fake.hook("tool.execute.before").fire(bgRefused) } catch (e) { bgRefusedMsg = String(e?.message ?? e) }
assert.ok(bgRefusedMsg.includes("只允许一层"), "brainstorm → team is REFUSED through the full chain — depth is sealed structurally")
assert.strictEqual(bgRefused.input.background, undefined, "a refused call is not rewritten")
const bgLeadBs = { tool: "subagent", sessionID: "ses_1", agent: "team", input: { agent: "brainstorm", prompt: "x" } }
await fake.hook("tool.execute.before").fire(bgLeadBs)
assert.strictEqual(bgLeadBs.input.background, true, "the lead may still dispatch brainstorm itself — forced background true, never refused")
const untouched = { tool: "shell", sessionID: "ses_1", agent: "team", input: { command: "npm test" } }
await fake.hook("tool.execute.before").fire(untouched)
assert.deepEqual(untouched.input, { command: "npm test" }, "other tools are never rewritten")
const noObj = { tool: "subagent", sessionID: "ses_1", agent: "team", input: null }
await fake.hook("tool.execute.before").fire(noObj)
assert.equal(noObj.input, null, "an input that is not an object is left alone rather than invented")
console.log("   OK (lead → background true, brainstorm → background false, non-specialist targets refused, nothing else touched)")

console.log("7c2. non-lead Team calls may not background their own work — the mirror of the force")
let BGD_PINNED = 0
{
  const B = (cond, msg) => {
    BGD_PINNED++
    assert.ok(cond, msg)
  }
  const { createTeamScope } = await import("./dist/host/v2-scope.js")
  const { applyV2BackgroundForce, applyV2NonLeadBackgroundDeny, isBackgroundTruthy, NESTED_ALLOWED } = await import("./dist/host/v2-guard.js")
  const scope = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))
  const f = makeFakeCtx({ directory: ws, agents: [] })
  const rows = []
  const bgd = await applyV2NonLeadBackgroundDeny(f.ctx, { scope, onDeny: (info) => rows.push(info) })
  const bgf = await applyV2BackgroundForce(f.ctx, { scope })
  const fireBoth = (ev) => f.hook("tool.execute.before").handlers.forEach((h) => h(ev))
  // (a) a specialist's backgrounded shell is rewritten to false — and the accounting
  //     names tool + role and NOTHING about the command (the R6 rule binds diagnostics).
  const SECRET = "npm test SECRET-CMDLINE --env-file=D:\\private\\secrets.env"
  const shellEv = { tool: "shell", sessionID: "ses_impl", agent: "implementer", input: { command: SECRET, background: true, timeout: 300000 } }
  await fireBoth(shellEv)
  assert.strictEqual(shellEv.input.background, false, "(a) the truthy background becomes false — the call proceeds in its original synchronous shape, not as a failure")
  assert.strictEqual(shellEv.input.command, SECRET, "(a) only the flag is rewritten — the command bytes stay exact")
  assert.strictEqual(shellEv.input.timeout, 300000, "(a) nothing else in the input changes")
  B(rows.length === 1 && rows[0].tool === "shell" && rows[0].agent === "implementer", "(a) the trajectory sink got exactly one row with tool + role")
  B(!JSON.stringify(rows).includes("SECRET-CMDLINE") && !JSON.stringify(rows).includes("secrets"), "(a) no command text or path reached the sink")
  // (b) every truthy spelling lands the same way; falsy and absent stay byte-exact.
  for (const v of ["True", "true", "yes", 1]) {
    const ev = { tool: "shell", sessionID: "ses_impl", agent: "implementer", input: { command: "npm test", background: v } }
    await fireBoth(ev)
    assert.strictEqual(ev.input.background, false, `(b) the ${JSON.stringify(v)} spelling is a background request too`)
  }
  assert.strictEqual(bgd.report.denied, 5, "(b) five rewrites and no more")
  const offEv = { tool: "shell", sessionID: "ses_impl", agent: "implementer", input: { command: "x", background: false } }
  const absentEv = { tool: "shell", sessionID: "ses_impl", agent: "implementer", input: { command: "x" } }
  await fireBoth(offEv)
  await fireBoth(absentEv)
  assert.strictEqual(offEv.input.background, false, "(b) an explicit false is already foreground — untouched")
  assert.ok(!("background" in absentEv.input), "(b) an omitted background is NOT invented")
  B(isBackgroundTruthy("0") === false && isBackgroundTruthy(false) === false, "(b) '0' / false are not truthy spellings")
  // (c) the lead passes through untouched, under every lead spelling identity.ts normalises.
  for (const leadName of ["team", "Team", "TEAM"]) {
    const ev = { tool: "shell", sessionID: "ses_lead", agent: leadName, input: { command: "npm test", background: true } }
    await fireBoth(ev)
    assert.strictEqual(ev.input.background, true, `(c) the lead (${leadName}) keeps its own background lever`)
  }
  assert.strictEqual(bgd.report.leadSkipped, 3, "(c) the lead skip is COUNTED, not silent")
  B(rows.length === 5, "(c) the lead's backgrounded calls logged nothing new — the deny rows are still exactly the five rewrites so far: (a)'s one plus (b)'s four spellings, ALL of them the implementer's (the per-role sweep is leg (f) below)")
  // (d) the force branches by caller: the lead's dispatch → true, brainstorm's
  //     nested dispatch → false; the mirror still skips `subagent` for both.
  const kid = { tool: "subagent", sessionID: "ses_lead", agent: "team", input: { agent: "implementer", prompt: "x" } }
  await fireBoth(kid)
  assert.strictEqual(kid.input.background, true, "(d) the lead's subagent dispatch is forced to true")
  const kidSpec = { tool: "subagent", sessionID: "ses_bs", agent: "brainstorm", input: { agent: "architect", prompt: "x", background: true } }
  await fireBoth(kidSpec)
  assert.strictEqual(kidSpec.input.background, false, "(d) brainstorm's nested dispatch is forced synchronous (background:false) — a child's background wake-up has no receiver")
  assert.strictEqual(bgd.report.subagentSkipped, 2, "(d) both subagent calls skipped by the mirror, counted")
  B(rows.every((r) => r.tool !== "subagent"), "(d) the mirror logged nothing against subagent")
  assert.strictEqual(bgf.report.seen, 2, "(d) the force saw both subagent calls")
  assert.strictEqual(bgf.report.forced, 1, "(d) one lead dispatch forced to true")
  assert.strictEqual(bgf.report.forcedForeground, 1, "(d) one specialist dispatch forced to false")
  //     …and the force resolves a nameless event through the scope's learned role,
  //     the same way the mirror does.
  scope.learn("brainstorm", "ses_bs_mystery")
  const kidAnon = { tool: "subagent", sessionID: "ses_bs_mystery", input: { agent: "architect", prompt: "x" } }
  await fireBoth(kidAnon)
  assert.strictEqual(kidAnon.input.background, false, "(d) ours-by-session and nameless: the stored brainstorm role answers, so the force still lands false")
  assert.strictEqual(bgf.report.forcedForeground, 2, "(d) …and lands on forcedForeground, not on a skip")
  assert.strictEqual(bgf.report.noAgentSkipped, 0, "(d) …no-agent skip stays 0 when the store knows the caller")
  //     …target seal is a WHITELIST (host 2.6.0): brainstorm may dispatch ONLY the
  //     six Team specialists; `team`, `brainstorm`, the foreign built-ins (`general`,
  //     `explore`), unknown names and a blank target are all refused — its
  //     `resource:"*"` allow would otherwise match any of them, 2.6.0 defaults subagent
  //     depth to 2, and `general` is a foreign session our scope never governs. Lead
  //     dispatches are never target-checked.
  const fireForce = (ev) => {
    let msg = ""
    try {
      for (const h of f.hook("tool.execute.before").handlers) h(ev)
    } catch (e) {
      msg = String(e?.message ?? e)
    }
    return msg
  }
  const kidSelf = { tool: "subagent", sessionID: "ses_bs", agent: "brainstorm", input: { agent: "Brainstorm", prompt: "x" } }
  assert.ok(fireForce(kidSelf).includes("只允许一层"), "(d) brainstorm → brainstorm is REFUSED (throws)")
  assert.strictEqual(kidSelf.input.background, undefined, "(d) a refused call's input is not rewritten")
  const kidTeam = { tool: "subagent", sessionID: "ses_bs", agent: "brainstorm", input: { agent: "Team", prompt: "x" } }
  assert.ok(fireForce(kidTeam).includes("team"), "(d) brainstorm → team (any spelling) is REFUSED")
  assert.strictEqual(kidTeam.input.background, undefined, "(d) a refused call's input is not rewritten")
  for (const target of ["explore", "general", "some_custom_agent"]) {
    const ev = { tool: "subagent", sessionID: "ses_bs", agent: "brainstorm", input: { agent: target, prompt: "x" } }
    assert.ok(fireForce(ev).includes("只允许一层"), `(d) brainstorm → ${target} is REFUSED — the six-specialist whitelist, not a black-list`)
    assert.strictEqual(ev.input.background, undefined, `(d) a refused ${target} call's input is not rewritten`)
  }
  const kidBlank = { tool: "subagent", sessionID: "ses_bs", agent: "brainstorm", input: { prompt: "x" } }
  const blankMsg = fireForce(kidBlank)
  assert.ok(blankMsg.includes("只允许一层"), "(d) a blank target is REFUSED too — an unnamed target is not one of the six")
  assert.ok(blankMsg.includes("(空)") && !blankMsg.includes("undefined"), "(d) …and the refusal names it as (空), never `undefined`")
  assert.strictEqual(kidBlank.input.background, undefined, "(d) a refused blank-target call's input is not rewritten")
  assert.strictEqual(bgf.report.refusedNested, 6, "(d) every refusal is counted: brainstorm, team, explore, general, unknown, blank")
  for (const target of ["architect", "implementer", "reviewer", "tester", "researcher", "computerUser"]) {
    const ev = { tool: "subagent", sessionID: "ses_bs", agent: "brainstorm", input: { agent: target, prompt: "x" } }
    assert.strictEqual(fireForce(ev), "", `(d) brainstorm → ${target} is allowed (the six-specialist whitelist)`)
    assert.strictEqual(ev.input.background, false, `(d) …and ${target} is forced synchronous`)
  }
  //     …and the whitelist is BOUND to the export's specialist family: a role renamed,
  //     added or removed in agents.ts turns this red instead of silently refusing (or
  //     admitting) the stale name forever.
  const WIN_SPECIALISTS = Object.keys(agents)
    .map((id) => normalizeAgentName(id))
    .filter((id) => id !== "team" && id !== "brainstorm")
    .sort()
  B(
    JSON.stringify([...NESTED_ALLOWED].map((id) => normalizeAgentName(id)).sort()) === JSON.stringify(WIN_SPECIALISTS),
    `(d) NESTED_ALLOWED IS the export's specialist family minus team/brainstorm (${WIN_SPECIALISTS.join(", ")})`,
  )
  const leadToBrainstorm = { tool: "subagent", sessionID: "ses_lead", agent: "team", input: { agent: "brainstorm", prompt: "x" } }
  assert.strictEqual(fireForce(leadToBrainstorm), "", "(d) lead → brainstorm is NOT refused — only non-lead callers are checked")
  assert.strictEqual(leadToBrainstorm.input.background, true, "(d) …and keeps the lead's background:true")
  // (e) foreign is untouched and counted; an ours event that carries no `agent`
  //     falls back to the role the scope already learned for that sessionID.
  const foreign = { tool: "shell", sessionID: "ses_build", agent: "build", input: { command: "y", background: true } }
  await fireBoth(foreign)
  assert.strictEqual(foreign.input.background, true, "(e) a build session's background call is not ours to rewrite (#22)")
  assert.strictEqual(bgd.report.foreignSkipped, 1, "(e) the foreign skip is counted")
  scope.learn("implementer", "ses_mystery")
  const anon = { tool: "shell", sessionID: "ses_mystery", input: { command: "y", background: true } }
  await fireBoth(anon)
  assert.strictEqual(anon.input.background, false, "(e) ours-by-session and nameless: the stored role answers, so the rewrite DOES happen")
  assert.strictEqual(bgd.report.noAgentSkipped, 0, "(e) the fallback means `noAgentSkipped` is not the happy path — the store knows this caller")
  assert.strictEqual(bgd.report.denied, 6, "(e) the rewrite lands on `denied`, not on a skip counter")
  B(rows.length === 6 && rows[5].agent === "implementer" && rows[5].sessionID === "ses_mystery", "(e) the row carries the RESOLVED role plus the session id")
  //     …and `noAgentSkipped` stays a live number when NOTHING can name the caller:
  //     a scope whose `agentOf` answers "" (a session the store never saw), or an
  //     older scope shape with no `agentOf` seam at all.  Neither writes the args.
  const anonScope = {
    names: new Set(["team", "implementer"]),
    isOurs: () => true,
    decide: () => "ours",
    learn: () => {},
    count: (v) => v,
    report: { ours: 0, foreign: 0, unknown: 0 },
  }
  for (const shape of ["agentOf answers empty", "no agentOf seam"]) {
    const f3 = makeFakeCtx({ directory: ws, agents: [] })
    const scope3 = shape === "no agentOf seam" ? { ...anonScope, agentOf: undefined } : { ...anonScope, agentOf: () => "" }
    const bgd3 = await applyV2NonLeadBackgroundDeny(f3.ctx, { scope: scope3 })
    const bgf3 = await applyV2BackgroundForce(f3.ctx, { scope: scope3 })
    const ev3 = { tool: "shell", sessionID: "ses_unlearned", input: { command: "y", background: true } }
    for (const h of f3.hook("tool.execute.before").handlers) await h(ev3)
    assert.strictEqual(ev3.input.background, true, `(e) a scope that cannot name the caller (${shape}) → the args are NOT rewritten`)
    assert.strictEqual(bgd3.report.noAgentSkipped, 1, `(e) …and the pass is counted (${shape})`)
    assert.strictEqual(bgd3.report.denied, 0, `(e) …and nothing was denied (${shape})`)
    const subEv3 = { tool: "subagent", sessionID: "ses_unlearned", input: { agent: "architect", prompt: "x" } }
    for (const h of f3.hook("tool.execute.before").handlers) await h(subEv3)
    assert.ok(!("background" in subEv3.input), `(e) the force leaves an unnameable caller's subagent call untouched (${shape}) — never guesses a direction`)
    assert.strictEqual(bgf3.report.noAgentSkipped, 1, `(e) …and counts it (${shape})`)
    assert.strictEqual(bgf3.report.forced + bgf3.report.forcedForeground, 0, `(e) …and forces nothing (${shape})`)
    for (const r of [...bgd3.registrations, ...bgf3.registrations]) await r.dispose()
  }
  //     …fail-open: a throwing scope seam is counted `threw` and the call is left
  //     byte-exact, never broken by the guard.
  const f4 = makeFakeCtx({ directory: ws, agents: [] })
  const throwScope = { ...anonScope, decide: () => { throw new Error("scope died") }, agentOf: () => "" }
  const bgf4 = await applyV2BackgroundForce(f4.ctx, { scope: throwScope })
  const sub4 = { tool: "subagent", sessionID: "ses_x", agent: "brainstorm", input: { agent: "architect", prompt: "x" } }
  let escaped4 = false
  try {
    for (const h of f4.hook("tool.execute.before").handlers) await h(sub4)
  } catch {
    escaped4 = true
  }
  assert.strictEqual(escaped4, false, "(e) a throwing scope is swallowed — fail-open, the call still runs")
  assert.ok(!("background" in sub4.input), "(e) …with the input left untouched")
  assert.strictEqual(bgf4.report.threw, 1, "(e) …and counted threw, never silent")
  for (const r of bgf4.registrations) await r.dispose()
  // (f) the mirror is PER-ROLE, and every specialist has to be fired: (a), (b) and
  //     (e) above all ran as the implementer, so a role that quietly misses this
  //     gate is invisible to the counters — every specialist is a non-lead Team
  //     session just like the others, and each one must be exercised here.
  //     The expected growth below is the LITERAL seven, bound to a list that is itself
  //     asserted to be the export's specialist family: drop one role from the list
  //     and `denied + 7` goes red on the spot.
  const SPECIALISTS = ["architect", "implementer", "reviewer", "tester", "researcher", "computerUser", "brainstorm"]
  B(
    JSON.stringify([...SPECIALISTS].sort()) ===
      JSON.stringify(Object.keys(agents).filter((id) => id.toLowerCase() !== "team").sort()),
    `(f) the list IS the specialist family the export declares (${SPECIALISTS.join(", ")})`,
  )
  const deniedBefore = bgd.report.denied
  const rowsBefore = rows.length
  for (const who of SPECIALISTS) {
    const ev = { tool: "shell", sessionID: `ses_sweep_${who}`, agent: who, input: { command: "npm test", background: "True" } }
    await fireBoth(ev)
    assert.strictEqual(ev.input.background, false, `(f) ${who}'s truthy background is rewritten to false — the mirror is not implementer-only`)
    assert.strictEqual(ev.input.command, "npm test", `(f) ${who}: only the flag moves, the command bytes stay exact`)
    B(
      rows[rows.length - 1].agent === who &&
        rows[rows.length - 1].tool === "shell" &&
        rows[rows.length - 1].sessionID === `ses_sweep_${who}`,
      `(f) the newest row is ${who}'s — tool + role + the session it fired as`,
    )
  }
  assert.strictEqual(bgd.report.denied, deniedBefore + 7, "(f) exactly seven more rewrites, one per specialist — this literal 7 is what the list above has to match")
  B(rows.length === rowsBefore + 7, "(f) seven new deny rows and no silent extra")
  // fail-open: a throwing trajectory sink never breaks the guarded call.
  const f2 = makeFakeCtx({ directory: ws, agents: [] })
  const sinkBad = await applyV2NonLeadBackgroundDeny(f2.ctx, { scope, onDeny: () => { throw new Error("sink died") } })
  const ev2 = { tool: "shell", sessionID: "ses_impl", agent: "implementer", input: { background: "True" } }
  let escaped = false
  for (const h of f2.hook("tool.execute.before").handlers) {
    try { h(ev2) } catch { escaped = true }
  }
  assert.strictEqual(escaped, false, "fail-open: a throwing sink does not escape into the host hook")
  assert.strictEqual(ev2.input.background, false, "…and the rewrite stands")
  assert.strictEqual(sinkBad.report.sinkThrew, 1, "the sink failure is its own counter")
  const noSeam = await applyV2NonLeadBackgroundDeny({ tool: undefined }, { scope })
  assert.deepEqual(noSeam.registrations, [], "no hook seam → the layer is simply absent")
  for (const r of [...bgd.registrations, ...bgf.registrations, ...sinkBad.registrations]) await r.dispose()
}
console.log(`   OK (${BGD_PINNED} mirror assertions — rewrite/count/exception/fail-open; commenting the enforcement goes red)`)

console.log("7c3. the mirror ARRIVES in production — wired through setup(), on the trail, counted on BOTH rows")
// 7c2 proves the layer; this group proves the wiring.  Everything below goes
// through the FULL `setup()` chain on the fake host — nobody calls
// `applyV2NonLeadBackgroundDeny` by hand here, so commenting out the two lines in
// v2.ts turns (a) red instead of leaving a written-and-tested layer that no host
// ever reaches (arrival ≠ write).
let BGW_PINNED = 0
{
  const W = (cond, msg) => {
    BGW_PINNED++
    assert.ok(cond, msg)
  }
  const v2srcBg = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "src", "host", "v2.ts"), "utf8")
  const tjRoot = mktmp("bg-deny-arrival")
  writeCfg({ trajectoryDir: tjRoot })
  try {
    const f = makeFakeCtx({ directory: workspace("bg-deny-arrival"), agents: allAgents })
    const boot = await withCapturedConsole(() => plugin.setup(f.ctx))
    const SECRET = "npm test BGWIRE-SECRET-CMDLINE"
    // (a) a non-lead Team session's backgrounded shell: by the time the WHOLE
    //     handler chain setup registered has run, the call is foreground.
    const a = { tool: "shell", sessionID: "ses_w_impl", agent: "implementer", input: { command: SECRET, background: true } }
    await f.hook("tool.execute.before").fire(a)
    assert.strictEqual(a.input.background, false, "(a) setup's chain rewrote background to false — the guard is REACHED, not just written")
    assert.strictEqual(a.input.command, SECRET, "(a) the command bytes stay exact — only the flag moves")
    // (b) the force branches by caller through the full chain: the lead's subagent
    //     dispatch → true, brainstorm's nested dispatch → false; the mirror skips
    //     `subagent` unconditionally, so the two layers cannot fight over one call.
    const bLead = { tool: "subagent", sessionID: "ses_w_lead", agent: "Team", input: { agent: "tester", prompt: "x" } }
    await f.hook("tool.execute.before").fire(bLead)
    assert.strictEqual(bLead.input.background, true, "(b) setup's chain forces the lead's subagent dispatch to true")
    const b = { tool: "subagent", sessionID: "ses_w_bs", agent: "brainstorm", input: { agent: "architect", prompt: "x", background: true } }
    await f.hook("tool.execute.before").fire(b)
    assert.strictEqual(b.input.background, false, "(b) setup's chain forces brainstorm's nested dispatch synchronous — force and mirror do not collide")
    // (c) the lead's same-shape call is untouched, end to end rather than unit-only.
    const c = { tool: "shell", sessionID: "ses_w_lead", agent: "Team", input: { command: "npm test", background: true } }
    await f.hook("tool.execute.before").fire(c)
    assert.strictEqual(c.input.background, true, "(c) the lead keeps its own background lever through the full chain")
    // (b2) the depth seal arrives too: brainstorm targeting team is refused.
    const refusedCall = { tool: "subagent", sessionID: "ses_w_bs", agent: "brainstorm", input: { agent: "team", prompt: "x" } }
    let refusedMsg = ""
    try {
      await f.hook("tool.execute.before").fire(refusedCall)
    } catch (e) {
      refusedMsg = String(e?.message ?? e)
    }
    assert.ok(refusedMsg.includes("只允许一层"), "(b2) setup's chain REFUSES a brainstorm dispatch targeting team")
    assert.strictEqual(refusedCall.input.background, undefined, "(b2) …leaving the refused input untouched")
    // (d) teardown writes the numbers, so the claim is readable after the fact.
    await boot.value()
    const rows = readDeathRows(tjRoot)
    const deny = rows.filter((r) => r.event === "bg_forced_foreground")
    W(deny.length === 1, "(d) exactly ONE bg_forced_foreground row — the specialist rewrite and nothing else")
    const row = deny[0] ?? {}
    W(row.tool === "host" && row.step_id === "v2-bg-deny", "(d) the row keeps this file's host-row discriminator spelling (`tool: \"host\"`)")
    W(row.native_tool === "shell" && row.agent === "implementer" && row.sessionID === "ses_w_impl", "(d) tool + role + session, spelled `native_tool` like the other observation rows — not a third spelling for the observed tool")
    // (d) The R6 claim is about BYTES, not about the lines `readDeathRows` happens
    //     to parse: walk the whole store (payload files and subdirectories included)
    //     and assert none of it carries the command line.  This layer writes no
    //     payload today, so the verdict does not change — the 口径 does, and a future
    //     offload under this root cannot silently widen the claim's blind spot.
    const storeFiles = []
    const walkStore = (dir) => {
      for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
        const p = path.join(dir, ent.name)
        if (ent.isDirectory()) walkStore(p)
        else if (ent.isFile()) storeFiles.push(p)
      }
    }
    walkStore(tjRoot)
    const leaked = storeFiles.filter((p) => fs.readFileSync(p, "utf8").includes("BGWIRE-SECRET-CMDLINE"))
    W(storeFiles.length > 0, "(d) the recursive store scan opened real files — an empty walk would pass vacuously")
    W(leaked.length === 0, `(d) no command text reached ANY byte under the store (${storeFiles.length} files scanned, ${leaked.length} carrying it) — R6 binds a diagnostic, payload dirs included`)
    W(!("input" in row) && !("args" in row) && !("command" in row), "(d) the row carries no args field at all")
    const shutdown = rows.find((r) => r.step_id === "v2-shutdown")
    W(shutdown?.bg_deny_seen === 4, "(d) the shutdown row counts every named call the mirror looked at (4 fired)")
    W(shutdown?.bg_deny_forced_foreground === 1, "(d) …and the rewrite is a measured number, not a comment")
    W(shutdown?.bg_deny_lead_skipped === 1, "(d) the lead exemption is COUNTED, not silent")
    W(shutdown?.bg_deny_subagent_skipped === 2, "(d) the subagent exception is COUNTED, not silent")
    W(shutdown?.subagent_seen === 3, "(d) the force saw all three subagent calls (lead + brainstorm + the refused one)")
    W(shutdown?.subagent_forced === 1, "(d) …forced the lead's to true")
    W(shutdown?.subagent_forced_foreground === 1, "(d) …and the brainstorm nested dispatch to false")
    W(shutdown?.subagent_refused_nested === 1, "(d) …refused the brainstorm → team dispatch and counted it")
    W(shutdown?.subagent_no_agent_skipped === 0, "(d) both callers were named; the skip stays 0")
    W(shutdown?.subagent_threw === 0, "(d) no fail-open throw on a normal chain")
  } finally {
    clearCfg()
  }
  // (e) BOTH rows carry the counter set.  The throttled `v2-surface` row cannot be
  //     flushed inside a suite (its own 20 s throttle), so the wiring is pinned at
  //     its single definition: the fields live in `observationCounters`, and both
  //     rows spread THAT closure — which is what makes #87's one-return-path shape
  //     structurally impossible here.
  const ocStart = v2srcBg.indexOf("observationCounters = (source) => ({")
  W(ocStart > 0, "(e) the one closure both rows spread still exists")
  // An -1 end marker would make the slice run to the END OF FILE, and then every
  // `inside observationCounters` pin below degrades to `anywhere in v2.ts` — the
  // shutdown row's own inline literals satisfy that, so the group passes forever.
  const ocEnd = v2srcBg.indexOf("\n    })", ocStart)
  W(ocEnd > ocStart, "(e) the closure END marker was found (an unbounded slice below is the vacuous-pass shape)")
  const ocBody = v2srcBg.slice(ocStart, ocEnd)
  // Reverse pin: the two spread sites live OUTSIDE the closure, so a slice that lost
  // its bound fails HERE instead of quietly matching text from outside the region.
  W(!ocBody.includes('...observationCounters('), "(e) the slice really is bounded — the spread sites sit outside it, so an unbounded slice cannot pass these pins on their text")
  for (const k of [
    "bg_deny_seen",
    "bg_deny_forced_foreground",
    "bg_deny_lead_skipped",
    "bg_deny_subagent_skipped",
    "bg_deny_foreign_skipped",
    "bg_deny_no_agent_skipped",
    "bg_deny_sink_threw",
    "bg_deny_threw",
  ]) {
    W(ocBody.includes(`${k}: bgDeny.report.`), `(e) ${k} is inside observationCounters, so surface AND shutdown carry it`)
  }
  for (const k of [
    "subagent_seen",
    "subagent_forced",
    "subagent_forced_foreground",
    "subagent_refused_nested",
    "subagent_no_agent_skipped",
    "subagent_threw",
  ]) {
    W(ocBody.includes(`${k}: bgForce.report.`), `(e) ${k} is inside observationCounters, so surface AND shutdown carry it`)
  }
  W(/\.\.\.observationCounters\("surface"\)/.test(v2srcBg), '(e) the throttled v2-surface row still spreads that closure')
  W(/\.\.\.observationCounters\("shutdown"\)/.test(v2srcBg), '(e) the v2-shutdown row spreads it too — never one path only (#87)')
  const shStart = v2srcBg.indexOf('step_id: "v2-shutdown"')
  const shBlock = v2srcBg.slice(shStart, v2srcBg.indexOf('...observationCounters("shutdown")', shStart))
  W(/bg_deny_forced_foreground: bgDeny\.report\.denied/.test(shBlock), "(e) the shutdown row's own literal names the counter explicitly (n8: a field only the spread adds can silently drift)")
  W(/subagent_forced_foreground: bgForce\.report\.forcedForeground/.test(shBlock), "(e) the shutdown row's own literal names the new brainstorm-synchronous counter explicitly")
  W(/subagent_refused_nested: bgForce\.report\.refusedNested/.test(shBlock), "(e) the shutdown row's own literal names the nested-target refusal counter explicitly")
}
console.log(`   OK (${BGW_PINNED} arrival assertions — setup-chain rewrite, the trail row, counters on both rows; commenting the wiring goes red on (a))`)

console.log("7e. Team-scope isolation — nothing outside Team may be touched (#22)")
// The user's rule: every change the plugin makes must stay inside Team mode, and
// build/plan/a third-party agent have to look like a fresh install.  Each v2 hook
// fires for EVERY session on the host, so this is not a property the layers can
// get by accident — it is a question each one asks before it writes.
{
  const { createTeamScope } = await import("./dist/host/v2-scope.js")
  const s = createTeamScope(["team", "researcher"])
  assert.equal(s.decide({ agent: "team" }), "ours")
  assert.equal(s.decide({ agent: "build" }), "foreign")
  assert.equal(s.decide({ agent: undefined, sessionID: "ses_x" }), "unknown", "no agent and an unseen session is NOT ours")
  s.learn("researcher", "ses_x")
  assert.equal(s.decide({ sessionID: "ses_x" }), "ours", "a session we served a tool call for is known even if the event omits agent")
  assert.equal(s.decide({ sessionID: "ses_y" }), "unknown", "…and that memory does not generalize to strangers")
  s.count("foreign"); s.count("foreign"); s.count("unknown")
  assert.deepEqual({ ...s.report }, { ours: 0, foreign: 2, unknown: 1 }, "the counts are what tm_stats reads; a skipped call must leave a trace")

  const f = makeFakeCtx({ directory: ws, agents: [] })
  const { applyV2PermissionGuards, applyV2BackgroundForce } = await import("./dist/host/v2-guard.js")
  const { applyV2NativeOffload } = await import("./dist/host/v2-offload.js")
  const scope = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))
  const gg = await applyV2PermissionGuards(f.ctx, { envProtectMode: "off", scope })
  const bgg = await applyV2BackgroundForce(f.ctx, { scope })
  const off = applyV2NativeOffload(f.ctx, {
    pipelines: { nextStepId: () => "s0001", govern: () => ({ offloaded: true, ref: "tm://x", access_token: "t", expire_at: 1, tokens: 900, preview: "P" }) },
    env: {},
    scope,
  })
  const BIG = "y".repeat(9000)
  // ① somebody else's permission decision stays theirs
  const evForeign = { sessionID: "ses_build", agent: "build", action: "webfetch", resources: ["http://169.254.169.254/"], effect: "allow" }
  await f.hook("permission.evaluate").handlers.forEach((h) => h(evForeign))
  assert.equal(evForeign.effect, "allow", "a build session's metadata fetch is not ours to flip — Team-scoped by request")
  assert.equal(gg.report.foreignSkipped, 1, "and the skip is COUNTED, because the size of that hole is a fact the user can act on")
  const evOurs = { sessionID: "ses_team", agent: "team", action: "webfetch", resources: ["http://169.254.169.254/"], effect: "allow" }
  await f.hook("permission.evaluate").handlers.forEach((h) => h(evOurs))
  assert.equal(evOurs.effect, "deny", "the same fetch inside Team is still denied")
  // ② somebody else's dispatch is not converted to background
  const bForeign = { tool: "subagent", sessionID: "ses_build", agent: "build", input: { prompt: "x" } }
  await f.hook("tool.execute.before").handlers.forEach((h) => h(bForeign))
  assert.equal(bForeign.input.background, undefined, "a build agent's synchronous dispatch stays synchronous")
  assert.ok(bgg.report.seen >= 0 && bgg.report.forced === 0, "and nothing was forced")
  const bOurs = { tool: "subagent", sessionID: "ses_team", agent: "team", input: { prompt: "x" } }
  await f.hook("tool.execute.before").handlers.forEach((h) => h(bOurs))
  assert.equal(bOurs.input.background, true, "ours still gets it (the lead)")
  const bOursSpec = { tool: "subagent", sessionID: "ses_bs", agent: "brainstorm", input: { agent: "architect", prompt: "x" } }
  await f.hook("tool.execute.before").handlers.forEach((h) => h(bOursSpec))
  assert.equal(bOursSpec.input.background, false, "ours non-lead (brainstorm) gets the synchronous shape instead")
  // ③ somebody else's tool result is never rewritten, and never copied into our store
  const rForeign = { content: [{ type: "text", text: BIG }], metadata: { keep: 1 } }
  await f.hook("tool.execute.after").handlers.forEach((h) => h({ tool: "shell", sessionID: "ses_build", agent: "build", result: rForeign }))
  assert.equal(rForeign.content[0].text, BIG, "a build session's oversized stdout reaches context untouched")
  assert.equal(off.report.seen, 0, "and it is not counted as governed — the coverage number must not lie by omission")
  const rOurs = { content: [{ type: "text", text: BIG }] }
  await f.hook("tool.execute.after").handlers.forEach((h) => h({ tool: "shell", sessionID: "ses_team", agent: "team", result: rOurs }))
  assert.ok(rOurs.content[0].text.includes("tm://x"), "ours does get offloaded")
  // ④ the request layer: a foreign agent's tools, temperature and system prompt are
  //    exactly what the host assembled
  const foreignReq = {
    agent: "build",
    system: [],
    messages: [],
    options: {},
    tools: Object.fromEntries(["read", "shell", "webfetch", "browser_navigate"].map((n) => [n, { description: "d", input: {} }])),
  }
  await fake.hook("session.context").fire(foreignReq)
  assert.equal(Object.keys(foreignReq.tools).length, 4, "build is offered every tool the host gave it — we delete nothing for a stranger")
  assert.equal(foreignReq.options.temperature, undefined, "and we do not set its temperature")
  assert.equal(foreignReq.system.length, 0, "no board note in somebody else's system prompt")
  // ⑤ an event with no agent at all is treated as NOT ours (isolation wins over
  //    coverage), and the count is where the loss becomes visible.
  const anon = { content: [{ type: "text", text: BIG }] }
  await f.hook("tool.execute.after").handlers.forEach((h) => h({ tool: "shell", sessionID: "ses_never_seen", result: anon }))
  assert.equal(anon.content[0].text, BIG, "unknown owner → untouched")
  assert.equal(scope.report.unknown >= 1, true, "…but counted as unknown, which is how a host that drops `agent` gets noticed")
  for (const r of [...gg.registrations, ...bgg.registrations, ...(await Promise.all(off.registrations))]) await r.dispose()
}
console.log("   OK (five layers ask who owns the call; foreign untouched, unknown untouched and counted)")

console.log("7d. JIT governance over the HOST's own tools")
const { applyV2NativeOffload, renderNativeOffload, NATIVE_GOVERNED_TOOLS } = await import("./dist/host/v2-offload.js")
const BIG = "x".repeat(9000)
// A stub pipeline so this group tests THIS layer's decisions (which tool, which
// part, what shape survives); the threshold/preview/store machinery it calls is
// the same instance tm_* uses and is covered in test-tm-tools.
function offloadHarness({ govern, env, config } = {}) {
  const f = makeFakeCtx({ directory: workspace("off"), agents: [] })
  const calls = []
  const pipelines = {
    nextStepId: (() => { let n = 0; return () => `s${String(++n).padStart(4, "0")}` })(),
    govern: (stepId, tool, content, opts) => {
      calls.push({ stepId, tool, len: content.length, contentType: opts.contentType })
      return govern ? govern(stepId, tool, content, opts) : content
    },
  }
  const o = applyV2NativeOffload(f.ctx, { pipelines, env: env ?? {}, config })
  return { f, o, calls }
}
const handled = (tool, result) => {
  const { f, o } = offloadHarness({ govern: () => ({ offloaded: true, ref: "tm://runs/r/steps/s0001/result", access_token: "tok", expire_at: 1777000000000, tokens: 2400, preview: "PREVIEW≤80" }) })
  const ev = { tool, result }
  const hook = f.hook("tool.execute.after")
  return { ev, run: () => hook.handlers.forEach((h) => h(ev)), o }
}
{
  const img = { type: "file", uri: "file:///a.png", mime: "image/png", name: "shot" }
  const t = handled("shell", { content: [{ type: "text", text: BIG }, img, { type: "text", text: "tail" }], metadata: { cwd: "/w" }, output: BIG })
  t.run()
  assert.equal(t.o.report.offloaded, 1, "an oversized native shell result is offloaded")
  assert.equal(t.o.report.seen, 1, "and counted as seen whether or not it needed it")
  const parts = t.ev.result.content
  assert.ok(parts[0].text.includes("tm_fetch") && parts[0].text.includes("tm://runs/r/steps/s0001/result"), "the text part becomes preview + handle")
  assert.ok(!parts[0].text.includes(BIG.slice(0, 40)), "the full body is NOT still in the part the model reads")
  assert.deepEqual(parts[1], img, "a screenshot attachment is never dropped to save tokens")
  assert.equal(parts[2].text, "", "a second text part is blanked rather than left carrying the payload")
  assert.deepEqual(t.ev.result.metadata, { cwd: "/w" }, "metadata passes through untouched")
  // 9000 ASCII chars ≈ 2250 tokens by the CJK-aware口径, preview "PREVIEW≤80" is a
  // handful — so the saving is measured off the body minus what actually arrived.
  assert.ok(t.o.report.tokensSaved > 2100 && t.o.report.tokensSaved <= 2250, "the saving is net of the preview, not the payload size")
}
{
  const t = handled("mcp_thing", { content: [{ type: "text", text: BIG }] })
  t.run()
  assert.equal(t.ev.result.content[0].text, BIG, "a tool outside the governed surface is not interpreted at all")
  assert.equal(t.o.report.seen, 0, "…is not counted as governed…")
  assert.equal(t.o.report.unmatched, 1, "…but IS counted as a gap in the coverage (#23: the number must be able to say it missed something)")
}
{
  // `write` joined the surface with #23: coverage may not depend on which tool the
  // model picked. Safety did not move — the rewrite is still decided per payload.
  const t = handled("write", { content: [{ type: "text", text: BIG }] })
  t.run()
  assert.ok(t.ev.result.content[0].text.includes("tm_fetch"), "an oversized native write result is offloaded like any other governed tool")
  assert.equal(t.o.report.seen, 1, "and it counts toward the governed surface")
}
{
  const t = handled("read", { stdout: BIG })
  t.run()
  assert.equal(t.o.report.considered, 0, "an UNRECOGNIZED result shape is left alone rather than guessed at")
}
{
  const { f } = offloadHarness({ govern: () => { throw new Error("store down") } })
  const ev = { tool: "shell", result: { content: [{ type: "text", text: BIG }] } }
  f.hook("tool.execute.after").handlers.forEach((h) => h(ev))
  assert.ok(ev.result.content[0].text === BIG || ev.result.content[0].text.length > 1000, "a governance failure degrades to the host's verbatim result")
}
{
  const off = offloadHarness({
    config: { nativeOffload: "off" },
    govern: () => ({ offloaded: true, ref: "r", access_token: "a", expire_at: 1, tokens: 1, preview: "p" }),
  })
  const ev = { tool: "shell", result: { content: [{ type: "text", text: BIG }] } }
  off.f.hook("tool.execute.after").handlers.forEach((h) => h(ev))
  assert.equal(ev.result.content[0].text, BIG, "nativeOffload=off restores the host's verbatim injection")
  assert.equal(off.o.report.seen, 1, "it still sees the call, so tm_stats can say the switch is why nothing moved")
  assert.equal(off.o.active, false, "and reports itself inactive so the boot note can say so out loud")
}
{
  const noHook = { tool: {} }
  const o = applyV2NativeOffload(noHook, { pipelines: { nextStepId: () => "s1", govern: () => "" } })
  assert.equal(o.registrations.length, 0, "a host with no tool.hook yields no seam — reported, not assumed")
  assert.equal(o.active, false, "and `active` means governance IS running, not merely that the switch is on")
  assert.equal(applyV2NativeOffload({ tool: { hook: () => Promise.resolve({ dispose: async () => {} }) } }, { pipelines: { nextStepId: () => "s1", govern: () => "" }, config: { nativeOffload: "off" } }).active, false, "switching it off reads the same because the effect is the same: nothing is governed")
}
const rendered = renderNativeOffload("shell", { offloaded: true, ref: "tm://runs/r/steps/s0001/result", access_token: "tok", expire_at: 1777000000000, tokens: 2400, preview: "PREVIEW" })
assert.ok(/2400 token 没有进入上下文/.test(rendered), "the sentence states how much did NOT arrive")
assert.ok(/mode:"structure" \| "lines"/.test(rendered), "and names the two ways to page the body back")
assert.ok(/不要为了看一眼把全文读回来/.test(rendered), "it tells the model not to page the whole body back just to look once")
assert.deepEqual(
  [...NATIVE_GOVERNED_TOOLS].sort(),
  ["bash", "edit", "execute", "glob", "grep", "patch", "question", "read", "shell", "subagent", "webfetch", "websearch", "write"],
  "every tool a Team role can call is on the list (#23) — coverage may not depend on which tool the model happened to pick",
)
const { isGovernedNative } = await import("./dist/host/v2-offload.js")
assert.ok(isGovernedNative("browser_navigate") && isGovernedNative("browser_tabs_list"), "the host's 45 browser tools are covered BY NAMESPACE: a 45-name list would go stale on the 46th and we would not notice")
assert.ok(!isGovernedNative("todowrite") && !isGovernedNative("mcp_thing"), "and a tool this host does not have is not silently claimed as governed")
// Widening the NAMES is safe only because the decision to rewrite is made per
// PAYLOAD: a shape nobody has observed is left byte-exact and counted, never
// interpreted. Without this, "closed list" was protecting against our own guesswork.
{
  const t = handled("edit", { weirdShape: { deeply: "nested" } })
  t.run()
  assert.deepEqual(t.ev.result, { weirdShape: { deeply: "nested" } }, "an unknown result shape is not interpreted, even for a tool on the list")
  assert.equal(t.o.report.seen, 1, "the call was in the governed surface")
  assert.equal(t.o.report.considered, 0, "…and nothing was rewritten")
  const u = { tool: "mcp_something", agent: "team", sessionID: "ses_cov", result: { content: [{ type: "text", text: BIG }] } }
  const h = offloadHarness()
  await h.f.hook("tool.execute.after").handlers.forEach((fn) => fn(u))
  assert.equal(h.o.report.unmatched, 1, "a tool we do not govern is COUNTED as a gap instead of being invisible in the coverage number")
  assert.equal(h.o.report.ours, 1, "…on a session that is ours; the denominator is every call, not only the recognised ones")
}
// The v2 envelope: read out of the host's own result mapping, and the reason the
// v1 matcher is dead there is measurable — `<task ` occurs zero times in 2.0.16.
// A sub-agent reply arrives wrapped, so governance must swap the BODY and
// reproduce the wrapper: the sessionID inside it is how the lead gets the whole
// reply back, and a generic governed sentence would delete that pointer.
{
  const { parseHostEnvelope } = await import("./dist/task-offload.js")
  const sync = `<subagent sessionID="ses_c1" state="completed">
${BIG.slice(0, 400)}
</subagent>`
  const withDesc = `<subagent sessionID="ses_c2" state="completed" description="读法清单">
body
</subagent>`
  const failed = `<subagent sessionID="ses_c3" state="error">
why it broke
</subagent>`
  assert.equal(parseHostEnvelope(sync)?.form, "v2-subagent", "the synchronous v2 envelope is recognised")
  assert.equal(parseHostEnvelope(withDesc)?.description, "读法清单", "and so is the background form with its description attribute")
  assert.equal(parseHostEnvelope(failed), null, "a FAILED child is not offloaded — hiding why it broke is worse than the tokens")
  assert.equal(parseHostEnvelope("just text"), null, "non-envelope text is left alone")
  const e = offloadHarness({
    govern: () => ({ offloaded: true, ref: "tm://r", access_token: "t", expire_at: 1777000000000, tokens: 3000, preview: "PREVIEW" }),
  })
  const ev = { tool: "subagent", result: { content: [{ type: "text", text: sync }], metadata: { sessionID: "ses_c1" } } }
  e.f.hook("tool.execute.after").handlers.forEach((h) => h(ev))
  const txt = ev.result.content[0].text
  assert.ok(/^<subagent sessionID="ses_c1" state="completed">/.test(txt), "the wrapper survives the rewrite, attributes intact")
  assert.ok(txt.includes("PREVIEW") && txt.includes("tm_join") && txt.includes("ses_c1"), "preview + a pointer naming the child session")
  assert.ok(!txt.includes(BIG.slice(0, 400)), "the body is gone from the context")
  assert.equal(e.o.report.envelopes, 1, "recognised is counted even where nothing was rewritten — a zero must not read as 'nothing was big'")
}
console.log("   OK (closed tool list, unknown shapes untouched, attachments and metadata preserved, failure degrades, off restores verbatim)")

console.log("7d2. the native snapshot stays ADDRESSABLE under the cap")
{
  const { estimateTokens } = await import("./dist/tm/config.js")
  // A native `browser_snapshot` is not a document, it is an addressing table:
  // `browser_click {tabID, ref}` reads the ref straight out of it. Offloading the
  // whole result — which is what the generic rule does to everything else — would
  // have saved tokens and cost the click, so this is the counter-example that pins
  // the difference.
  // A realistic snapshot is decoration plus addressing: the tree's text lines are the
  // bulk, and the interactive nodes are scattered through it. This is the payload shape
  // that decides whether JIT over native browsing is a help or a hazard.
  const refs = Array.from({ length: 260 }, (_, i) => `  - button "提交 #${i}" [ref=e${i + 1}]`)
  const prose = Array.from({ length: 220 }, (_, i) => `  - StaticText "段落 ${i}：这里是一段很长的说明文字，用来说明静态节点在快照里占掉的预算，模型不会去点它。"`)
  const snap = [
    "- RootWebArea 示例站",
    ...prose.flatMap((p, i) => (i % 4 === 0 ? [refs[i % refs.length], p] : [p])),
    ...refs.slice(220),
    `  - link "页尾" [ref=e999]`,
  ].join(String.fromCharCode(10))
  const before = new Set([...snap.matchAll(/ref=e\d+/g)].map((m) => m[0]))
  const t = handled("browser_snapshot", { content: [{ type: "text", text: snap }], metadata: {}, output: snap })
  t.run()
  const out = String(t.ev.result.content[0].text)
  assert.equal(t.o.report.capped, 1, "a snapshot is capped, not offloaded")
  assert.equal(t.o.report.offloaded, 0, "and it never claims to have been offloaded")
  const after = new Set([...out.matchAll(/ref=e\d+/g)].map((m) => m[0]))
  assert.equal(after.size, before.size, `EVERY addressing token survives the cap — a dropped ref is a wrong-element click (${after.size} of ${before.size})`)
  assert.ok(estimateTokens(snap) > 1200, "the input really is over the budget, so this is a cap and not a pass-through")
  const headCut = new Set([...snap.split(String.fromCharCode(10)).slice(0, 300).join(String.fromCharCode(10)).matchAll(/ref=e\d+/g)].map((m) => m[0])).size
  assert.ok(after.size > headCut, `a head cut would have stranded refs in the tail (${headCut} visible there vs ${after.size} here})`)
  assert.match(out, /tm_fetch \{ ref:/, "and the capped tail ships with a handle to page back in")
  assert.match(out, /分段取回|不要凭猜去点|ref/, "and the note tells the model what is in front of it")
  const cost = estimateTokens(out)
  const raw = estimateTokens(snap)
  // The rule the assertion pins is the interesting one: refs buy their own space up to
  // budget x 4 (ADDRESSING_OVERTAKE_FACTOR), so the cost is bounded by the addressing
  // content, NOT by the nominal budget — and it still has to be smaller than the raw
  // payload, or we are governing nothing.
  assert.ok(cost <= 1200 * 4 + 250, `the snapshot stays under the overtake ceiling (${cost} tokens vs ceiling 4 800, raw ${raw})`)
  assert.ok(cost < raw / 2, `and the cap took more than half the payload out (${raw} -> ${cost})`)
  assert.ok(cost > 900, `without pretending a 260-node page fits in a 200-token slot (${cost})`)
  assert.ok(!/PREVIEW≤80/.test(out), "the 80-token preview path is NOT what a snapshot gets")
  // The adversarial case: a page whose addressing content alone blows past the ceiling.
  // Governance must then SAY how many refs are missing — that is the difference between
  // a bounded context and a wrong-element click reported as success.
  {
    const huge = Array.from({ length: 2000 }, (_, i) => `  - button "n${i}" [ref=e${i + 1}]`).join(String.fromCharCode(10))
    const t2 = handled("browser_snapshot", { content: [{ type: "text", text: huge }], metadata: {}, output: huge })
    t2.run()
    const out2 = String(t2.ev.result.content[0].text)
    const kept2 = new Set([...out2.matchAll(/ref=e\d+/g)].map((m) => m[0])).size
    assert.ok(kept2 < 2000, `a page beyond the ceiling is genuinely capped (${kept2} refs kept)`)
    assert.match(out2, /另有 \d+ 行带 ref 的内容被截掉/, "and the reply counts the addressing lines that did not fit")
    const m2 = out2.match(/另有 (\d+) 行带 ref/)
    const dropped = Number(m2 ? m2[1] : -1)
    assert.equal(kept2 + dropped, 2000, "kept + dropped is the whole page — the arithmetic the model acts on has to close")
  }
}
console.log("   OK (snapshot refs stay addressable under the cap; the kept/dropped arithmetic closes)")

console.log("7d3. P2 — a payload tm_fetch already served is not hidden a second time")
{
  const { createServedPayloadRegistry } = await import("./dist/tm/pipelines.js")
  // What tm_fetch hands back IS store bytes. Returning it from a Code Mode program
  // made those bytes the `execute` RESULT, and `execute` is governed — so the body
  // was replaced by a preview of itself ("点两次取全文，两次都只拿到预览").
  const PAGE = "line " + "y".repeat(9000)
  const reg = createServedPayloadRegistry()
  reg.remember(PAGE)
  const build = () => {
    const calls = []
    const rows = []
    const f = makeFakeCtx({ directory: workspace("off"), agents: [] })
    const o = applyV2NativeOffload(f.ctx, {
      env: {},
      pipelines: {
        nextStepId: (() => { let n = 0; return () => `s${String(++n).padStart(4, "0")}` })(),
        govern: (stepId, tool, content) => {
          calls.push({ tool, len: content.length })
          // Mirrors the real seam: under the threshold govern hands the content
          // straight back (`offloaded:false`), over it, a handle.
          return content.length >= 8000
            ? { offloaded: true, ref: "tm://runs/r/steps/s0001/result", access_token: "tok", expire_at: 1777000000000, tokens: 2400, preview: "PREVIEW≤80" }
            : { offloaded: false }
        },
        // Size stand-in for the real table (which is exercised end-to-end in (g)):
        // this group tests THIS layer's decisions, and the point here is only that
        // the threshold question is asked at all.
        wouldOffload: (t) => t.length >= 8000,
        isServedPayload: (t) => reg.has(t),
        store: { appendTrajectory: (r) => rows.push(r) },
      },
    })
    return { f, o, calls, rows }
  }
  const fire = (h, tool, text) => {
    const ev = { tool, sessionID: "ses_p2", agent: "team", result: { content: [{ type: "text", text }] } }
    h.f.hook("tool.execute.after").handlers.forEach((fn) => fn(ev))
    return ev
  }
  // (a) the bug
  {
    const h = build()
    const ev = fire(h, "execute", PAGE)
    assert.equal(ev.result.content[0].text, PAGE, "a served payload reaches the context byte-exact")
    assert.equal(h.calls.length, 0, "…and govern was never called on it")
    assert.equal(h.o.report.offloaded, 0, "no second handle is minted…")
    assert.equal(h.o.report.passthroughFetch, 1, "…and the passthrough is a COUNTER, not a silent skip")
    assert.equal(h.o.report.seen, 1, "the call still counts as seen: coverage did not shrink")
    assert.equal(h.rows.length, 1, "the skip lands on the trajectory")
    assert.equal(h.rows[0].event, "passthrough_fetch", "the row names itself")
    assert.equal(h.rows[0].native_tool, "execute", "and names the tool it skipped")
    assert.ok(Number(h.rows[0].tokens) > 2000, "the row states how big the page was")
    assert.ok(!JSON.stringify(h.rows[0]).includes("yyy"), "the row carries no payload bytes (R6口径)")
  }
  // (a2) 🟡2: a SMALL served page could never have been hidden, so passing it
  // through is not a decision — it must not be counted as one, and it must stay
  // visible as a considered payload on the normal path.
  {
    const small = "tiny page " + "y".repeat(180)
    reg.remember(small)
    const h = build()
    const ev = fire(h, "execute", small)
    assert.equal(ev.result.content[0].text, small, "a small served page still arrives byte-exact")
    assert.equal(h.o.report.passthroughFetch, 0, "…but NO passthrough is claimed: it was never a candidate")
    assert.equal(h.o.report.considered, 1, "…it counts as considered, like any other payload")
    assert.equal(h.calls.length, 1, "…and govern really was asked (and answered 'not big enough')")
    assert.equal(h.rows.length, 0, "…so no passthrough row is written for it")
  }
  // (b) regression nail: the same tool, anything else — still governed
  {
    const h = build()
    const ev = fire(h, "execute", BIG)
    assert.ok(ev.result.content[0].text.includes("tm_fetch") && ev.result.content[0].text.includes("PREVIEW≤80"), "an equally large non-fetch result is still offloaded")
    assert.equal(h.o.report.offloaded, 1, "…counted as offloaded")
    assert.equal(h.o.report.passthroughFetch, 0, "…and not as a passthrough")
  }
  // (c) conservative direction: wrapping changes the bytes -> a miss -> governed
  {
    const h = build()
    fire(h, "execute", `${PAGE}\nextra line`)
    assert.equal(h.o.report.passthroughFetch, 0, "concatenated text does not match the fingerprint")
    assert.equal(h.o.report.offloaded, 1, "…so it is governed exactly as before")
  }
  // (d) the browser promise did not loosen: `execute` stays governed; only the
  // EXACT bytes tm_fetch served skip, so a snapshot inside a program is still capped.
  {
    const { NATIVE_GOVERNED_TOOLS } = await import("./dist/host/v2-offload.js")
    assert.ok(NATIVE_GOVERNED_TOOLS.has("execute"), "execute is still on the governed surface — P2 exempts bytes, not the tool")
    const h = build()
    const refs = Array.from({ length: 300 }, (_, i) => `  - button "n${i}" [ref=e${i + 1}]`).join(String.fromCharCode(10))
    const ev = fire(h, "browser_snapshot", refs)
    assert.ok(String(ev.result.content[0].text).includes("tm_fetch"), "a snapshot returned through a program is still capped with its handle")
    assert.equal(h.o.report.capped, 1, "…and counted as capped")
    assert.equal(h.o.report.passthroughFetch, 0, "…as a passthrough it is never counted")
  }
  // (f) 🟡3: capacity 64 — wide enough for a real paging run, and eviction puts a
  // page back on the normal path (governed again), never into a permanent exemption.
  {
    const r2 = createServedPayloadRegistry()
    for (let i = 0; i < 65; i++) r2.remember(`page-${i}`)
    assert.ok(r2.has("page-64"), "the newest registration hits")
    assert.ok(r2.has("page-1"), "…and everything inside the 64-slot window still hits")
    assert.ok(!r2.has("page-0"), "the 65th registration evicted the oldest — eviction = governed again, never a leak")
    const r9 = createServedPayloadRegistry()
    for (let i = 0; i < 9; i++) r9.remember(`p-${i}`)
    assert.ok(r9.has("p-0"), "a 9-page paging run then re-sending page 1 is still recognised (the 8-slot window was too small)")
  }
  // (g) 🔵6: the REAL pipeline instance wired into the REAL layer.  Both sides are
  // individually consistent, so handing `applyV2NativeOffload` a DIFFERENT pipeline
  // than the one `tm_fetch` registered into (v2.ts:530 builds it) leaves the stub
  // tests green forever — this is the wiring, exercised end to end.
  {
    const tmMod = await import("./dist/tm/index.js")
    const rt = await tmMod.createTmTools(
      { directory: workspace("p2e2e"), client: {}, $: undefined },
      { autoCreate: false, configRoots: { globalDir: workspace("p2e2e-cfg") } },
    )
    const BODY = Array.from({ length: 1400 }, (_, i) => `row ${i} ${"z".repeat(40)}`).join(String.fromCharCode(10))
    const handle = rt.pipelines.govern(rt.pipelines.nextStepId(), "tm_read", BODY, { contentType: "text" })
    assert.equal(handle.offloaded, true, "fixture: the payload really offloaded")
    const page = (await rt.tools.tm_fetch.execute({ ref: handle.ref, access_token: handle.access_token }, { directory: "." })).output
    assert.ok(page.length > 50000, "fixture: a real paged body, large enough that govern WOULD hide it")
    assert.equal(rt.pipelines.wouldOffload(page, "text"), true, "the shared threshold predicate agrees it would be hidden")
    const f = makeFakeCtx({ directory: workspace("p2e2e-ws"), agents: [] })
    const o = applyV2NativeOffload(f.ctx, { pipelines: rt.pipelines, env: {} })
    const ev = { tool: "execute", sessionID: "ses_e2e", agent: "team", result: { content: [{ type: "text", text: page }] } }
    f.hook("tool.execute.after").handlers.forEach((fn) => fn(ev))
    assert.equal(ev.result.content[0].text, page, "REAL pipeline + REAL layer: the fetched page reaches the context byte-exact")
    assert.equal(o.report.passthroughFetch, 1, "…counted as a passthrough…")
    assert.equal(o.report.offloaded, 0, "…with no second handle minted")
  }
  // (e) the counter reaches BOTH observation rows.  The shared definition is
  // `observationCounters(source)`, which BOTH rows spread (#87: a count that only
  // lands on teardown is invisible on a CLI run, which never reaches dispose); the
  // surface row additionally spells its native_* fields out inline, so the field
  // has to be there too or that literal drifts from its neighbours.
  {
    const v2src = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "src", "host", "v2.ts"), "utf8")
    const surfaceBlock = v2src.slice(v2src.indexOf('step_id: "v2-surface"'), v2src.indexOf('...observationCounters("surface")'))
    const ocStart = v2src.indexOf("observationCounters = (source) => ({")
    const sharedBlock = v2src.slice(ocStart, v2src.indexOf("\n    })", ocStart))
    for (const [label, block] of [
      ["v2-surface inline literal", surfaceBlock],
      ["the shared observationCounters set (spread by v2-shutdown too)", sharedBlock],
    ]) {
      assert.ok(block.length > 0, `${label}: the block was located (an empty slice would fail the match for the wrong reason)`)
      assert.match(
        block,
        /\bnative_fetch_passthrough: offload\.report\.passthroughFetch,/,
        `${label} carries the P2 passthrough count, read off the report — never a literal`,
      )
    }
    assert.equal(
      (v2src.match(/\bnative_fetch_passthrough: offload\.report\.passthroughFetch,/g) ?? []).length,
      2,
      "exactly two places read it (the surface literal + the shared set) — a third copy is a second truth",
    )
  }
}
console.log("   OK (served bytes pass through byte-exact + counted + on the trajectory, only when govern WOULD have hidden them; other output, concatenations and browser snapshots are governed as before; 64-slot window; count rides BOTH observation rows off the same report field; real pipeline wired end to end)")

console.log("7d4. host 2.4.4's completion envelope — three spellings, ONE grammar, ONE source")
{
  const { HOST_COMPLETION_TAGS, hostCompletionHeadOf, parseHostEnvelope, renderOffloadedSubagent } = await import("./dist/task-offload.js")
  const { completionFromText } = await import("./dist/host/v2-subagent.js")
  const { childrenFromParentHistory } = await import("./dist/tm/dispatch.js")
  const SID = "ses_env1"
  const asTranscript = (text) => [{ info: { role: "user" }, parts: [{ type: "text", text }] }]

  /* ① The roster is ONE array in ONE file. Two matchers each hard-coding their own
        tag list is exactly what cost the 2.4.4 round (`completion_settled:0` beside a
        child that had already finished), so the list itself is a pinned contract. */
  assert.deepEqual(
    [...HOST_COMPLETION_TAGS],
    ["task", "subagent", "background-result"],
    "the tag roster is the three spellings the host has actually emitted, in no other order-dependent meaning",
  )

  /* ② Table-driven: every spelling must satisfy BOTH sides — the settle reader
        (`completionFromText`, which moves the row out of 运行中) and the body reader
        (`parseHostEnvelope` / the transcript scan). A spelling the settle side knows and
        the body side does not is the 2.4.4 bug wearing the opposite face. */
  const spellings = [
    ["2.4.4 verbatim attribute order", `<background-result kind="subagent" sessionID="${SID}" state="completed" description="Host 2.4.x tool/changelog research">BODY-244</background-result>`],
    ["2.4.4 with attributes REVERSED", `<background-result state="completed" description="rev" kind="subagent" sessionID="${SID}">BODY-REV</background-result>`],
    ["2.4.4 under the v1 `id` key", `<background-result id="${SID}" state="completed">BODY-ID</background-result>`],
    ["2.0.16–2.3.x subagent, sessionID first", `<subagent sessionID="${SID}" state="completed" description="old">BODY-OLD</subagent>`],
    ["2.0.16–2.3.x subagent, attributes swapped", `<subagent state="completed" sessionID="${SID}">BODY-SWAP</subagent>`],
    ["v1 task with the nested task_result", `<task id="${SID}" state="completed"><task_result>BODY-TASK</task_result></task>`],
  ]
  for (const [label, text] of spellings) {
    const head = hostCompletionHeadOf(text)
    assert.ok(head, `${label}: the head is read at all`)
    assert.equal(head.sessionID, SID, `${label}: the child id is extracted (${head.sessionID})`)
    assert.equal(head.state, "completed", `${label}: the host's own state word survives verbatim`)
    assert.deepEqual(
      completionFromText(text),
      { sessionID: SID, state: "completed" },
      `${label}: the SETTLE side recognises it — this is what moves a row out of 运行中`,
    )
    const env = parseHostEnvelope(text)
    assert.ok(env, `${label}: the BODY side recognises it too (no state-yes/body-no split)`)
    assert.equal(env.sessionId, SID, `${label}: the body belongs to the id the envelope names`)
    assert.ok(env.body.length > 0, `${label}: a completed envelope carries a body`)
    const cand = childrenFromParentHistory(asTranscript(text))
    assert.equal(cand.length, 1, `${label}: the parent-transcript scan finds exactly one candidate`)
    assert.equal(cand[0].sessionID, SID, `${label}: the candidate is keyed by the child id`)
    assert.equal(cand[0].state, "completed", `${label}: and the state comes from the envelope, not from a guess`)
    assert.equal(cand[0].body, env.body, `${label}: the scan hands back the SAME body the parser did`)
  }
  // the 2.4.4 head is reproduced VERBATIM by the rewrite — `kind="subagent"` included,
  // because the host and the UI key on that element and a normalised wrapper is a new tag.
  {
    const bg = `<background-result kind="subagent" sessionID="${SID}" state="completed" description="取证">BODY</background-result>`
    const env = parseHostEnvelope(bg)
    assert.equal(env.tag, "background-result", "the envelope carries WHICH generation emitted it")
    assert.equal(env.attrs, ' kind="subagent" sessionID="ses_env1" state="completed" description="取证"', "and its attribute text verbatim (leading space kept), so the rewrite cannot lose `kind`")
    const rewrapped = renderOffloadedSubagent(env, "PREVIEW", 3000)
    assert.ok(rewrapped.startsWith(`<background-result kind="subagent" sessionID="${SID}" state="completed" description="取证">`), "the rewrite reopens the SAME tag with the SAME attributes")
    assert.ok(rewrapped.trimEnd().endsWith("</background-result>"), "…and closes the SAME tag (no `<subagent` normalisation)")
    assert.ok(rewrapped.includes("PREVIEW") && rewrapped.includes(SID) && rewrapped.includes("tm_join"), "preview + a pointer naming the child the lead fetches back")
    assert.ok(!rewrapped.includes("BODY\n"), "the body itself left the context")
  }

  /* ③ The grammar boundary, stated as the deliberate rule it is: an attribute value is
        double-quoted or it is not read. `sessionID='ses_x'` yields NOTHING on either side,
        so the split "the state is recognised but the body is not" is structurally impossible
        — which is the reason the same rule is applied to both readers rather than the
        lenient single-quote form. */
  const negatives = [
    ["single-quoted sessionID", `<background-result kind="subagent" sessionID='ses_q1' state="completed">BODY</background-result>`],
    ["single-quoted everything", `<subagent sessionID='ses_q2' state='completed'>BODY</subagent>`],
    ["an unquoted sessionID", `<subagent sessionID=ses_q3 state="completed">BODY</subagent>`],
    ["the PLURAL pseudo-tag", `<background-results kind="subagent" sessionID="ses_p" state="completed">BODY</background-results>`],
    ["an ellipsis placeholder id", `<background-result kind="subagent" sessionID="ses_…" state="completed">BODY</background-result>`],
    ["an id that is not a session", `<subagent sessionID="1" state="completed">BODY</subagent>`],
    ["no state attribute at all", `<subagent sessionID="ses_ns">BODY</subagent>`],
    ["prose that only mentions the tag", "the host sends a subagent envelope, no markup here"],
  ]
  for (const [label, text] of negatives) {
    assert.equal(hostCompletionHeadOf(text), null, `${label}: no head is read — the grammar is double-quoted attributes only (deliberate)`)
    assert.equal(completionFromText(text), null, `${label}: the settle side says NO — a row is never settled on a half-parsed envelope`)
    assert.equal(parseHostEnvelope(text), null, `${label}: the body side says NO too — both sides keep the same verdict`)
    assert.deepEqual(childrenFromParentHistory(asTranscript(text)), [], `${label}: the parent scan invents no candidate`)
  }

  /* ④ `state` decides the BODY, never the settle: an error/running envelope IS a host
        statement about the child (the row moves to 失败/运行中 accordingly) and contributes
        no report text — rewriting it would hide why it broke. */
  for (const [state, expect] of [["error", "error"], ["running", "running"], ["interrupted", "error"]]) {
    const text = `<background-result kind="subagent" sessionID="ses_st" state="${state}">半成品正文</background-result>`
    const head = hostCompletionHeadOf(text)
    assert.equal(head.state, state, `state="${state}": the head still reads the host's own word`)
    assert.equal(completionFromText(text).state, state, `state="${state}": the settle side gets it lower-cased, unfiltered`)
    assert.equal(parseHostEnvelope(text), null, `state="${state}": NO body is offered for offload — the failure text stays readable`)
    const cand = childrenFromParentHistory(asTranscript(text))
    assert.equal(cand[0].state, expect, `state="${state}": the row is classified ${expect}`)
    assert.equal(cand[0].body, undefined, `state="${state}": the lead is never handed 半成品正文 as a delivery`)
  }

  /* ⑤ An unclosed wrapper: the HEAD reader tolerates it by design (task-offload.ts:143 —
        whether the host happened to close is not evidence about the child), so the two sides
        DIFFER on purpose here: the offload path may still swap the body (the whole text is
        still recoverable from the child session), while the collect path gives state and
        NO body, so a host truncated by a cap can never be read as a finished report. */
  {
    const open = `<background-result kind="subagent" sessionID="ses_unclosed" state="completed">被截断的半截正文`
    const head = hostCompletionHeadOf(open)
    assert.ok(head, "an unclosed head IS read — 2.4.4's spelling is not judged by a string older hosts wrote")
    const cand = childrenFromParentHistory(asTranscript(open))
    assert.equal(cand.length, 1, "the child is still recognised (the state is the host's own assertion)")
    assert.equal(cand[0].body, undefined, "…and no body is taken from an unclosed wrapper: 半截正文 is not a delivery")
    assert.ok(parseHostEnvelope(open), "the OFFLOAD side does take it (documented divergence: the text stays retrievable via tm_join, and the pointer is what the rewrite ships)")
    const quoted = `lead 复述了一句：${`<subagent sessionID="ses_mid" state="completed">B</subagent>`}然后继续写`
    assert.equal(parseHostEnvelope(quoted), null, "a message that merely QUOTES an envelope is never rewritten — the injection must BE the text")
  }

  /* ⑥ End to end through `execute.after`: a 2.4.4 result really is offloaded, and the
        wrapper that comes back is the host's own. */
  {
    const big244 = `<background-result kind="subagent" sessionID="ses_big" state="completed" description="大正文">${BIG}</background-result>`
    const t = handled("subagent", { content: [{ type: "text", text: big244 }], metadata: { sessionID: "ses_big" }, output: big244 })
    t.run()
    const txt = String(t.ev.result.content[0].text)
    assert.ok(/^<background-result kind="subagent" sessionID="ses_big" state="completed" description="大正文">/.test(txt), "the offloaded text STILL opens with the 2.4.4 tag, attributes verbatim")
    assert.ok(txt.trimEnd().endsWith("</background-result>"), "…and closes it")
    assert.ok(txt.includes("PREVIEW≤80") && txt.includes("tm_join") && txt.includes("ses_big"), "preview + a pointer naming the child")
    assert.ok(!txt.includes(BIG.slice(0, 200)), "the body left the context")
    assert.equal(t.o.report.envelopes, 1, "recognised is counted for the new spelling too — a zero must not read as 'nothing was big'")
  }

  /* ⑦ The single-source rule, scanned at the source layer (dist can be stale): nobody may
        write a second ENVELOPE MATCHER. Prose that NAMES a spelling (the tm_join description,
        a module header) is allowed; a compiled pattern or a string-compare on the tag is not,
        because a second pattern is what drifts.

        Each pattern requires the tag to carry an ATTRIBUTE (`sessionID=` / `id=` / `state=`):
        the board path uses `<task>` as a directory placeholder (`<board>/<task>/…`, ten lines
        across blackboard.ts / note.ts / board.ts / lead.ts / agents.ts) and a matcher-shaped
        pattern that accepted a bare `<task` flagged that prose as an implementation — which
        killed the group, then everything after it. The attribute requirement is the real
        signature of an envelope matcher, and it is verified BOTH ways below. */
  const ATTR = String.raw`[^\n]{0,40}(?:sessionID|sessionid|state|kind|\bid\b)`
  const SECOND_MATCHER = [
    // a regex literal assigned to a *RE-shaped* name, matching a tag WITH an attribute
    [new RegExp(`(?:const|let|var)\\s+\\w*(?:RE|REGEX|PATTERN)\\w*\\s*=\\s*/[^\\n]*<(?:subagent|background-result|task)\\b${ATTR}`, "u"), "a second regex constant naming an envelope head"],
    // a RegExp built from a string, naming a tag with an attribute
    [/new RegExp\([^)\n]*<(?:subagent|background-result|task)\b[^)\n]{0,40}(?:sessionID|sessionid|state|kind|\bid\b)/, "a new RegExp naming an envelope head"],
    // a string comparison against the literal tag head (an attribute always follows in a matcher)
    [/\.(?:indexOf|startsWith|endsWith|includes|match|search|split|replace)\(\s*[`"']<(?:subagent|background-result|task)\b[^`'"\n]{0,40}(?:sessionID|sessionid|state|kind|\bid\b)/, "a string comparison against a literal envelope head"],
  ]
  const scanMatchers = (rootDir) => {
    const files = []
    const walk = (dir) => {
      for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
        const p = path.join(dir, ent.name)
        if (ent.isDirectory()) walk(p)
        else if (ent.name.endsWith(".ts")) files.push(p)
      }
    }
    walk(rootDir)
    const hits = []
    for (const f of files) {
      const code = fs.readFileSync(f, "utf8")
      for (const [re, why] of SECOND_MATCHER) {
        const m = code.match(re)
        if (m) hits.push(`${path.basename(f)}: ${why} — ${String(m[0]).slice(0, 72).replace(/\s+/g, " ")}`)
      }
    }
    return hits
  }
  const repoRoot = path.dirname(fileURLToPath(import.meta.url))
  {
    /* Both directions, on a fixture tree the test itself writes (so the predicate is proven
       without touching src, which three fix packages are editing right now): a planted matcher
       MUST be found, and the board-shaped placeholders MUST NOT be. */
    const fix = workspace("matcher-fixture")
    const badDir = path.join(fix, "bad")
    const okDir = path.join(fix, "ok")
    fs.mkdirSync(badDir)
    fs.mkdirSync(okDir)
    fs.writeFileSync(
      path.join(badDir, "copy.ts"),
      [
        'const SUBAGENT_RE2 = /^<subagent\\s+sessionID="([^"]*)"\\s+state="completed">/',
        'const alien = new RegExp("<background-result\\\\s+sessionID")',
        'if (text.indexOf("<task id=") === 0) settle()',
      ].join("\n"),
    )
    fs.writeFileSync(
      path.join(okDir, "prose.ts", ),
      [
        'const SEG = /<task>/' + "", // the board placeholder: a path segment, no attributes
        'export const note = "run 目录下的 <task> 段与 <session-key>"',
        'const line = "the host injects <subagent …> per round, see tm_join"',
      ].join("\n"),
    )
    const found = scanMatchers(badDir)
    assert.equal(found.length, 3, `the predicate catches all three ways a second matcher is written (got ${found.length}): ${found.join(" | ").slice(0, 200)}`)
    const clean = scanMatchers(okDir)
    assert.deepEqual(clean, [], `the predicate does NOT fire on a path placeholder (<task>) or on prose — that false positive is what silenced this whole group: ${clean.join(" | ")}`)
    fs.rmSync(fix, { recursive: true, force: true })
  }
  {
    const hits = scanMatchers(path.join(repoRoot, "src")).filter((h) => !h.startsWith("task-offload.ts"))
    assert.deepEqual(hits, [], `no src file outside task-offload.ts compiles a second envelope matcher (the 2.4.4 failure mode) — hits: ${hits.join(" | ")}`)
    console.log(`   · 单源扫描命中数 = ${hits.length}（真源 task-offload.ts 不在扫描范围内），反例植入 3/3 报警、占位符 0 误报`)
    // and the two consumers go through the single source rather than re-declaring the list
    const subSrc = fs.readFileSync(path.join(repoRoot, "src", "host", "v2-subagent.ts"), "utf8")
    const dispSrc = fs.readFileSync(path.join(repoRoot, "src", "tm", "dispatch.ts"), "utf8")
    assert.match(subSrc, /import \{[^}]*hostCompletionHeadOf[^}]*\} from "\.\.\/task-offload\.js"/, "v2-subagent.ts reads the head through the single source")
    assert.match(dispSrc, /HOST_COMPLETION_TAGS/, "dispatch.ts takes the tag list from the single source")
    /* Currency lock: the lead-facing wording may not name a tag this roster does NOT know.
       (dispatch.ts:1832/1834 hard-code two of the three spellings in the tm_join DESCRIPTION
       instead of rendering `ENVELOPE_TAG_HINT`; that is a maintenance hazard, reported as a
       finding — what IS pinned here is the direction that actually lies: naming a generation
       the roster dropped, which is how 2.4.4 read as "the child never reported".) */
    const namedTags = [...dispSrc.matchAll(/<(subagent|background-result|task)\b/g)].map((m) => m[1])
    const stale = [...new Set(namedTags)].filter((t) => !HOST_COMPLETION_TAGS.includes(t))
    assert.deepEqual(stale, [], "dispatch.ts names no completion tag outside the roster")
    assert.ok(/background-result/.test(dispSrc), "…and it does name the 2.4.4 spelling, so the lead is not told to look for a retired tag")
  }
  console.log("   OK (6 spellings settle AND deliver; 8 negatives agree on both sides; error/running give state only; unclosed gives no body; 2.4.4 wrapper reproduced verbatim end to end; one matcher, one roster, no stale tag named)")
}

console.log("8. the config projection — what the installer copies onto disk")
const genRoot = workspace("gen")
const GEN = fileURLToPath(new URL("./scripts/gen-v2-config.mjs", import.meta.url))
const gen = () => execFileSync(process.execPath, [GEN, "--dir", genRoot], { encoding: "utf8" })
gen()

const agentFiles = fs.readdirSync(path.join(genRoot, "agents")).sort()
const cmdFiles = fs.readdirSync(path.join(genRoot, "commands")).sort()
assert.deepEqual(
  agentFiles,
  Object.keys(agents).map((id) => `${id}.md`).sort(),
  `all eight roles are projected as markdown (got ${agentFiles.join(",")})`,
)
assert.deepEqual(
  cmdFiles,
  Object.keys(commands).map((n) => `${n}.md`).sort(),
  `every /team-* command is projected (got ${cmdFiles.join(",")})`,
)
// The installers verify the generated roles against a hand-kept list.  A role added
// to src/agents.ts and forgotten there is checked by neither installer, and a
// hardcoded total in the summary lies about it — so both lists are bound to
// Object.keys(agents) here, and the count must be derived, never a literal.
const ps1Src = fs.readFileSync(new URL("./scripts/install.ps1", import.meta.url), "utf8")
const shSrc = fs.readFileSync(new URL("./scripts/install.sh", import.meta.url), "utf8")
const psRoleList = ps1Src.match(/\$v2Roles\s*=\s*@\(([^)]*)\)/)
const shRoleList = shSrc.match(/local role_list="([^"]*)"/)
assert.ok(psRoleList, "install.ps1: the v2 role check uses one named list")
assert.ok(shRoleList, "install.sh: the v2 role check uses one named list")
const psRoles = [...psRoleList[1].matchAll(/"([^"]+)"/g)].map((m) => m[1])
const shRoles = shRoleList[1].trim().split(/\s+/)
assert.deepEqual(
  psRoles.slice().sort(),
  Object.keys(agents).slice().sort(),
  "install.ps1 role checklist matches Object.keys(agents) — a new role cannot be missed",
)
assert.deepEqual(
  shRoles.slice().sort(),
  Object.keys(agents).slice().sort(),
  "install.sh role checklist matches Object.keys(agents) — a new role cannot be missed",
)
assert.ok(
  !/roles\s*:\s*\d+\/\d+/.test(ps1Src) && !/roles\s*:\s*\d+\/\d+/.test(shSrc),
  "the installers derive the role count from the list instead of hardcoding a total",
)

const teamMd = fs.readFileSync(path.join(genRoot, "agents", "Team.md"), "utf8")
const archMd = fs.readFileSync(path.join(genRoot, "agents", "architect.md"), "utf8")
assert.match(teamMd, /^mode: "primary"$/m, "the lead is selectable as a primary agent")
// The specialists are deliberately NOT selectable: `mode: subagent` runs only in a
// child session (v2 docs, 2026-10-25), which is what keeps the agent picker down to
// Team.  Checked on EVERY role file, not just architect — one role left on `all` puts
// an extra entry back in the picker.
for (const id of Object.keys(agents)) {
  const md = fs.readFileSync(path.join(genRoot, "agents", `${id}.md`), "utf8")
  assert.match(
    md,
    id === "Team" ? /^mode: "primary"$/m : /^mode: "subagent"$/m,
    `${id}: projected mode — Team primary, every specialist subagent-only (picker = Team alone)`,
  )
}
assert.match(
  archMd,
  /action: "subagent"\s*\n\s*resource: "\*"\s*\n\s*effect: "deny"/,
  "T3 rides the projection: a specialist may not launch children — only the lead and brainstorm (one nested level) dispatch",
)
const brainstormMd = fs.readFileSync(path.join(genRoot, "agents", "brainstorm.md"), "utf8")
assert.match(
  brainstormMd,
  /action: "subagent"\s*\n\s*resource: "\*"\s*\n\s*effect: "allow"/,
  "brainstorm's projected subagent allow is the ONE nested dispatch level, and its children cannot dispatch further",
)
assert.ok(
  archMd.includes(agents.architect.prompt.trimEnd().slice(0, 80)),
  "the body IS the projected prompt, not a paraphrase of it",
)

const planMd = fs.readFileSync(path.join(genRoot, "commands", "team-plan.md"), "utf8")
assert.match(planMd, /^agent: "Team"$/m, "the command runs as the lead, which dispatches the specialist")
assert.ok(planMd.includes("$ARGUMENTS"), "the v1 placeholder survives — v2 expands the same tokens")
// Every specialist command, not only plan: `agent: "Team"` AND the specialist named in
// the body.  The host cannot run a subagent-only role in the main session, so a command
// left pointing at one is dead on arrival — and one whose body lost its dispatch order
// would quietly become the lead doing the specialist's work itself.
const CMD_SPECIALIST = {
  "team-plan": "architect",
  "team-implement": "implementer",
  "team-review": "reviewer",
  "team-test": "tester",
  "team-research": "researcher",
}
for (const [name, specialist] of Object.entries(CMD_SPECIALIST)) {
  const md = fs.readFileSync(path.join(genRoot, "commands", `${name}.md`), "utf8")
  assert.match(md, /^agent: "Team"$/m, `${name}.md runs as the lead`)
  assert.ok(md.includes(specialist), `${name}.md names the ${specialist} it dispatches`)
  assert.match(md, /dispatch/i, `${name}.md orders a dispatch rather than a self-run`)
}
assert.ok(
  !/^template:/m.test(planMd.split("---")[1] ?? ""),
  "no `template` key in frontmatter — the docs forbid it because the body supplies it",
)

assert.match(gen(), /已是最新/, "re-running writes nothing (the installer may run it on every update)")
fs.writeFileSync(path.join(genRoot, "agents", "Team.md"), "# my own team agent\n", "utf8")
assert.match(gen(), /不是我生成的文件/, "a hand-written agents/team.md is refused, never clobbered")
assert.equal(
  fs.readFileSync(path.join(genRoot, "agents", "Team.md"), "utf8"),
  "# my own team agent\n",
  "and its bytes are untouched",
)
// The personality fork: v2 does not register tm_ptc_run, so a v2 role must not
// be told to use it.  gen() above already throws if a V2_TEXT key stops
// matching (the source was edited and the table was not), so these two
// assertions are the other half — the substitution landed in the bytes on disk.
// Restore the generated lead file first: the case above left a hand-written stub in
// place precisely to prove the generator refuses to clobber it, and the delegation
// mandate lives only in the lead — asserting against that stub would test the stub.
fs.rmSync(path.join(genRoot, "agents", "Team.md"), { force: true })
gen()
const allRoles = agentFiles.map((f) => fs.readFileSync(path.join(genRoot, "agents", f), "utf8")).join("\n")
assert.ok(!allRoles.includes("tm_ptc_run"), "no v2 role is told to call a tool v2 does not register")
// The same rule covers the file trio and the tool NAME the host uses for it: a
// lead told to reach for `tm_read` or "the built-in bash" calls something that is
// not on its surface, and the wasted round is exactly what the prompt exists to
// save.  `bash` survives in ONE place — the markdown code-fence language list,
// where it is a highlighting name and not a tool — so the check is on the two
// shapes that DO name a tool.
for (const gone of ["tm_read", "tm_grep", "tm_bash"]) {
  assert.ok(!allRoles.includes(gone), `the v2 prompts no longer name ${gone}`)
}
assert.ok(!/built-in bash|read-only bash|bash where granted/.test(allRoles), "and they name `shell`, which is what v2 calls it")
assert.ok(allRoles.includes("`execute` (Code Mode)"), "the batching mandate names the tool v2 actually has")
// The delegation mandate, forked by MEASUREMENT: a live dispatch reached
// execute.before {tool:"subagent"} and permission.evaluate {action:"subagent"},
// so a lead told to call `task` is pointed at a tool it does not have — and on v2
// background needs no operator flag (the plugin forces it), so the v1 sentence
// about OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS would have the lead checking a
// switch that does not exist before delegating at all.
assert.ok(allRoles.includes("delegation goes through the host's `subagent`"), "delegation names the tool v2 actually exposes")
assert.ok(!/the host's `task`/.test(allRoles), "no mandate points at `task`, which is not on the v2 surface")
assert.ok(!allRoles.includes("OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS"), "the v1 background flag is not asked of a v2 lead")
assert.ok(allRoles.includes("forces `background: true` on EVERY dispatch"), "and it is told the shape is not its choice")
assert.ok(allRoles.includes("## Recon batching (parallel calls first)"), "and so does the specialist section heading")
// The LEDGER mandate needs the same fork: v2 has no `todowrite`, so a lead told
// to "create a todo list" has no named tool to do it with, and the statuses are a
// different enum than the host's.  A rule with no verb is the rule that quietly
// stops being followed.
const leadMd = fs.readFileSync(path.join(genRoot, "agents", "Team.md"), "utf8")
assert.ok(leadMd.includes("`tm_ledger`"), "the v2 lead's LEDGER rule names the tool that holds the list")
assert.ok(!/todo list|TodoList|in_progress/.test(allRoles), "and never names todowrite's vocabulary (the sentence lives in SHARED_RULES, so ALL roles are scanned, not just the lead)")
// Skills rollback (user decision 2026-12-11): the generator used to project
// <config>/skills/team-*/SKILL.md.  It no longer emits them, and the run that
// stopped emitting also reclaims OUR stale dirs — under the same ownership
// rule as the role reclaim.  A user's own skill (no marker) is never touched.
const skillsDir = path.join(genRoot, "skills")
const staleSkillDir = path.join(skillsDir, "team-workflow")
const foreignSkillDir = path.join(skillsDir, "user-skill")
const mixedSkillDir = path.join(skillsDir, "team-goals")
for (const d of [staleSkillDir, foreignSkillDir, mixedSkillDir]) fs.mkdirSync(d, { recursive: true })
const MARKER_LINE = "<!-- generated by @te-river/opencode-team-mode -->\n"
fs.writeFileSync(path.join(staleSkillDir, "SKILL.md"), `${MARKER_LINE}old body\n`, "utf8")
fs.writeFileSync(path.join(foreignSkillDir, "SKILL.md"), "---\nname: user-skill\n---\nmy body\n", "utf8")
fs.writeFileSync(path.join(mixedSkillDir, "SKILL.md"), `${MARKER_LINE}old body\n`, "utf8")
fs.writeFileSync(path.join(mixedSkillDir, "notes.md"), "my notes\n", "utf8")
// --print is a preview: it must delete nothing, even a stale skill of ours —
// and it must SAY what it would reclaim (a silent preview is how this regressed).
const printOut = execFileSync(process.execPath, [GEN, "--dir", genRoot, "--print"], { encoding: "utf8" })
assert.ok(fs.existsSync(path.join(staleSkillDir, "SKILL.md")), "--print never deletes a stale skill dir (preview mode)")
assert.match(printOut, /回收[^\r\n]*--print，未落盘/, "…and reports the planned reclaim on its own line — the summary also says --print，未落盘, so a silent preview must still go red here")
const reclaimOut = gen()
assert.ok(!fs.existsSync(staleSkillDir), "a stale skill dir we generated is reclaimed whole")
assert.ok(fs.existsSync(path.join(foreignSkillDir, "SKILL.md")), "a user's own skill (no marker) is never touched")
assert.ok(!fs.existsSync(path.join(mixedSkillDir, "SKILL.md")), "our SKILL.md is removed from a mixed dir")
assert.ok(fs.existsSync(path.join(mixedSkillDir, "notes.md")), "…and the user's other file in that dir survives")
assert.match(reclaimOut, /回收/, "the reclaim is reported")
assert.match(reclaimOut, /不是我生成的文件/, "the foreign skill is reported with the refusal wording, not silently kept")
console.log("   OK (14 files, modes + triples projected, idempotent, foreign files respected, prompt forked, stale skills reclaimed, foreign skill kept)")

console.log("8b. the surface probe — names in, values never")
const probeDir = workspace("probe")
const probeFile = path.join(probeDir, "surface.jsonl")
const summaries = []
const pfake = makeFakeCtx({ directory: probeDir, agents: [] })
const probe = await applyV2Probe(pfake.ctx, {
  env: { TM_V2_PROBE: probeFile },
  flushMs: 60_000,
  onSummary: (s) => summaries.push(s),
})
assert.equal(probe.enabled, true, "the probe says whether TM_V2_PROBE reached it — an empty file otherwise has two causes")
// The host's convention is ctx.session.hook("context"): the POINT name, not
// "session.context".  Registering the dotted form attaches a hook nothing ever
// fires, and the probe would then report an empty host surface as a fact.
for (const want of ["session.context", "tool.execute.before", "tool.execute.after", "permission.evaluate"]) {
  assert.ok(pfake.hookNames().includes(want), `the probe attaches ${want} under the name the host actually calls`)
}
// (a legitimate point like `execute.before` already carries a dot, so the check is
// on the DOMAIN being spelled twice, not on the dot count)
assert.ok(
  !pfake.hookNames().some((n) => /^(session|tool|permission)\.\1\./.test(n)),
  "no hook is registered with the domain spelled into its own name (that attaches a hook nothing fires)",
)
await pfake.hook("session.context").fire({ agent: "team", tools: { browser_tabs_open: {}, read: {} } })
assert.deepEqual(probe.report.toolNames, ["browser_tabs_open", "read"], "the tool surface is recorded BY NAME")
assert.equal(probeSummary(probe.report).probe_browser_tools, "browser_tabs_open", "the native browser namespace is separable from the rest")
await pfake.hook("tool.execute.before").fire({ tool: "read", input: { path: "/tmp/private/notes.md" } })
await pfake.hook("permission.evaluate").fire({ action: "shell", resources: ["Get-ChildItem env:SECRET_TOKEN"] })
await pfake.hook("permission.evaluate").fire({ action: "webfetch", resources: ["https://internal.example/x?token=abc"] })
assert.equal(probe.report.evaluations, 2, "every evaluation is counted, named or not")
assert.equal(probe.report.urlResources, 1, "a URL-bearing resource is counted as a BOOLEAN, never as the URL")
const rawProbe = fs.readFileSync(probeFile, "utf8")
for (const secret of ["SECRET_TOKEN", "internal.example", "token=abc", "private/notes.md"]) {
  assert.ok(!rawProbe.includes(secret), `the probe file never carries the value ${secret} — the R6口径 applies to diagnostics too`)
}
assert.ok(rawProbe.includes("shell") && rawProbe.includes("webfetch"), "but the action names land, which is the whole point")
assert.ok(rawProbe.includes('"inputKeys":["path"]'), "an input's KEY names are recorded, not its argument values")
assert.equal(summaries.length, 1, "one snapshot at attach — an idle session re-running the context hook must not append per request")
probe.flush(true)
assert.equal(summaries.length, 2, "a forced flush is how the final state still lands")
assert.equal(summaries[1].probe_evaluations, 2, "and it carries the counters, which is what #12 needs")
const noPerm = makeFakeCtx({ directory: probeDir, agents: [] })
delete noPerm.ctx.permission
const probe2 = await applyV2Probe(noPerm.ctx, { env: {} })
assert.equal(probe2.enabled, false, "with no TM_V2_PROBE the probe observes without writing a file")
assert.ok(
  probe2.report.hooksMissing.some((h) => h === "permission.evaluate"),
  "a seam the host does not expose is NAMED — otherwise 'no browser tools' and 'nobody was listening' are one answer",
)
for (const r of probe.registrations) await r.dispose()
assert.equal(probe.registrations.length, 4, "all four observations are registered as disposables")
// Three things this suite learned the hard way, now pinned:
// (1) a throwing hook body may never break somebody's model request, and must
//     report that it threw rather than leaving an empty host to be inferred;
// (2) the message KEY NAMES are recorded — the real v2 shape is {info, parts[]} —
//     which is what any envelope detector has to walk into;
// (3) the counter uses the SAME parser the offload uses. Grepping for the v1
//     string made "0 envelopes" mean "wrong matcher", not "nothing was big".
{
  const f2 = makeFakeCtx({ directory: probeDir, agents: [] })
  const p2 = await applyV2Probe(f2.ctx, { env: {} })
  const body = "1：一\n".repeat(40)
  await f2
    .hook("session.context")
    .fire({
      agent: "team",
      tools: { read: {} },
      messages: [{ info: { role: "user" }, parts: [{ type: "text", text: `<subagent sessionID="ses_a" state="completed" description="读法">\n${body}\n</subagent>` }] }],
    })
  assert.deepEqual(p2.report.messageShapes[0]?.keys, ["info", "parts"], "the probe records the host's real message shape as key NAMES")
  assert.equal(p2.report.taskEnvelopes, 1, "a v2 envelope inside a text part is counted")
  assert.deepEqual([...p2.report.envelopeForms], ["v2-subagent"], "and labelled with the form the host actually used")
  assert.ok(p2.report.maxEnvelopeChars > 200, "its length is measured, so a threshold argument has a number behind it")
  await f2.hook("session.context").fire(null)
  assert.ok(
    p2.report.hooksMissing.some((h) => h.includes("callback-threw")),
    "a throwing observer body is swallowed AND reported — an observer that can break what it observes is not an observer",
  )
}
console.log(`   OK (4 hooks under host names, names/counts only, ${(rawProbe.match(/\n/g) ?? []).length} probe lines, missing seam reported)`)

console.log("8c. the capability matrix exists on v2 too, from observations")
{
  const { renderCapabilityMatrix } = await import("./dist/capabilities.js")
  const f3 = makeFakeCtx({ directory: probeDir, agents: [] })
  const p3 = await applyV2Probe(f3.ctx, { env: {} })
  const rows = (await import("./dist/host/v2-capabilities.js")).v2CapabilityRows({
    ctx: f3.ctx,
    probe: p3,
    guardsInstalled: true,
    backgroundForced: true,
    offload: { active: true, registrations: [{}], report: { seen: 3, offloaded: 1 } },
    sessionHooks: 2,
    hasTodoSeam: false,
    hasAsk: false,
  })
  const md = renderCapabilityMatrix(rows)
  assert.ok(md.includes("session.hook(\"context\")") && md.includes("execute.after"), "the matrix names the v2 seams, not v1's SDK")
  assert.ok(md.includes("ctx.ask") && !/官方确认框.*\bok\b/.test(md), "the dialog seam is never greened on a host that has none")
  assert.ok(md.includes("todo"), "the missing goal seam is a row, not silence")
  // `declared` must not be wearable as `ok`: a hook that was attached but never
  // called is a different fact from one that ran, and after a host upgrade that
  // difference is the whole report.
  const ctxRow = rows.find((r) => r.seam.includes('session.hook("context")'))
  assert.equal(ctxRow.state, "declared", "with no request observed yet, the context seam is declared, NOT ok")
  await f3.hook("session.context").fire({ agent: "team", tools: { read: {} }, messages: [] })
  const after = (await import("./dist/host/v2-capabilities.js")).v2CapabilityRows({
    ctx: f3.ctx, probe: p3, guardsInstalled: true, backgroundForced: true,
    offload: { active: true, registrations: [{}], report: { seen: 3, offloaded: 1 } },
    sessionHooks: 2, hasTodoSeam: false, hasAsk: false,
  })
  assert.equal(after.find((r) => r.seam.includes('session.hook("context")')).state, "ok", "one real request observed, and the row earns ok")
  assert.equal(after.find((r) => r.seam.includes("ctx.storage")).state, "declared", "a domain we have never written to stays declared, whatever else improved")
}
console.log("   OK (rows derived from observations, declared ≠ ok, missing seams named)")

console.log("8d. the event feed (#8): tm_join's settle detection on v2")
{
  const { applyV2EventFeed, FEED_TYPES } = await import("./dist/host/v2-events.js")
  const repoRoot = path.dirname(fileURLToPath(import.meta.url))
  const v2src = fs.readFileSync(path.join(repoRoot, "src", "host", "v2.ts"), "utf8")
  // The bug this module exists for: v1 pumped host events into the child registry
  // and v2 subscribed to nothing, so a settled child stayed "running" and tm_join
  // reported a state it had never observed.  A unit test alone would not catch the
  // bug coming back, so the wiring is pinned too.
  // Tolerant of line breaks, but it still
  // has to prove the same fact: the personality opens the feed WITH an event consumer.
  assert.ok(/applyV2EventFeed\(\s*ctx,\s*\{[\s\S]{0,60}?onEvent:/.test(v2src), "the personality opens the feed")
  assert.ok(/tmRuntime\.observeDispatchEvent\(ev\)/.test(v2src), "and hands every forwarded event to the dispatcher")
  assert.ok(/event_forwarded/.test(v2src) && /event_unknown_types/.test(v2src), "what it saw is written down at teardown")
  assert.ok(/事件流没接通/.test(v2src), "and a host that will not stream says so out loud at boot")
  // The probe field is named for what it MEASURES: the transform callback runs before the config
  // directory merges, so it never sees our eight roles. The old name implied "the editor's ids"
  // and a filter made it look truncated (2 of 7) rather than early.
  assert.ok(/agents_editor_ids_at_transform/.test(v2src), "the probe field is named for what it measures")
  assert.ok(!/agents_editor_ids:/.test(v2src), "and the misleading name is gone")

  // (a) no subscribe on this host -> inactive with a reason, and nothing thrown
  const silent = await applyV2EventFeed({}, { onEvent: () => {} })
  assert.equal(silent.report.active, false, "no ctx.event domain means no feed")
  assert.match(silent.report.stopped ?? "", /no ctx\.event\.subscribe/, "and the reason is named, not blank")

  // (b) the async-iterable shape: whitelist forwarded, everything else counted by NAME
  const seen = []
  const pushed = []
  let returnCalled = 0
  // The idle branch yields a tick rather than spinning: an async generator that is
  // never suspended at a yield cannot process the return() the feed asks for on
  // stop(), so a test stream that only awaits timers would hang teardown (measured —
  // the first draft of this group hung exactly there).
  const stream = {
    [Symbol.asyncIterator]: async function* () {
      try {
        while (true) {
          await new Promise((r) => setTimeout(r, 2))
          const raw = pushed.shift()
          yield raw ?? { type: "session.tick", properties: {} }
        }
      } finally {
        returnCalled++
      }
    },
  }
  const feed = await applyV2EventFeed(
    { event: { subscribe: async () => stream } },
    { onEvent: (ev) => seen.push(ev) },
  )
  assert.equal(feed.report.active, true, "subscribe() returning an iterable is an open feed")
  // The host's spellings differ across generations; a name we do not recognise is
  // counted and stays unseen rather than being forwarded on a guess.
  pushed.push({ type: "session.idle", properties: { sessionID: "s1" } })
  pushed.push({ type: "permission.evaluated", properties: { sessionID: "s1", secret: "NEVER-LOG-THIS" } })
  pushed.push({ kind: "session.status", payload: { sessionID: "s1", status: { type: "idle" } } })
  await new Promise((r) => setTimeout(r, 60))
  assert.deepEqual(seen.map((e) => e.type), ["session.idle", "session.status"], "only whitelisted types reach the consumer, under either spelling")
  assert.deepEqual(seen[1].properties, { sessionID: "s1", status: { type: "idle" } }, "properties-vs-payload is normalized to the HostEvent the dispatcher reads")
  assert.deepEqual(Object.keys(feed.report.unknown), ["permission.evaluated", "session.tick"], "an unseen type is recorded by NAME only (the idle ticks land here too)")
  assert.ok(!JSON.stringify(feed.report).includes("NEVER-LOG-THIS"), "and never with its payload — the privacy rule applies to the feed too")
  assert.equal(feed.report.forwarded, 2, "forwarded counted")
  await feed.stop()
  assert.equal(returnCalled, 1, "stop() closes the SAME iterator the loop is pulling from")
  const beforeStop = seen.length
  pushed.push({ type: "session.idle", properties: { sessionID: "s2" } })
  await new Promise((r) => setTimeout(r, 25))
  assert.equal(seen.length, beforeStop, "after stop() nothing more is forwarded")
  assert.ok(FEED_TYPES.includes("session.error") && FEED_TYPES.includes("session.idle"), "the dispatcher's own vocabulary is what the whitelist holds")
  // The 2.0.28 spellings, read off a live `v2-surface` row's `event_unknown_types`
  // (measured, not guessed): the host publishes `session.execution.*` where older
  // generations said `session.idle` / `session.error`.  Pinned so a future edit
  // cannot quietly drop the names the live host actually emits.
  assert.ok(
    FEED_TYPES.includes("session.execution.succeeded") &&
      FEED_TYPES.includes("session.execution.failed") &&
      FEED_TYPES.includes("session.execution.interrupted"),
    "the measured 2.0.28 execution spellings are whitelisted",
  )

  // (f) the retry error tap fires on the 2.0.28 failure spelling too, and the
  // event is forwarded (not miscounted as unknown).  The governor's own
  // `errorTextOf` does the extraction — this only proves the routing.
  const errs = []
  const probeFeed = await applyV2EventFeed(
    {
      event: {
        subscribe: async () => ({
          subscribe: (cb) => cb({ type: "session.execution.failed", properties: { sessionID: "s1", error: { message: "429 Too Many Requests" } } }),
        }),
      },
    },
    { onEvent: () => {}, onError: (e) => errs.push(e) },
  )
  assert.equal(errs.length, 1, "session.execution.failed reaches the retry error tap")
  assert.match(String(errs[0]?.properties?.error?.message ?? ""), /429/, "and carries the provider text the governor classifies")
  assert.equal(probeFeed.report.forwarded, 1, "and the whitelisted failure spelling is forwarded, not counted unknown")
  assert.deepEqual(Object.keys(probeFeed.report.unknown), [], "nothing about it lands in the unknown tally")

  // (c) a host that pushes instead of being pulled (callback subscribe on the stream)
  const pulled = []
  const cbFeed = await applyV2EventFeed(
    { event: { subscribe: async () => ({ subscribe: (cb) => { cb({ type: "session.error", properties: { sessionID: "s9" } }) } }) } },
    { onEvent: (e) => pulled.push(e) },
  )
  assert.equal(cbFeed.report.active, true, "the push-shaped stream is also a feed")
  assert.deepEqual(pulled.map((e) => e.type), ["session.error"], "and it reaches the consumer")

  // (d) a throwing consumer may not escape into the host's event loop
  const bad = await applyV2EventFeed(
    { event: { subscribe: async () => ({ subscribe: (cb) => cb({ type: "session.idle", properties: {} }) }) } },
    { onEvent: () => { throw new Error("consumer exploded") } },
  )
  assert.match(bad.report.stopped ?? "", /consumer exploded/, "the failure is recorded as the reason the feed stopped")

  // (e) the capability row reads off these counters, never off the domain's existence
  const { v2CapabilityRows } = await import("./dist/host/v2-capabilities.js")
  const f4 = makeFakeCtx({ directory: probeDir, agents: [] })
  const p4 = await applyV2Probe(f4.ctx, { env: {} })
  const base = {
    ctx: f4.ctx, probe: p4, guardsInstalled: true, backgroundForced: true,
    offload: { active: true, registrations: [{}], report: { seen: 3, offloaded: 1 } },
    sessionHooks: 2, hasTodoSeam: false, hasAsk: false,
  }
  const rowOf = (r) => r.find((x) => x.seam.includes("ctx.event"))
  assert.equal(rowOf(v2CapabilityRows({ ...base, eventFeed: { active: true, received: 0, forwarded: 0, unknown: {} } })).state, "not-seen",
    "subscribed but nothing has arrived yet is NOT a green row")
  const live = rowOf(v2CapabilityRows({ ...base, eventFeed: { active: true, received: 4, forwarded: 2, unknown: { "permission.evaluated": 2 } } }))
  assert.equal(live.state, "ok", "an event that actually arrived is what earns ok")
  assert.equal(live.evidence, "event", "and the row says where the evidence came from")
  assert.equal(rowOf(v2CapabilityRows({ ...base, eventFeed: { active: false, received: 0, forwarded: 0, unknown: {}, stopped: "subscribe threw" } })).state, "missing",
    "a feed that could not open is a missing seam, not a quiet one")
}
console.log("   OK (whitelist by name, payload never recorded, iterator closed on teardown, row derived from counters)")

console.log("9. teardown")
await cleanup()
const undisposed = fake.registrations.filter((r) => !r.disposed)
assert.equal(undisposed.length, 0, `every registration is disposed on teardown (${undisposed.map((r) => r.label).join(",")})`)
assert.ok(
  fake.registrations.some((r) => r.label === "tool.transform") &&
    fake.registrations.some((r) => r.label === "agent.transform"),
  "both transforms went through the host's registrar (so they can be undone)",
)
console.log(`   OK (${fake.registrations.length} registrations released)`)

for (const dir of made) {
  try {
    fs.rmSync(dir, { recursive: true, force: true })
  } catch {
    /* temp dir */
  }
}

// This region is a revival: an unclosed `catch {` in the temp-dir sweep above swallowed it
// whole, so it parsed, never ran, and the suite stayed green for at least two commits that
// claimed these exact pins. It now carries its OWN bindings (the ones it used to borrow from
// the 7d2 block are long gone out of scope) and announces itself, because an assertion that
// cannot be seen running is an assertion that is not running.
console.log("9b. the report cap")
{
  const { estimateTokens } = await import("./dist/tm/config.js")

  // A report is not a log: the generic offload would leave the lead describing a
  // table it could not see (measured live — a 2 917-token tm_stats answer arriving
  // through Code Mode's `execute` and coming back as an 80-token preview).
  {
    const prose = Array.from({ length: 60 }, (_, i) => `口径说明第 ${i} 段：这一整段都是散文，模型不需要逐字读，删掉它不损失任何结构。`).join(String.fromCharCode(10))
    const table = [
      "| 工具 | 调用 | 卸载 | 省下 token |",
      "|---|---:|---:|---:|",
      ...Array.from({ length: 12 }, (_, i) => `| tm_webfetch${i} | ${i + 3} | ${i} | ${1000 * (i + 1)} |`),
    ].join(String.fromCharCode(10))
    const report = `**口径**：统计自本插件保留的 trajectory。${String.fromCharCode(10)}${prose}${String.fromCharCode(10)}### 令牌经济${String.fromCharCode(10)}${table}${String.fromCharCode(10)}结尾散句。`
    const t = handled("execute", { content: [{ type: "text", text: report }], metadata: {}, output: report })
    t.run()
    const out = String(t.ev.result.content[0].text)
    assert.equal(t.o.report.reportCapped, 1, "the report path is its own outcome, counted apart from offload and cap")
    for (const row of table.split(String.fromCharCode(10))) {
      assert.ok(out.includes(row), `every table row survives — a table with a hole in it is not a table (${row.slice(0, 24)})`)
    }
    assert.ok(out.includes("### 令牌经济"), "the table keeps its heading")
    assert.ok(!out.includes("口径说明第 40 段"), "the prose between tables is what paid for it")
    assert.match(out, /表格已整份留在上面/, "and the reply says which half is in front of the model")
    assert.ok(estimateTokens(report) > 1600, "the payload really was over the report budget")
    // What the cap PROMISES is a bound, not a ratio. The budget is 1 600 tokens and this
    // payload is 2 377, so the arithmetic ceiling on saving is 33% — the previous line
    // demanded ">50%" and stayed green for two commits only because this whole block sat
    // inside an unclosed `catch {}` and never ran. What IS checkable: the output lands on
    // the budget it was given, the structure arrives whole, and prose is what paid.
    assert.ok(estimateTokens(out) <= 1600 + 120, `the kept report fits its budget (${estimateTokens(out)} <= 1600 plus the note)`)
    assert.ok(estimateTokens(out) < estimateTokens(report), "and something was dropped to get there")
    // A non-report payload still takes the old path — this branch must not become a
    // reason to keep more prose in context than the threshold allows.
    const log = "line of log output " + "x".repeat(9000)
    const t2 = handled("shell", { content: [{ type: "text", text: log }], metadata: {}, output: log })
    t2.run()
    assert.equal(t2.o.report.reportCapped, 0, "a plain log does not enter the report branch")
    assert.match(String(t2.ev.result.content[0].text), /PREVIEW≤80|已按 JIT 治理卸载/, "the generic offload still governs it")
  }
  console.log("   OK (report keeps its table; prose pays for it; a plain log still takes the generic offload)")
}
console.log("12. a child's own report is readable in process — no credential (#32, 2026-09-26)")
{
  const { normaliseContextMessages } = await import("./dist/host/v2-session-client.js")
  // (a) the shape measured on a live 2.0.18: ctx.session.context answers with an ARRAY of
  //     flat {id, time:{created}, text, type} items — which is NOT v1's [{info,parts[]}].
  //     lastAssistantMessage tolerates an unknown shape by returning no text, so the call
  //     SUCCEEDED and the body was dropped: that is why tm_join said 正文不经本工具 for a
  //     report that was sitting right there.
  const flat = [
    { id: "m1", time: { created: 1 }, type: "user", text: "简报：SECRET-BRIEF" },
    { id: "m2", time: { created: 2 }, type: "text", text: "STATUS: 交付完成" },
  ]
  const norm = normaliseContextMessages(flat)
  assert.equal(norm[0].info.role, "user", "the brief stays the user turn")
  assert.equal(norm[1].info.role, "assistant", "a non-user item is the answer")
  assert.deepEqual(norm[1].parts, [{ type: "text", text: "STATUS: 交付完成" }], "the flat text becomes a text part")
  assert.equal(norm[1].info.time.completed, undefined, "and no completion time is invented — that field IS the settle verdict")
  const v1 = [{ info: { role: "assistant" }, parts: [{ type: "text", text: "already shaped" }] }]
  assert.equal(normaliseContextMessages(v1)[0], v1[0], "a host that answers in the v1 shape has its items passed through, unwrapped")
  assert.equal(
    normaliseContextMessages([{ id: "m", type: "text", parts: [{ type: "text", text: "PARTS-OK" }] }])[0].parts[0].text,
    "PARTS-OK",
    "an item that already carries parts is not rewritten",
  )
  assert.equal(normaliseContextMessages("not-an-array"), "not-an-array", "an unexpected envelope is left alone, not interpreted")

  // (b) end to end through a booted personality whose ctx really answers get/context, so the
  //     wiring (bridge → tm_join) is tested, not just the pure function.
  const fakeT = makeFakeCtx({
    directory: workspace("transcript-e2e"),
    agents: allAgents,
    sessionData: {
      sessions: { ses_kidT: { parentID: "ses_leadT", agent: "researcher" } },
      messages: { ses_kidT: flat },
    },
  })
  const bootT = await withCapturedConsole(() => plugin.setup(fakeT.ctx))
  const byT = Object.fromEntries(fakeT.tools.list().map((t) => [t.id ?? t.name, t]))
  const CTXT = { sessionID: "ses_leadT", agent: "team", messageID: "msg_t", id: "call_t" }
  const fireT = (name, input) => fakeT.hook(`tool.${name}`).handlers.forEach((h) => h(input))
  fireT("execute.before", {
    tool: "subagent", sessionID: "ses_leadT", agent: "team",
    input: { agent: "researcher", background: true, description: "正文复验", prompt: "只回一句" },
  })
  fireT("execute.after", {
    tool: "subagent", sessionID: "ses_leadT", agent: "team",
    result: {
      content: [{ type: "text", text: "The subagent is working in the background (sessionID: ses_kidT)." }],
      metadata: { sessionID: "ses_kidT", status: "running", truncated: false },
      output: "",
    },
  })
  fakeT.hook("session.context").handlers.forEach((h) =>
    h({
      sessionID: "ses_leadT", agent: "team",
      messages: [{ role: "user", parts: [{ type: "text", synthetic: true, text: '<subagent sessionID="ses_kidT" state="completed" description="正文复验">T-INJECTED</subagent>' }] }],
    }),
  )
  const joinT = textOf(await byT.tm_join.execute({ ids: ["ses_kidT"] }, CTXT))
  assert.ok(joinT.includes("STATUS: 交付完成"), "tm_join delivers the child's own report: " + joinT.replace(/\n/g, " | ").slice(0, 300))
  assert.match(joinT, /正文来源=ctx\.session\.context/, "and credits the seam that answered, not the v1 endpoint this host lacks")
  assert.ok(!joinT.includes("简报：SECRET-BRIEF"), "the child's brief is not dragged into the parent's context")
  assert.ok(!joinT.includes("正文不经本工具"), "the old sentence — a claim about the host nobody had measured — is gone")
  await bootT.value()
  // (d) the boot section's ORDER, pinned against the direction its real caller feeds it:
  //     tm_stats hands these rows NEWEST-first, and the selector sorted by array index —
  //     so it printed the OLDEST five boots as if they were the running process, and the
  //     row a user needs after a re-install was simply absent. A live session found it.
  {
    const { bootSnapshots } = await import("./dist/tm/stats.js")
    const host = (run, ts, tools) => ({ tool: "host", step_id: "v2-boot", run_id: run, ts, tools_registered: tools })
    const newestFirst = [
      host("r-20260926-184150-a", "2026-09-26T18:41:50.000Z", 9),
      host("r-20260926-120630-b", "2026-09-26T12:06:30.000Z", 9),
      host("r-20260926-003448-c", "2026-09-26T00:34:48.000Z", 10),
    ]
    const picked = bootSnapshots(newestFirst)
    assert.equal(picked[0].run_id, "r-20260926-184150-a", "the first row is the NEWEST boot by timestamp, not by position")
    assert.equal(picked[picked.length - 1].run_id, "r-20260926-003448-c", "and the oldest stays at the end")
    assert.deepEqual(
      bootSnapshots([...newestFirst].reverse()).map((l) => l.run_id),
      picked.map((l) => l.run_id),
      "feeding it in the other order changes nothing — the timestamp decides, not the index",
    )
    // The other half of the same comparator: WITHIN one run the last write is the
    // informative one (the surface snapshot is throttled and rewritten), so a timestamp
    // tie must fall back to "later write wins", not to the feed's newest-first order.
    const sameRun = [
      { tool: "host", step_id: "v2-surface", run_id: "r-same", ts: "2026-09-26T10:00:00.000Z", tools_registered: 9, native_seen: 1 },
      { tool: "host", step_id: "v2-surface", run_id: "r-same", ts: "2026-09-26T10:00:00.000Z", tools_registered: 9, native_seen: 7 },
    ]
    assert.equal(bootSnapshots(sameRun)[0].native_seen, 7, "a tie inside one run keeps the LAST write")
  }
  console.log("   OK (flat context items normalise; the report reaches tm_join; the seam is named honestly)")
}


console.log("13. the host's own sub-agents are collectable (decision 4, 2026-09-26)")
{
  const { hostChildIdOf, pendingDispatchOf, hostChildIsOpen } = await import("./dist/host/v2-subagent.js")
  const { hostChildRecord, renderChildLine: joinLine } = await import("./dist/tm/dispatch.js")
  // (a) the two readers, against the shapes the user's own desktop session exported
  //     (e-f.json: `subagent` ack + `<subagent …>` injection).
  assert.equal(
    hostChildIdOf({ metadata: { sessionID: "ses_child1", status: "running", truncated: false } }),
    "ses_child1",
    "the ack's metadata.sessionID is the child's id — measured, not guessed",
  )
  assert.equal(
    hostChildIdOf({ content: [{ type: "text", text: "The subagent is working in the background (sessionID: ses_child2). You will be notified automatically when it finishes." }] }),
    "ses_child2",
    "the ack sentence is a second source, because no field shape is promised across host versions",
  )
  assert.equal(
    hostChildIdOf({ content: [{ type: "text", text: "PROBE-OK" }], metadata: { sessionID: "ses_sync", status: "completed" } }),
    "ses_sync",
    "a synchronous child DOES carry an id (the host always sets {sessionID,status}) — what makes it un-collectable is status, not a missing id",
  )
  assert.equal(hostChildIsOpen({ metadata: { sessionID: "ses_sync", status: "completed" } }), false, "and `completed` is what stops it being registered")
  assert.equal(hostChildIsOpen({ metadata: { sessionID: "ses_open", status: "running" } }), true, "`running` is the open case")
  const pend = pendingDispatchOf({ agent: "Architect", background: true, description: "注入形状取证", prompt: "只回一句 SECRET-PROMPT" })
  assert.equal(pend.agent, "architect", "the dispatched role is lower-cased onto the row, as the registry keys it")
  assert.equal(pend.label, "注入形状取证", "the description is the task name the lead will read")
  assert.ok(!JSON.stringify(pend).includes("SECRET-PROMPT"), "the prompt is never carried — R6 binds a diagnostic as much as a guard")
  assert.equal(pendingDispatchOf({ prompt: "no agent named" }), null, "an input without a role is not a dispatch we can attribute")
  assert.equal(pendingDispatchOf("not-an-object"), null, "and a non-object input is left alone, never interpreted")
  assert.equal(
    hostChildRecord({ sessionID: "ses_a", parentSessionID: "ses_a", agent: "team", label: "x" }),
    null,
    "a child whose id equals the caller's is refused — it would make tm_join wait on its own session",
  )
  const row = hostChildRecord({ sessionID: "ses_b", parentSessionID: "ses_a", agent: " RESEARCHER ", label: "长".repeat(60) })
  assert.equal(row.agent, "researcher", "role normalised")
  assert.equal(row.label.length, 40, "label bounded")
  assert.equal(row.via, "host-injection", "the row carries WHERE it came from, so the reply contract can differ")
  // (b) end to end through the booted personality: the hooks v2.ts registered are the
  //     ones under test, so a wiring mistake cannot hide behind a passing unit check.
  const fire = (name, input) => fake.hook(`tool.${name}`).handlers.forEach((h) => h(input))
  fire("execute.before", {
    tool: "subagent",
    sessionID: CTX.sessionID,
    agent: "team",
    input: { agent: "architect", background: true, description: "取证", prompt: "只回一句 PROBE-OK" },
  })
  fire("execute.after", {
    tool: "subagent",
    sessionID: CTX.sessionID,
    agent: "team",
    result: {
      content: [{ type: "text", text: "The subagent is working in the background (sessionID: ses_hostkid1)." }],
      metadata: { sessionID: "ses_hostkid1", status: "running", truncated: false },
      output: "",
    },
  })
  const snapshot = textOf(await byName.tm_join.execute({}, CTX))
  assert.match(snapshot, /ses_hostkid1/, "tm_join now SEES the host's background child — before this it answered 没有待收集的派发 about work the user could watch on screen")
  assert.match(snapshot, /architect/, "and names the role it was dispatched for")
  assert.match(
    snapshot,
    /"取证"/,
    "the ack PAIRED with its dispatch: the label came from execute.before's `input`, not " +
      "from the generic fallback — a live 2.0.18 round caught this reading `args`, which the " +
      "host does not send, and registering every child unpaired",
  )
  assert.match(snapshot, /宿主 subagent 派发/, "the row says where the child came from, so the lead knows the body arrives another way")
  // A foreign session's dispatch is nobody's to register (#22).
  fire("execute.before", { tool: "subagent", sessionID: "ses_build1", agent: "build", args: { agent: "general", background: true, description: "别人的" } })
  fire("execute.after", { tool: "subagent", sessionID: "ses_build1", agent: "build", result: { metadata: { sessionID: "ses_buildkid", status: "running" } } })
  const again = textOf(await byName.tm_join.execute({}, CTX))
  assert.ok(!again.includes("ses_buildkid"), "a non-Team session's child is not entered into our registry")
  // (c1) the settle path the live round proved was missing: no child `session.idle`
  //      reaches a plugin, and the parent is busy, so the host's own completion envelope
  //      is the only observation available mid-turn.
  const { completionFromText } = await import("./dist/host/v2-subagent.js")
  assert.deepEqual(
    completionFromText('<subagent sessionID="ses_hostkid1" state="completed" description="取证">\nPROBE-OK\n</subagent>'),
    { sessionID: "ses_hostkid1", state: "completed" },
    "the v2 envelope is recognised, with the attributes in the order 2.0.18 writes them",
  )
  assert.deepEqual(
    completionFromText('<task id="ses_old" state="completed">x</task>'),
    { sessionID: "ses_old", state: "completed" },
    "and v1's spelling too, because a reloaded plugin can serve a session with either history",
  )
  assert.equal(completionFromText("the word subagent appears in this prose, no envelope"), null, "prose mentioning the tool is not a completion")
  // Round 6 measured that `session.prompt` fires 0 times and `session.model.request`
  // carries no messages, so the scan had to move to `session.context` — the seam whose
  // `messages` the probe counts. The payload also has to satisfy the request layer, which
  // registers on the same hook, so the other fields are present and empty.
  fake.hook("session.context").handlers.forEach((h) =>
    h({
      sessionID: CTX.sessionID,
      agent: "team",
      tools: {},
      system: [],
      options: {},
      model: { providerID: "p", modelID: "m" },
      messages: [{ role: "user", parts: [{ type: "text", text: '<subagent sessionID="ses_hostkid1" state="completed">PROBE-OK</subagent>' }] }],
    }),
  )
  const settledRow = textOf(await byName.tm_join.execute({}, CTX))
  assert.match(settledRow, /ses_hostkid1/, "the child is still listed after settling")
  assert.ok(!/ses_hostkid1[^\n]*运行中/.test(settledRow), "and it is no longer 运行中 — the injection settled it (the live round left it running forever)")
  assert.match(settledRow, /已完成/, "with the completed tag, from the host's own assertion")
  // (c) settle provenance: an event we measured is not the same claim as an inference,
  //     and the row must not be able to say the first while holding the second.
  assert.match(joinLine({ ...row, state: "idle", via: "host-injection", settleSource: "parent-idle" }, 5000), /推定已结算/, "a presumption is printed as one")
  assert.ok(!/推定/.test(joinLine({ ...row, state: "idle", settleSource: "event" }, 5000)), "a child that reported its own idle is not labelled a guess")
  // (c2) the 2.0.28 completion spellings reach the SAME branches.  The feed
  //      forwards `session.execution.succeeded` / `.failed` / `.interrupted`
  //      (measured on 2.0.28), but a forwarded name with no branch in
  //      `observeEvent` is a silent no-op — settle detection stayed broken while
  //      `event_forwarded` climbed.  This block goes RED before the mapping: the
  //      child stays 运行中 (state "running") for all three spellings.
  {
    const { buildDispatchTools } = await import("./dist/tm/dispatch.js")
    const pipes = { store: { appendTrajectory: () => {} }, nextStepId: () => "sEv", govern: (_s, _t, c) => c }
    const reg = buildDispatchTools({ client: null, pipelines: pipes })
    const recOf = (sid) => reg.children().find((c) => c.sessionID === sid)
    reg.register({ sessionID: "ses_ev_ok", parentSessionID: "ses_leadE", agent: "architect", label: "a" })
    reg.observeEvent({ type: "session.execution.succeeded", properties: { sessionID: "ses_ev_ok" } })
    assert.equal(recOf("ses_ev_ok")?.state, "idle", "session.execution.succeeded settles like session.idle (before the mapping it stayed 运行中)")
    reg.register({ sessionID: "ses_ev_int", parentSessionID: "ses_leadE", agent: "tester", label: "b" })
    reg.observeEvent({ type: "session.execution.interrupted", properties: { sessionID: "ses_ev_int" } })
    assert.equal(recOf("ses_ev_int")?.state, "idle", "an interrupted execution is a settled one, not a running one")
    reg.register({ sessionID: "ses_ev_bad", parentSessionID: "ses_leadE", agent: "reviewer", label: "c" })
    reg.observeEvent({ type: "session.execution.failed", properties: { sessionID: "ses_ev_bad", error: { message: "boom" } } })
    assert.equal(recOf("ses_ev_bad")?.state, "error", "session.execution.failed takes the error branch, not the settle one")
    assert.match(String(recOf("ses_ev_bad")?.error ?? ""), /boom/, "and carries the host's error text")
  }
  const dsrc = fs.readFileSync(fileURLToPath(new URL("./dist/tm/dispatch.js", import.meta.url)), "utf8")
  // The old line read 正文不经本工具 — a claim about the host that turned out to be false
  // (group 12). What the tool may say now is narrower: which seam answered, and which one
  // failed when none did.
  assert.match(dsrc, /正文来源=/, "a delivered body credits the seam that answered")
  assert.match(dsrc, /没有读到它的正文/, "and a missing one says it could not read it, without claiming the host cannot")
  const audit = /log\(\{ step_id: "join", event: "host_subagent"[^)]*\)/.exec(dsrc)?.[0] ?? ""
  assert.ok(audit.length > 0, "the host-child registration writes its audit line")
  assert.ok(!audit.includes("label"), "the audit line carries ids and role only — the description is model-authored text (R6)")
  // And the counter has to be VISIBLE, or "we registered them" is unfalsifiable again.
  const ssrc = fs.readFileSync(fileURLToPath(new URL("./dist/tm/stats.js", import.meta.url)), "utf8")
  assert.match(ssrc, /host_children_registered/, "tm_stats renders the registration count")
  assert.match(ssrc, /这一轮没有后台子代理/, "and it says out loud that seen>0 with registered=0 is the gap, not an empty round")
  // (d) the two snapshot-cap defects the user's real-task log exposed: the host writes
  //     refs as `@e8 [link]`, which the old pattern did not recognise at all, and a
  //     single-line JSON snapshot used to be capped down to NOTHING.
  const { capKeepingAddressing } = await import("./dist/tm/preview.js")
  const hostSnapshot = Array.from({ length: 300 }, (_, i) =>
    i % 7 ? `  [generic] "static text ${i}"` : ` @e${i} [link] "clickable ${i}"`).join(String.fromCharCode(10))
  const keptRefs = capKeepingAddressing(hostSnapshot, 400)
  assert.match(keptRefs.text, /@e\d+ \[link\]/, "the host's @eN refs survive the cap — they are the next click's arguments")
  assert.ok(keptRefs.kept < keptRefs.total, "and the static text is what paid for them")
  const oneLine = JSON.stringify({ tab: { id: "tab_x" }, content: "很长的静态文本 ".repeat(3000), truncated: true })
  const fell = capKeepingAddressing(oneLine, 1200)
  assert.ok(fell.text.length > 0 && fell.fellBack, "a one-line payload is never capped to an empty string — that is a blank page the model reports as 该网站没有内容")
  assert.ok(/截断/.test(fell.text), "and the head cut says so inside the text")
  // (e) the report cap dropped prose BULLETS, which is where tm_stats writes its facts —
  //     round 8 searched the rendered output for 「完成注入监听」 and found nothing, while
  //     the trajectory row carrying it existed the whole time.
  const { capKeepingTables } = await import("./dist/tm/preview.js")
  const report = ["## 启动与人格",
    "- `v2-surface` · 完成注入监听：session.context 触发 10 次 → 结算 1 个",
    "",
    ...Array.from({ length: 60 }, (_, i) => `段落散文 ${i}：这一大段解释性文字在预算紧张时可以丢掉，它不承载事实。`),
    "### 指标", "| 项 | 值 |", "|---|---|", "| 调用 | 42 |"].join(String.fromCharCode(10))
  const capped = capKeepingTables(report, 220)
  assert.match(capped.text, /完成注入监听/, "a fact bullet survives the report cap")
  assert.match(capped.text, /\| 调用 \| 42 \|/, "the table survives")
  assert.ok(!/段落散文 5：/.test(capped.text), "and it is the paragraph prose that pays")
  // (f) THE 2.4.4 REGRESSION, end to end through the hooks the personality actually
  //     registered. Host 2.4.4 injects `<background-result kind="subagent" …>` instead of
  //     `<subagent …>`; the two matchers that each knew only the old spellings left
  //     `completion_envelopes:0 / completion_settled:0` beside a child that had already
  //     finished, i.e. tm_join reported a settled sub-agent as 运行中 forever. This block is
  //     the symptom-layer check for that claim: real hooks, real row, real verdict.
  {
    const fire244 = (name, input) => fake.hook(`tool.${name}`).handlers.forEach((h) => h(input))
    fire244("execute.before", {
      tool: "subagent",
      sessionID: CTX.sessionID,
      agent: "team",
      input: { agent: "tester", background: true, description: "2.4.4 信封结算", prompt: "只回一句 PROBE-244" },
    })
    fire244("execute.after", {
      tool: "subagent",
      sessionID: CTX.sessionID,
      agent: "team",
      result: {
        content: [{ type: "text", text: "The subagent is working in the background (sessionID: ses_host244)." }],
        metadata: { sessionID: "ses_host244", status: "running", truncated: false },
        output: "",
      },
    })
    const mid = textOf(await byName.tm_join.execute({}, CTX))
    assert.match(mid, /ses_host244[^\n]*运行中/, "the child starts out 运行中 (the row exists before any envelope)")
    // the host's own completion injection, in the 2.4.4 spelling, riding the 2.0.20 message
    // shape (`{role, content[]}`) — so this leg pins the tag fix and the normaliser at once.
    fake.hook("session.context").handlers.forEach((h) =>
      h({
        sessionID: CTX.sessionID,
        agent: "team",
        tools: {},
        system: [],
        options: {},
        model: { providerID: "p", modelID: "m" },
        messages: [
          {
            role: "user",
            content: [
              {
                type: "text",
                // synthetic:true is the host's own injection marker (task-offload's three
                // locks); the fixture carries it so the rule holds when the scanner starts
                // honouring the flag too.
                synthetic: true,
                text: '<background-result kind="subagent" sessionID="ses_host244" state="completed" description="2.4.4 信封结算">STATUS: done\\nEVIDENCE: PROBE-244</background-result>',
              },
            ],
          },
        ],
      }),
    )
    const after244 = textOf(await byName.tm_join.execute({}, CTX))
    assert.match(after244, /ses_host244/, "the row is still listed after settling")
    assert.ok(!/ses_host244[^\n]*运行中/.test(after244), "and it is NO LONGER 运行中 — the 2.4.4 tag settled it (the bug this fix exists for)")
    assert.match(after244, /ses_host244[^\n]*已完成/, "with the completed tag, from the host's own assertion")
    assert.match(after244, /2\.4\.4 信封结算/, "the label came from the envelope's own description, not from the generic fallback")
    assert.deepEqual(
      completionFromText('<background-result kind="subagent" sessionID="ses_host244" state="completed" description="x">B</background-result>'),
      { sessionID: "ses_host244", state: "completed" },
      "and the pure reader behind that wiring recognises the same string (the failure was in the reader, so the reader is pinned too)",
    )
  }
  console.log("   OK (measured ack shape → registry row → tm_join, Team-scoped, provenance-labelled, 2.4.4 background-result settles through the wired hooks)")
}

console.log("14. the lead can STOP a background child — five verdicts, not one success word (#33)")
{
  const { cancelOutcomeOf, cancelVerdictLine, cancelOutcomeParts, cancelOutcomeLabel } =
    await import("./dist/tm/dispatch.js")

  // (a) the pure reader: the host's own contract is "interrupted=true when an active
  //     execution was interrupted and FALSE for the idle no-op", so `false` is a real
  //     answer and NOT a failure. Five outcomes must stay five.
  assert.equal(cancelOutcomeOf({ data: { outcome: "stopped" } }).outcome, "stopped", "stopped rides the adapter envelope")
  assert.equal(cancelOutcomeOf({ data: { outcome: "idle" } }).outcome, "idle", "the idle no-op keeps its own verdict")
  assert.equal(cancelOutcomeOf({ data: { outcome: "unknown" } }).outcome, "unknown", "no boolean = unconfirmed, not stopped")
  assert.equal(cancelOutcomeOf({ data: { outcome: "no-seam" } }).outcome, "no-seam", "a host with no interrupt says so")
  assert.equal(cancelOutcomeOf({ ok: false, message: "boom" }).outcome, "threw", "a host refusal is its own outcome")
  assert.equal(cancelOutcomeOf({ data: { outcome: "weird" } }).outcome, "unknown", "an unrecognisable result is NOT read as a stop")
  assert.equal(cancelOutcomeOf(null).outcome, "threw", "an empty client result is a failure, not a silence")
  // Each verdict says something different, and none of them says 已停止 for a case nobody
  // observed — the shape goal #6 refuses.
  assert.match(cancelVerdictLine("idle"), /没有活动执行/, "idle names the host's no-op")
  assert.match(cancelVerdictLine("unknown"), /我不知道/, "unconfirmed admits it")
  assert.ok(!/已停止/.test(["stopped", "idle", "unknown", "no-seam", "threw"].map((o) => cancelVerdictLine(o)).join("|")), "no collapse into one success word")
  assert.equal(cancelOutcomeParts({ idle: 2, stopped: 1 }).join(" "), `1 ${cancelOutcomeLabel("stopped")} 2 ${cancelOutcomeLabel("idle")}`, "counted per outcome, fixed order")
  assert.deepEqual(cancelOutcomeParts({}), [], "an absent outcome prints nothing rather than 0")

  // (b) the seam end to end on a booted personality: a registered host child, then
  //     tm_join { cancel: true } reaches ctx.session.interrupt with THAT child's id.
  //     This is the whole user complaint — before #33 the bridge wrapped `abort` for
  //     nothing, so on 2.x cancel:true could not stop a child at all.
  const bootStop = async (stop, name) => {
    const fakeT = makeFakeCtx({
      directory: workspace(name),
      agents: allAgents,
      sessionData: {
        sessions: { ses_kidS: { parentID: "ses_leadS", agent: "tester" } },
        messages: { ses_kidS: [{ id: "m1", time: { created: 1 }, type: "text", text: "STATUS: 半成品" }] },
        stop,
      },
    })
    const boot = await withCapturedConsole(() => plugin.setup(fakeT.ctx))
    const by = Object.fromEntries(fakeT.tools.list().map((t) => [t.id ?? t.name, t]))
    const CTXT = { sessionID: "ses_leadS", agent: "team", messageID: "msg_s", id: "call_s" }
    const fire = (which, input) => fakeT.hook(`tool.execute.${which}`).handlers.forEach((h) => h(input))
    fire("before", { tool: "subagent", sessionID: "ses_leadS", agent: "team", input: { agent: "tester", background: true, description: "跑飞的用例", prompt: "P" } })
    fire("after", {
      tool: "subagent", sessionID: "ses_leadS", agent: "team",
      result: { content: [{ type: "text", text: "The subagent is working in the background (sessionID: ses_kidS)." }], metadata: { sessionID: "ses_kidS", status: "running" }, output: "" },
    })
    return { by, CTXT, boot, fakeT }
  }

  {
    const { by, CTXT, boot, fakeT } = await bootStop({ interrupted: true }, "stop-confirmed")
    const out = textOf(await by.tm_join.execute({ cancel: true }, CTXT))
    assert.deepEqual(fakeT.stopCalls, [{ sessionID: "ses_kidS" }], "the stop reached the host with the CHILD's id, not the lead's")
    assert.match(out, /已由宿主中断/, "and the row carries the confirmed verdict")
    assert.match(out, /1 已由宿主中断/, "counted in the summary")
    assert.ok(!/宿主无 abort 接口/.test(out), "the old sentence — true for a whole release — is no longer the answer on a host that DOES give interrupt")
    await boot.value()
  }
  {
    // The idle no-op must not be reported as a stop, and must not be reported as a
    // failure either. It means our registry row was stale.
    const { by, CTXT, boot, fakeT } = await bootStop({ interrupted: false }, "stop-idle")
    const out = textOf(await by.tm_join.execute({ cancel: true }, CTXT))
    assert.equal(fakeT.stopCalls.length, 1, "one attempt")
    assert.match(out, /没有活动执行/, "the host's no-op is said as a no-op")
    assert.match(out, /1 空闲未中断/, "and counted as its own outcome")
    assert.ok(!/aborted on request/.test(out), "a no-op is never laundered into v1's confirmed wording")
    await boot.value()
  }
  {
    const { by, CTXT, boot } = await bootStop({ status: "running" }, "stop-no-boolean")
    const out = textOf(await by.tm_join.execute({ cancel: true }, CTXT))
    assert.match(out, /没有给出 interrupted 布尔|未确认/, "a call that returned no boolean is UNCONFIRMED")
    assert.match(out, /1 未确认/, "…and lands in its own tally")
    await boot.value()
  }
  {
    const { by, CTXT, boot } = await bootStop(new Error("SessionNotFoundError"), "stop-throws")
    const out = textOf(await by.tm_join.execute({ cancel: true }, CTXT))
    assert.match(out, /中断被宿主拒绝|被宿主拒绝/, "a host refusal is named as one")
    assert.match(out, /SessionNotFoundError/, "…with the host's own reason, not a bare 失败")
    await boot.value()
  }
  {
    // A host whose ctx has no `interrupt` at all: the refusal must name the MISSING SEAM,
    // which is the rule AGENTS.md records for the adoption path too.
    const { by, CTXT, boot } = await bootStop(null, "stop-no-seam")
    const out = textOf(await by.tm_join.execute({ cancel: true }, CTXT))
    assert.match(out, /没给中断子会话的缝|无中断缝/, "no seam is said as no seam")
    await boot.value()
  }

  // (c) v1's path is untouched. `src/host/v1.ts` is FROZEN and its shipped test pins the
  //     exact wording, so a client that exposes `abort` must still be routed there — the
  //     new `interrupt` branch is a FALLBACK, never a replacement. Order is the invariant.
  {
    const { createTmTools } = await import("./dist/tm/index.js")
    const abortCalls = []
    let interruptReached = 0
    const rt = await createTmTools({
      directory: workspace("stop-v1-frozen"),
      project: "",
      $: undefined,
      client: {
        session: {
          messages: async () => ({ data: [] }),
          status: async () => ({ data: { ses_old: { type: "busy" } } }),
          abort: async function (o) { abortCalls.push(o); return { ok: true, data: {} } },
          interrupt: async () => { interruptReached++; return { data: { outcome: "stopped" } } },
        },
      },
    })
    rt.registerHostChild({ sessionID: "ses_old", parentSessionID: "ses_v1", agent: "tester", label: "遗留" })
    // Read the RAW v1 result shape here, not the v2 one: this leg deliberately bypasses
    // `bindV2Tool`, because what it pins is the branch the tool itself takes, and wrapping
    // it in the v2 translation would test the translation instead.
    const raw = await rt.tools.tm_join.execute({ cancel: true }, { agent: "team", sessionID: "ses_v1" })
    const out = String(raw?.output ?? "") + String(raw?.content ?? "")
    assert.deepEqual(abortCalls, [{ path: { id: "ses_old" } }], "an abort-capable client still goes through client.session.abort")
    assert.equal(interruptReached, 0, "and never reaches the v2 interrupt branch — the ORDER is the frozen-personality guard")
    assert.match(out, /aborted on request/, "with its byte-exact shipped wording")
    await rt.dispose()
  }

  // (d) the claim is falsifiable after the fact: the counters ride the trajectory, and the
  //     capability matrix has a row for the stop seam. Without these, "v2 can cancel" would
  //     be a sentence in a README rather than something tm_stats can be checked against.
  const v2src = fs.readFileSync(fileURLToPath(new URL("./dist/host/v2.js", import.meta.url)), "utf8")
  assert.match(v2src, /stop_confirmed/, "teardown records the confirmed count")
  assert.match(v2src, /stop_refused/, "…and the idle no-op separately")
  const capsrc = fs.readFileSync(fileURLToPath(new URL("./dist/host/v2-capabilities.js", import.meta.url)), "utf8")
  assert.match(capsrc, /ctx\.session\.interrupt/, "the capability matrix carries the stop seam as a row")
  assert.match(capsrc, /idle no-op/, "…and says what the host's false means")
  // tm_stats must be able to ANSWER "can the lead kill a child?" after the fact. A claim
  // with no readback path is the same defect as a lie (goal #6), and the zero case has to
  // say "nobody tried" rather than read as a broken host.
  const ssrc = fs.readFileSync(fileURLToPath(new URL("./dist/tm/stats.js", import.meta.url)), "utf8")
  assert.match(ssrc, /stop_tried/, "tm_stats renders the stop attempt count")
  assert.match(ssrc, /stop_refused/, "…with the idle no-op kept separate from a real stop")
  assert.match(ssrc, /没人用过 cancel:true/, "…and an untested seam says so instead of implying a defect")
  console.log("   OK (stop reaches the host; five verdicts stay distinct; v1 byte-exact; counters printed)")
}

console.log("15. the 2.0.20 message shape is normalised AT the seam — a real body, or the shape that says why not (A1, 2026-09-30)")
{
  const { normaliseContextMessages, contextShapeEvidence } = await import("./dist/host/v2-session-client.js")
  const { lastAssistantMessage } = await import("./dist/tm/dispatch.js")

  // (a) What the name-level probe recorded on 2.0.20 (`{keys:["content","id","metadata",
  //     "role"], content:["array(1)"]}`) and what the published `Session.Message.Info`
  //     contract describes: a MESSAGE whose body is `content: (Text|Reasoning|Tool)[]` and
  //     whose kind is on `role`. The previous normaliser passed such an item through as
  //     "already message-shaped", `lastAssistantMessage` then found no `parts` and no
  //     `text`, and the seam ANSWERED while the body was dropped — which is the live
  //     symptom: `child_body_missing … via="ctx.session.context"`, and 正文来源= printed
  //     for nobody, today not once.
  const v2020 = [
    { id: "msg_u1", role: "user", metadata: {}, content: [{ type: "text", text: "简报：A1-BRIEF-SECRET" }] },
    {
      id: "msg_a1",
      role: "assistant",
      metadata: {},
      content: [
        { type: "reasoning", text: "A1-THINKING" },
        { type: "text", text: "STATUS: A1-DELIVERED" },
        { type: "tool", id: "t1", name: "shell", executed: true },
        { type: "text", text: "CHANGES: 两处" },
      ],
    },
  ]
  const norm = normaliseContextMessages(v2020)
  assert.equal(norm[0].info.role, "user", "the kind on `role` becomes the role")
  assert.equal(norm[1].info.role, "assistant", "for every item, not only the answer")
  assert.equal(norm[1].parts, v2020[1].content, "only the bag is renamed — the host's own part array, element for element")
  assert.equal(norm[1].info.time, undefined, "2.0.20's ctx carries no `time`, and none is invented (that field IS the settle verdict)")
  assert.equal(
    lastAssistantMessage(v2020).text,
    "",
    "the RAW shape is still nothing downstream: the fix lives at the seam that knows it, not as a second guess in the collect path",
  )
  assert.equal(
    lastAssistantMessage(norm).text,
    "STATUS: A1-DELIVERED\nCHANGES: 两处",
    "the text parts are joined in order, and reasoning/tool parts are never counted as the reply",
  )
  assert.equal(lastAssistantMessage(norm).completedAt, undefined, "a body with no completion time settles nothing on its own")

  // The documented discriminator (`type`) reads the same way.
  const docShape = [{ id: "msg_d", type: "assistant", content: [{ type: "text", text: "DOC-KIND-OK" }] }]
  assert.equal(lastAssistantMessage(normaliseContextMessages(docShape)).text, "DOC-KIND-OK", "the OpenAPI spelling (kind on `type`) reads identically")
  const trailingUser = [
    { id: "a", role: "assistant", content: [{ type: "text", text: "THE-ANSWER" }] },
    { id: "u", role: "user", content: [{ type: "text", text: "A-LATER-BRIEF" }] },
  ]
  assert.equal(lastAssistantMessage(normaliseContextMessages(trailingUser)).text, "THE-ANSWER", "a later user turn is skipped, never delivered as the child's report")

  // INVERTED 2026-09-30 (correctness recheck, Major #2). The old pair of assertions pinned
  // the FALSE behaviour — "a kind nobody recognises is left unset instead of guessed" +
  // "an unset kind is still a candidate turn". Downstream skips on `role && role !==
  // "assistant"`, so an UNSET role WAS an assistant candidate: leaving it empty was
  // guessing "assistant" in other words, and a host that spelled the discriminator a
  // value outside MESSAGE_KINDS would have had its item delivered as the child's report
  // while the comment promised the opposite. The seam now carries the raw value
  // (lower-cased) so the skip is real. Only an item with NO discriminator on either
  // field stays unset — that is v1's bare Part[] rule, and it stays readable.
  const kindless = [{ id: "x", content: [{ type: "text", text: "KINDLESS" }] }]
  assert.equal(normaliseContextMessages(kindless)[0].info.role, undefined, "no discriminator on either field leaves the role unset (bare Part[] case)")
  assert.equal(lastAssistantMessage(normaliseContextMessages(kindless)).text, "KINDLESS", "a bare item is still readable as a candidate — v1's list follows the same rule")
  const unknownRole = [{ id: "k", role: "Task", content: [{ type: "text", text: "NOT-A-REPORT" }] }]
  assert.equal(normaliseContextMessages(unknownRole)[0].info.role, "task", "a present-but-unknown kind carries the host's raw value, lower-cased")
  assert.equal(lastAssistantMessage(normaliseContextMessages(unknownRole)).text, "", "counter-example: an unknown-kind item is NOT delivered as the body")
  const unknownType = [{ id: "k2", type: "mystery", content: [{ type: "text", text: "ALSO-NOT-A-REPORT" }] }]
  assert.equal(lastAssistantMessage(normaliseContextMessages(unknownType)).text, "", "the same through the documented `type` discriminator")

  // MINOR #3: a PART item that carries its own `content` bag is not a message. Renaming
  // the bag would have made it an unroled assistant candidate — a TOOL OUTPUT delivered
  // as the reply — so the item passes through untouched and stays unread as a body.
  const partItem = [{ id: "p", type: "tool", content: [{ type: "text", text: "TOOL-OUTPUT" }] }]
  assert.equal(normaliseContextMessages(partItem)[0], partItem[0], "a role-less item whose `type` is a part kind gets no message-level conversion")
  assert.equal(lastAssistantMessage(normaliseContextMessages(partItem)).text, "", "and its tool output is never the child's report")

  // `time` is COPIED when the host wrote it (the contract's Assistant.time), never inferred.
  const timed = [{ role: "assistant", time: { created: 5, completed: 9 }, content: [{ type: "text", text: "TIMED" }] }]
  assert.equal(lastAssistantMessage(normaliseContextMessages(timed)).completedAt, 9, "a `time.completed` the host really wrote is carried through")
  const halfTimed = [{ role: "assistant", time: { created: 5 }, content: [{ type: "text", text: "HALF" }] }]
  assert.equal(lastAssistantMessage(normaliseContextMessages(halfTimed)).completedAt, undefined, "and `created` alone settles nothing")

  // (b) the shape report — names and counts only, never a value (the R6 口径 binds a
  //     diagnostic), and the thing that keeps `child_body_missing` falsifiable.
  const emptyContent = contextShapeEvidence([{ id: "m", role: "assistant", metadata: {}, content: [] }])
  assert.match(emptyContent, /items=1/, "one item, said as a count")
  assert.match(emptyContent, /content=0/, "an empty content bag says the bag was empty")
  assert.match(emptyContent, /keys=\[id\+role\+metadata\+content\]/, "with the key NAMES it saw")
  const noText = contextShapeEvidence([{ id: "m", role: "assistant", content: [{ type: "tool", id: "t", name: "shell", executed: true }] }])
  assert.match(noText, /kinds=\[tool\] text=0/, "a tool-only assistant turn is reported as zero text parts, not as a reply")
  assert.equal(contextShapeEvidence([]), "items=0", "an empty list is its own answer")
  assert.equal(contextShapeEvidence(undefined), "no-list", "and no list at all is a different one")
  const withText = contextShapeEvidence([{ id: "m", role: "assistant", content: [{ type: "text", text: "A1-DELIVERED" }] }])
  assert.match(withText, /text=1/, "a readable part is counted")
  assert.ok(!withText.includes("A1-DELIVERED"), "and the evidence never carries the body — counts and names only")

  // (c) end to end through a booted personality whose ctx really answers with the 2.0.20
  //     shape, and through the REAL trajectory file, so both the user-visible sentence and
  //     the audit row are checked — not just the pure function.
  const tjRoot = mktmp("a1-trajectory")
  writeCfg({ trajectoryDir: tjRoot })
  const fakeC = makeFakeCtx({
    directory: workspace("a1-2020"),
    agents: allAgents,
    sessionData: {
      sessions: {
        ses_kidOK: { parentID: "ses_leadC", agent: "implementer" },
        ses_kidEMPTY: { parentID: "ses_leadC", agent: "reviewer" },
      },
      messages: {
        ses_kidOK: v2020,
        ses_kidEMPTY: [{ id: "msg_e", role: "assistant", metadata: {}, content: [] }],
      },
    },
  })
  const bootC = await withCapturedConsole(() => plugin.setup(fakeC.ctx))
  try {
    const byC = Object.fromEntries(fakeC.tools.list().map((t) => [t.id ?? t.name, t]))
    const CTXC = { sessionID: "ses_leadC", agent: "team", messageID: "msg_c", id: "call_c" }
    const fireC = (name, input) => fakeC.hook(`tool.${name}`).handlers.forEach((h) => h(input))
    const dispatchChild = (kid, role, label) => {
      fireC("execute.before", {
        tool: "subagent", sessionID: "ses_leadC", agent: "team",
        input: { agent: role, background: true, description: label, prompt: "只回一句" },
      })
      fireC("execute.after", {
        tool: "subagent", sessionID: "ses_leadC", agent: "team",
        result: {
          content: [{ type: "text", text: `The subagent is working in the background (sessionID: ${kid}).` }],
          metadata: { sessionID: kid, status: "running", truncated: false },
          output: "",
        },
      })
    }
    dispatchChild("ses_kidOK", "implementer", "A1 正文")
    dispatchChild("ses_kidEMPTY", "reviewer", "A1 空正文")
    // The host's own completion envelopes settle them (2.0.20's ctx gives no `time`, so the
    // body cannot be the settle source and is not claimed as one).
    fakeC.hook("session.context").handlers.forEach((h) =>
      h({
        sessionID: "ses_leadC", agent: "team", tools: {}, system: [], options: {},
        model: { providerID: "p", modelID: "m" },
        messages: [{
          role: "user",
          parts: [
            { type: "text", synthetic: true, text: '<subagent sessionID="ses_kidOK" state="completed" description="A1 正文">INJECTED-OK</subagent>' },
            { type: "text", synthetic: true, text: '<subagent sessionID="ses_kidEMPTY" state="completed" description="A1 空正文">INJECTED-EMPTY</subagent>' },
          ],
        }],
      }),
    )
    const joinC = textOf(await byC.tm_join.execute({ ids: ["ses_kidOK", "ses_kidEMPTY"] }, CTXC))
    assert.ok(joinC.includes("STATUS: A1-DELIVERED"), "tm_join delivers a 2.0.20 child's own report: " + joinC.replace(/\n/g, " | ").slice(0, 300))
    assert.ok(joinC.includes("CHANGES: 两处"), "every text part of it, in order")
    assert.match(joinC, /正文来源=ctx\.session\.context/, "the sentence that never printed on 2.0.20 now does, and credits the seam that answered")
    assert.ok(!joinC.includes("A1-BRIEF-SECRET"), "the child's brief is not dragged into the parent's context")
    assert.ok(!joinC.includes("A1-THINKING"), "reasoning parts are never delivered as the reply")
    const blockOf = (sid) =>
      joinC.split(/(?=^--- )/m).filter((b) => b.startsWith("--- ")).find((b) => b.includes(`(${sid})`)) ?? ""
    const okBlock = blockOf("ses_kidOK")
    assert.ok(okBlock.includes("正文来源=ctx.session.context"), "the seam is credited ON the block that carries the body: " + okBlock.replace(/\n/g, " | ").slice(0, 200))
    const emptyBlock = blockOf("ses_kidEMPTY")
    assert.ok(emptyBlock.length > 0, "the empty child is still listed")
    assert.ok(emptyBlock.includes("没有读到它的正文"), "and its block says the body could not be read: " + emptyBlock.replace(/\n/g, " | ").slice(0, 240))
    assert.ok(!emptyBlock.includes("正文来源="), "while the success sentence is NOT printed for it — normalisation may not launder a miss into a read")

    const rows = fs
      .readdirSync(path.join(tjRoot, "runs"))
      .flatMap((run) =>
        fs
          .readFileSync(path.join(tjRoot, "runs", run, "steps.jsonl"), "utf8")
          .split(/\r?\n/)
          .filter(Boolean)
          .map((l) => {
            try {
              return JSON.parse(l)
            } catch {
              return null
            }
          })
          .filter(Boolean),
      )
    const bodyRows = rows.filter((e) => e.event === "child_body" || e.event === "child_body_missing")
    const okRow = bodyRows.find((e) => e.child === "ses_kidOK")
    const missRow = bodyRows.find((e) => e.child === "ses_kidEMPTY")
    assert.equal(okRow?.event, "child_body", "the trajectory records that a body was REALLY read, beside the seam name")
    assert.equal(okRow?.via, "ctx.session.context", "and which seam read it")
    assert.equal(missRow?.event, "child_body_missing", "the empty child keeps the missing row — the three conclusions stay distinguishable")
    assert.match(String(missRow?.shape), /content=0/, "with the SHAPE that says why: the seam answered, the bag was empty")
    assert.ok(!JSON.stringify(missRow).includes("A1-DELIVERED"), "no body text rides the audit row (R6)")
    await bootC.value()
  } finally {
    clearCfg()
  }
  console.log("   OK (2.0.20's content[]/role item reads as a body, credits its seam, and an empty one still says so with its shape)")
}

console.log("16. the role-visibility claim is per-id, and the context shape is readable (correctness recheck: Major #1 + Minor #4)")
{
  const { agentVisibilityLine } = await import("./dist/tm/stats.js")
  const six = "team,architect,researcher,reviewer,implementer,tester"
  // Major #1: "已装" is a per-id OBSERVATION. The cold 2.0.20 boot: the pre-merge editor
  // snapshot misses all six while the request has resolved only `team` — the old line
  // asserted 已装而看不见 for the WHOLE unseen list off that one id, writing up five
  // never-observed roles as a conclusion.
  const mixed = agentVisibilityLine({
    agents_editor_rounds: 1,
    agents_editor_unseen: six,
    agents_resolved_in_request: "team",
  })
  const segs = mixed.split("；")
  assert.equal(segs.length, 2, "two non-empty sets ⇒ two segments, one assertion strength each")
  const installed = segs.find((s) => s.includes("所以是已装而看不见"))
  const undecided = segs.find((s) => s.includes("本进程无法区分"))
  assert.ok(installed && installed.includes("team") && !installed.includes("architect"), "the 已装 segment names ONLY the id the host actually resolved")
  assert.ok(undecided && undecided.includes("architect") && undecided.includes("tester"), "the undecided segment carries the never-observed ids")
  assert.ok(!undecided.includes("所以是已装而看不见"), "and states no conclusion about them")
  assert.match(undecided, /该 id 出现在本行的 agents_resolved_in_request/, "the deciding criterion is named per id")
  // Single-set cases keep one strength each — the old sentences, scoped to their set.
  const allObserved = agentVisibilityLine({ agents_editor_rounds: 2, agents_editor_unseen: "team,reviewer", agents_resolved_in_request: "team,reviewer" })
  assert.ok(allObserved.includes("所以是已装而看不见") && !allObserved.includes("本进程无法区分"), "all observed ⇒ only the 已装 claim")
  const noneObserved = agentVisibilityLine({ agents_editor_rounds: 1, agents_editor_unseen: six, agents_resolved_in_request: "" })
  assert.ok(noneObserved.includes("本进程无法区分") && !noneObserved.includes("所以是已装而看不见"), "none observed ⇒ only the undecided claim")
  assert.ok(six.split(",").every((id) => noneObserved.includes(id)), "…and it still names every unseen id")
  assert.equal(
    agentVisibilityLine({ agents_missing: "team" }),
    "旧版行的 editor 未列角色：team（该字段记的是合并前的 editor 快照，不作为文件缺失的结论）",
    "the legacy-row wording is byte-exact",
  )
  // Minor #4: AGENTS.md promises a `child_body_missing` row can be checked against the
  // shape the seam saw — the counter row is what makes that claim readable in the
  // trajectory instead of write-only (names and counts only, R6 口径).
  const v2src16 = fs.readFileSync(fileURLToPath(new URL("./dist/host/v2.js", import.meta.url)), "utf8")
  assert.match(v2src16, /session_context_shape/, "observationCounters publishes the context shape")
  assert.match(v2src16, /report\.contextShape/, "…read off report.contextShape, with an explicit none case")
}
console.log("   OK (per-id strength, two segments never mixed; the shape claim has a readback)")
console.log("17. the lead can STEER a running child — three outcomes, parentage is a hard gate (steering, 2026-10-04)")
{
  const {
    steerOutcomeOf, steerVerdictLine, steerOutcomeParts, steerOutcomeLabel,
    unsendOutcomeOf, unsendVerdictLine, unsendOutcomeParts, parseUnsendArg, inboxItemLines,
  } = await import("./dist/tm/dispatch.js")

  // (a) the pure reader.  The host's contract is `Session.Inbox.Delivery = "steer" |
  //     "queue"` plus "Steering wakes session execution" — admitting the input is an
  //     observation only when the answer NAMES the inbox item, so `steered` without a
  //     `^msg_` id contradicts itself and the conservative reading wins.
  assert.equal(steerOutcomeOf({ data: { outcome: "steered", inboxID: "msg_a1", seam: "session.prompt" } }).outcome, "steered", "an answer that names the item is acceptance")
  assert.equal(steerOutcomeOf({ data: { outcome: "steered" } }).outcome, "not-steered", "a `steered` with no id is NOT a success — the seam may not launder its own contradiction")
  assert.equal(steerOutcomeOf({ data: { outcome: "steered", inboxID: "ses_wrong" } }).outcome, "not-steered", "and an id that is not ^msg_ shaped is not an inbox item")
  assert.equal(steerOutcomeOf({ data: { outcome: "not-steered", message: "宿主说 no" } }).outcome, "not-steered", "a refusal keeps its own verdict")
  assert.equal(steerOutcomeOf({ data: { outcome: "no-seam" } }).outcome, "no-seam", "a host with neither prompt nor synthetic says so")
  assert.equal(steerOutcomeOf({ data: { outcome: "weird" } }).outcome, "not-steered", "an unrecognisable result is NOT read as acceptance")
  assert.equal(steerOutcomeOf(null).outcome, "not-steered", "an empty client result is a failure, not a silence")
  const okLine = steerVerdictLine("steered", { inboxID: "msg_a1", seam: "session.prompt" })
  assert.match(okLine, /已受理/, "the success word exists for the one observed case")
  assert.match(okLine, /不等于子代理已经读到/, "and it still says the input is queued, not read")
  assert.ok(!/已送达/.test(okLine), "even the accepted case never claims delivery")
  assert.ok(!/已受理/.test(steerVerdictLine("not-steered", { note: "x" }) + steerVerdictLine("no-seam")), "no success word for an unobserved accept")
  assert.match(steerVerdictLine("no-seam"), /没给插话的缝/, "no seam is said as no seam")
  assert.equal(steerOutcomeParts({ "not-steered": 1, steered: 2 }).join(" "), `2 ${steerOutcomeLabel("steered")} 1 ${steerOutcomeLabel("not-steered")}`, "counted per outcome, fixed order")
  assert.deepEqual(steerOutcomeParts({}), [], "an absent outcome prints nothing rather than 0")

  // unsend: "Cancel an inbox item that has not yet been delivered. Unavailable items are a
  // no-op" — so an answer that names nothing may have cancelled nothing.
  assert.equal(unsendOutcomeOf({ data: { outcome: "cancelled", inboxID: "msg_a1" } }).outcome, "cancelled", "the host naming the item back is a withdrawal")
  assert.equal(unsendOutcomeOf({ data: { outcome: "cancelled" } }).outcome, "noop", "a cancel that names no item is not believed")
  assert.equal(unsendOutcomeOf({ data: { outcome: "noop" } }).outcome, "noop", "the documented no-op keeps its own verdict")
  assert.equal(unsendOutcomeOf({ data: { outcome: "no-seam" } }).outcome, "no-seam", "no cancel seam is its own answer")
  assert.equal(unsendOutcomeOf({ ok: false, message: "boom" }).outcome, "threw", "a host refusal is named as one")
  assert.equal(unsendOutcomeOf({ data: { outcome: "mystery" } }).outcome, "noop", "a shape we cannot read is NOT read as a withdrawal")
  assert.match(unsendVerdictLine("noop"), /no-op/, "and it quotes the host's own sentence")
  assert.ok(!/已撤回/.test([unsendVerdictLine("noop"), unsendVerdictLine("threw", { note: "x" }), unsendVerdictLine("no-seam")].join("|")), "three non-cancels, none of them a success word")
  assert.deepEqual(unsendOutcomeParts({}), [], "the unsend tally is as quiet as the steer one when nothing ran")

  // parseUnsendArg: three shapes accepted, none of them guessed.
  assert.deepEqual(parseUnsendArg({ sessionID: "ses_a", inboxID: "msg_b" }), { ok: true, sessionID: "ses_a", inboxID: "msg_b" }, "the object form")
  assert.deepEqual(parseUnsendArg('{"sessionID":"ses_a","inboxID":"msg_b"}'), { ok: true, sessionID: "ses_a", inboxID: "msg_b" }, "the JSON-string form models actually send")
  assert.deepEqual(parseUnsendArg("ses_a|msg_b"), { ok: true, sessionID: "ses_a", inboxID: "msg_b" }, "the compact form")
  assert.equal(parseUnsendArg({ sessionID: "ses_a" }).ok, false, "a missing inboxID is an error, not a default")
  assert.match(parseUnsendArg({ sessionID: "ses_a", inboxID: "notmsg" }).error, /\^msg_/u, "and the refusal names the documented pattern")
  assert.equal(parseUnsendArg("{oops").ok, false, "unparseable JSON is refused before anything is sent")

  // inboxItemLines: ids and shape only — the body of an inbox item never enters the parent.
  const bodyText = "INBOX-BODY-MUST-NOT-LEAK"
  const listed = inboxItemLines([
    { id: "msg_u1", role: "user", delivery: "steer", text: bodyText },
    { id: "msg_u2", kind: "synthetic", delivery: "queue" },
    { id: "ses_not_an_inbox_id", text: "NOPE" },
  ])
  assert.equal(listed.lines.length, 2, "only ^msg_ items are listed")
  assert.equal(listed.skipped, 1, "and the one we could not recognise is counted, not silently dropped")
  assert.ok(listed.lines.join("\n").includes("delivery=steer"), "the delivery mode is reported — it is the thing steer/queue decides")
  assert.ok(listed.lines.join("\n").includes(`textlen=${bodyText.length}`), "a LENGTH is reported")
  assert.ok(!listed.lines.join("\n").includes("INBOX-BODY-MUST-NOT-LEAK"), "never the body (R6 binds a read-back too)")

  // (b) end to end on a booted personality: a registered host child, then tm_join { steer }
  //     reaches ctx.session.prompt with THAT child's id.
  const bootSteer = async (name, extra) => {
    const fakeT = makeFakeCtx({
      directory: workspace(name),
      agents: allAgents,
      sessionData: {
        sessions: {
          ses_kidW: { parentID: "ses_leadW", agent: "implementer" },
          ses_foreign: { parentID: "ses_somebody_elses_session", agent: "tester" },
          ses_orphan: { agent: "tester" },
        },
        messages: { ses_kidW: [{ id: "m1", time: { created: 1 }, type: "text", text: "STATUS: 还在跑" }] },
        ...extra,
      },
    })
    const boot = await withCapturedConsole(() => plugin.setup(fakeT.ctx))
    const by = Object.fromEntries(fakeT.tools.list().map((t) => [t.id ?? t.name, t]))
    const CTXT = { sessionID: "ses_leadW", agent: "team", messageID: "msg_w", id: "call_w" }
    const fire = (which, input) => fakeT.hook(`tool.execute.${which}`).handlers.forEach((h) => h(input))
    fire("before", { tool: "subagent", sessionID: "ses_leadW", agent: "team", input: { agent: "implementer", background: true, description: "改 A1", prompt: "P" } })
    fire("after", {
      tool: "subagent", sessionID: "ses_leadW", agent: "team",
      result: { content: [{ type: "text", text: "The subagent is working in the background (sessionID: ses_kidW)." }], metadata: { sessionID: "ses_kidW", status: "running" }, output: "" },
    })
    return { by, CTXT, boot, fakeT }
  }

  {
    const { by, CTXT, boot, fakeT } = await bootSteer("steer-accepted", { prompt: { id: "msg_steer1" } })
    const out = textOf(await by.tm_join.execute({ steer: "先停手，验收改成只跑 v2 套件", ids: ["ses_kidW"] }, CTXT))
    assert.deepEqual(
      fakeT.promptCalls.map((c) => ({ sessionID: c.sessionID, delivery: c.delivery })),
      [{ sessionID: "ses_kidW", delivery: "steer" }],
      "the interjection reached the host with the CHILD's id, and delivery defaults to steer",
    )
    assert.match(fakeT.promptCalls[0].text, /先停手/, "and carried the text itself")
    assert.match(out, /已受理/, "the one case allowed a success word")
    assert.match(out, /msg_steer1/, "naming the inbox item the host returned")
    assert.match(out, /seam=session\.prompt/, "and crediting the seam that carried it")
    assert.match(out, /1 已受理/, "counted")
    assert.ok(!/已送达/.test(out), "never 已送达")
    // the untouched half: a plain collect call on the same boot still collects
    const plain = textOf(await by.tm_join.execute({ ids: ["ses_kidW"] }, CTXT))
    assert.ok(!/插话/.test(plain), "an ids-only call says nothing about steering — the shipped semantics are unchanged")
    await boot.value()
  }
  {
    const { by, CTXT, boot, fakeT } = await bootSteer("steer-queue", { prompt: { id: "msg_q1" } })
    textOf(await by.tm_join.execute({ steer: "排队一句，别打断它", ids: ["ses_kidW"], delivery: "queue" }, CTXT))
    assert.equal(fakeT.promptCalls[0].delivery, "queue", "the queue spelling is sent as written")
    await boot.value()
  }
  {
    // The parentage gate is a HARD gate: nothing reaches the host for a session that is
    // not the caller's child, and a session whose parent nobody named is not ours either.
    const { by, CTXT, boot, fakeT } = await bootSteer("steer-foreign", { prompt: { id: "msg_no" } })
    const out = textOf(await by.tm_join.execute({ steer: "这条不该发出去", ids: ["ses_foreign"] }, CTXT))
    assert.equal(fakeT.promptCalls.length, 0, "a foreign session is never steered — not even attempted")
    assert.match(out, /不是本会话/, "and the refusal says it is not the caller's")
    assert.match(out, /ses_somebody_elses_session/, "naming whose child it actually is")
    assert.ok(!/已受理/.test(out), "a refusal cannot print the success word")
    const orph = textOf(await by.tm_join.execute({ steer: "这条也不该发", ids: ["ses_orphan"] }, CTXT))
    assert.equal(fakeT.promptCalls.length, 0, "unknown parentage fails closed too")
    assert.match(orph, /parentID/, "…and says the host never named one")
    await boot.value()
  }
  {
    // A host that refuses, and a host that answers without naming the item: both are
    // `not-steered`, both carry the host's own words, neither may print 已受理.
    const refused = await bootSteer("steer-refused", { prompt: new Error("BadRequestError: session is not running") })
    const outR = textOf(await refused.by.tm_join.execute({ steer: "插一句", ids: ["ses_kidW"] }, refused.CTXT))
    assert.equal(refused.fakeT.promptCalls.length, 1, "it did reach the host")
    assert.match(outR, /未插话/, "and came back as not-steered")
    assert.match(outR, /BadRequestError/, "with the host's own reason, not a bare 失败")
    assert.ok(!/已受理/.test(outR), "no success word")
    await refused.boot.value()
    const noId = await bootSteer("steer-no-id", { prompt: { status: "ok" } })
    const outN = textOf(await noId.by.tm_join.execute({ steer: "插一句", ids: ["ses_kidW"] }, noId.CTXT))
    assert.match(outN, /未插话/, "an answer with no inbox id is NOT acceptance")
    assert.match(outN, /没有回 inbox id/, "…and says what was missing")
    assert.ok(!/已受理/.test(outN), "the success word stays where the observation is")
    await noId.boot.value()
    const noSeam = await bootSteer("steer-no-seam", {})
    const outS = textOf(await noSeam.by.tm_join.execute({ steer: "插一句", ids: ["ses_kidW"] }, noSeam.CTXT))
    assert.equal(noSeam.fakeT.promptCalls.length, 0, "a host with no prompt seam is not called")
    assert.match(outS, /没给插话的缝/, "and the refusal names the MISSING SEAM")
    await noSeam.boot.value()
    const synth = await bootSteer("steer-synthetic", { synthetic: { id: "msg_syn1" } })
    const outY = textOf(await synth.by.tm_join.execute({ steer: "插一句", ids: ["ses_kidW"] }, synth.CTXT))
    assert.equal(synth.fakeT.promptCalls.length, 0, "prompt is absent, so nothing was called there")
    assert.equal(synth.fakeT.syntheticCalls[0].delivery, "steer", "the synthetic seam got the same flat contract")
    assert.match(outY, /seam=session\.synthetic/, "…and the reply credits the seam that ACTUALLY carried it")
    await synth.boot.value()
  }
  {
    // unread / unsend, both spellings of the inbox op, and the body never rides along.
    const { by, CTXT, boot, fakeT } = await bootSteer("unread-list", {
      inbox: {
        list: [
          { id: "msg_undel1", role: "user", delivery: "steer", text: "UNDelivered-BODY-SECRET" },
          { id: "msg_undel2", kind: "synthetic", delivery: "queue" },
        ],
        cancel: { id: "msg_undel1" },
      },
    })
    const out = textOf(await by.tm_join.execute({ unread: true, ids: ["ses_kidW"] }, CTXT))
    assert.deepEqual(fakeT.inboxListCalls, [{ sessionID: "ses_kidW" }], "the query used the CHILD's id")
    assert.ok(out.includes("msg_undel1") && out.includes("msg_undel2"), "both ids are listed")
    assert.ok(!out.includes("UNDelivered-BODY-SECRET"), "and no body enters the parent's context")
    assert.match(out, /delivery=queue/, "the shape is reported")
    const unsent = textOf(await by.tm_join.execute({ unsend: { sessionID: "ses_kidW", inboxID: "msg_undel1" } }, CTXT))
    assert.deepEqual(fakeT.inboxCancelCalls, [{ sessionID: "ses_kidW", inboxID: "msg_undel1" }], "the withdrawal reached the host with both ids")
    assert.match(unsent, /已撤回/, "a cancel the host named back is reported as one")
    assert.match(unsent, /1 已撤回/, "and counted")
    await boot.value()
    // the flat spelling must resolve too — otherwise a host that namespaces its methods
    // differently reads, to the lead, as a host with no inbox at all.
    const flat = await bootSteer("unread-flat", { inbox: { list: [{ id: "msg_flat1" }] }, inboxFlat: true })
    const outF = textOf(await flat.by.tm_join.execute({ unread: true, ids: ["ses_kidW"] }, flat.CTXT))
    assert.ok(outF.includes("msg_flat1"), "the fallback spelling session[inbox.list] is reached")
    assert.equal(flat.fakeT.inboxListCalls.length, 1, "one call, not one per spelling")
    await flat.boot.value()
    const noop = await bootSteer("unsend-noop", { inbox: { cancel: {} } })
    const outP = textOf(await noop.by.tm_join.execute({ unsend: "ses_kidW|msg_gone" }, noop.CTXT))
    assert.match(outP, /没有指认/, "an answer that names nothing is the documented no-op")
    assert.ok(!/已撤回/.test(outP), "and it is never reported as a withdrawal")
    await noop.boot.value()
    const noSeamU = await bootSteer("unsend-no-seam", {})
    const outQ = textOf(await noSeamU.by.tm_join.execute({ unsend: { sessionID: "ses_kidW", inboxID: "msg_x" } }, noSeamU.CTXT))
    assert.match(outQ, /没给 session\.inbox\.cancel 的缝/, "no cancel seam is said as one")
    assert.ok(!/已撤回/.test(outQ), "and nothing was withdrawn")
    await noSeamU.boot.value()
  }
  {
    // args errors refuse BEFORE any host call, and the three actions cannot be mixed —
    // a mixed call would make the three outcome counts meaningless.
    const { by, CTXT, boot, fakeT } = await bootSteer("steer-args", { prompt: { id: "msg_x" } })
    const noIds = textOf(await by.tm_join.execute({ steer: "该点名" }, CTXT))
    assert.match(noIds, /要用 ids 点名一个子会话/, "steer without a named child is refused")
    const twoIds = textOf(await by.tm_join.execute({ steer: "该点名", ids: ["ses_kidW", "ses_foreign"] }, CTXT))
    assert.match(twoIds, /只能针对一个子会话/, "and two children in one call is refused")
    const both = textOf(await by.tm_join.execute({ steer: "a", unread: true, ids: ["ses_kidW"] }, CTXT))
    assert.match(both, /三选一/, "two actions at once is refused")
    const badDelivery = textOf(await by.tm_join.execute({ steer: "a", ids: ["ses_kidW"], delivery: "now" }, CTXT))
    assert.match(badDelivery, /只能是 "steer" 或 "queue"/, "an undocumented delivery value is refused, not defaulted")
    const badId = textOf(await by.tm_join.execute({ unsend: { sessionID: "ses_kidW", inboxID: "12345" } }, CTXT))
    assert.match(badId, /\^msg_/u, "an inboxID outside the host's pattern is refused")
    assert.equal(fakeT.promptCalls.length, 0, "none of the five reached the host")
    assert.equal(fakeT.inboxCancelCalls.length, 0, "not even the withdrawal")
    await boot.value()
  }

  // (c) v1 stays untouched.  `src/host/v1.ts` is FROZEN, and its SDK client DOES expose a
  //     `session.prompt` — with `{path, body}` and no `delivery` field.  A capability gate
  //     that only looked for a method named `prompt` would fire that v1 endpoint with a v2
  //     contract and call whatever came back a steering verdict, so the gate is the bridge
  //     marker and the test pins that nothing was called.
  {
    const { createTmTools } = await import("./dist/tm/index.js")
    let promptReached = 0
    let inboxReached = 0
    const rt = await createTmTools({
      directory: workspace("steer-v1-frozen"),
      project: "",
      $: undefined,
      client: {
        session: {
          messages: async () => ({ data: [] }),
          status: async () => ({ data: { ses_old: { type: "busy" } } }),
          get: async ({ path }) => ({ data: { id: path.id, parentID: "ses_v1", agent: "tester" } }),
          abort: async () => ({ ok: true, data: {} }),
          prompt: async () => {
            promptReached++
            return { data: { id: "msg_from_v1" } }
          },
          inbox: { list: async () => { inboxReached++; return { data: [] } }, cancel: async () => { inboxReached++; return { data: {} } } },
        },
      },
    })
    rt.registerHostChild({ sessionID: "ses_old", parentSessionID: "ses_v1", agent: "tester", label: "遗留" })
    const raw = await rt.tools.tm_join.execute({ steer: "v1 不该收到这条", ids: ["ses_old"] }, { agent: "team", sessionID: "ses_v1" })
    const out = String(raw?.output ?? "") + String(raw?.content ?? "")
    assert.equal(promptReached, 0, "an abort-capable v1 client NEVER reaches session.prompt — the same technique that pins interruptReached === 0")
    assert.equal(inboxReached, 0, "and its inbox-shaped methods are not called either")
    assert.match(out, /没给插话的缝/, "the v1 path answers that the seam does not exist")
    assert.ok(!/已受理/.test(out), "which is the one thing it may not print")
    const rawU = await rt.tools.tm_join.execute({ unread: true, ids: ["ses_old"] }, { agent: "team", sessionID: "ses_v1" })
    assert.match(String(rawU?.output ?? ""), /session\.inbox\.list/, "unread names the missing seam too")
    assert.equal(inboxReached, 0, "without calling it")
    await rt.dispose()
  }

  // (d) R6: the interjection text never rides the trajectory — only ids, counts, shapes.
  {
    const tjRoot = mktmp("steer-trajectory")
    writeCfg({ trajectoryDir: tjRoot })
    try {
      const { by, CTXT, boot } = await bootSteer("steer-r6", { prompt: { id: "msg_r6" } })
      const SENTINEL = "SENTINEL-插话正文-不能进轨迹"
      textOf(await by.tm_join.execute({ steer: SENTINEL, ids: ["ses_kidW"] }, CTXT))
      await boot.value()
      const rows = fs
        .readdirSync(path.join(tjRoot, "runs"))
        .flatMap((run) =>
          fs.readFileSync(path.join(tjRoot, "runs", run, "steps.jsonl"), "utf8").split(/\r?\n/).filter(Boolean)
            .map((l) => { try { return JSON.parse(l) } catch { return null } }).filter(Boolean),
        )
      const steerRow = rows.find((e) => e.event === "steer")
      assert.ok(steerRow, "the steer is audited at all")
      assert.equal(steerRow.child, "ses_kidW", "with the child id")
      assert.equal(steerRow.delivery, "steer", "the delivery mode")
      assert.equal(steerRow.outcome, "steered", "and the outcome")
      assert.ok(steerRow.chars > 0, "a LENGTH is recorded")
      assert.ok(!JSON.stringify(rows).includes(SENTINEL), "and the text itself is nowhere in the audit trail (R6 binds a diagnostic)")
    } finally {
      clearCfg()
    }
  }

  // (e) the parameter surface actually reaches the model.  tm_join builds its args WITHOUT
  //     zod, so on v2 they arrive through the descriptor channel — and a descriptor the
  //     translator cannot type is a parameter the model cannot send.
  assert.equal(byName.tm_join.input.properties.steer.type, "string", "steer reads as a string")
  assert.deepEqual(byName.tm_join.input.properties.delivery.enum, ["steer", "queue"], "delivery arrives as the documented enum, not as free text")
  assert.equal(byName.tm_join.input.properties.unread.type, "boolean", "unread reads as a boolean")
  assert.equal(byName.tm_join.input.properties.unsend.type, "string", "unsend is described as its JSON text (the descriptor channel has no object rule)")
  assert.ok(String(byName.tm_join.input.properties.steer.description).includes("已受理"), "and the guidance text survives the translation")
  console.log("   OK (steer reaches the host with the child's id; three outcomes stay distinct; parentage is a hard gate; v1 never called; the text stays out of the trail)")
}

console.log("19. the shell timeout clamp came back to 2.x — the same lever, the same discipline (#43)")
{
  const { applyV2ShellTimeoutClamp, resolveShellTimeout, parseShellTimeout } = await import("./dist/host/v2-guard.js")
  const repoRoot = path.dirname(fileURLToPath(import.meta.url))
  const { resolveConfig } = await import("./dist/tm/config.js")
  // The REAL default allowlist, not a hand-written one: the clamp applies only to a
  // command `classifyReadonlyCommand` already accepts, so testing against a invented list
  // would pin the classifier's opinion rather than the shipped one.
  const tmCfg = resolveConfig({})
  const RO = tmCfg.bashReadonlyAllowed
  const PROBE = "tasklist"
  assert.equal(resolveShellTimeout({ command: PROBE, timeoutMs: null, probeMs: 60_000, maxMs: 0, readonlyAllowed: RO }).changed, false, "sanity: the probe command is in the shipped allowlist")
  const p = (command, timeoutMs, extra = {}) => resolveShellTimeout({ command, timeoutMs, probeMs: 60_000, maxMs: 0, readonlyAllowed: RO, ...extra })
  assert.equal(p(PROBE, 120_000).changed, true, "a read-only probe at 120s is clamped — this is issue #6, three serialised probes used to cost six minutes of dead air")
  assert.equal(p(PROBE, 120_000).to, 60_000, "clamped to the documented probe ceiling")
  assert.equal(p(PROBE, 30_000).changed, false, "a timeout already under the ceiling is left alone")
  assert.equal(p(PROBE, null).changed, false, "a model that set NO timeout never gets one invented for it")
  assert.equal(p("npm run build", 300_000).changed, false, "a non-read-only command is untouched — the clamp never widens what may run and never second-guesses a real build")
  assert.equal(p("rm -rf build", 300_000).changed, false, "and certainly not on the R2 danger face")
  assert.equal(p(PROBE, 120_000, { probeMs: 0 }).changed, false, "TM_BASH_TIMEOUT_PROBE_MS=0 disables the probe ceiling")
  assert.equal(p("npm run build", 900_000, { maxMs: 600_000 }).to, 600_000, "the operator ceiling is opt-in and applies to everything")
  assert.equal(typeof p(PROBE, 120_000).from, "number", "the line reports what it changed FROM, so a clamp is checkable")
  assert.equal(parseShellTimeout("120000"), 120_000, "a string number is parsed, not rejected")
  assert.equal(parseShellTimeout("abc"), null, "garbage is not a timeout")
  assert.equal(parseShellTimeout(undefined), null, "absent stays absent")

  // (b) the hook itself, on the fake host
  const f = makeFakeCtx({ directory: ws, agents: allAgents })
  const clamps = []
  const layer = await applyV2ShellTimeoutClamp(f.ctx, {
    probeMs: 60_000,
    maxMs: 0,
    readonlyAllowed: RO,
    scope: { decide: (e) => (e && e.agent === "team" ? "ours" : "foreign"), count: (v) => v },
    onClamp: (info) => clamps.push(info),
  })
  assert.equal(layer.registrations.length, 1, "the clamp rides tool.hook(\"execute.before\")")
  await f.hook("tool.execute.before").fire({ tool: "shell", agent: "team", sessionID: "ses_t", input: { command: PROBE, timeout: 120_000 } })
  assert.equal(layer.report.clamped, 1, "the probe got clamped")
  assert.equal(clamps.length, 1, "and the clamp was REPORTED — a clamp nobody can see reads as the tool killing a probe for no reason")
  assert.deepEqual({ via: clamps[0].via, from: clamps[0].from, to: clamps[0].to, sid: clamps[0].sessionID }, { via: "probe", from: 120_000, to: 60_000, sid: "ses_t" }, "the line carries from/to/via/session")
  const untouched = { tool: "shell", agent: "team", sessionID: "ses_t", input: { command: "npm run build", timeout: 300_000 } }
  await f.hook("tool.execute.before").fire(untouched)
  assert.equal(untouched.input.timeout, 300_000, "a non-probe command keeps the model's number exactly")
  const invented = { tool: "shell", agent: "team", sessionID: "ses_t", input: { command: PROBE } }
  await f.hook("tool.execute.before").fire(invented)
  assert.ok(!("timeout" in invented.input), "and the hook NEVER adds a timeout the model did not write")
  const foreign = { tool: "shell", agent: "build", sessionID: "ses_b", input: { command: PROBE, timeout: 120_000 } }
  await f.hook("tool.execute.before").fire(foreign)
  assert.equal(foreign.input.timeout, 120_000, "a foreign agent's request is not ours to touch (#22)")
  assert.equal(layer.report.foreignSkipped, 1, "counted, not silently passed")
  const broken = { tool: "shell", agent: "team", sessionID: "ses_t", get input() { throw new Error("host gave a poisoned input") } }
  await f.hook("tool.execute.before").fire(broken)
  assert.equal(layer.report.threw, 1, "a throw inside the clamp is counted and swallowed")
  assert.ok(layer.report.seen > 0, "every shell call it looked at is counted")

  // (c) the wiring exists in the personality, not just in the module
  const v2src = fs.readFileSync(path.join(repoRoot, "src", "host", "v2.ts"), "utf8")
  assert.ok(/applyV2ShellTimeoutClamp\(ctx,/.test(v2src), "the personality installs the clamp")
  assert.ok(/step_id: "timeout-clamp"/.test(v2src), "and writes a trajectory line per clamp")
}
console.log("   OK (issue #6 restored on 2.x: only a volunteered number, only inside the read-only allowlist, never on a foreign session, never throwing into the hook, and every clamp reported)")

console.log("20. R6's file-path face is back on 2.x — the native read/write/edit/glob/grep tools cannot read an env file (#44)")
{
  const { applyV2PermissionGuards, pathGuard } = await import("./dist/host/v2-guard.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")

  // (a) the pure classifier matrix — no hook, no host
  assert.equal(pathGuard("read", ["src/.env"], "audit")?.effect, "deny", "a read of .env is denied")
  assert.equal(pathGuard("read", ["src/.env"], "audit")?.why, "env-file-path", "…and names the rule")
  assert.ok(!pathGuard("read", ["src/.env"], "audit")?.message?.includes("批准"), "a red line offers no consent path — v2 cannot raise a dialog")
  for (const p of [".env", ".env.local", ".env.production", "src/.env", "~/.bashrc", ".zshrc", ".profile"]) {
    assert.equal(pathGuard("read", [p], "audit")?.effect, "deny", `${p} is an env file`)
  }
  assert.equal(pathGuard("read", [".env.example"], "audit"), null, ".env.example is a checked-in template — blocking it is a regression")
  assert.equal(pathGuard("read", ["src/index.ts"], "audit"), null, "an ordinary source path is untouched")
  assert.equal(pathGuard("read", ["README.md"], "audit"), null, "…and so is a doc")
  assert.equal(pathGuard("read", ["package.json"], "audit"), null, "…and a manifest")
  assert.equal(pathGuard("grep", ["*.env"], "audit")?.effect, "deny", "a glob include selecting env files is denied")
  assert.equal(pathGuard("grep", ["TODO"], "audit"), null, "an ordinary grep pattern is NOT mistaken for a path")
  assert.equal(pathGuard("grep", ["process.env"], "audit"), null, "a code identifier is not a file path")
  assert.equal(pathGuard("read", ["src/.env"], "off")?.effect, "deny", "off no longer lifts the env-file path red line — pathGuard keeps the mode parameter and deliberately never reads it")
  assert.equal(pathGuard("patch", ["src/.env"], "audit"), null, "patch is not in the covered set — its resource shape is unobserved, so it is not guessed at")
  assert.equal(pathGuard.length, 3, "pathGuard keeps its 3-positional-arg arity (action, resources, _mode): the mode is deliberately never read, and a \"cleanup\" that deletes the formal would break the positional caller in v2-guard.ts, not just the contract")

  // (b) the hook, on the fake host
  const f = makeFakeCtx({ directory: ws, agents: [] })
  const scope = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))
  const g = await applyV2PermissionGuards(f.ctx, { envProtectMode: "audit", scope })
  const fire = (ev) => f.hook("permission.evaluate").fire(ev)

  const readEnv = { sessionID: "ses_1", agent: "team", action: "read", resources: ["src/.env"], effect: "allow" }
  await fire(readEnv)
  assert.equal(readEnv.effect, "deny", "the hook flips a native read of .env")
  assert.ok(!String(readEnv.message).includes("批准"), "and the message offers no consent path")

  const example = { sessionID: "ses_1", agent: "team", action: "read", resources: [".env.example"], effect: "allow" }
  await fire(example)
  assert.equal(example.effect, "allow", ".env.example stays readable — the anti-false-positive core")

  const src = { sessionID: "ses_1", agent: "team", action: "read", resources: ["src/index.ts"], effect: "allow" }
  await fire(src)
  assert.equal(src.effect, "allow", "an ordinary source file is left exactly as the host decided")
  const doc = { sessionID: "ses_1", agent: "team", action: "read", resources: ["README.md"], effect: "allow" }
  await fire(doc)
  assert.equal(doc.effect, "allow", "…and a doc")

  const grepEnv = { sessionID: "ses_1", agent: "team", action: "grep", resources: ["*.env"], effect: "allow" }
  await fire(grepEnv)
  assert.equal(grepEnv.effect, "deny", "a grep include selecting env files is denied")
  const grepPlain = { sessionID: "ses_1", agent: "team", action: "grep", resources: ["TODO"], effect: "allow" }
  await fire(grepPlain)
  assert.equal(grepPlain.effect, "allow", "a plain grep pattern is untouched")

  const alreadyDenied = { sessionID: "ses_1", agent: "team", action: "read", resources: ["src/.env"], effect: "deny" }
  await fire(alreadyDenied)
  assert.equal(alreadyDenied.effect, "deny", "a host that already denied keeps its decision — the guard only ever gets stricter")

  const foreign = { sessionID: "ses_build", agent: "build", action: "read", resources: ["src/.env"], effect: "allow" }
  await fire(foreign)
  assert.equal(foreign.effect, "allow", "a build session's read is not ours to flip (#22)")
  assert.equal(g.report.foreignSkipped, 1, "…and the skip is counted")
  assert.ok(g.report.envFileDenied >= 3, "the file-path denials are counted for v2-surface / v2-shutdown")

  for (const r of g.registrations) await r.dispose()
}
console.log("   OK (R6 file-path face live on 2.x: .env / rc family denied with no consent path, .env.example and ordinary paths untouched, grep patterns not mistaken for paths, foreign sessions skipped and counted, pathGuard arity 3 pinned — the unused _mode stays)")

console.log("21. the lead id is `Team`, and identity is case-insensitive (#38)")
{
  // (a) the pure normalizer — the ONE definition every call site routes through
  const { normalizeAgentName, isLeadAgent, sameAgent } = await import("./dist/identity.js")
  assert.equal(normalizeAgentName("Team"), "team", "normalize lower-cases")
  assert.equal(normalizeAgentName("  TEAM "), "team", "…and trims")
  assert.equal(normalizeAgentName(undefined), "", "a non-string is empty, never a match")
  assert.ok(isLeadAgent("Team") && isLeadAgent("team") && isLeadAgent("TEAM"), "all three spellings are the lead")
  assert.ok(!isLeadAgent("architect"), "a specialist is not the lead")
  assert.ok(sameAgent("team", "Team"), "sameAgent ignores case")
  assert.ok(!sameAgent("", ""), "empty never matches empty")

  // (b) the lead lock on tm_join accepts BOTH spellings — the regression pin that
  // makes the rename transparent to an existing install / session / `--agent team`.
  const leadT = await byName.tm_join.execute({}, { agent: "Team", sessionID: "ses_leadT" })
  const leadL = await byName.tm_join.execute({}, { agent: "team", sessionID: "ses_leadL" })
  assert.ok(!textOf(leadT).includes("能收集派发结果"), "tm_join accepts the new spelling `Team`")
  assert.ok(!textOf(leadL).includes("能收集派发结果"), "…and still accepts the old spelling `team`")
  const spec = await byName.tm_join.execute({}, { agent: "architect", sessionID: "ses_spec" })
  assert.ok(textOf(spec).includes("能收集派发结果"), "a specialist is still refused the collect side")

  // (c) tm_ledger: lead allow (both spellings), every specialist denied
  const ledT = await byName.tm_ledger.execute({ action: "add", text: "x" }, { agent: "Team", sessionID: "ses_ledT" })
  const ledL = await byName.tm_ledger.execute({ action: "add", text: "x" }, { agent: "team", sessionID: "ses_ledL" })
  assert.ok(!textOf(ledT).includes("只有领队"), "tm_ledger allows `Team`")
  assert.ok(!textOf(ledL).includes("只有领队"), "…and `team`")
  for (const who of ["architect", "implementer", "reviewer", "tester", "researcher", "computerUser", "brainstorm"]) {
    const r = await byName.tm_ledger.execute({ action: "add", text: "x" }, { agent: who, sessionID: "ses_" + who })
    assert.ok(textOf(r).includes("只有领队"), `tm_ledger denies ${who}`)
  }

  // (d) the generator emits agents/Team.md and binds the lead command to `Team`
  const genRoot38 = workspace("gen38")
  execFileSync(process.execPath, [GEN, "--dir", genRoot38], { encoding: "utf8" })
  assert.ok(fs.existsSync(path.join(genRoot38, "agents", "Team.md")), "the generator writes agents/Team.md")
  // Windows is case-insensitive, so existsSync("team.md") is true for Team.md —
  // the meaningful check is the NAME the directory actually stores.
  assert.ok(fs.readdirSync(path.join(genRoot38, "agents")).includes("Team.md"), "…and the stored name is `Team.md`")
  assert.ok(!fs.readdirSync(path.join(genRoot38, "agents")).includes("team.md"), "…not a lowercase team.md")
  const runMd = fs.readFileSync(path.join(genRoot38, "commands", "team-run.md"), "utf8")
  assert.match(runMd, /^agent: "Team"$/m, "the lead command binds to `Team`")

  // (e) the runtime fallback: a default_agent naming a missing role warns; a good
  // config does not; a broken config never throws.
  const { checkDefaultAgentRole } = await import("./dist/host/v2-default-agent.js")
  const cfgDir = workspace("cfg38")
  fs.mkdirSync(path.join(cfgDir, "agents"), { recursive: true })
  fs.writeFileSync(path.join(cfgDir, "agents", "Team.md"), "---\n---\n", "utf8")
  fs.writeFileSync(path.join(cfgDir, "opencode.jsonc"), '{\n  // a comment\n  "default_agent": "Team",\n  "secret": "TOKEN-abc"\n}\n', "utf8")
  assert.equal(checkDefaultAgentRole({ configDir: cfgDir }).state, "ok", "a default_agent whose role file exists is ok")
  fs.writeFileSync(path.join(cfgDir, "opencode.jsonc"), '{\n  "default_agent": "Ghost"\n}\n', "utf8")
  const miss = checkDefaultAgentRole({ configDir: cfgDir })
  assert.equal(miss.state, "missing-role", "a default_agent with no role file is missing-role")
  assert.equal(miss.defaultAgent, "Ghost", "…and names the role")
  fs.writeFileSync(path.join(cfgDir, "opencode.jsonc"), "{ this is not json", "utf8")
  assert.equal(checkDefaultAgentRole({ configDir: cfgDir }).state, "unreadable", "a broken config is a counted state, never a throw")
  assert.equal(checkDefaultAgentRole({ configDir: workspace("cfg38-empty") }).state, "no-config", "no config file is its own state")

  // (f) the warning reaches the server log through setup, and carries no config content
  const prevCfg = process.env.OPENCODE_CONFIG_DIR
  process.env.OPENCODE_CONFIG_DIR = cfgDir
  fs.writeFileSync(path.join(cfgDir, "opencode.jsonc"), '{\n  "default_agent": "Ghost",\n  "secret": "TOKEN-abc"\n}\n', "utf8")
  const warnFake = makeFakeCtx({ directory: ws, agents: allAgents })
  const w = await withCapturedConsole(() => plugin.setup(warnFake.ctx))
  const warnText = (w.warns ?? []).join("\n")
  assert.ok(/default_agent="Ghost"/.test(warnText), "the missing-role warning names the role")
  assert.ok(/静默退回 build/.test(warnText), "…and says the host falls back to build silently")
  assert.ok(/install\.ps1|install\.sh/.test(warnText), "…and gives the exit (re-run the installer)")
  assert.ok(!warnText.includes("TOKEN-abc"), "the warning never prints config content")
  await w.value?.()
  process.env.OPENCODE_CONFIG_DIR = prevCfg
}
console.log("   OK (identity is case-insensitive end to end; the generator emits Team.md; the default-agent fallback warns without leaking config)")

console.log("22. the generator reclaims a stale role file it wrote before (#47)")
{
  const g22 = workspace("gen22")
  const agentsDir22 = path.join(g22, "agents")
  fs.mkdirSync(agentsDir22, { recursive: true })
  const MARK = "generated by @te-river/opencode-team-mode"
  // (a) a stale file WE generated, under a name this run no longer emits.  On a
  // case-sensitive FS the real bug is agents/team.md surviving beside
  // agents/Team.md (the host then loads TWO Team roles); on Windows those two
  // names are ONE file, so the reclaim must not delete what it just wrote.  The
  // genuinely-stale `legacy.md` proves the reclaim on BOTH platforms.
  fs.writeFileSync(path.join(agentsDir22, "legacy.md"), `---\n# ${MARK}\n---\nold\n`, "utf8")
  fs.writeFileSync(path.join(agentsDir22, "team.md"), `---\n# ${MARK}\n---\nold lead\n`, "utf8")
  const out1 = execFileSync(process.execPath, [GEN, "--dir", g22], { encoding: "utf8" })
  assert.ok(fs.existsSync(path.join(agentsDir22, "Team.md")), "the current lead file is written")
  assert.ok(!fs.existsSync(path.join(agentsDir22, "legacy.md")), "a marker-bearing stale role file is reclaimed")
  assert.match(out1, /回收 .*legacy\.md/, "and the reclaim is printed, not silent")
  // The host takes an agent's ID from the FILE NAME, so a case-only difference is
  // the difference between the lead being registered as `Team` — the value the
  // installer itself writes into `default_agent` — and `team`, a default that
  // resolves to nothing and makes the host fall back to `build`.  Exactly one file
  // may exist for the role and its spelling must be canonical; on a
  // case-insensitive FS this assertion fails whenever the rename is missing, which
  // is the counter-example it exists for (measured on 2.0.24 / 2026-10-07).
  const leadFiles = fs.readdirSync(agentsDir22).filter((n) => n.toLowerCase() === "team.md")
  assert.equal(leadFiles.length, 1, `exactly one lead role file (got ${JSON.stringify(fs.readdirSync(agentsDir22))})`)
  assert.equal(leadFiles[0], "Team.md", "…and its on-disk spelling is the canonical Team.md")
  if (process.platform === "win32") {
    // team.md and Team.md are ONE file: nothing stale, the file we just wrote
    // survives, and the stale spelling is RENAMED rather than left in place.
    assert.ok(fs.existsSync(path.join(agentsDir22, "Team.md")), "on Windows the same file is NOT self-deleted")
    assert.match(out1, /已修正大小写 team\.md → Team\.md/, "…the stale spelling is renamed, and the rename is printed")
  } else {
    assert.ok(!fs.existsSync(path.join(agentsDir22, "team.md")), "on a case-sensitive FS the stale lowercase file is reclaimed")
    assert.ok(fs.readdirSync(agentsDir22).includes("Team.md"), "…leaving only the canonical Team.md")
  }

  // (b) a hand-written file with a stale name is NEVER deleted — reported instead.
  fs.writeFileSync(path.join(agentsDir22, "legacy.md"), "# my own role\n", "utf8")
  const out2 = execFileSync(process.execPath, [GEN, "--dir", g22], { encoding: "utf8" })
  assert.ok(fs.existsSync(path.join(agentsDir22, "legacy.md")), "a hand-written stale file is kept")
  assert.equal(fs.readFileSync(path.join(agentsDir22, "legacy.md"), "utf8"), "# my own role\n", "…byte-exact")
  assert.match(out2, /不是我生成/, "…and the refusal to delete is printed")

  // (c) idempotent: a second run has nothing to reclaim and prints no fake reclaim.
  fs.rmSync(path.join(agentsDir22, "legacy.md"), { force: true })
  const out3 = execFileSync(process.execPath, [GEN, "--dir", g22], { encoding: "utf8" })
  assert.ok(!/回收 /.test(out3), "a clean re-run reclaims nothing")
  assert.ok(!/已修正大小写/.test(out3), "…and there is no stale spelling left to fix")
}
console.log("   OK (a stale generated role file is reclaimed; a hand-written one is kept and reported; re-runs are idempotent)")

console.log("23. file identity is platform-neutral — a macOS case-insensitive volume cannot lose the target (#48)")
{
  // Importing the generator must NOT run it: the default --dir is the user's
  // real ~/.config/opencode, so the module guards main() behind argv[1].
  const genMod = await import(pathToFileURL(GEN).href)
  const { identityVerdict, verifyKeepIntact, reportKeepLoss } = genMod

  // (a) pure verdict.  dev+ino decides when available; a zero inode is NOT an
  // identity (some Windows/FS combinations report 0 for every file), and on a
  // non-Windows platform an unavailable inode means "cannot tell" — which must
  // KEEP the file, never delete it.  This is the macOS/APFS trap: case-insensitive
  // but case-preserving, so a real-path comparison would call one file two.
  assert.equal(identityVerdict({ dev: 1, ino: 2 }, { dev: 1, ino: 2 }, "linux"), "same", "dev+ino equal → same file")
  assert.equal(identityVerdict({ dev: 1, ino: 2 }, { dev: 1, ino: 3 }, "linux"), "different", "dev+ino differ → distinct files")
  assert.equal(identityVerdict({ dev: 1, ino: 2 }, { dev: 2, ino: 2 }, "linux"), "different", "same ino, different dev → distinct")
  assert.equal(identityVerdict(null, { dev: 1, ino: 2 }, "linux"), "unknown", "a failed stat on non-win32 → cannot tell (keep)")
  assert.equal(identityVerdict({ dev: 1, ino: 0 }, { dev: 1, ino: 0 }, "linux"), "unknown", "ino 0 is not an identity → cannot tell (keep)")
  assert.equal(identityVerdict({ dev: 1, ino: 0 }, { dev: 1, ino: 0 }, "darwin"), "unknown", "ino 0 on macOS → cannot tell (keep)")
  assert.equal(identityVerdict({ dev: 1, ino: 0 }, { dev: 1, ino: 0 }, "win32"), "fallback", "ino 0 on win32 → real-path fallback")

  // (a2) THE COUNTER-EXAMPLE that used to make this flake: NTFS reports a 64-bit
  // file index while a non-bigint `stat.ino` is a double, so two DISTINCT files
  // above 2^53 land on one Number — and the reclaim then "recognised" a stale role
  // file as the target and renamed it over it.  These two BigInts are exactly that
  // pair: different values, equal as doubles.  The old code rejected BigInt input
  // outright (Number.isFinite(1n) is false) and answered "fallback"; a caller that
  // had already truncated them to Numbers got "same".  Both are wrong, and
  // "different" is the only answer that keeps the target.
  const inoA = 9007199254740992n // 2^53
  const inoB = 9007199254740993n // 2^53 + 1
  assert.notEqual(inoA, inoB, "the two file indexes are genuinely different")
  assert.equal(Number(inoA), Number(inoB), "…and collapse onto ONE double — the collision this guards")
  assert.equal(identityVerdict({ dev: 1n, ino: inoA }, { dev: 1n, ino: inoB }, "win32"), "different", "exact comparison still calls them two files")
  assert.equal(
    identityVerdict({ dev: 1n, ino: inoA }, { dev: 1n, ino: inoB }, "linux"),
    "different",
    "…on every platform, not only the win32 fallback branch",
  )
  assert.equal(
    identityVerdict({ dev: 1n, ino: inoA }, { dev: 1, ino: Number(inoA) }, "linux"),
    "same",
    "a bigint identity and its number spelling compare exactly (an integral double converts to BigInt losslessly)",
  )
  assert.equal(
    identityVerdict({ dev: 1n, ino: inoB }, { dev: 1, ino: Number(inoA) }, "linux"),
    "different",
    "…and a mixed pair that collides as doubles is still two files (no bigint→Number cast)",
  )
  assert.equal(identityVerdict({ dev: 0n, ino: 7n }, { dev: 0n, ino: 7n }, "win32"), "same", "BigInt dev 0 is a real device, not 'unavailable'")
  assert.equal(identityVerdict({ dev: 1n, ino: 0n }, { dev: 1n, ino: 0n }, "win32"), "fallback", "BigInt ino 0 stays unavailable → win32 fallback")
  assert.equal(identityVerdict({ dev: 1n, ino: 0n }, { dev: 1n, ino: 0n }, "linux"), "unknown", "…and unknown off win32, so the file is kept")

  // (a3) the REAL stat path is bigint-backed.  If this ever goes back to a plain
  // `statSync`, the counter-example above becomes unreachable in production — the
  // collapse happens at the stat, before any verdict is asked for.
  const sidDir = workspace("stat-identity")
  const sidFile = path.join(sidDir, "f.txt")
  fs.writeFileSync(sidFile, "x")
  const realId = genMod.statIdentity(sidFile)
  assert.equal(typeof realId.ino, "bigint", `statIdentity reports the inode as BigInt (got ${typeof realId.ino})`)
  assert.equal(typeof realId.dev, "bigint", "…and the device as BigInt")
  assert.equal(genMod.statIdentity(path.join(sidDir, "absent.txt")), null, "a failed stat is null, never a zero identity")

  // (b) the post-delete recheck: a vanished keep file is reported, and the
  // reporting half sets a NON-ZERO exit code (a broken install must not look
  // like success).
  const kd = workspace("keep48")
  const kf = path.join(kd, "Team.md")
  fs.writeFileSync(kf, "x")
  assert.deepEqual(verifyKeepIntact([kf]), { ok: true, missing: [] }, "an intact keep set passes")
  fs.rmSync(kf)
  const lost = verifyKeepIntact([kf])
  assert.equal(lost.ok, false, "a vanished target fails the recheck")
  assert.deepEqual(lost.missing, [kf], "…and names the file that disappeared")
  const prevExit = process.exitCode
  const cap = await withCapturedConsole(() => reportKeepLoss(lost.missing))
  const exitAfter = process.exitCode
  process.exitCode = prevExit
  assert.equal(exitAfter, 1, "the loss sets a non-zero exit code")
  assert.match(cap.errors.join("\n"), /回收后目标文件消失/, "the loss is printed as an error")
  assert.match(cap.errors.join("\n"), /Team\.md/, "…naming the file")

  // (c) end-to-end: a genuinely stale marker file (a DIFFERENT inode) is
  // reclaimed and printed.
  const g23 = workspace("gen23")
  const agentsDir23 = path.join(g23, "agents")
  fs.mkdirSync(agentsDir23, { recursive: true })
  const MARK = "generated by @te-river/opencode-team-mode"
  fs.writeFileSync(path.join(agentsDir23, "legacy.md"), `---\n# ${MARK}\n---\nold\n`, "utf8")
  const outA = execFileSync(process.execPath, [GEN, "--dir", g23], { encoding: "utf8" })
  assert.ok(!fs.existsSync(path.join(agentsDir23, "legacy.md")), "a marker-bearing stale file with a different inode is reclaimed")
  assert.match(outA, /回收 .*legacy\.md/, "…and the reclaim is printed")

  // (d) end-to-end: an entry differing from the target only by case must NOT
  // take the target with it — the macOS/APFS scenario's local guard.  On a
  // case-insensitive FS the two names are one file and the guard must say so.
  const g23b = workspace("gen23b")
  const agentsDir23b = path.join(g23b, "agents")
  fs.mkdirSync(agentsDir23b, { recursive: true })
  fs.writeFileSync(path.join(agentsDir23b, "team.md"), `---\n# ${MARK}\n---\nold lead\n`, "utf8")
  const outB = execFileSync(process.execPath, [GEN, "--dir", g23b], { encoding: "utf8" })
  assert.ok(fs.existsSync(path.join(agentsDir23b, "Team.md")), "the target Team.md still exists after the reclaim pass")
  const sameIno = (() => {
    try {
      // bigint, like the generator's own stat: this is an identity comparison, and
      // a double inode can call two distinct files one.
      const s1 = fs.statSync(path.join(agentsDir23b, "Team.md"), { bigint: true })
      const s2 = fs.statSync(path.join(agentsDir23b, "team.md"), { bigint: true })
      return s1.ino !== 0n && s1.dev === s2.dev && s1.ino === s2.ino
    } catch {
      return false
    }
  })()
  if (sameIno) assert.match(outB, /同一个文件/, "…and the case-only entry is reported as the same file, not deleted")
  const lead23 = fs.readdirSync(agentsDir23b).filter((n) => n.toLowerCase() === "team.md")
  assert.deepEqual(lead23, ["Team.md"], `…and the lead file ends up under the canonical spelling (got ${JSON.stringify(lead23)})`)

  // (e) end-to-end: a hand-written file with a stale name is kept and reported.
  const g23c = workspace("gen23c")
  const agentsDir23c = path.join(g23c, "agents")
  fs.mkdirSync(agentsDir23c, { recursive: true })
  fs.writeFileSync(path.join(agentsDir23c, "legacy.md"), "# my own role\n", "utf8")
  const outC = execFileSync(process.execPath, [GEN, "--dir", g23c], { encoding: "utf8" })
  assert.ok(fs.existsSync(path.join(agentsDir23c, "legacy.md")), "a hand-written stale file is kept")
  assert.match(outC, /不是我生成/, "…and the refusal to delete is printed")
}
console.log("   OK (dev+ino decides identity; an undecidable case keeps the file; a vanished target is loud and non-zero; stale reclaimed, case-only and hand-written kept)")

console.log("26. R6's file-path face on the seam that sees the whole input — grep/glob cannot walk around it (#58)")
{
  const { applyV2PermissionGuards, applyV2EnvFileInputGuard } = await import("./dist/host/v2-guard.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")
  const repoRoot = path.dirname(fileURLToPath(import.meta.url))
  const v2src = fs.readFileSync(path.join(repoRoot, "src", "host", "v2.ts"), "utf8")

  const f = makeFakeCtx({ directory: ws, agents: [] })
  const scope = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))
  const g = await applyV2PermissionGuards(f.ctx, { envProtectMode: "audit", scope })
  const eg = await applyV2EnvFileInputGuard(f.ctx, { envProtectMode: "audit", scope, report: g.report })
  const fire = (ev) => f.hook("tool.execute.before").fire(ev)

  // (a) grep: the search PATH is the field `permission.evaluate` never sees — its
  // resource is the pattern, so this is the exact hole #58 measured on 2.0.24.
  const grepEnv = { tool: "grep", sessionID: "ses_1", agent: "team", input: { pattern: "SECRET", path: "src/.env" } }
  await assert.rejects(fire(grepEnv), /R6 红线/, "a grep whose search path is .env is refused at execute.before")
  const grepOk = { tool: "grep", sessionID: "ses_1", agent: "team", input: { pattern: "SECRET", path: "src/index.ts" } }
  await fire(grepOk)
  assert.equal(g.report.envFileDeniedByInput, 1, "…and exactly the env-file call was counted")

  // (b) glob: the include filter
  const globEnv = { tool: "glob", sessionID: "ses_1", agent: "team", input: { pattern: "**/*", include: "*.env" } }
  await assert.rejects(fire(globEnv), /R6 红线/, "a glob include selecting env files is refused")
  const globOk = { tool: "glob", sessionID: "ses_1", agent: "team", input: { pattern: "**/*", include: "*.ts" } }
  await fire(globOk)

  // (c) read/write/edit keep their filePath face on this seam too
  const readEnv = { tool: "read", sessionID: "ses_1", agent: "team", input: { filePath: ".env" } }
  await assert.rejects(fire(readEnv), /R6 红线/, "a native read of .env is refused here as well")
  const readOk = { tool: "read", sessionID: "ses_1", agent: "team", input: { filePath: "src/index.ts" } }
  await fire(readOk)

  // (d) a non-Team session is not ours to touch (#22)
  const foreign = { tool: "grep", sessionID: "ses_build", agent: "build", input: { pattern: "SECRET", path: "src/.env" } }
  await fire(foreign)
  assert.equal(g.report.envFileInputForeignSkipped, 1, "a build session's grep is skipped and counted")

  // (e) an internal failure is swallowed and counted, never thrown into the host
  const boom = { tool: "grep", sessionID: "ses_1", agent: "team", input: { get path() { throw new Error("boom") } } }
  await fire(boom)
  assert.equal(g.report.envFileInputThrew, 1, "a guard that cannot decide allows the call and counts the throw")

  // (f) the counters and the wiring are visible where tm_stats reads them
  assert.equal(g.report.envFileDeniedByInput, 3, "grep + glob + read denials are counted for v2-surface / v2-shutdown")
  assert.ok(/applyV2EnvFileInputGuard\(ctx,/.test(v2src), "the personality installs the input guard")
  assert.ok(/guard_envfile_denied_by_input: guards\.report\.envFileDeniedByInput/.test(v2src), "…and the counter rides the observation rows")
  assert.ok(/tools_in_request: tmInRequestSurface\(\)/.test(v2src), "tools_in_request now rides the throttled v2-surface row too (#58)")
  assert.ok(/tmInRequestSurface = \(\) =>/.test(v2src), "…from a late-bound reader, so the probe cannot read it before the request layer exists")

  for (const r of eg.registrations) await r.dispose()
  for (const r of g.registrations) await r.dispose()
}
console.log("   OK (grep/glob/read env-file paths refused at execute.before, ordinary paths untouched, foreign sessions skipped, internal throws swallowed and counted, tools_in_request observable on the CLI)")

// 30. 错峰重试 — recognise a provider throttle, inject an EXACT wait, cool down (#49 feature 3)
console.log("30. 错峰重试 — recognise a provider throttle, inject an exact wait, cool down (#49 feature 3)")
{
  const { classifyProviderError, backoffMs, createRetryGovernor, resolveRetryConfig, applyV2RetryGovernor, RETRY_MARKER, RETRY_DEFAULTS, roleOfSession, isTurnEndEvent } =
    await import("./dist/host/v2-retry.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")

  // (a) the pure classifier — explicit signatures only, never a guess
  assert.equal(classifyProviderError("Allocated quota exceeded").kind, "quota", "the plan's own signature is quota")
  assert.equal(classifyProviderError("HTTP 429 Too Many Requests").kind, "rate", "429 is rate")
  assert.equal(classifyProviderError("503 Service Unavailable").kind, "transient", "5xx is transient")
  assert.equal(classifyProviderError("some random failure").kind, "unknown", "no signature → unknown, never a guess")
  assert.equal(classifyProviderError("").kind, "unknown", "empty text is not an error")
  assert.equal(classifyProviderError(null).kind, "unknown", "a non-string is not an error")
  assert.equal(classifyProviderError("429 retry after 30 seconds").retryAfterMs, 30000, "a Retry-After hint is parsed to ms")
  assert.equal(classifyProviderError("quota exceeded (429)").kind, "quota", "the most specific class wins")

  // (b) the backoff sequence base → ×2 → … → cap (jitter 0 for a deterministic read)
  const seq = [0, 1, 2, 3, 4].map((a) => backoffMs(a, 1000, 8000, 0, () => 0.5))
  assert.deepEqual(seq, [1000, 2000, 4000, 8000, 8000], "base doubles to the cap and stays there")

  // (c) jitter stays inside [1-j, 1+j]
  assert.equal(backoffMs(0, 1000, 100000, 0.3, () => 0), 700, "random 0 → the low edge 1-j")
  assert.equal(backoffMs(0, 1000, 100000, 0.3, () => 1), 1300, "random 1 → the high edge 1+j")
  for (let i = 0; i < 50; i++) {
    const d = backoffMs(0, 1000, 100000, 0.3, Math.random)
    assert.ok(d >= 700 && d <= 1300, `jittered delay ${d} stays in [700,1300]`)
  }

  // (d) the breaker trips on the Nth consecutive throttle error
  let clock = 0
  const g = createRetryGovernor({ baseMs: 5000, maxMs: 60000, jitter: 0, breakAfter: 3, cooldownMs: 1000, now: () => clock, random: () => 0.5 })
  g.observe("quota exceeded")
  g.observe("quota exceeded")
  assert.equal(g.inCooldown(), false, "2 soft-quota errors are below breakAfter 3 → no cooldown")
  g.observe("quota exceeded")
  assert.equal(g.inCooldown(), true, "the 3rd consecutive error trips the breaker")
  assert.equal(g.report.breakTrips, 1, "the trip is counted")
  assert.equal(g.report.quotaSeen, 3, "every quota error is counted")

  // (e) the cooldown window is judged against the clock
  clock = 999
  assert.equal(g.inCooldown(), true, "still inside the 1000ms window")
  clock = 1000
  assert.equal(g.inCooldown(), false, "the window closes at cooldownMs")

  // (f) illegal knobs fall back to defaults, and only an explicit off disables
  const { resolveConfig } = await import("./dist/tm/config.js")
  const rc = (values) => resolveRetryConfig(resolveConfig(values))
  assert.equal(rc({ retryBaseMs: "abc" }).baseMs, 5000, "an illegal base falls back, it does not disable")
  assert.equal(rc({ retryJitter: 5 }).jitter, 0.95, "an out-of-range jitter is clamped to the ceiling")
  assert.equal(rc({ retry: "off" }).enabled, false, "only an explicit off disables")
  assert.equal(rc({}).enabled, true, "default is on")
  // (f2) THE SHIPPED LADDER.  The default carries NO jitter, so consecutive
  // errors #1/#2/#3 inject exactly 5s / 10s / 20s — the ask is a fixed ladder,
  // and a jittered one is a different promise wearing these words.
  assert.equal(RETRY_DEFAULTS.jitter, 0, "the default jitter is 0 — the ladder is fixed, not random")
  assert.equal(RETRY_DEFAULTS.baseMs, 5000, "…and the first wait is 5s")
  assert.equal(rc({}).jitter, 0, "the registry default reaches the resolved config as 0")
  assert.equal(rc({}).maxRetries, 5, "one request earns FIVE retries by default (user rule)")
  assert.equal(rc({}).chainGapMs, 600000, "a 10-minute quiet gap starts a new chain")
  assert.equal(rc({ retryMaxRetries: "abc" }).maxRetries, 5, "an illegal retry budget falls back to 5, it never disables")
  {
    const defaults = resolveRetryConfig(resolveConfig({}))
    const ladderGov = createRetryGovernor({ ...defaults, random: () => 0.37 })
    const waits = ["HTTP 429 Too Many Requests", "HTTP 429 Too Many Requests", "quota exceeded (429)"].map((t) => ladderGov.observe(t).delayMs)
    assert.deepEqual(waits, [5000, 10000, 20000], `three consecutive errors wait exactly 5s/10s/20s — got: ${waits}`)
    assert.equal(backoffMs(3, defaults.baseMs, defaults.maxMs, defaults.jitter, () => 0.9), 40000, "error #4 keeps doubling (40s)")
    assert.equal(backoffMs(4, defaults.baseMs, defaults.maxMs, defaults.jitter, () => 0.1), 60000, "error #5 rests on the 60s cap")
    assert.equal(defaults.breakAfter, 5, "the breaker threshold is unchanged by the ladder")
  }

  // (i) THE HARD-QUOTA SPLIT — USER CORRECTION 2026-10-21: alibaba's
  // `Allocated quota exceeded … error-code#token-limit` is a TRANSIENT per-minute
  // throttle (the window rolls over); it RIDES the ladder like any rate limit.
  // Hard is the billing family only — no wait revives an unpaid account.
  {
    const alibaba = "Allocated quota exceeded, please increase your quota limit. For details, see: https://www.alibabacloud.com/help/en/model-studio/error-code#token-limit"
    const hc = classifyProviderError(alibaba)
    assert.equal(hc.kind, "quota", "the alibaba token-limit text is quota")
    assert.equal(hc.hardQuota, false, "…but a SOFT quota — a transient throttle a wait CAN fix (user correction)")
    const sg0 = createRetryGovernor({ baseMs: 5000, maxMs: 60000, jitter: 0, breakAfter: 99, cooldownMs: 60000, now: () => 0, random: () => 0.5 })
    assert.equal(sg0.observe(alibaba).delayMs, 5000, "the alibaba throttle rides the ladder's first rung (5s)")
    const sd0 = sg0.takeDirective()
    assert.ok(String(sd0.text).includes("秒内重试"), "…with a normal wait-and-retry directive")
    assert.ok(!String(sd0.text).includes("停止"), "…which does NOT tell the model to stop")
    assert.equal(classifyProviderError("quota exceeded").hardQuota, false, "a bare quota exceeded stays soft")
    assert.equal(classifyProviderError("HTTP 429 Too Many Requests").hardQuota, false, "rate is never hard quota")
    const hard = "Error: Insufficient balance (code: 余额不足), please top up"
    assert.equal(classifyProviderError(hard).kind, "quota", "the billing family is quota")
    assert.equal(classifyProviderError(hard).hardQuota, true, "…and HARD: waiting cannot fix an unpaid account")
    assert.equal(classifyProviderError("insufficient_quota").hardQuota, true, "OpenAI's billing exhaustion is hard")
    const hg = createRetryGovernor({ baseMs: 5000, maxMs: 60000, jitter: 0, breakAfter: 5, cooldownMs: 60000, now: () => 0, random: () => 0.5 })
    assert.equal(hg.observe(hard).delayMs, 0, "a hard quota names no wait")
    const hd = hg.takeDirective()
    assert.ok(String(hd.text).includes("停止"), "the hard directive says stop")
    assert.ok(!String(hd.text).includes("请等待"), "…and does NOT tell the model to wait and retry")
    assert.ok(String(hd.text).includes("主代理自己执行"), "…and routes the work to the main agent (sub-agents only get bounced again)")
    assert.equal(hg.inCooldown(), false, "the first hard quota does not cool down yet")
    hg.observe(hard)
    assert.equal(hg.inCooldown(), true, "the SECOND consecutive hard quota trips the breaker immediately (breakAfter is 5)")
    // host 2.1.2 (#57146): the structured retryAfterMs beats the ladder rung, and the
    // row names which source answered — an unqueried shape must not look like a hint.
    const rows9 = []
    const sg = createRetryGovernor({ baseMs: 5000, maxMs: 60000, jitter: 0, breakAfter: 9, cooldownMs: 600000, now: () => 0, random: () => 0.5, onEvent: (r) => rows9.push(r) })
    sg.observeEvent({ name: "ProviderError", properties: { message: "HTTP 429 Too Many Requests", retryAfterMs: 90000 } })
    const srow = rows9.find((r) => r.event === "classified")
    assert.equal(srow.delay_ms, 90000, "the structured retryAfterMs wins over the 5s rung")
    assert.equal(srow.retry_after_source, "structured", "and the classified row says the source was structured")
    sg.observeEvent({ message: "503 Service Unavailable, retry after 30 seconds" })
    const trow = rows9.filter((r) => r.event === "classified")[1]
    assert.equal(trow.delay_ms, 30000, "the text-scraped hint still works (streak 2 rung 10s < 30s)")
    assert.equal(trow.retry_after_source, "text", "labelled as the text source")
  }

  // (j) THE LADDER IS PER REQUEST — and the agent is never told how many retries
  // it has had (user rules, 2026-10-21): 5 retries of ONE failing request walk
  // 5s/10s/20s/40s/60s; the 6th error spends the budget and names no wait; a NEW
  // error after that starts a fresh chain at 5s; sessions never share a chain.
  {
    const pg = createRetryGovernor({ baseMs: 5000, maxMs: 60000, jitter: 0, breakAfter: 99, cooldownMs: 60000, now: () => 0, random: () => 0.5 })
    const five = Array.from({ length: 5 }, () => pg.observe("HTTP 429 Too Many Requests", { sessionID: "ses_a" }).delayMs)
    assert.deepEqual(five, [5000, 10000, 20000, 40000, 60000], `one request walks 5s/10s/20s/40s/60s — got ${five}`)
    assert.equal(pg.observe("HTTP 429 Too Many Requests", { sessionID: "ses_a" }).delayMs, 0, "the 6th error is past the budget — no wait is named")
    const stop = pg.takeDirective("ses_a")
    assert.ok(String(stop.text).includes("预算耗尽"), "the stop directive says the budget is spent")
    assert.ok(/已重试\s*5\s*次/.test(String(stop.text)), "…and names the retry count (approved wording)")
    assert.equal(pg.report.mainExhausted + pg.report.childExhausted, 1, "the exhaustion is counted exactly once")
    assert.equal(pg.observe("HTTP 429 Too Many Requests", { sessionID: "ses_a" }).delayMs, 5000, "a post-exhausted error starts a NEW chain at 5s")
    assert.equal(pg.observe("HTTP 429 Too Many Requests", { sessionID: "ses_b" }).delayMs, 5000, "another session starts its own chain at 5s")
    assert.equal(pg.observe("HTTP 429 Too Many Requests", { sessionID: "ses_b" }).delayMs, 10000, "…and advances independently of A")
    assert.ok(pg.directive("ses_a"), "A has a pending directive")
    assert.equal(pg.directive("ses_c"), null, "a session with no errors has none")
    pg.observeIdle("ses_b")
    assert.equal(pg.observe("HTTP 429 Too Many Requests", { sessionID: "ses_b" }).delayMs, 5000, "idle ends the chain — the next failure is retry #1 again")
    assert.ok(pg.report.chainsReset >= 2, "chain resets are counted (post-exhausted + idle)")
    const ladder = pg.takeDirective("ses_a")
    assert.ok(ladder && /尝试\s*1/.test(String(ladder.text)), "the wait directive uses the native 尝试 N wording")
  }

  // (k) SUB-AGENT vs MAIN-AGENT: a child that spends its budget hands the work back
  // to the lead; the two sessions never share a chain or a directive.
  {
    const ws31 = workspace("retry-roles")
    const f3 = makeFakeCtx({ directory: ws31, agents: [] })
    const scope3 = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))
    const g3 = createRetryGovernor({
      baseMs: 5000,
      maxMs: 60000,
      jitter: 0,
      breakAfter: 99,
      cooldownMs: 60000,
      now: () => 0,
      random: () => 0.5,
      roleOf: (sid) =>
        sid === "ses_child" ? { role: "sub", parentSessionID: "ses_lead", agent: "implementer" } : sid === "ses_lead" ? { role: "main", agent: "team" } : { role: "unknown" },
    })
    await applyV2RetryGovernor(f3.ctx, { scope: scope3, governor: g3, onEvent: () => {} })
    const fire3 = (ev) => f3.hook("session.context").fire(ev)
    const leadCtx = (system) => ({ sessionID: "ses_lead", agent: "team", system, messages: [], tools: {}, options: {} })
    const childCtx = (system) => ({ sessionID: "ses_child", agent: "implementer", system, messages: [], tools: {}, options: {} })
    await fire3(leadCtx([])) // learn the lead's session
    for (let i = 0; i < 6; i++) g3.observe("HTTP 429 Too Many Requests", { sessionID: "ses_child", role: "sub", parentSessionID: "ses_lead", agent: "implementer" })
    assert.equal(g3.report.childExhausted, 1, "the child's exhaustion is counted as a child event")
    assert.equal(g3.report.mainExhausted, 0, "the child's errors never advance a main-agent budget")
    const leadSys = []
    await fire3(leadCtx(leadSys))
    assert.equal(leadSys.length, 1, "the lead's next request carries the notice")
    assert.ok(String(leadSys[0].text).includes("主代理自己执行"), "…telling the lead to run the step itself")
    const childSys = []
    await fire3(childCtx(childSys))
    assert.equal(childSys.length, 1, "the child's own request carries the stop directive")
    assert.ok(String(childSys[0].text).includes("预算耗尽") && String(childSys[0].text).includes("交回主代理"), "…saying the budget is spent and the work goes back to the lead")
    // The user's explicit rule: child exhaustion NEVER denies the lead's dispatch.
    const dispatch3 = { sessionID: "ses_lead", agent: "team", action: "subagent", resources: [], effect: "allow" }
    await f3.hook("permission.evaluate").fire(dispatch3)
    assert.equal(dispatch3.effect, "allow", "child exhaustion never denies the lead's dispatch (user rule)")
  }

  // (l) HOST-NATIVE RETRIES WIN: when the host schedules its OWN retry
  // (`session.retry.scheduled` — the desktop renders 「尝试 N - 在 X 秒内重试」 from it),
  // our ladder directive stands down and the attempt count follows the host's.
  {
    const hg2 = createRetryGovernor({ baseMs: 5000, maxMs: 60000, jitter: 0, breakAfter: 99, cooldownMs: 60000, now: () => 0, random: () => 0.5 })
    hg2.observe("HTTP 429 Too Many Requests", { sessionID: "ses_h" })
    assert.ok(hg2.directive("ses_h"), "the ladder directive is armed at first")
    hg2.observeHostRetry({ properties: { sessionID: "ses_h", attempt: 2, at: 47000, error: { type: "Provider", message: "HTTP 524", status: 524, retryAfterMs: 47000 } } })
    assert.equal(hg2.directive("ses_h"), null, "a host-scheduled retry stands the ladder directive down")
    assert.equal(hg2.report.hostRetries, 1, "the host retry is counted")
    assert.equal(hg2.observe("HTTP 429 Too Many Requests", { sessionID: "ses_h" }).delayMs, 20000, "the ladder rung follows the host's attempt count (attempt 2 → 20s)")
    assert.ok(hg2.directive("ses_h"), "with no host retry for this failure, the ladder directive is back (takeover)")
    const hq = createRetryGovernor({ baseMs: 5000, maxMs: 60000, jitter: 0, breakAfter: 99, cooldownMs: 60000, now: () => 0, random: () => 0.5 })
    hq.observe("Error: Insufficient balance (code: 余额不足), please top up", { sessionID: "ses_q" })
    assert.ok(hq.directive("ses_q"), "the hard-quota directive is armed")
    hq.observeHostRetry({ properties: { sessionID: "ses_q", attempt: 1, at: 5000 } })
    assert.ok(hq.directive("ses_q"), "a host retry never silences the hard-quota stop")
  }

  // (m) the role question is a pure function, and the idle tap covers every host
  // spelling of "the turn ended" (2.0.28 renamed them — the error tap's lesson).
  {
    const kids = [{ sessionID: "ses_kid", parentSessionID: "ses_lead", agent: "implementer" }]
    assert.deepEqual(roleOfSession("ses_kid", kids, () => ""), { role: "sub", parentSessionID: "ses_lead", agent: "implementer" }, "a registered child is a sub-agent with its parent")
    assert.equal(roleOfSession("ses_spec", [], () => "implementer").role, "sub", "a Team specialist not yet in the registry is still a SUB-agent")
    assert.equal(roleOfSession("ses_lead", [], () => "team").role, "main", "the lead is the main agent")
    assert.equal(roleOfSession("ses_x", [], () => "").role, "unknown", "an unseen session is unknown")
    assert.equal(isTurnEndEvent("session.idle"), true, "older hosts end a turn with session.idle")
    assert.equal(isTurnEndEvent("session.execution.succeeded"), true, "2.0.28 ends one with execution.succeeded")
    assert.equal(isTurnEndEvent("session.execution.interrupted"), true, "…and interrupted")
    assert.equal(isTurnEndEvent("session.execution.failed"), false, "a failure is not a turn end (the error tap owns it)")
  }

  // (n) ③ PLUGIN-DRIVEN RE-DRIVE: the ladder is not just advice — the layer waits out
  // the rung, then re-drives the dead session itself via ctx.session.synthetic
  // (verified callable on 2.1.2).  Fake timers fire the schedule without sleeping.
  {
    const ws32 = workspace("redrive")
    const f4 = makeFakeCtx({ directory: ws32, agents: [] })
    const scope4 = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))
    const timersFired = []
    const timersCleared = []
    let redriveSink = null
    const rows4 = []
    const g4 = createRetryGovernor({
      baseMs: 5000,
      maxMs: 60000,
      jitter: 0,
      breakAfter: 99,
      cooldownMs: 600000,
      now: () => 0,
      random: () => 0.5,
      redrive: (req) => { redriveSink?.(req) },
    })
    const layer4 = await applyV2RetryGovernor(f4.ctx, {
      scope: scope4,
      governor: g4,
      onEvent: (r) => rows4.push(r),
      bindRedrive: (fn) => { redriveSink = fn },
      timers: { set: (cb, ms) => { timersFired.push({ cb, ms }); return timersFired.length }, clear: (h) => { timersCleared.push(h) } },
    })
    const syntheticCalls = []
    f4.ctx.session.synthetic = async (input) => { syntheticCalls.push(input) }
    const fire4 = (ev) => f4.hook("session.context").fire(ev)
    await fire4({ sessionID: "ses_rd", agent: "team", system: [], messages: [], tools: {}, options: {} })
    g4.observe("HTTP 429 Too Many Requests", { sessionID: "ses_rd" })
    assert.equal(timersFired.length, 1, "a rate failure schedules one re-drive")
    assert.equal(timersFired[0].ms, 5000, "the re-drive waits the ladder's first rung (5s)")
    assert.ok(rows4.some((r) => r.event === "plugin_retry_scheduled" && r.session === "ses_rd"), "the schedule rides the trajectory")
    timersFired[0].cb()
    await new Promise((r) => setImmediate(r))
    assert.equal(syntheticCalls.length, 1, "the re-drive admitted synthetic input")
    assert.equal(syntheticCalls[0].sessionID, "ses_rd", "…to the failed session")
    assert.equal(syntheticCalls[0].resume, true, "…and scheduled execution (resume:true)")
    assert.ok(String(syntheticCalls[0].text).includes("自动重试"), "…labelled as an auto retry")
    assert.ok(rows4.some((r) => r.event === "plugin_retry_admitted"), "the admission rides the trajectory")
    assert.equal(layer4.report.pluginRetries, 1, "the plugin-retry counter moved")
    // an unknown/foreign session is never re-driven — no pushing input into others' chats
    g4.observe("HTTP 429 Too Many Requests", { sessionID: "ses_foreign_x" })
    assert.equal(timersFired.length, 1, "a session the plugin never saw gets no re-drive")
    // the alibaba token-limit throttle is SOFT (user correction 2026-10-21): it rides the ladder and re-drives
    g4.observe("Allocated quota exceeded, please increase your quota limit", { sessionID: "ses_rd" })
    assert.equal(timersFired.length, 2, "the transient quota throttle re-drives too")
    assert.equal(timersFired[1].ms, 10000, "…at the chain's second rung (10s)")
    // a true HARD (billing) quota: no re-drive unless the provider stated a retry time
    g4.observe("Error: Insufficient balance (code: 余额不足), please top up", { sessionID: "ses_rd" })
    assert.equal(timersFired.length, 2, "hard quota without a retry time names no re-drive")
    g4.observeEvent({ properties: { sessionID: "ses_rd", message: "Insufficient balance", retryAfterMs: 120000 } })
    assert.equal(timersFired.length, 3, "hard quota WITH a provider retry time re-drives at that time")
    assert.equal(timersFired[2].ms, 120000, "…after exactly the provider's 120s")
    // the host scheduling its own retry stands ours down
    layer4.cancelRedrive("ses_rd")
    assert.ok(timersCleared.length >= 1, "a host retry cancels the pending plugin re-drive")
    const clearedBefore = timersCleared.length
    g4.observe("HTTP 429 Too Many Requests", { sessionID: "ses_rd" })
    await fire4({ sessionID: "ses_rd", agent: "team", system: [], messages: [], tools: {}, options: {} })
    assert.ok(timersCleared.length > clearedBefore, "a session assembling its own request stands the re-drive down")
  }

  // (g) the hooks, on the fake host
  const ws30 = workspace("retry")
  const f = makeFakeCtx({ directory: ws30, agents: [] })
  const scope = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))
  const rows = []
  const gov = createRetryGovernor({ baseMs: 5000, maxMs: 60000, jitter: 0, breakAfter: 5, cooldownMs: 60000, random: () => 0.5, onEvent: (row) => rows.push(row) })
  const layer = await applyV2RetryGovernor(f.ctx, { scope, governor: gov, onEvent: (row) => rows.push(row) })
  const fireCtx = (ev) => f.hook("session.context").fire(ev)
  const firePerm = (ev) => f.hook("permission.evaluate").fire(ev)

  // no error yet → nothing injected
  const before = { sessionID: "ses_lead", agent: "team", system: [], messages: [], tools: {}, options: {} }
  await fireCtx(before)
  assert.equal(before.system.length, 0, "no directive before any error")

  // a quota error arms the next request with the EXACT seconds
  gov.observe("quota exceeded", { sessionID: "ses_lead" })
  const after = { sessionID: "ses_lead", agent: "team", system: [], messages: [], tools: {}, options: {} }
  await fireCtx(after)
  assert.equal(after.system.length, 1, "the next request carries the directive")
  const injected = String(after.system[0].text)
  assert.ok(injected.includes(RETRY_MARKER), "the directive carries the recognisable marker")
  assert.ok(injected.includes("5 秒"), `the directive names the EXACT wait (got: ${injected})`)
  assert.equal(layer.report.directivesInjected, 1, "the injection is counted")

  // consumed once — a replayed hook cannot duplicate it
  const replay = { sessionID: "ses_lead", agent: "team", system: [], messages: [], tools: {}, options: {} }
  await fireCtx(replay)
  assert.equal(replay.system.length, 0, "the directive is consumed once, so a replay injects nothing")

  // a foreign session is not ours to inject into
  gov.observe("quota exceeded", { sessionID: "ses_lead" })
  const foreignCtx = { sessionID: "ses_build", agent: "build", system: [], messages: [], tools: {}, options: {} }
  await fireCtx(foreignCtx)
  assert.equal(foreignCtx.system.length, 0, "a build session's request is not ours to touch")

  // (h) the cooldown denies a new dispatch, and only a dispatch
  for (let i = 0; i < 5; i++) gov.observe("quota exceeded", { sessionID: "ses_lead" })
  assert.equal(gov.inCooldown("ses_lead"), true, "5 consecutive errors trip the breaker")
  const dispatch = { sessionID: "ses_lead", agent: "team", action: "subagent", resources: [], effect: "allow" }
  await firePerm(dispatch)
  assert.equal(dispatch.effect, "deny", "a dispatch during cooldown is denied")
  assert.ok(String(dispatch.message).includes("配额保护"), "the refusal says it is quota protection, not a fault")
  assert.ok(String(dispatch.message).includes("自己执行"), "…and routes the work to the main agent instead of more dispatches")
  assert.ok(String(dispatch.message).includes('retry: "off"'), "…and names the escape hatch")
  assert.equal(layer.report.cooldownDenied, 1, "the cooldown denial is counted")
  assert.ok(rows.some((r) => r.event === "classified" && r.kind === "quota"), "each recognised error emits a classified row")
  assert.ok(rows.some((r) => r.event === "cooldown"), "the breaker trip emits a cooldown row")
  assert.ok(rows.some((r) => r.event === "injected"), "the injection emits a row")
  assert.ok(rows.some((r) => r.event === "denied"), "the cooldown denial emits a row")

  const foreignDispatch = { sessionID: "ses_build", agent: "build", action: "subagent", resources: [], effect: "allow" }
  await firePerm(foreignDispatch)
  assert.equal(foreignDispatch.effect, "allow", "a foreign session's dispatch is not ours to cool down")
  assert.equal(layer.report.foreignSkipped, 1, "…and the skip is counted")

  const readCall = { sessionID: "ses_lead", agent: "team", action: "read", resources: [], effect: "allow" }
  await firePerm(readCall)
  assert.equal(readCall.effect, "allow", "a non-subagent action is never judged by the cooldown")

  const alreadyDenied = { sessionID: "ses_lead", agent: "team", action: "subagent", resources: [], effect: "deny" }
  await firePerm(alreadyDenied)
  assert.equal(alreadyDenied.effect, "deny", "a host that already denied keeps its decision")

  // (i) a throw inside the hook is swallowed and counted, never propagated
  const boomCtx = { sessionID: "ses_lead", agent: "team", system: [], messages: [], tools: {}, options: {} }
  boomCtx.system.push = () => { throw new Error("system exploded") }
  gov.observe("Allocated quota exceeded")
  await fireCtx(boomCtx)
  assert.equal(layer.report.threw, 1, "a throwing injection is swallowed and counted")

  for (const r of layer.registrations) await r.dispose()
}
console.log("   OK (explicit signatures only; the DEFAULT is the fixed 5s/10s/20s ladder with jitter 0, doubling to the 60s cap after that, and a configured jitter still stays in [1-j,1+j]; the Nth error trips the breaker; the next request carries the EXACT seconds once; cooldown denies only a Team dispatch and names retry: \"off\"; foreign/other actions untouched; a throw is swallowed and counted)")

console.log("31. 拆分任务 — a big brief arms ONE advice line for the lead's next request (#49 feature 4)")
{
  const { applyV2SessionLayer, resolveSplitConfig, briefTextOf, splitAdviceText, SPLIT_MARKER } =
    await import("./dist/host/v2-session.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")

  // (a) the pure knobs — defaults on, only an explicit off disables, numbers clamped
  assert.equal(resolveSplitConfig().enabled, true, "default is on")
  assert.equal(resolveSplitConfig().briefTokens, 4000, "the default brief threshold is 4000")
  assert.equal(resolveSplitConfig().maxCriteria, 3, "the default criteria cap is 3")
  const { resolveConfig } = await import("./dist/tm/config.js")
  const sc = (values) => resolveSplitConfig(resolveConfig(values))
  assert.equal(sc({ splitAdvice: "off" }).enabled, false, "only an explicit off disables")
  assert.equal(sc({ splitBriefTokens: "abc" }).briefTokens, 4000, "an illegal threshold falls back")
  assert.equal(sc({ splitBriefTokens: 10 }).briefTokens, 200, "a below-floor threshold is clamped up")
  assert.equal(sc({ splitMaxCriteria: 999 }).maxCriteria, 50, "an above-cap criteria count is clamped down")

  // (b) the brief reader — only a real subagent input yields text
  assert.equal(briefTextOf({ prompt: "do the thing" }), "do the thing", "the prompt is the brief")
  assert.equal(briefTextOf({ description: "short" }), "short", "description is the fallback")
  assert.equal(briefTextOf({ prompt: "p", description: "d" }), "p", "prompt wins over description")
  assert.equal(briefTextOf(null), "", "a non-object input is not a brief")
  assert.equal(briefTextOf({}), "", "an input with no text is not a brief")

  // (c) the advice text names the split rule and the escape hatch
  const advice = splitAdviceText(9000, 4000, 3)
  assert.ok(advice.includes(SPLIT_MARKER), "the advice carries the recognisable marker")
  assert.ok(advice.includes("可独立验收"), "the advice names the property that separates splitting from chopping")
  assert.ok(advice.includes('splitAdvice: "off"'), "the advice names the escape hatch")

  // (d) the hooks, on the fake host
  const ws31 = workspace("split")
  const f = makeFakeCtx({ directory: ws31, agents: [] })
  const scope = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))
  const rows = []
  const layer = await applyV2SessionLayer(f.ctx, {
    note: "", noteAgents: [], plan: new Map(), scope,
    split: resolveSplitConfig(), onSplit: (row) => rows.push(row),
  })
  const fireCtx = (ev) => f.hook("session.context").fire(ev)
  const fireBefore = (ev) => f.hook("tool.execute.before").fire(ev)
  const ctxEvent = () => ({ sessionID: "ses_lead", agent: "team", system: [], messages: [], tools: {}, options: {} })

  // a SHORT brief arms nothing
  await fireBefore({ tool: "subagent", sessionID: "ses_lead", agent: "team", input: { prompt: "small brief" } })
  const shortCtx = ctxEvent()
  await fireCtx(shortCtx)
  assert.equal(shortCtx.system.length, 0, "a short brief injects nothing")
  assert.equal(layer.report.splitSeen, 1, "the brief was still measured")
  assert.equal(layer.report.splitAdvised, 0, "…and nothing was advised")

  // a LONG brief arms the advice for the NEXT request
  const big = "x".repeat(20000)
  await fireBefore({ tool: "subagent", sessionID: "ses_lead", agent: "team", input: { prompt: big } })
  const bigCtx = ctxEvent()
  await fireCtx(bigCtx)
  assert.equal(bigCtx.system.length, 1, "the next request carries the advice")
  assert.ok(String(bigCtx.system[0].text).includes(SPLIT_MARKER), "the injected line is the split advice")
  assert.equal(layer.report.splitSeen, 2, "the big brief was measured")
  assert.equal(layer.report.splitAdvised, 1, "the injection is counted")

  // consumed once — a replayed hook cannot duplicate it
  const replay = ctxEvent()
  await fireCtx(replay)
  assert.equal(replay.system.length, 0, "the advice is consumed once, so a replay injects nothing")

  // a non-subagent tool is never measured
  await fireBefore({ tool: "read", sessionID: "ses_lead", agent: "team", input: { prompt: big } })
  assert.equal(layer.report.splitSeen, 2, "a non-subagent call is not a brief")

  // a foreign session's dispatch is not ours to advise
  await fireBefore({ tool: "subagent", sessionID: "ses_build", agent: "build", input: { prompt: big } })
  const foreignCtx = { sessionID: "ses_build", agent: "build", system: [], messages: [], tools: {}, options: {} }
  await fireCtx(foreignCtx)
  assert.equal(foreignCtx.system.length, 0, "a build session's request is not ours to touch")
  assert.equal(layer.report.splitSeen, 2, "…and its brief was not even measured")

  // a specialist's request never receives the lead's advice
  await fireBefore({ tool: "subagent", sessionID: "ses_lead", agent: "team", input: { prompt: big } })
  const childCtx = { sessionID: "ses_kid", agent: "implementer", system: [], messages: [], tools: {}, options: {} }
  await fireCtx(childCtx)
  assert.equal(childCtx.system.length, 0, "a child session's request does not get the lead's advice")
  const leadCtx = ctxEvent()
  await fireCtx(leadCtx)
  assert.equal(leadCtx.system.length, 1, "…the lead's next request still does")

  assert.ok(rows.some((r) => r.event === "advised"), "arming the advice emits a row")
  assert.ok(rows.some((r) => r.event === "injected"), "the injection emits a row")

  // (e) TM_SPLIT_ADVICE=off registers no trigger at all
  const fOff = makeFakeCtx({ directory: workspace("split-off"), agents: [] })
  const offLayer = await applyV2SessionLayer(fOff.ctx, {
    note: "", noteAgents: [], plan: new Map(), scope,
    split: sc({ splitAdvice: "off" }),
  })
  await fOff.hook("tool.execute.before").fire({ tool: "subagent", sessionID: "ses_lead", agent: "team", input: { prompt: big } })
  const offCtx = ctxEvent()
  await fOff.hook("session.context").fire(offCtx)
  assert.equal(offCtx.system.length, 0, "off means no advice, even for a huge brief")
  assert.equal(offLayer.report.splitSeen, 0, "…and the trigger is not even registered")

  // (f) a throw inside the trigger is swallowed and counted
  const fBoom = makeFakeCtx({ directory: workspace("split-boom"), agents: [] })
  const boomLayer = await applyV2SessionLayer(fBoom.ctx, {
    note: "", noteAgents: [], plan: new Map(), scope, split: resolveSplitConfig(),
  })
  const boomEvent = { tool: "subagent", sessionID: "ses_lead", agent: "team" }
  Object.defineProperty(boomEvent, "input", { get() { throw new Error("boom") } })
  await fBoom.hook("tool.execute.before").fire(boomEvent)
  assert.equal(boomLayer.report.splitThrew, 1, "a throwing brief read is swallowed and counted")

  for (const r of layer.registrations) await r.dispose()
  for (const r of offLayer.registrations) await r.dispose()
  for (const r of boomLayer.registrations) await r.dispose()
}
console.log("   OK (defaults on / off disables / numbers clamped; only a subagent brief is measured; a big brief arms ONE advice line for the lead's next request and a short one arms none; consumed once; foreign and child sessions untouched; a throw is swallowed and counted)")

console.log("32. subagentConcurrency — a BURST is really capped, not just the dispatch after it")
{
  const { applyV2PermissionGuards, createSubagentCapGate, SUBAGENT_PENDING_TTL_MS } = await import("./dist/host/v2-guard.js")
  const { applyV2SubagentRegistry } = await import("./dist/host/v2-subagent.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")

  // (a) THE CORE ASSERTION — one message, nine dispatches, an injected clock.
  // Counting only REGISTERED children (the 1.7.3 mechanism) makes all nine pass,
  // because registration happens after the call completes; counting in-flight
  // admissions makes the 9th the first refusal. Drop the pending increment and
  // this assertion goes red on the very first line.
  let t = 1_000_000
  const gate = createSubagentCapGate({ limit: 8, now: () => t })
  const burst = []
  for (let i = 0; i < 9; i++) burst.push(gate.admit("ses_lead"))
  assert.deepEqual(burst.slice(0, 8).map((v) => v.ok), Array(8).fill(true), "前 8 次并派全部放行（上限 8）")
  assert.equal(burst[8].ok, false, "第 9 次被拒 —— 若只数已登记的 running 子代理，这里会是 true 而变红")
  assert.equal(gate.counts().pending, 8, "在飞计数停在 8；若放行时不占位，这里会是 0 而变红")
  assert.equal(gate.counts().pendingMax, 8, "峰值记下 8，突发在事后也可查")
  assert.equal(gate.counts().denied, 1, "拒绝被计数")

  // (b) a registered child releases the in-flight slot, and the next dispatch passes.
  // Released BY ID: a replay that released by caller would free another in-flight
  // call's slot (see Minor 2 / group 32c).
  assert.equal(gate.release(burst[0].id, "register"), true, "登记成功后能按 admission id 释放一个位子")
  assert.equal(gate.release(burst[0].id, "register"), false, "同一个 id 再释放是 no-op —— 重放不能放出第二个位子")
  assert.equal(gate.admit("ses_lead").ok, true, "释放后再派能通过 —— 若 release 是空实现，这里会因 pending 仍为 8 而被拒")
  assert.equal(gate.counts().released, 1, "释放计入 released，与 TTL 回收分开")

  // (c) TTL: a slot nobody released is reclaimed, and counted on its own
  const pendingBeforeTtl = gate.counts().pending
  t += SUBAGENT_PENDING_TTL_MS - 1
  assert.equal(gate.counts().pending, pendingBeforeTtl, "TTL 未到，位子还在（不是一到点就全清）")
  t += 1
  assert.equal(gate.counts().pending, 0, "TTL 到期后位子被回收 —— 若丢了这条兜底，泄漏会让上限永久变紧而这里为 8")
  assert.equal(gate.counts().ttlReleased, pendingBeforeTtl, "TTL 回收有独立计数（泄漏可排查）")
  assert.equal(gate.admit("ses_lead").ok, true, "回收后能继续派发")

  // (d) running children count toward the same ceiling
  const rows = (n) => Array.from({ length: n }, (_, i) => ({ state: "running", startedAt: t }))
  const busy = createSubagentCapGate({ limit: 8, running: () => rows(8), now: () => t })
  const v = busy.admit("ses_lead")
  assert.equal(v.ok, false, "已登记 running 8 个时，第一个在飞派发就被拒")
  assert.equal(v.running, 8, "拒绝文案里带 running 数")
  assert.equal(busy.counts().pending, 0, "被拒的派发不占位（否则拒绝本身会让上限越用越紧）")

  // (e) 0 = unlimited, and takes no decision at all
  const free = createSubagentCapGate({ limit: 0, now: () => t })
  for (let i = 0; i < 100; i++) assert.equal(free.admit("ses_lead").ok, true, `子代理并发 0 = 不限：第 ${i + 1} 次也不拒`)
  assert.equal(free.counts().pending, 0, "不限时既不放位也不占位")
  assert.equal(free.counts().denied, 0, "不限时一条拒绝都没有")

  // (f) the hook: through the fake host, three dispatches with a ceiling of 2
  const f = makeFakeCtx({ directory: ws, agents: [] })
  const scope = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))
  const g = await applyV2PermissionGuards(f.ctx, { envProtectMode: "off", scope, subagentConcurrency: 2 })
  const dispatch = () => ({ sessionID: "ses_lead", agent: "team", action: "subagent", resources: [], effect: "allow" })
  const e1 = dispatch(); await f.hook("permission.evaluate").fire(e1)
  const e2 = dispatch(); await f.hook("permission.evaluate").fire(e2)
  const e3 = dispatch(); await f.hook("permission.evaluate").fire(e3)
  assert.equal(e1.effect, "allow", "第 1 次派发放行")
  assert.equal(e2.effect, "allow", "第 2 次放行")
  assert.equal(e3.effect, "deny", "同一条消息里的第 3 次被拒 —— 旧机制会全放行，这就是本次要修的那个洞")
  assert.ok(/子代理并发上限 2/.test(String(e3.message)), "拒绝文案说出上限")
  assert.ok(/running 0 \+ 在飞 2/.test(String(e3.message)), "…以及当前的 running 与在飞两个数")
  assert.ok(/tm_join/.test(String(e3.message)) && /0 = 不限/.test(String(e3.message)), "…和三条出路（等结算 / tm_join cancel / 调大或设 0）")
  assert.match(String(e3.message), /先用 tm_join 确认是不是卡住的运行中行/, "① 先让 agent 去确认是不是卡住的行 —— 旧的“等已结算的收口”在快照永远显示运行中时是空转指令")
  assert.equal(g.cap.counts().denied, 1, "钩子上的拒绝也进了计数，tm_stats 才看得到")
  // Minor 5: the cap's refusal is ITS OWN counter.  Folding it into `report.denied`
  // made tm_stats' `guard_denied` read as "the egress/R6 red line fired".
  assert.equal(g.report.denied, 0, "cap 拒绝不写进门禁 denied —— 否则 guard_denied 被污染")
  // a release (registration) frees one slot through the SAME gate instance
  const paired = g.cap.pair("ses_lead")
  assert.ok(paired > 0, "execute.before 能把这次调用和它占的 admission 配对")
  assert.equal(g.cap.release(paired, "register"), true, "按配到的 id 释放")
  const e4 = dispatch(); await f.hook("permission.evaluate").fire(e4)
  assert.equal(e4.effect, "allow", "释放后再派能过 —— 若 cap 实例没被共享，这里会仍被拒而变红")

  // (g) 0 through the hook: 100 dispatches, none refused
  const f2 = makeFakeCtx({ directory: ws, agents: [] })
  const g2 = await applyV2PermissionGuards(f2.ctx, { envProtectMode: "off", scope, subagentConcurrency: 0 })
  let refused = 0
  for (let i = 0; i < 100; i++) {
    const ev = { sessionID: "ses_lead2", agent: "team", action: "subagent", resources: [], effect: "allow" }
    await f2.hook("permission.evaluate").fire(ev)
    if (ev.effect !== "allow") refused++
  }
  assert.equal(refused, 0, "subagentConcurrency=0 时 100 次并派一次都不拒")
  assert.equal(g2.cap.counts().pending, 0, "…也不占位")

  // (h) a dispatch that produced NO child gives its slot back (call-end release)
  const f3 = makeFakeCtx({ directory: ws, agents: [] })
  const ended = []
  applyV2SubagentRegistry(f3.ctx, {
    register: () => false,
    onCallEnd: (caller, why) => ended.push(`${caller}:${why}`),
    scope,
  })
  await f3.hook("tool.execute.after").fire({ tool: "subagent", sessionID: "ses_lead", agent: "team", result: { content: [] } })
  assert.deepEqual(ended, ["ses_lead:no-child"], "没产出子代理的调用会回调 onCallEnd —— 丢掉这个释放，位子只能等 TTL，并发上限会假性变紧")

  for (const r of g.registrations) await r.dispose()
  for (const r of g2.registrations) await r.dispose()
}
console.log("   OK (burst capped at the ceiling by counting in-flight admissions, slot released on register / on a childless call / by a 60s TTL with its own counter, running children counted, 0 takes no decision, refusal names running + pending + the three ways out)")

console.log("32b. the RUNNING side can never lock the cap forever (Major)")
{
  const { createSubagentCapGate, SUBAGENT_RUNNING_STALE_MS } = await import("./dist/host/v2-guard.js")
  let at = 9_000_000

  // (a) ADOPTED rows.  A row rebuilt from the host's session tree is settled only by an
  // observation this process may never get, so counting it is exactly how the ceiling
  // became a permanent lock: with limit 2 and one adopted row, the SECOND dispatch was
  // refused while tm_join kept printing 运行中 and the refusal told the agent to wait.
  const adopted = createSubagentCapGate({
    limit: 2,
    now: () => at,
    running: () => [{ state: "running", adopted: true, startedAt: at }],
  })
  const a1 = adopted.admit("ses_lead")
  const a2 = adopted.admit("ses_lead")
  assert.equal(
    a1.ok && a2.ok,
    true,
    "上限 2 + 一条接管行：两笔都放行 —— 修复前接管行永久占一个位子，第二笔必被拒（这条断言在旧实现上是红的）",
  )
  assert.equal(adopted.counts().runningAdopted, 1, "接管行被排除，并单独计数（不是静默少算）")

  // (b) A row that simply never settles ages out of the count.  The TTL is disabled here
  // on purpose, so the pass can only come from the staleness window.
  const started = at
  const stuck = createSubagentCapGate({
    limit: 2,
    now: () => at,
    ttlMs: Number.MAX_SAFE_INTEGER,
    running: () => [{ state: "running", startedAt: started }],
  })
  at += SUBAGENT_RUNNING_STALE_MS - 1
  assert.equal(stuck.admit("ses_lead").ok, true, "窗口未到：这条运行中的行仍然算数")
  assert.equal(stuck.counts().runningStale, 0, "…也还没被标成陈旧")
  at += 1
  assert.equal(stuck.counts().runningStale, 1, "窗口一过，卡住的行被判陈旧并排除")
  assert.equal(stuck.counts().runningCounted, 0, "…不再计进 running（旧实现这里永远是 1）")
  assert.equal(
    stuck.admit("ses_lead").ok,
    true,
    "于是派发恢复 —— 修复前这一行永久占位，上限再也放不出位子，拒绝文案还让 agent 去等一个不会来的结算",
  )

  // (c) the exclusions are VISIBLE: a ceiling that quietly counts fewer rows than it says
  // is the same class of dishonesty as one that says nothing at all.
  const { renderStats, summarizeEvents } = await import("./dist/tm/stats.js")
  const md = renderStats(
    summarizeEvents([
      {
        ts: new Date(1_700_000_000_000).toISOString(),
        tool: "host",
        step_id: "v2-surface",
        event: "personality",
        api: 2,
        counters_at: "surface",
        subagent_cap_limit: 8,
        subagent_cap_denied: 1,
        subagent_cap_pending_max: 3,
        subagent_cap_ttl_released: 0,
        subagent_cap_running_stale: 2,
        subagent_cap_running_adopted: 1,
      },
    ]),
    { runDirs: 1, roots: [] },
  )
  assert.match(md, /计数排除：超窗运行中 2 个/, "tm_stats 说出被排除的运行中行（不是静默少算）")
  assert.match(md, /接管行 1 个/, "…并区分接管行，因为两者的下一步完全不同")
}
console.log("   OK (adopted rows excluded and counted; a never-settling running row ages out after 3× the in-flight TTL and stops locking the ceiling)")

console.log("32c. a dispatch that cannot run takes no slot; ids are not reused; no silent 'unlimited' (Minor 1/2/3)")
{
  const { applyV2PermissionGuards, createSubagentCapGate, normalizeCapLimit, DEFAULT_SUBAGENT_CONCURRENCY } = await import("./dist/host/v2-guard.js")
  const { applyV2SubagentRegistry } = await import("./dist/host/v2-subagent.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")
  const scope = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))

  // Minor 1 — `v2-retry`'s cooldown denies exactly at this layer, and a denied call never
  // reaches execute.after: admitting it leaked one slot per attempt for a whole 60s TTL.
  const f = makeFakeCtx({ directory: ws, agents: [] })
  const g = await applyV2PermissionGuards(f.ctx, { envProtectMode: "off", scope, subagentConcurrency: 1 })
  const denied = { sessionID: "ses_lead", agent: "team", action: "subagent", resources: [], effect: "deny" }
  await f.hook("permission.evaluate").fire(denied)
  assert.equal(g.cap.counts().pending, 0, "已经 deny 的派发不占位（它永远不会触发 execute.after，只能等 TTL）")
  const asked = { sessionID: "ses_lead", agent: "team", action: "subagent", resources: [], effect: "ask" }
  await f.hook("permission.evaluate").fire(asked)
  assert.equal(g.cap.counts().pending, 1, "ask 仍占位（选定的取舍）：用户批准后这次调用真的会跑，提前放位会让一串待答问题同时越过上限")
  for (const r of g.registrations) await r.dispose()

  // Minor 2 — the child-id-equals-caller branch used to return without releasing, so every
  // such ack cost a slot until the TTL; and a replayed execute.after must not release a
  // second slot (it used to free another in-flight call's).
  const f3 = makeFakeCtx({ directory: ws, agents: [] })
  const ends = []
  const reg = applyV2SubagentRegistry(f3.ctx, {
    register: () => false,
    pairAdmission: () => 7,
    onCallEnd: (caller, why, id) => ends.push(`${caller}:${why}:${id ?? 0}`),
    scope,
  })
  const before = { tool: "subagent", sessionID: "ses_lead", agent: "team", id: "call_x", input: { agent: "tester" } }
  const selfChild = { tool: "subagent", sessionID: "ses_lead", agent: "team", id: "call_x", result: { metadata: { sessionID: "ses_lead", status: "running" } } }
  await f3.hook("tool.execute.before").fire(before)
  await f3.hook("tool.execute.after").fire(selfChild)
  assert.deepEqual(ends, ["ses_lead:unusable-child:7"], "子 id == caller 的分支也释放，并且带的是这次调用的 admission id")
  await f3.hook("tool.execute.after").fire(selfChild)
  assert.equal(ends.length, 1, "重放同一个 execute.after 不再放第二个位子（旧实现会放掉同一 caller 另一笔）")
  assert.equal(reg.report.replayed, 1, "重放被单独计数，不是静默忽略")
  for (const p of reg.registrations) await (await p).dispose()

  // Minor 3 — the default is a CEILING, never "unlimited", and an out-of-range value falls
  // back to the default instead of clamping to 0 (which means unlimited here).
  assert.equal(normalizeCapLimit(undefined), DEFAULT_SUBAGENT_CONCURRENCY, "缺省不是“不限”")
  assert.equal(normalizeCapLimit(-1), 8, "负值回落默认 8，而不是夹到 0（0 = 不限）")
  assert.equal(normalizeCapLimit(0), 0, "0 依然是不限")
  assert.equal(normalizeCapLimit(Number.NaN), 8, "NaN 也不是不限")
  const dflt = createSubagentCapGate({ limit: undefined })
  let ok = 0
  for (let i = 0; i < 9; i++) if (dflt.admit("s").ok) ok++
  assert.equal(ok, 8, "缺省上限就是 8，第 9 笔被拒 —— 旧代码 `?? 0` 会全放行")
}
console.log("   OK (denied dispatches take no slot, ask keeps one, self-child acks release by admission id, replays are deduped and counted, the default is 8 and negative values fall back to it)")

console.log("32d. the wiring: guards.cap, subagentRunning and the release keys, end to end")
{
  const cfgFile = path.join(process.env.OPENCODE_CONFIG_DIR, "team-mode.jsonc")
  fs.writeFileSync(cfgFile, `{ "subagentConcurrency": 2 }`)
  const w = makeFakeCtx({ directory: ws, agents: [] })
  const boot = await withCapturedConsole(() => plugin.setup(w.ctx))
  const ev = () => ({ sessionID: "ses_lead", agent: "team", action: "subagent", resources: [], effect: "allow" })
  const dispatch = async () => {
    const e = ev()
    await w.hook("permission.evaluate").fire(e)
    return e
  }
  const ack = async (id, result, agent = "researcher") => {
    await w.hook("tool.execute.before").fire({ tool: "subagent", sessionID: "ses_lead", agent: "team", id, input: { agent, description: `查证 ${id}`, background: true } })
    await w.hook("tool.execute.after").fire({ tool: "subagent", sessionID: "ses_lead", agent: "team", id, result })
  }
  const openChild = (sid) => ({ metadata: { sessionID: sid, status: "running" }, content: [{ type: "text", text: `The subagent is working in the background (sessionID: ${sid}).` }] })

  assert.equal((await dispatch()).effect, "allow", "第 1 笔放行")
  assert.equal((await dispatch()).effect, "allow", "第 2 笔放行")
  const d3 = await dispatch()
  assert.equal(d3.effect, "deny", "配置里的 subagentConcurrency: 2 真的接到了 permission.evaluate 上")

  // The ack for the call that took a slot: an OPEN child → registered → slot released.
  await ack("call_1", openChild("ses_kid1"))
  const d4 = await dispatch()
  assert.equal(d4.effect, "deny", "1 running + 1 在飞 = 上限，仍被拒")
  assert.match(String(d4.message), /running 1 \+ 在飞 1/, "两个数都对：running 来自 tm_join 的注册表（若 subagentRunning 没接线，这里会是 running 0），在飞从 2 掉到 1（release 真的发生了）")

  // A call that produced NO child gives its slot back, so the next dispatch passes.
  await ack("call_2", { content: [{ type: "text", text: "调用失败" }] })
  const d5 = await dispatch()
  assert.equal(d5.effect, "allow", "无子代理的调用释放位子后再派能过 —— 删掉 onCallEnd 的 release 这里会 deny")

  // A replayed ack must not free a second slot (it used to loosen the ceiling).
  await ack("call_2", { content: [{ type: "text", text: "调用失败" }] })
  assert.equal((await dispatch()).effect, "deny", "重放同一个 ack 不会放位 —— 否则上限被悄悄放松")

  // A duplicate child (register returns false) must not release either: `if (opened)`.
  await ack("call_3", openChild("ses_kid1"), "tester")
  assert.equal((await dispatch()).effect, "deny", "同一个子代理重复登记不释放位子 —— 删掉 register 包装里的 if (opened) 这里会放行")

  fs.rmSync(cfgFile, { force: true })
  await boot.value?.()
}
console.log("   OK (the ceiling from config reaches the hook, tm_join's registry feeds the running count, and both release keys are wired — switching either key or dropping if (opened) turns a case red)")


console.log("33. the v2 personality's configDefaults sit BELOW the file layers (the inert template must not shadow them)")
{
  const repoRoot = path.dirname(fileURLToPath(import.meta.url))
  const v2src = fs.readFileSync(path.join(repoRoot, "src", "host", "v2.ts"), "utf8")
  // v2 has no domain gate, so the wildcard is the personality's default.  It is
  // passed as `configDefaults` (BELOW the file layers), never written into the
  // auto-created file — a file nobody edited must not narrow the allowlist.
  assert.ok(
    /configDefaults:\s*\{\s*webfetchAllowedDomains:\s*\["\*"\]\s*\}/.test(v2src),
    "the personality defaults the allowlist to the wildcard",
  )
  const filesSrc = fs.readFileSync(path.join(repoRoot, "src", "tm", "config-files.ts"), "utf8")
  assert.ok(
    /\.\.\.\(opts\.configDefaults \?\? \{\}\), \.\.\.layered\.values/.test(filesSrc),
    "configDefaults is spread FIRST, so a file value always wins",
  )
}
console.log("   OK (the wildcard default is wired; the merge order keeps a user-edited file in charge)")

console.log("34. 任务状态卡 — 请求侧 JIT 状态注入：一条 ≤300 token 的 system 条目，hash 门控原地替换")
{
  const { STATE_CARD_MARKER, STATE_CARD_MAX_TOKENS, STATE_CARD_BOARD_CHARS, renderStateCard, applyV2StateCard } = await import("./dist/host/v2-state.js")
  const { estimateTokens } = await import("./dist/tm/config.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")

  const rowsOf = (root) =>
    fs
      .readdirSync(path.join(root, "runs"))
      .flatMap((run) =>
        fs
          .readFileSync(path.join(root, "runs", run, "steps.jsonl"), "utf8")
          .split(/\r?\n/)
          .filter(Boolean)
          .map((l) => {
            try {
              return JSON.parse(l)
            } catch {
              return null
            }
          })
          .filter(Boolean),
      )

  const tj1 = mktmp("state-card")
  // `dynamicTail: "off"` 是本组的对照（也是注册表默认）：本组钉的是 **system** 注入那一条
  // 路径的逐字节行为，尾层（`dynamicTail: "on"` 才启用）会把卡片搬到请求末尾，见组 39。
  writeCfg({ trajectoryDir: tj1, dynamicTail: "off" })
  const w = makeFakeCtx({ directory: workspace("state-card"), agents: allAgents })
  const boot = await withCapturedConsole(() => plugin.setup(w.ctx))
  const SID = "ses_state_lead"
  const KEY = `team-mode/ledger/${SID}`
  // The ledger lives in the fake `ctx.storage` — the SAME domain tm_ledger writes
  // through, so this drives the real reader (`createStorageLedgerStore.load`).
  const seedLedger = (items) =>
    w.ctx.storage._map.set(KEY, { sessionID: SID, items, updated: Date.now() })
  const isCard = (p) => String(p?.text ?? "").startsWith(STATE_CARD_MARKER)
  const req = () => ({ agent: "team", sessionID: SID, system: [], messages: [], options: {}, tools: {} })
  const fire = (e) => w.hook("session.context").fire(e)

  seedLedger([
    { id: 31, text: "把 v2 状态卡接到请求层，并让 v2-adapter 套件把三条验收钉死", status: "doing", at: 1 },
    { id: 29, text: "等用户批准 stateCard 配置键", status: "blocked", at: 2 },
  ])
  // A running child, registered the way the host reports one: an ack carrying
  // `metadata.sessionID` — so `tmRuntime.hostChildren()` (the card's real source)
  // has something to report.
  const childCall = { tool: "subagent", sessionID: SID, agent: "team", id: "call_1", input: { agent: "implementer", description: "实现状态卡", background: true } }
  await w.hook("tool.execute.before").fire(childCall)
  await w.hook("tool.execute.after").fire({
    tool: "subagent",
    sessionID: SID,
    agent: "team",
    id: "call_1",
    result: { metadata: { sessionID: "ses_ab12cd", status: "running" }, content: [{ type: "text", text: "The subagent is working in the background (sessionID: ses_ab12cd)." }] },
  })

  // ① exactly ONE card, carrying the list, the child and the board — ≤300 tokens.
  const r1 = req()
  await fire(r1)
  const cards = r1.system.filter(isCard)
  assert.equal(cards.length, 1, "lead 的请求恰好携带 1 条状态卡")
  const card = cards[0].text
  assert.match(card, /^\[Team 状态卡\]\nhash:[0-9a-f]{16}\n/, "卡片 = marker + 16 位 hex + 正文")
  assert.ok(card.includes("账本（进行 1 / 阻塞 1 / 待办 0）："), `计数来自完整账本：${card}`)
  assert.ok(card.includes("#31 [doing] 把 v2 状态卡接到请求层"), "进行中的项在卡上")
  assert.ok(card.includes("#29 [blocked]") && card.includes("（等批准）"), "阻塞项带着「等批准」的提示")
  assert.match(card, /运行子代理（1）：ses_ab12cd implementer/, "运行中的子代理（id + 角色）在卡上")
  assert.ok(card.includes("看板："), "看板根在卡上")
  assert.ok(!card.includes("上轮修剪"), "没有修剪数据时整行省略")
  assert.ok(estimateTokens(card) <= STATE_CARD_MAX_TOKENS, `卡片 ${estimateTokens(card)} token ≤ ${STATE_CARD_MAX_TOKENS}`)
  const snapshot = JSON.stringify(r1.system)

  // ② same state → byte-exact, on a replayed hook AND on a freshly assembled request.
  await fire(r1)
  assert.equal(JSON.stringify(r1.system), snapshot, "同一状态再组装：system 逐字节不变（hash 门控，一个字节都没写）")
  const r2 = req()
  await fire(r2)
  assert.equal(JSON.stringify(r2.system), snapshot, "新组装的请求也是同一串字节")

  // ③ a changed state replaces the SAME slot — the array does not grow.
  const idx = r1.system.findIndex(isCard)
  seedLedger([
    { id: 31, text: "把 v2 状态卡接到请求层，并让 v2-adapter 套件把三条验收钉死", status: "doing", at: 1 },
    { id: 29, text: "等用户批准 stateCard 配置键", status: "blocked", at: 2 },
    { id: 33, text: "新增一条：补边界测试", status: "open", at: 3 },
  ])
  await fire(r1)
  assert.equal(r1.system.length, JSON.parse(snapshot).length, "数组长度不变")
  assert.equal(r1.system.filter(isCard).length, 1, "marker 条目仍是 1 条")
  assert.equal(r1.system.findIndex(isCard), idx, "替换的是同一个位置上的那一条")
  assert.ok(r1.system[idx].text.includes("#33 [open] 新增一条"), "新账本项出现在同一条卡片里")
  assert.notEqual(r1.system[idx].text, card, "而且真的换了内容")
  const afterReplace = JSON.stringify(r1.system)
  await fire(r1)
  assert.equal(JSON.stringify(r1.system), afterReplace, "替换之后再同状态组装又是逐字节不变")

  // ④ an empty state is NOT a card (and it does not suppress the board note).
  const tj2 = mktmp("state-card-empty")
  writeCfg({ trajectoryDir: tj2, dynamicTail: "off" })
  const e2 = makeFakeCtx({ directory: workspace("state-card-empty"), agents: allAgents })
  const boot2 = await withCapturedConsole(() => plugin.setup(e2.ctx))
  e2.ctx.storage._map.set("team-mode/ledger/ses_empty", { sessionID: "ses_empty", items: [{ id: 1, text: "已经收口的一项", status: "done", at: 1 }], updated: 1 })
  const emptyReq = { agent: "team", sessionID: "ses_empty", system: [], messages: [], options: {}, tools: {} }
  await e2.hook("session.context").fire(emptyReq)
  assert.equal(emptyReq.system.filter(isCard).length, 0, "账本 0 项且 0 个运行子代理 → 整卡省略")
  assert.ok(emptyReq.system.some((p) => String(p?.text ?? "").includes("## Team Blackboard")), "…但黑板注记照旧（这一层没有碰别人的注入）")
  await boot2.value()

  // ⑤ a non-Team agent gets nothing.
  const archReq = { agent: "architect", sessionID: SID, system: [], messages: [], options: {}, tools: {} }
  await fire(archReq)
  assert.equal(archReq.system.filter(isCard).length, 0, "非 Team agent 不注入")

  // ⑥ a storage read that THROWS: nothing injected, ONE `state_skipped` row per session.
  const storage = w.ctx.storage
  const realGet = storage.get
  storage.get = async () => {
    throw new Error("boom")
  }
  const bad1 = req()
  await fire(bad1)
  const bad2 = req()
  await fire(bad2)
  storage.get = realGet
  assert.equal(bad1.system.filter(isCard).length, 0, "读账本抛错 → 不注入")
  assert.equal(bad2.system.filter(isCard).length, 0, "再抛一次也不注入")
  await boot.value()
  const rows1 = rowsOf(tj1)
  const skippedRows = rows1.filter((r) => r.step_id === "v2-state" && r.event === "state_skipped")
  assert.equal(skippedRows.length, 1, "每会话只记一条 state_skipped（两次失败不刷屏）")
  assert.match(String(skippedRows[0].why), /boom/, "轨迹行带着失败原因")
  const shutdown = rows1.find((r) => r.step_id === "v2-shutdown")
  assert.ok(shutdown, "shutdown 行照旧写出")
  assert.ok(shutdown.state_card_injected >= 1, "surface/shutdown 行带 state_card_injected 计数")
  assert.ok(shutdown.state_card_replaced >= 1, "原地替换也计数")
  assert.ok(shutdown.state_card_unchanged >= 1, "hash 命中（什么都没写）也计数")
  assert.ok(shutdown.state_card_agent_skipped >= 1, "非 Team 的跳过是数字，不是沉默")
  assert.ok(shutdown.state_card_skipped >= 1, "读取失败也计数")
  assert.equal(shutdown.state_card_threw, 0, "hook 内部没有抛错（抛错永不外溢）")

  // ⑦ `stateCard: "off"`: byte-identical to the build before this layer — it does not register.
  const tj4 = mktmp("state-card-off")
  writeCfg({ trajectoryDir: tj4, stateCard: "off", dynamicTail: "off" })
  const o = makeFakeCtx({ directory: workspace("state-card-off"), agents: allAgents })
  const bootOff = await withCapturedConsole(() => plugin.setup(o.ctx))
  o.ctx.storage._map.set(KEY, { sessionID: SID, items: [{ id: 31, text: "有进行项也不该出现", status: "doing", at: 1 }], updated: 1 })
  const offReq = { agent: "team", sessionID: SID, system: [], messages: [], options: {}, tools: {} }
  await o.hook("session.context").fire(offReq)
  assert.equal(offReq.system.filter(isCard).length, 0, "off = 不注入")
  assert.equal(
    o.hook("session.context").handlers.length + 1,
    w.hook("session.context").handlers.length,
    "off 比 on 恰好少一个 session.context handler —— 层根本没注册",
  )
  await bootOff.value()
  const rows4 = rowsOf(tj4)
  assert.equal(rows4.filter((r) => r.step_id === "v2-state").length, 0, "off 时不写 v2-state 轨迹行")

  // The off/on handler difference, stated as its own assertion rather than assumed.
  writeCfg({ trajectoryDir: mktmp("state-card-on-again"), dynamicTail: "off" })
  const onAgain = makeFakeCtx({ directory: workspace("state-card-on-again"), agents: allAgents })
  const bootOn = await withCapturedConsole(() => plugin.setup(onAgain.ctx))
  assert.equal(
    onAgain.hook("session.context").handlers.length,
    o.hook("session.context").handlers.length + 1,
    "on 比 off 恰好多一个 session.context handler —— 这就是「层不注册」的可测形式",
  )
  await bootOn.value()
  clearCfg()

  // ⑧ the layer's two gates that the wired personality cannot reach are pinned
  //    DIRECTLY (same precedent as tm_ledger's runtime onlyAgent gate): a scope
  //    that does not own `team` must leave the request byte-exact…
  const fu = makeFakeCtx({ directory: workspace("state-card-scope"), agents: allAgents })
  const layer = await applyV2StateCard(fu.ctx, {
    boardRoot: "/board",
    scope: createTeamScope(["researcher"]),
    loadLedger: async () => ({ sessionID: "s", items: [{ id: 1, text: "x", status: "doing", at: 1 }], updated: 1 }),
    children: () => [],
  })
  const foreignReq = { agent: "team", sessionID: "s", system: [] }
  await fu.hook("session.context").fire(foreignReq)
  assert.equal(foreignReq.system.length, 0, "scope 判定非 ours 的会话不注入、一个字节都不动")
  assert.equal(layer.report.foreignSkipped, 1, "而且跳过被计数（不是静默）")
  // …and `stateCard: "off"` through the layer API registers nothing at all.
  const layerOff = await applyV2StateCard(fu.ctx, {
    enabled: false,
    boardRoot: "/board",
    loadLedger: async () => null,
    children: () => [],
  })
  assert.equal(layerOff.registrations.length, 0, "enabled:false 时层不注册")
  assert.equal(layerOff.report.enabled, false, "report 也如实说它没开")
  for (const r of layer.registrations) await r.dispose()

  // ⑨ the render cap trims from the OLDEST item, and an empty state is null.
  const many = Array.from({ length: 40 }, (_, i) => ({ id: i + 1, text: "很长的一项".repeat(30), status: "open", at: i }))
  const big = renderStateCard({ ledger: { sessionID: "s", items: many, updated: 1 }, children: [], boardRoot: "/board" })
  assert.ok(estimateTokens(big) <= STATE_CARD_MAX_TOKENS, `40 条长项也压到 ${estimateTokens(big)} token ≤ ${STATE_CARD_MAX_TOKENS}`)
  assert.ok(big.includes("#40 [open]"), "最新的一项活下来")
  assert.ok(!big.includes("#1 [open]"), "裁剪从最旧的一项开始")
  assert.equal(renderStateCard({ ledger: null, children: [], boardRoot: "/board" }), null, "空状态 = null（不注入）")

  // ⑩ m5：没有 sessionID 时绝不列「运行中子代理」——那是别人的会话。
  const runningKid = { sessionID: "ses_other_kid", parentSessionID: "ses_other_parent", agent: "implementer", state: "running" }
  const noSidCard = renderStateCard({
    ledger: { sessionID: "s", items: [{ id: 1, text: "只有账本项", status: "doing", at: 1 }], updated: 1 },
    children: [runningKid],
    boardRoot: "/board",
  })
  assert.ok(noSidCard && noSidCard.includes("#1 [doing]"), "没有 sessionID 的账本项照样出卡")
  assert.ok(!noSidCard.includes("运行子代理"), "…但 children 行整行省略（m5：不猜归属）")
  const ownedCard = renderStateCard({
    ledger: { sessionID: "s", items: [{ id: 1, text: "只有账本项", status: "doing", at: 1 }], updated: 1 },
    children: [runningKid],
    boardRoot: "/board",
    sessionID: "ses_other_parent",
  })
  assert.ok(ownedCard.includes("ses_other"), "有 sessionID 且 parent 匹配时照样列出来")
  const fe = makeFakeCtx({ directory: workspace("state-card-nosid"), agents: allAgents })
  const layerE = await applyV2StateCard(fe.ctx, {
    boardRoot: "/board",
    loadLedger: async () => ({ sessionID: "", items: [{ id: 1, text: "只有账本项", status: "doing", at: 1 }], updated: 1 }),
    children: () => [runningKid],
  })
  const emptySidReq = { agent: "team", sessionID: "", system: [] }
  await fe.hook("session.context").fire(emptySidReq)
  const emptySidCards = emptySidReq.system.filter(isCard)
  assert.equal(emptySidCards.length, 1, "空 sessionID 也注入了账本卡")
  assert.ok(!emptySidCards[0].text.includes("运行子代理"), "…而卡里没有别人的子代理（m5 的人格级回归）")
  for (const r of layerE.registrations) await r.dispose()

  // ⑪ m6：超长 boardRoot + 多个子代理仍 ≤300 token，看板行被 shorten、计数仍是真值。
  const longBoard = "/" + "very-long-workspace-name-with-lots-of-segments/".repeat(12)
  assert.ok(longBoard.length > 300, `构造的看板根确实超长（${longBoard.length} 字符）`)
  const boardCard = renderStateCard({
    ledger: { sessionID: "s", items: [{ id: 1, text: "一项", status: "doing", at: 1 }], updated: 1 },
    children: Array.from({ length: 8 }, (_, i) => ({ sessionID: `ses_kid${i}00`, parentSessionID: "s", agent: "implementer", state: "running" })),
    boardRoot: longBoard,
    sessionID: "s",
  })
  assert.ok(estimateTokens(boardCard) <= STATE_CARD_MAX_TOKENS, `超长看板根 + 8 个子代理仍压到 ${estimateTokens(boardCard)} token ≤ ${STATE_CARD_MAX_TOKENS}`)
  const boardLine = boardCard.split("\n").find((l) => l.startsWith("看板："))
  assert.ok(boardLine.length <= "看板：".length + STATE_CARD_BOARD_CHARS + 1, "看板根被 shorten 到字符上限（m6）")
  assert.ok(boardCard.includes("运行子代理（8"), "children 行的计数保留真实总数（m6）")

  // ⑫ n8：shutdown 的内联字面量显式带 state_card_agent_skipped（漏了会被
  //    observationCounters 展开悄悄补上，两处必然漂移）。
  const v2srcState = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "src", "host", "v2.ts"), "utf8")
  const shStart = v2srcState.indexOf('step_id: "v2-shutdown"')
  const shEnd = v2srcState.indexOf('...observationCounters("shutdown")', shStart)
  const shutdownBlock = v2srcState.slice(shStart, shEnd)
  assert.ok(
    /state_card_agent_skipped: stateCard\.report\.agentSkipped/.test(shutdownBlock),
    "v2-shutdown 的内联字面量显式带 state_card_agent_skipped（n8）",
  )
  assert.ok(
    /state_card_cleared: stateCard\.report\.cleared/.test(shutdownBlock),
    "v2-shutdown 的内联字面量显式带 state_card_cleared（R2）",
  )

  // ⑬ R2：状态清空后旧卡必须被摘掉（宿主会跨请求保留 event.system）。
  let ledgerNow = { sessionID: "ses_clear", items: [{ id: 1, text: "先有一项", status: "doing", at: 1 }], updated: 1 }
  const fc = makeFakeCtx({ directory: workspace("state-card-clear"), agents: allAgents })
  const layerC = await applyV2StateCard(fc.ctx, {
    boardRoot: "/board",
    loadLedger: async () => ledgerNow,
    children: () => [],
  })
  const sysC = []
  const clearReq = { agent: "team", sessionID: "ses_clear", system: sysC }
  await fc.hook("session.context").fire(clearReq)
  assert.equal(sysC.filter(isCard).length, 1, "先注入一张卡")
  ledgerNow = { sessionID: "ses_clear", items: [{ id: 1, text: "已经收口", status: "done", at: 1 }], updated: 2 }
  await fc.hook("session.context").fire(clearReq)
  assert.equal(sysC.filter(isCard).length, 0, "账本清空后旧卡被摘掉（R2：不留高估形态）")
  assert.equal(layerC.report.cleared, 1, "…并计入 cleared")
  assert.equal(layerC.report.empty, 0, "empty 只计「本来就没有卡」")
  await fc.hook("session.context").fire(clearReq)
  assert.equal(layerC.report.empty, 1, "没有卡可摘时才计 empty")
  assert.equal(layerC.report.cleared, 1, "cleared 不再增长")
  for (const r of layerC.registrations) await r.dispose()
}
console.log("   OK (one ≤300-token card with a 16-hex hash gate: same state byte-exact, a change replaces the same slot, empty state omitted, a failed read counted once, off = not registered)")


console.log("36. 窗口占用条目 — 独立 system 条目：最近 5% 分桶、同档逐字节不变、变档原地替换、不可得即摘除")
{
  const { STATE_CARD_MARKER, WINDOW_MARKER, windowBucket, renderWindowEntry } = await import("./dist/host/v2-state.js")
  const { createUsagePercent } = await import("./dist/host/v2-usage.js")

  // ---- pure: the bucket and the entry shape ----
  assert.equal(windowBucket(42), 40, "42% → 40%（最近 5% 的整数倍）")
  assert.equal(windowBucket(46), 45, "46% → 45%")
  assert.equal(windowBucket(47.5), 50, "47.5% → 50%")
  assert.equal(windowBucket(Number.NaN), 0, "非数字不会变成 NaN%")
  const entry = renderWindowEntry(40, "lxns/glm")
  assert.equal(entry, `${WINDOW_MARKER}\nhash:${entry.split("\n")[1].slice(5)}\n窗口：40% · 模型 lxns/glm`, "条目 = marker + hash 行 + 一行占用")
  assert.match(entry, /^\[Team 窗口占用\]\nhash:[0-9a-f]{16}\n窗口：40% · 模型 lxns\/glm$/, "条目形状固定")

  const CATbig = [{ id: "glm", providerID: "lxns", modelID: "glm", limit: { context: 100000, output: 1000 } }]

  // ---- pure: the reader never guesses a denominator ----
  const noCat = makeFakeCtx({ directory: workspace("state-window-nocat"), agents: [], models: [] })
  const zeroReader = createUsagePercent(noCat.ctx)
  assert.equal(await zeroReader("s", [{ usage: { input: 1000 } }]), null, "没有目录 = 没有分母 → null，不是 0%")
  assert.equal(await zeroReader("s", []), null, "没有用量 → null")

  const root = mktmp("state-window")
  writeCfg({ trajectoryDir: path.join(root, "tj"), blackboardDir: path.join(root, "board"), dynamicTail: "off" })
  const f = makeFakeCtx({ directory: workspace("state-window"), agents: allAgents, models: CATbig })
  const boot = await withCapturedConsole(() => plugin.setup(f.ctx))
  const SID = "ses_window"
  const reader = createUsagePercent(f.ctx)
  const reading = await reader(SID, [{ role: "assistant", model: { providerID: "lxns", id: "glm" }, usage: { input: 42000 } }])
  assert.equal(reading.used, 42000, "用量来自消息自带的 usage")
  assert.equal(reading.limit, 100000, "分母来自 catalog 的 limit.context")
  assert.equal(reading.percent, 42, "42% = 42000 / 100000")

  const isWindow = (p) => String(p?.text ?? "").startsWith(WINDOW_MARKER)
  const isCard = (p) => String(p?.text ?? "").startsWith(STATE_CARD_MARKER)
  const turn = (used) => ({
    role: "assistant",
    model: { providerID: "lxns", id: "glm" },
    ...(used === null ? {} : { usage: { input: used } }),
    parts: [{ type: "text", text: "一句不用剪的正文" }],
  })
  const fire = async (messages) => {
    const req = { agent: "team", sessionID: SID, system: [], messages, options: {}, tools: {} }
    await f.hook("session.context").fire(req)
    return req
  }

  // ① 42000 tokens of a 100000 window → exactly ONE window entry at the 40% bucket.
  const r1 = await fire([turn(42000)])
  const w1 = r1.system.filter(isWindow)
  assert.equal(w1.length, 1, "恰好一条窗口占用条目")
  assert.equal(r1.system.filter(isCard).length, 0, "账本为空 ⇒ 状态卡照旧不注入（两条条目互不牵连）")
  assert.ok(w1[0].text.includes("40%"), `42000/100000 = 42% → 40% 桶：${w1[0].text}`)
  assert.ok(w1[0].text.includes("lxns/glm"), "条目里带着模型 id")
  const snapshot = JSON.stringify(r1.system)

  // ② same bucket + same model → byte-exact, on a replay AND on a fresh request.
  await f.hook("session.context").fire(r1)
  assert.equal(JSON.stringify(r1.system), snapshot, "同一档位再组装：一个字节都没写")
  const r2 = await fire([turn(42000)])
  assert.equal(JSON.stringify(r2.system), snapshot, "新组装的请求也是同一串字节")

  // ③ 46000 → 45% bucket: the SAME slot is replaced, the array does not grow.
  const idx = r1.system.findIndex(isWindow)
  const before = r1.system.length
  await f.hook("session.context").fire({ agent: "team", sessionID: SID, system: r1.system, messages: [turn(46000)], options: {}, tools: {} })
  assert.equal(r1.system.length, before, "原地替换：数组长度不变")
  assert.equal(r1.system.findIndex(isWindow), idx, "替换的是同一个位置上的那一条")
  assert.equal(r1.system.filter(isWindow).length, 1, "marker 条目仍是 1 条")
  assert.ok(r1.system[idx].text.includes("45%"), `46000/100000 = 46% → 45% 桶：${r1.system[idx].text}`)

  // ④ usage gone → the entry is REMOVED (never left claiming a stale window).
  const r3 = { agent: "team", sessionID: SID, system: r1.system.slice(), messages: [turn(null)], options: {}, tools: {} }
  await f.hook("session.context").fire(r3)
  assert.equal(r3.system.filter(isWindow).length, 0, "读不到用量 → 条目被摘掉")
  // …and with nothing to remove, the outcome is its OWN counter, not a silent pass.
  const r4 = { agent: "team", sessionID: SID, system: r3.system.slice(), messages: [turn(null)], options: {}, tools: {} }
  await f.hook("session.context").fire(r4)
  assert.equal(r4.system.filter(isWindow).length, 0, "本来就没有条目时也不注入")

  // ⑤ no catalog = no denominator → the entry never appears at all.
  const rootNoCat = mktmp("state-window-nocat2")
  writeCfg({ trajectoryDir: path.join(rootNoCat, "tj"), blackboardDir: path.join(rootNoCat, "board"), dynamicTail: "off" })
  const fnc = makeFakeCtx({ directory: workspace("state-window-nocat2"), agents: allAgents, models: [] })
  const bootNoCat = await withCapturedConsole(() => plugin.setup(fnc.ctx))
  const rnc = { agent: "team", sessionID: SID, system: [], messages: [turn(42000)], options: {}, tools: {} }
  await fnc.hook("session.context").fire(rnc)
  assert.equal(rnc.system.filter(isWindow).length, 0, "模型表里没有这个模型 → 整条不显示（绝不猜窗口）")
  await bootNoCat.value()

  await boot.value()
  const rows = fs
    .readdirSync(path.join(root, "tj", "runs"))
    .flatMap((run) =>
      fs
        .readFileSync(path.join(root, "tj", "runs", run, "steps.jsonl"), "utf8")
        .split(/\r?\n/)
        .filter(Boolean)
        .map((l) => {
          try {
            return JSON.parse(l)
          } catch {
            return null
          }
        })
        .filter(Boolean),
    )
  const shutdown = rows.find((r) => r.step_id === "v2-shutdown")
  assert.ok(shutdown, "shutdown 行照旧写出")
  assert.ok(shutdown.state_window_injected >= 2, "注入/替换都计入 state_window_injected")
  assert.ok(shutdown.state_window_unchanged >= 1, "同档位不计为写（state_window_unchanged）")
  assert.ok(shutdown.state_window_cleared >= 1, "摘除计入 state_window_cleared")
  assert.ok(shutdown.state_window_absent >= 1, "本来就没有这条条目也计数（state_window_absent）")

  const v2srcWin = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "src", "host", "v2.ts"), "utf8")
  for (const field of ["state_window_injected", "state_window_unchanged", "state_window_cleared", "state_window_absent"]) {
    assert.equal(
      (v2srcWin.match(new RegExp(`${field}: stateCard\\.report\\.window`, "g")) ?? []).length,
      2,
      `${field} 在 surface 与 shutdown 两行都带（两处口径必须一致）`,
    )
  }
}
console.log("   OK (窗口占用是独立条目：42%→40%/46%→45% 分桶，同档逐字节不变、变档原地替换、不可得即摘除；没有目录就是 null，不是 0%)")

console.log("36b. 缓存命中 — cacheStatsOf 的分母口径（没报 cache → null，不是 0%）、每请求一行 v2-cache、tm_stats 的命中率小节")
{
  const { cacheStatsOf, createUsagePercent } = await import("./dist/host/v2-usage.js")
  const { WINDOW_MARKER } = await import("./dist/host/v2-state.js")
  const { summarizeEvents, renderStats } = await import("./dist/tm/stats.js")

  // ---- pure: the four cases a hit rate has to keep apart ----
  const model = { providerID: "lxns", id: "glm" }
  const withCache = { used: 12000, limit: 100000, percent: 12, model, cache: { read: 9000, write: 2000, input: 1000, present: true } }
  assert.equal(cacheStatsOf(withCache).hitRate, 0.75, "9000 / (9000+2000+1000) = 0.75")
  assert.deepEqual(
    [cacheStatsOf(withCache).read, cacheStatsOf(withCache).write, cacheStatsOf(withCache).input],
    [9000, 2000, 1000],
    "原始三值原样给出",
  )
  const noCacheReport = { ...withCache, cache: { read: 0, write: 0, input: 1000, present: false } }
  assert.equal(cacheStatsOf(noCacheReport).hitRate, null, "provider 没报 cache ⇒ null，不是 0（缺字段不等于 0 命中）")
  assert.equal(cacheStatsOf({ ...withCache, cache: { read: 0, write: 0, input: 0, present: true } }).hitRate, null, "三值全 0 ⇒ 分母 0 ⇒ null，绝不除零")
  assert.equal(cacheStatsOf({ ...withCache, cache: { read: 0, write: 0, input: 500, present: true } }).hitRate, 0, "报了 cache 且 read=0、有 input ⇒ 真的是 0%")
  assert.equal(cacheStatsOf(null).hitRate, null, "没有读数 ⇒ null")

  // ---- the reader carries the SAME block's cache counters (or none at all) ----
  const CAT = [{ id: "glm", providerID: "lxns", modelID: "glm", limit: { context: 100000 } }]
  const nocat = makeFakeCtx({ directory: workspace("cache-nocat"), agents: [], models: [] })
  assert.equal(
    await createUsagePercent(nocat.ctx)("s", [{ usage: { input: 1000, cache: { read: 9000, write: 2000 } } }]),
    null,
    "没有目录 = 没有读数 —— 缓存行也不会凭空出现",
  )
  const cat = makeFakeCtx({ directory: workspace("cache-cat"), agents: [], models: CAT })
  const readCat = createUsagePercent(cat.ctx)
  const cached = await readCat("s", [{ model, usage: { input: 1000, cache: { read: 9000, write: 2000 } } }])
  assert.equal(cached.cache.read, 9000, "读数里带着 cache.read")
  assert.equal(cached.cache.present, true, "…并标明这个 provider 报了 cache")
  const plain = await readCat("s", [{ model, usage: { input: 1000 } }])
  assert.equal(plain.cache.present, false, "没有 cache 字段 ⇒ present=false")
  assert.equal(cacheStatsOf(plain).hitRate, null, "…因此命中率是 null，不是 0")

  // ---- end to end: one row per request that HAD a reading ----
  const root = mktmp("cache-stats")
  writeCfg({ trajectoryDir: path.join(root, "tj"), blackboardDir: path.join(root, "board"), dynamicTail: "off" })
  const f = makeFakeCtx({ directory: workspace("cache-stats"), agents: allAgents, models: CAT })
  const boot = await withCapturedConsole(() => plugin.setup(f.ctx))
  const SID = "ses_cache"
  const fire = async (messages) => {
    const req = { agent: "team", sessionID: SID, system: [], messages, options: {}, tools: {} }
    await f.hook("session.context").fire(req)
    return req
  }
  await fire([{ role: "assistant", model: { providerID: "lxns", id: "glm" }, usage: { input: 1000, cache: { read: 9000, write: 2000 } } }])
  await fire([{ role: "assistant", model: { providerID: "lxns", id: "glm" }, usage: { input: 42000 } }])
  await fire([{ role: "assistant", model: { providerID: "lxns", id: "glm" }, parts: [{ type: "text", text: "没有 usage 的一轮" }] }])
  await boot.value()
  const rows = fs
    .readdirSync(path.join(root, "tj", "runs"))
    .flatMap((run) =>
      fs
        .readFileSync(path.join(root, "tj", "runs", run, "steps.jsonl"), "utf8")
        .split(/\r?\n/)
        .filter(Boolean)
        .map((l) => {
          try {
            return JSON.parse(l)
          } catch {
            return null
          }
        })
        .filter(Boolean),
    )
  const cacheRows = rows.filter((r) => r.tool === "host" && r.step_id === "v2-cache" && r.event === "cache")
  assert.equal(cacheRows.length, 2, "有读数的两轮各一行；没有 usage 的那轮一行都没有")
  const [rowA, rowB] = cacheRows
  assert.equal(rowA.hit, 9000, "轨迹行带 cache.read")
  assert.equal(rowA.read, 9000, "…同一数值的可读别名也在")
  assert.equal(rowA.write, 2000, "轨迹行带 cache.write")
  assert.equal(rowA.input, 1000, "轨迹行带 input")
  assert.equal(rowA.rate, 0.75, "rate = 0.75（两位小数以内）")
  assert.equal(rowB.rate, null, "provider 没报 cache 的那轮：rate 是 null，不是 0")
  assert.equal(rowB.hit, 0, "…read 记 0（缺失记 0），但 rate 不因此变成 0")
  // The row is numbers only — it may never carry prose or a path.
  for (const r of cacheRows) {
    assert.deepEqual(
      Object.keys(r).filter((k) => !["ts", "run_id", "tool", "step_id", "event", "api", "hit", "read", "write", "input", "rate"].includes(k)),
      [],
      "轨迹行只有数值字段，没有任何正文/路径",
    )
  }

  // ---- A: a model the catalog does NOT describe still gets its cache row ----
  // The真机 case (2.2.0 + 1.9.0): the session runs a private deployment absent from
  // `ctx.model.list()`, so there is no percent — but the provider's cache counters are
  // a measurement with no denominator to look up. Tying the row to the window made the
  // meter read "没有 v2-cache 行", i.e. "caching never happens".
  const rootOff = mktmp("cache-offcatalog")
  writeCfg({ trajectoryDir: path.join(rootOff, "tj"), blackboardDir: path.join(rootOff, "board"), dynamicTail: "off" })
  const fOff = makeFakeCtx({ directory: workspace("cache-offcatalog"), agents: allAgents, models: [] })
  const bootOff = await withCapturedConsole(() => plugin.setup(fOff.ctx))
  const SID_OFF = "ses_cache_offcatalog"
  const OUTSIDE = { providerID: "lxns-hikari", id: "deepseek-ai/DeepSeek-V4.1-Flash-1017" }
  const fireOff = async (messages) => {
    const req = { agent: "team", sessionID: SID_OFF, system: [], messages, options: {}, tools: {} }
    await fOff.hook("session.context").fire(req)
    return req
  }
  const offTurn1 = await fireOff([
    { role: "assistant", model: OUTSIDE, usage: { input: 1000, cache: { read: 9000, write: 2000 } }, parts: [{ type: "text", text: "一句正文" }] },
  ])
  assert.equal(
    offTurn1.system.filter((p) => String(p?.text ?? "").startsWith(WINDOW_MARKER)).length,
    0,
    "目录里没有这个模型 ⇒ 窗口占用条目整条不显示（绝不用回退窗口冒充测量值）",
  )
  await fireOff([{ role: "assistant", model: OUTSIDE, parts: [{ type: "text", text: "没有 usage 的一轮" }] }])
  await bootOff.value()
  const offRows = fs
    .readdirSync(path.join(rootOff, "tj", "runs"))
    .flatMap((run) =>
      fs
        .readFileSync(path.join(rootOff, "tj", "runs", run, "steps.jsonl"), "utf8")
        .split(/\r?\n/)
        .filter(Boolean)
        .map((l) => {
          try {
            return JSON.parse(l)
          } catch {
            return null
          }
        })
        .filter(Boolean),
    )
  const offCache = offRows.filter((r) => r.tool === "host" && r.step_id === "v2-cache" && r.event === "cache")
  assert.equal(offCache.length, 1, "有 usage 的那一轮写一行 v2-cache；没有 usage 的那一轮零行（不是 0%）")
  assert.equal(offCache[0].read, 9000, "行里带 cache.read")
  assert.equal(offCache[0].write, 2000, "…cache.write")
  assert.equal(offCache[0].input, 1000, "…input")
  assert.equal(offCache[0].rate, 0.75, "9000/(9000+2000+1000)=0.75 —— 命中率不需要窗口")
  assert.equal(offRows.filter((r) => r.step_id === "v2-shutdown").length, 1, "shutdown 行照旧写出（这一轮确实跑完）")

  // ---- the tm_stats section ----
  const ts = new Date(1_700_000_000_000).toISOString()
  const md = renderStats(
    summarizeEvents([
      { ts, tool: "tm_read", step_id: "s1", event: "call" },
      { ts, tool: "host", step_id: "v2-cache", event: "cache", hit: 9000, read: 9000, write: 2000, input: 1000, rate: 0.75 },
      { ts, tool: "host", step_id: "v2-cache", event: "cache", hit: 0, read: 0, write: 0, input: 1000, rate: null },
    ]),
    { runDirs: 1, roots: [] },
  )
  assert.ok(md.includes("### 缓存命中"), "有「缓存命中」小节")
  assert.ok(md.includes("各 provider 对 cache.read / cache.write 的定义不同"), "口径 caveat 在（跨 provider 不可直接比较）")
  assert.ok(md.includes("**75.0%**"), "命中率保留 1 位小数")
  assert.ok(md.includes("cache.read 9,000") && md.includes("cache.write 2,000") && md.includes("input 1,000"), "原始三值都在")
  assert.ok(md.includes("1 行 `v2-cache`"), "样本行数只数与命中率可算的行")
  assert.ok(md.includes("另有 1 行 provider 未报 cache"), "算不出来的行数可见，不是悄悄丢掉")
  assert.ok(!md.includes("- `v2-cache` · "), "v2-cache 不进「启动与人格」小节（每请求一行会把那里刷满）")

  const emptyMd = renderStats(
    summarizeEvents([{ ts, tool: "tm_read", step_id: "s1", event: "call" }]),
    { runDirs: 1, roots: [] },
  )
  assert.ok(emptyMd.includes("没有 v2-cache 行（不是 0% 命中）"), "一个样本都没有 ⇒ 明说没有行，不是 0% 命中")
}
console.log("   OK (9000/12000 = 0.75；缺 cache 与三值全 0 都是 null 而不是 0%；有读数才写一行 v2-cache，没 usage 零行；目录缺模型时 v2-cache 照写而窗口条目仍不出现；tm_stats 有样本给三值+1 位小数，无样本说「不是 0%」)")

console.log("39. 易变上下文尾部注入 dynamicTail — system 逐字节稳定；状态卡/窗口/重试/拆分建议合并为请求末尾一条消息")
{
  const { DYNAMIC_TAIL_MARKER, DYNAMIC_TAIL_MESSAGE_ID, createDynamicSink, renderDynamicTail, firstTextOf, isDynamicTailMessage, applyV2DynamicTail } =
    await import("./dist/host/v2-tail.js")
  const { STATE_CARD_MARKER } = await import("./dist/host/v2-state.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")
  const { createRetryGovernor, applyV2RetryGovernor, RETRY_MARKER } = await import("./dist/host/v2-retry.js")
  const { CONFIG_KEYS } = await import("./dist/tm/config-layers.js")

  // ---- pure: 声明的渲染顺序 + 空 sink 的判据 ----
  const s0 = createDynamicSink()
  assert.equal(s0.take("nobody").size, 0, "没有内容 → 空 Map（不是 undefined）")
  s0.set("s1", "advice", "advice 正文")
  s0.set("s1", "state", "state 正文")
  s0.set("s1", "window", "window 正文")
  assert.equal(
    renderDynamicTail(s0.take("s1")),
    `${DYNAMIC_TAIL_MARKER}\n### 状态卡\nstate 正文\n### 窗口占用\nwindow 正文\n### 拆分建议\nadvice 正文`,
    "渲染顺序是声明固定的 state → window → retry → advice（不靠 Map 插入顺序）",
  )
  assert.ok(!isDynamicTailMessage({ role: "user", content: [{ type: "text", text: "普通消息" }] }), "普通消息不会被认成尾部")

  // ---- the key ----
  const spec = CONFIG_KEYS.find((k) => k.key === "dynamicTail")
  assert.ok(spec, "dynamicTail 在注册表里")
  assert.equal(spec.type, "string", "type = string")
  assert.equal(spec.default, "off", "默认 off（宿主 2.1.x 会把追加消息当作真实用户消息持久化并回放，实测 2026-10-22）")
  assert.deepEqual(spec.enum, ["on", "off"], "enum = on / off")
  assert.match(String(spec.doc), /前缀缓存/, "doc 说明它保的是前缀缓存")
  assert.match(String(spec.doc), /持久化并回放/, "doc 写明默认关闭的实测原因")

  const tjOn = mktmp("dynamic-tail")
  // 默认已是 off：本组测的是尾部注入这条路径，必须显式开启。
  writeCfg({ trajectoryDir: tjOn, dynamicTail: "on" })
  const h = makeFakeCtx({ directory: workspace("dynamic-tail"), agents: allAgents })
  const boot = await withCapturedConsole(() => plugin.setup(h.ctx))
  const SID = "ses_tail_lead"
  const KEY = `team-mode/ledger/${SID}`
  const seed = (items) => h.ctx.storage._map.set(KEY, { sessionID: SID, items, updated: Date.now() })
  const req = (messages = []) => ({ agent: "team", sessionID: SID, system: [], messages, options: {}, tools: {} })
  const fire = async (r) => {
    await h.hook("session.context").fire(r)
    return r
  }
  const tailsOf = (r) => r.messages.filter((m) => isDynamicTailMessage(m))
  const isCard = (p) => String(p?.text ?? "").startsWith(STATE_CARD_MARKER)

  // ① system 稳定：账本变化前后各组装一次，system 逐字节相同；尾部恰好一条
  seed([{ id: 31, text: "把易变注入搬到请求末尾", status: "doing", at: 1 }])
  const r1 = await fire(req())
  assert.equal(r1.system.filter(isCard).length, 0, "状态卡不在 system 里（那是前缀缓存最值钱的部分）")
  const t1 = tailsOf(r1)
  assert.equal(t1.length, 1, "请求末尾恰好一条动态上下文消息")
  const text1 = firstTextOf(t1[0])
  assert.ok(text1.startsWith(DYNAMIC_TAIL_MARKER), "首行是 [Team 动态上下文]")
  assert.equal(t1[0].id, DYNAMIC_TAIL_MESSAGE_ID, "消息 id 是我们铸造的那个")
  assert.equal(t1[0].role, "user", "形状 = role:user + content[type:text]")
  assert.equal(t1[0].content?.[0]?.synthetic, true, "part 带 synthetic:true（宿主用它区分注入上下文与用户输入）")
  assert.ok(text1.includes(STATE_CARD_MARKER) && text1.includes("#31 [doing]"), `状态卡内容在尾部消息里：${text1.slice(0, 120)}`)
  assert.equal(r1.messages[r1.messages.length - 1], t1[0], "它是消息数组的最后一条")
  const system1 = JSON.stringify(r1.system)

  seed([
    { id: 31, text: "把易变注入搬到请求末尾", status: "doing", at: 1 },
    { id: 33, text: "新增一条：补边界测试", status: "open", at: 2 },
  ])
  const r2 = await fire(req())
  assert.equal(JSON.stringify(r2.system), system1, "账本变化后 system 逐字节相同（前缀缓存因此可以命中）")
  assert.ok(firstTextOf(tailsOf(r2)[0]).includes("#33 [open]"), "变化只出现在尾部")

  // ② 不累积：把上一轮的 messages（含尾部消息）再喂回去 → 仍然只有一条
  const r3 = await fire(req(r2.messages))
  assert.equal(tailsOf(r3).length, 1, "旧的尾部被剥离后重建：仍然只有 1 条")
  assert.equal(r3.messages.length, r2.messages.length, "消息数组长度不增长")
  assert.ok(firstTextOf(tailsOf(r3)[0]).includes("#33 [open]"), "重建的那条带着当前账本")

  // ③ 重放安全 + 空 sink 一个字节都不动（这正是 off 对照所依赖的）
  const replayBefore = JSON.stringify(r3.messages)
  await h.hook("session.context").fire(r3)
  assert.equal(JSON.stringify(r3.messages), replayBefore, "同一份请求重放：sink 已空 ⇒ 消息数组逐字节不变（不会删掉刚追加的那条）")
  seed([])
  const r4 = await fire(req(r3.messages))
  assert.equal(JSON.stringify(r4.messages), replayBefore, "空 sink ⇒ 消息数组一字不动（含旧的尾部）")

  // ④ off：状态卡回到 system，且没有尾部消息；handler 恰好少一个（层没注册）
  const tjOff = mktmp("dynamic-tail-off")
  writeCfg({ trajectoryDir: tjOff, dynamicTail: "off" })
  const o = makeFakeCtx({ directory: workspace("dynamic-tail-off"), agents: allAgents })
  const bootOff = await withCapturedConsole(() => plugin.setup(o.ctx))
  o.ctx.storage._map.set(KEY, { sessionID: SID, items: [{ id: 31, text: "off 下回到 system", status: "doing", at: 1 }], updated: 1 })
  const rOff = { agent: "team", sessionID: SID, system: [], messages: [], options: {}, tools: {} }
  await o.hook("session.context").fire(rOff)
  assert.equal(rOff.messages.length, 0, "off：没有任何尾部消息")
  assert.equal(rOff.system.filter(isCard).length, 1, "off：状态卡回到 system（1.9.x 前的行为）")
  assert.ok(String(rOff.system.find(isCard).text).startsWith(`${STATE_CARD_MARKER}\nhash:`), "off：卡片形状与改动前一致（marker + hash 行）")
  assert.equal(
    o.hook("session.context").handlers.length + 1,
    h.hook("session.context").handlers.length,
    "off 比 on 恰好少一个 session.context handler —— 尾层根本没注册",
  )
  await bootOff.value()

  // ⑤ 重试指令：on 进尾部、system 无它；off 回到 system
  const rf = makeFakeCtx({ directory: workspace("dynamic-tail-retry"), agents: [] })
  const scope5 = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))
  const sink5 = createDynamicSink()
  const gov5 = createRetryGovernor({ baseMs: 5000, maxMs: 60000, jitter: 0, breakAfter: 5, cooldownMs: 60000, random: () => 0.5 })
  const retryOn = await applyV2RetryGovernor(rf.ctx, { scope: scope5, governor: gov5, sink: sink5 })
  const tail5 = await applyV2DynamicTail(rf.ctx, { scope: scope5, sink: sink5 })
  gov5.observe("quota exceeded", { sessionID: "ses_tail_retry" })
  const rr = { agent: "team", sessionID: "ses_tail_retry", system: [], messages: [], tools: {} }
  await rf.hook("session.context").fire(rr)
  assert.equal(rr.system.length, 0, "on：system 里没有重试指令")
  assert.equal(rr.messages.length, 1, "on：指令落在末尾那条消息里")
  const retryText = firstTextOf(rr.messages[0])
  assert.ok(retryText.startsWith(DYNAMIC_TAIL_MARKER) && retryText.includes(RETRY_MARKER), "on：尾部消息带着重试指令")
  assert.ok(retryText.includes("5 秒"), `on：指令里的确切秒数没丢：${retryText}`)
  assert.equal(retryOn.report.directivesInjected, 1, "on：注入照旧计数")
  assert.ok(tail5.report.messages >= 1, "on：尾层记下追加次数")

  const of = makeFakeCtx({ directory: workspace("dynamic-tail-retry-off"), agents: [] })
  const gov6 = createRetryGovernor({ baseMs: 5000, maxMs: 60000, jitter: 0, breakAfter: 5, cooldownMs: 60000, random: () => 0.5 })
  const retryOff = await applyV2RetryGovernor(of.ctx, { scope: scope5, governor: gov6 })
  gov6.observe("quota exceeded", { sessionID: "ses_tail_retry" })
  const ro = { agent: "team", sessionID: "ses_tail_retry", system: [], messages: [], tools: {} }
  await of.hook("session.context").fire(ro)
  assert.equal(ro.messages.length, 0, "off：没有尾部消息")
  assert.equal(ro.system.length, 1, "off：指令回到 system")
  assert.ok(String(ro.system[0].text).includes(RETRY_MARKER), "off：system 里就是那条指令")
  assert.equal(retryOff.report.directivesInjected, 1, "off：注入同样计数")

  // ⑥ 观测两行都带 dynamic_tail*
  await boot.value()
  const tjRows = fs
    .readdirSync(path.join(tjOn, "runs"))
    .flatMap((run) =>
      fs
        .readFileSync(path.join(tjOn, "runs", run, "steps.jsonl"), "utf8")
        .split(/\r?\n/)
        .filter(Boolean)
        .map((l) => {
          try {
            return JSON.parse(l)
          } catch {
            return null
          }
        })
        .filter(Boolean),
    )
  const shutdown = tjRows.find((r) => r.step_id === "v2-shutdown")
  assert.ok(shutdown, "shutdown 行照旧写出")
  assert.equal(shutdown.dynamic_tail, "on", "shutdown：dynamic_tail = on")
  assert.ok(shutdown.dynamic_tail_msgs >= 2, "shutdown：追加次数是数字")
  assert.ok(shutdown.dynamic_tail_bytes > 0, "shutdown：累计字符数是数字")
  assert.equal(shutdown.dynamic_tail_threw, 0, "shutdown：hook 内部没有抛错")
  const sameCount = (field) => (String(fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "src", "host", "v2.ts"), "utf8")).match(new RegExp(`${field}: dynamicTail\\.report`, "g")) ?? []).length
  for (const field of ["dynamic_tail", "dynamic_tail_msgs", "dynamic_tail_bytes"]) {
    assert.equal(sameCount(field), 2, `${field} 在 surface 与 shutdown 两行都带（口径一致）`)
  }
}
console.log("   OK (system 逐字节稳定且改变只出现在尾部；旧尾部被剥离不累积；重放/空 sink 一字不动；off 回到 system 且少一层；重试指令 on 进尾部 off 进 system)")

console.log("40. sessionInstructions — 易变上下文写成宿主的 keyed 指令（2.2.0）：hash 门控、清空即 remove、无缝合回退 system、put 抛错当轮保底")
{
  const { STATE_CARD_MARKER } = await import("./dist/host/v2-state.js")
  const { INSTRUCTION_KEYS, applyV2SessionInstructions, sessionInstructionsSeamOf, knownKeysOf } = await import(
    "./dist/host/v2-session-instructions.js"
  )
  const { createDynamicSink } = await import("./dist/host/v2-tail.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")
  const { CONFIG_KEYS } = await import("./dist/tm/config-layers.js")

  // ---- the key: 默认 on（缝存在时零成本，不存在时人格自己降级）----
  const spec = CONFIG_KEYS.find((k) => k.key === "sessionInstructions")
  assert.ok(spec, "sessionInstructions 在注册表里")
  assert.equal(spec.type, "string", "type = string")
  assert.equal(spec.default, "on", "默认 on")
  assert.deepEqual(spec.enum, ["on", "off"], "enum = on / off")
  assert.match(String(spec.doc), /不破缓存/, "doc 说明它不破 prompt cache")
  assert.match(String(spec.doc), /跨压缩存活/, "doc 说明跨压缩存活")
  assert.match(String(spec.doc), /自动回退到 system/, "doc 写明宿主没有该缝时的回退")

  // ---- pure: 四段 → 四个固定 key；缝的探测按字段判定 ----
  assert.deepEqual(
    ["state", "window", "retry", "advice"].map((s) => INSTRUCTION_KEYS[s]),
    ["team-state", "team-window", "team-retry", "team-advice"],
    "状态卡/窗口/重试/拆分建议 → 四个固定 key",
  )
  assert.equal(sessionInstructionsSeamOf({ session: {} }), null, "2.1.x：没有 instructions 域 ⇒ 缝不存在")
  assert.equal(sessionInstructionsSeamOf({}), null, "连 session 域都没有 ⇒ 缝不存在")
  assert.equal(
    sessionInstructionsSeamOf({ session: { instructions: { entry: { put: () => {} } } } }),
    null,
    "只有 put 没有 remove 不算缝（看到对象就认会把半条缝当成整条）",
  )
  const seamOk = sessionInstructionsSeamOf({ session: { instructions: { entry: { put: () => {}, remove: () => {} } } } })
  assert.ok(seamOk && typeof seamOk.put === "function" && typeof seamOk.remove === "function", "put + remove 才是缝")
  assert.deepEqual(knownKeysOf([{ key: "team-state" }, { key: 7 }, {}]), ["team-state"], "list() 只取字符串 key")
  assert.deepEqual(knownKeysOf({ data: [{ key: "team-retry" }] }), ["team-retry"], "list() 的 {data:[…]} 形状也认")

  // ---- pure: 层本身（sink → put/remove；hash 门控；抛错回退）----
  {
    const f = makeFakeCtx({
      directory: workspace("instr-pure"),
      sessionData: { instructions: { put: "ok", remove: "ok", list: [] } },
    })
    const scope = createTeamScope(Object.keys(agents).map((id) => id.toLowerCase()))
    const sink = createDynamicSink()
    const layer = await applyV2SessionInstructions(f.ctx, { scope, sink, enabled: true })
    assert.equal(layer.report.status, "on", "有缝 ⇒ status = on")
    assert.equal(layer.registrations.length, 1, "恰好注册一个 session.context handler")
    const ev = (system = []) => ({ agent: "team", sessionID: "ses_pure", system, messages: [], tools: {} })
    sink.set("ses_pure", "state", "卡片正文")
    const e1 = ev()
    await f.hook("session.context").fire(e1)
    assert.deepEqual(f.instructionPutCalls.map((c) => [c.sessionID, c.key, c.value]), [["ses_pure", "team-state", "卡片正文"]], "内容进 put，参数是 {sessionID,key,value}")
    sink.set("ses_pure", "state", "卡片正文")
    const e2 = ev()
    await f.hook("session.context").fire(e2)
    assert.equal(f.instructionPutCalls.length, 1, "hash 相同 ⇒ 第二次一个字节都不写")
    assert.equal(layer.report.skipped, 1, "…并且计进 skipped")
    const e3 = ev()
    await f.hook("session.context").fire(e3) // 空 sink = 内容消失
    assert.deepEqual(f.instructionRemoveCalls.map((c) => c.key), ["team-state"], "内容消失 ⇒ remove")
    assert.equal(layer.report.removed, 1, "remove 计数")
    assert.equal(layer.report.threw, 0, "全程没抛")
    // 重放：同一个事件对象再 fire 一次，什么都不做（否则会把刚 put 的条目 remove 掉）
    sink.set("ses_pure", "state", "卡片正文")
    const e4 = ev()
    await f.hook("session.context").fire(e4)
    const putAfter = f.instructionPutCalls.length
    await f.hook("session.context").fire(e4)
    assert.equal(f.instructionPutCalls.length, putAfter, "同一事件对象的重放不再 put")
    assert.equal(layer.report.replayed, 1, "重放单独计数")
  }

  // ---- ① 人格接线：lead 的账本状态进 keyed 指令，system 不含卡片；同状态不重复 put；清空即 remove ----
  const tjA = mktmp("instructions-on")
  writeCfg({ trajectoryDir: tjA }) // 默认 on
  const A = makeFakeCtx({
    directory: workspace("instructions-on"),
    agents: allAgents,
    sessionData: { instructions: { put: "ok", remove: "ok", list: [] } },
  })
  const bootA = await withCapturedConsole(() => plugin.setup(A.ctx))
  const SIDI = "ses_instr_lead"
  const LEDGER_KEY = `team-mode/ledger/${SIDI}`
  const seedI = (items) => A.ctx.storage._map.set(LEDGER_KEY, { sessionID: SIDI, items, updated: 1 })
  const reqI = () => ({ agent: "team", sessionID: SIDI, system: [], messages: [], options: {}, tools: {} })
  const fireI = async (r) => {
    await A.hook("session.context").fire(r)
    return r
  }
  const cardIn = (r) => r.system.filter((p) => String(p?.text ?? "").startsWith(STATE_CARD_MARKER))
  seedI([{ id: 41, text: "把易变上下文写成 keyed 指令", status: "doing", at: 1 }])
  const rI1 = await fireI(reqI())
  assert.equal(A.instructionPutCalls.length, 1, "第一次请求：put 恰好一次")
  assert.equal(A.instructionPutCalls[0].key, "team-state", "key = team-state")
  assert.equal(A.instructionPutCalls[0].sessionID, SIDI, "写进的是这个会话")
  assert.ok(String(A.instructionPutCalls[0].value).includes(STATE_CARD_MARKER), "value 就是那张状态卡")
  assert.ok(String(A.instructionPutCalls[0].value).includes("#41 [doing]"), "卡片内容完整（不是一行占位）")
  assert.equal(cardIn(rI1).length, 0, "system 里没有状态卡（它去了宿主的 keyed 指令）")
  assert.equal(rI1.messages.length, 0, "也没有尾部消息：instructions 通道生效时 tail 层不参与")
  const rI2 = await fireI(reqI())
  assert.equal(A.instructionPutCalls.length, 1, "同一状态的第二次请求：hash 相同 ⇒ 不再 put")
  assert.equal(cardIn(rI2).length, 0, "system 仍然干净")
  seedI([])
  const rI3 = await fireI(reqI())
  assert.deepEqual(A.instructionRemoveCalls.map((c) => c.key), ["team-state"], "账本清空 ⇒ remove 掉那条 key")
  assert.equal(A.instructionRemoveCalls[0].sessionID, SIDI, "remove 的会话也没错")
  assert.equal(cardIn(rI3).length, 0, "system 里同样没有留高估的旧卡")
  await bootA.value()
  const rowA = readDeathRows(tjA).filter((r) => r.step_id === "v2-shutdown").pop()
  assert.ok(rowA, "A 的 shutdown 行写出来了")
  assert.equal(rowA.instructions, "on", "观测：instructions = on")
  assert.ok(rowA.instructions_put >= 1, "观测：instructions_put 有出口")
  assert.ok(rowA.instructions_removed >= 1, "观测：instructions_removed 有出口")
  assert.equal(rowA.instructions_failed, 0, "观测：没有失败")
  assert.equal(rowA.instructions_absent, 0, "观测：缝在（absent=0）")

  // ---- ② 没有这个缝（2.1.x）：层不注册，状态卡回到 system，观测量报 fallback-system ----
  const tjB = mktmp("instructions-absent")
  writeCfg({ trajectoryDir: tjB })
  const B = makeFakeCtx({ directory: workspace("instructions-absent"), agents: allAgents })
  const bootB = await withCapturedConsole(() => plugin.setup(B.ctx))
  B.ctx.storage._map.set(LEDGER_KEY, { sessionID: SIDI, items: [{ id: 42, text: "无缝合回退", status: "doing", at: 1 }], updated: 1 })
  const rB = { agent: "team", sessionID: SIDI, system: [], messages: [], options: {}, tools: {} }
  await B.hook("session.context").fire(rB)
  assert.equal(cardIn(rB).length, 1, "2.1.x：状态卡回到 system（与改动前逐字节一致）")
  assert.equal(rB.messages.length, 0, "没有尾部消息（dynamicTail 仍默认 off）")
  assert.equal(
    B.hook("session.context").handlers.length + 1,
    A.hook("session.context").handlers.length,
    "无缝比有缝恰好少一个 handler —— instructions 层根本没注册",
  )
  await bootB.value()
  const rowB = readDeathRows(tjB).filter((r) => r.step_id === "v2-shutdown").pop()
  assert.equal(rowB.instructions, "fallback-system", "观测：实际值降级为 fallback-system")
  assert.equal(rowB.instructions_absent, 1, "观测：instructions_absent = 1（宿主没有这个缝）")

  // ---- ③ put 抛错：当轮回退 system.push（不丢内容），failed 计数，钩子不抛 ----
  const tjC = mktmp("instructions-throws")
  writeCfg({ trajectoryDir: tjC })
  const C = makeFakeCtx({
    directory: workspace("instructions-throws"),
    agents: allAgents,
    sessionData: { instructions: { put: new Error("put refused"), remove: "ok", list: [] } },
  })
  const bootC = await withCapturedConsole(() => plugin.setup(C.ctx))
  C.ctx.storage._map.set(LEDGER_KEY, { sessionID: SIDI, items: [{ id: 43, text: "put 抛错也要保底", status: "doing", at: 1 }], updated: 1 })
  const rC = { agent: "team", sessionID: SIDI, system: [], messages: [], options: {}, tools: {} }
  await C.hook("session.context").fire(rC) // 抛错外溢会让这一行 reject，断言因此是「钩子不抛」
  assert.equal(cardIn(rC).length, 1, "put 抛错 ⇒ 该轮 system 里有卡（内容不丢）")
  assert.equal(C.instructionPutCalls.length, 1, "put 真的被调用过（不是跳过）")
  await bootC.value()
  const rowC = readDeathRows(tjC).filter((r) => r.step_id === "v2-shutdown").pop()
  assert.equal(rowC.instructions, "on", "缝在 ⇒ 仍然报 on（失败是运行期事件，不是通道降级）")
  assert.equal(rowC.instructions_failed, 1, "观测：instructions_failed = 1")

  // ---- ④ sessionInstructions:"off"：一次 put 都不调用，system 路径与今天一致 ----
  const tjD = mktmp("instructions-off")
  writeCfg({ trajectoryDir: tjD, sessionInstructions: "off" })
  const D = makeFakeCtx({
    directory: workspace("instructions-off"),
    agents: allAgents,
    sessionData: { instructions: { put: "ok", remove: "ok", list: [] } },
  })
  const bootD = await withCapturedConsole(() => plugin.setup(D.ctx))
  D.ctx.storage._map.set(LEDGER_KEY, { sessionID: SIDI, items: [{ id: 44, text: "off 下回到 system", status: "doing", at: 1 }], updated: 1 })
  const rD = { agent: "team", sessionID: SIDI, system: [], messages: [], options: {}, tools: {} }
  await D.hook("session.context").fire(rD)
  assert.equal(D.instructionPutCalls.length, 0, "off：一次 put 都没有")
  assert.equal(D.instructionListCalls.length, 0, "off：连 list 都不问")
  assert.equal(cardIn(rD).length, 1, "off：状态卡在 system 里")
  assert.ok(String(cardIn(rD)[0].text).startsWith(`${STATE_CARD_MARKER}\nhash:`), "off：卡片形状与改动前一致（marker + hash 行）")
  assert.equal(
    D.hook("session.context").handlers.length + 1,
    A.hook("session.context").handlers.length,
    "off 比 on 恰好少一个 session.context handler",
  )
  await bootD.value()
  const rowD = readDeathRows(tjD).filter((r) => r.step_id === "v2-shutdown").pop()
  assert.equal(rowD.instructions, "off", "观测：instructions = off")

  // ---- ⑤ 两条观测行都带 instructions*（surface 与 shutdown 同一口径）----
  const v2srcI = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "src", "host", "v2.ts"), "utf8")
  for (const field of ["instructions", "instructions_put", "instructions_removed", "instructions_failed"]) {
    const hits = (v2srcI.match(new RegExp(`${field}: sessionInstructions\\.report`, "g")) ?? []).length
    assert.equal(hits, 2, `${field} 在 surface 与 shutdown 两行都带（口径一致）`)
  }
}
console.log("   OK (状态卡进 keyed 指令且 system 干净；hash 门控不重复 put；清空即 remove；无缝合回退 system 并报 fallback-system；put 抛错当轮 system 保底且不抛；off 不调用 put)")



console.log("41. computeruse MCP — 按角色删除的哨兵、两种拼写、三处实测接缝（permission.evaluate / 内层 execute / 外层 code）、轨迹落盘")
{
  const P = await import("./dist/host/v2-permissions.js")
  const S = await import("./dist/host/v2-session.js")
  const PR = await import("./dist/host/v2-probe.js")

  // (a) 两个允许角色 / 五个拒绝角色。判据是 ROLE，不是七个字面工具名——服务器升级
  //     多一个工具时，字面清单会静默漏掉它，哨兵不会。桌面只交给"专门看屏幕的那个"
  //     角色：researcher 读不可信网页 + 握鼠标是本产品最坏的组合，tester 走浏览器。
  for (const role of ["Team", "team", "computeruser", "ComputerUser"]) {
    assert.equal(P.computerUseAllowed(role), true, `${role} 允许驱动桌面`)
    assert.ok(!S.toolsToRemove({}, role).includes(P.COMPUTER_USE_CATALOG), `${role}: 整个族不进删除集合`)
  }
  for (const role of ["architect", "implementer", "reviewer", "researcher", "tester", "brainstorm"]) {
    assert.equal(P.computerUseAllowed(role), false, `${role} 不允许驱动桌面`)
    assert.ok(S.toolsToRemove({}, role).includes(P.COMPUTER_USE_CATALOG), `${role}: 整个 computeruse 族进删除集合`)
  }
  const cuPlan = S.removalPlan(agents)
  for (const role of ["architect", "implementer", "reviewer", "researcher", "tester", "brainstorm"]) {
    assert.ok(cuPlan.get(role)?.has(P.COMPUTER_USE_CATALOG), `${role} 的 removalPlan 带哨兵`)
  }
  for (const role of ["team", "computeruser"]) {
    assert.ok(!cuPlan.get(role)?.has(P.COMPUTER_USE_CATALOG), `${role} 的 removalPlan 不带哨兵`)
  }

  // (b) pattern 不是 action：`computeruse_*` 不得被翻译成一个 triple（宿主没有这个动作，
  //     声明它等于宣称一个不存在的能力）。
  const wild = P.triplesFromAgentPermission({ [P.COMPUTER_USE_CATALOG]: "deny" }, { agentName: "architect" })
  assert.equal(wild.triples.filter((t) => String(t.action).endsWith("*")).length, 0, "星号 key 不会被翻译成 action")
  assert.ok(wild.unmapped.includes(P.COMPUTER_USE_CATALOG), "…而是作为「宿主没有这个动作」被报出来")

  // (c) 两种拼写都算：直接面 `computeruse_screenshot`，Code Mode 目录 `computeruse.screenshot`
  //     ——当年的原生 browser_* 门禁就是只认一种拼写、结果什么都没治理（该层已删，教训保留）。
  const cuFake = makeFakeCtx({ directory: workspace("cu"), agents: allAgents })
  const cuLayer = await S.applyV2SessionLayer(cuFake.ctx, {
    note: "",
    noteAgents: ["Team"],
    plan: cuPlan,
    computerUseDeclared: true,
  })
  const cuSurf = (agent) => ({
    agent,
    sessionID: `ses_cu_${agent}`,
    system: [],
    messages: [],
    tools: Object.fromEntries(
      ["read", "computeruse_screenshot", "computeruse.click", "computeruse__x", "tm_stats"].map((n) => [n, { description: "d", input: {} }]),
    ),
  })
  const deniedEv = cuSurf("architect")
  await cuFake.hook("session.context").fire(deniedEv)
  for (const gone of ["computeruse_screenshot", "computeruse.click", "computeruse__x"]) {
    assert.ok(!Object.keys(deniedEv.tools).includes(gone), `architect 的请求里没有 ${gone}`)
  }
  assert.ok(Object.keys(deniedEv.tools).includes("read"), "删的是这一族，不是整个工具面")
  const allowedEv = cuSurf("computeruser")
  await cuFake.hook("session.context").fire(allowedEv)
  for (const kept of ["computeruse_screenshot", "computeruse.click"]) {
    assert.ok(Object.keys(allowedEv.tools).includes(kept), `computeruser 保留 ${kept}（允许角色不该被删）`)
  }

  // (d) 三个计数器各用一组合成工具名触发一次
  PR.resetComputerUseObservation(true)
  const typoEv = {
    agent: "architect",
    sessionID: "ses_cu_typo",
    system: [],
    messages: [],
    tools: Object.fromEntries(["read", "mcp__computeruse__screenshot"].map((n) => [n, {}])),
  }
  await cuFake.hook("session.context").fire(typoEv)
  assert.ok(Object.keys(typoEv.tools).includes("mcp__computeruse__screenshot"), "这个拼写不匹配我们的前缀，所以删不掉")
  assert.equal(cuLayer.report.computerUseLeak.architect, 1, "泄漏计数落在请求层报告里")
  const leakFields = PR.computerUseFields([])
  assert.match(
    leakFields.computeruse_deny_leak,
    /architect:mcp__computeruse__screenshot/,
    "deny_leak 带角色与名字（前缀式不成立的唯一证据）",
  )
  // 泄漏还要在 lead 的请求里可见一次：v2 没有 toast 缝，模型是唯一的传话通道。
  const leadEv = { agent: "team", sessionID: "ses_cu_lead", system: [], messages: [], tools: {} }
  await cuFake.hook("session.context").fire(leadEv)
  assert.ok(
    leadEv.system.some((p) => String(p?.text ?? "").includes("## Team Computer Use")),
    "lead 的请求里出现一次泄漏警告",
  )
  await cuFake.hook("session.context").fire(leadEv)
  assert.equal(
    leadEv.system.filter((p) => String(p?.text ?? "").includes("## Team Computer Use")).length,
    1,
    "同一请求里只加一次（宿主会重放 context，重复注入会挤占请求）",
  )

  // 允许角色的两个计数：声明了但 0 个工具 ⇒ absent；出现工具 ⇒ 名字 + seen
  PR.resetComputerUseObservation(true)
  await cuFake.hook("session.context").fire({ agent: "computeruser", sessionID: "ses_cu_r1", system: [], messages: [], tools: { read: {} } })
  assert.equal(PR.computerUseFields([]).computeruse_absent, "declared-not-seen", "声明了却一个都没出现 ⇒ absent")
  PR.resetComputerUseObservation(true)
  await cuFake.hook("session.context").fire({ agent: "computeruser", sessionID: "ses_cu_r2", system: [], messages: [], tools: { "computeruse_screenshot": {} } })
  const seenFields = PR.computerUseFields([])
  assert.equal(seenFields.computeruse_absent, "seen", "出现了工具就不是 absent")
  assert.equal(seenFields.computeruse_tools, "computeruse_screenshot", "computeruse_tools 是名字，不是形容词")
  assert.equal(seenFields.computeruse_deny_leak, "", "允许角色不产生泄漏")
  PR.resetComputerUseObservation(null)
  assert.equal(PR.computerUseFields([]).computeruse_absent, "declaration-unread", "读不到配置 ⇒ 没看到，不是没有")

  // (e) 探针摘要带上这三个字段——它们从探针已经采集的工具名里算，不新开观测面
  PR.resetComputerUseObservation(true)
  const cuSummary = probeSummary({
    // 2.4.4 widened the report with `delivery` and `envelopeTags`; this hand-built fixture
    // carries both, because `probeSummary` reads them unguarded (src/host/v2-probe.ts →
    // deliveryFields / probe_envelope_tags). The missing guards are pinned as anchor A10 in
    // group 46, not papered over here: an onSummary throw is swallowed by v2.ts and the whole
    // v2-surface row disappears, which is 「没有地方去读」 printing as 「没有」.
    delivery: new Map(),
    envelopeTags: new Set(),
    agentsSeen: [],
    toolNames: ["read", "computeruse.screenshot"],
    executed: [],
    executedAfter: [],
    actions: [],
    messages: 0,
    taskEnvelopes: 0,
    maxEnvelopeChars: 0,
    messageShapes: [],
    envelopeForms: new Set(),
    urlResources: 0,
    evaluations: 0,
    hooksMissing: [],
    ctxDomains: [],
    probeTarget: "",
    lines: 0,
  })
  assert.equal(cuSummary.computeruse_tools, "computeruse.screenshot", "摘要带出运行时量到的名字（拼写不靠假设）")
  assert.equal(cuSummary.computeruse_absent, "unobserved", "还没看过请求 ⇒ unobserved，不是 absent")

  // (f) tm_stats 的那一行：三态分开印，名字不是形容词
  const ST = await import("./dist/tm/stats.js")
  const leakRows = ST.computerUseLines({
    computeruse_tools: "computeruse_screenshot",
    computeruse_deny_leak: "architect:mcp__computeruse__screenshot",
    computeruse_absent: "seen",
  })
  assert.ok(
    leakRows.some((l) => l.includes("deny 没匹配上") && l.includes("mcp__computeruse__screenshot")),
    "tm_stats: 泄漏行点出角色与名字（不是「权限有问题」这种形容词）",
  )
  assert.ok(
    leakRows.some((l) => l.includes("JIT 不过它")),
    "tm_stats: 截图是非文本部件、不经 JIT 这条边界印在行里",
  )
  const absentRows = ST.computerUseLines({ computeruse_absent: "declared-not-seen" })
  assert.ok(absentRows.some((l) => l.includes("没注册")), "tm_stats: 声明了却没出现 ⇒ 说 server 没注册")
  const unobservedRows = ST.computerUseLines({ computeruse_absent: "unobserved" })
  assert.ok(unobservedRows.some((l) => l.includes("没观测")), "tm_stats: 没观测 ≠ 没工具")
  assert.equal(ST.computerUseLines({}).length, 0, "没有这三个字段的行不印任何东西（不凭空造句）")

  // (g) THE MEASURED WIRE FORMAT (real host 2.2.1, independent verifier):
  //     {"where":"execute.before","tool":"execute","inputKeys":["code"]}
  //     {"where":"execute.before","tool":"computeruse_control_status","inputKeys":[]}
  //     {"where":"permission.evaluate","action":"computeruse_control_status"}
  //     Three layers, and the first one is a REAL host permission seam.  The previous
  //     version of this test built `input:{program}` — a key the host never sends — so
  //     it was green against a wire format nobody uses.
  {
    const CG = await import("./dist/host/v2-computeruse-gate.js")
    const { createTeamScope } = await import("./dist/host/v2-scope.js")
    const { RunStore } = await import("./dist/tm/store.js")
    const cuScope = createTeamScope(["team", "architect", "implementer", "reviewer", "researcher", "tester", "computeruser", "brainstorm"])
    const gdir = workspace("cuGate")
    const gateFake = makeFakeCtx({ directory: gdir, agents: allAgents })
    // A REAL store: the leak row must land on disk, where tm_stats and the user can
    // read it.  The round that failed left 0 rows because the only outlet was the
    // 20 s-throttled `v2-surface` snapshot and a one-shot CLI session never flushes.
    const cuStore = new RunStore({
      projectRoot: gdir,
      blackboardDir: path.join(gdir, "bb"),
      trajectoryDir: path.join(gdir, "traj"),
      runId: "r-cu-gate",
      ttlDays: 1,
    })
    const cg = CG.applyV2ComputerUseGate(gateFake.ctx, {
      scope: cuScope,
      onLeak: (row) => cuStore.appendTrajectory({ tool: "host", step_id: "v2-computeruse", api: 2, ...row }),
    })
    const cuRows = () => {
      let text = ""
      try {
        text = fs.readFileSync(cuStore.trajectoryFile(), "utf8")
      } catch {
        return []
      }
      return text.split(/\r?\n/).filter(Boolean).map((l) => JSON.parse(l))
    }
    assert.equal(cg.registrations.length, 3, "三个接缝各一条注册：permission.evaluate + execute.before/after")
    assert.equal(cg.report.permissionSeam, true, "宿主给了 permission.hook ⇒ 主防线在位")

    PR.resetComputerUseObservation(true)

    // (g1) LAYER 1 — permission.evaluate with the MEASURED action name.  A permission
    //      hook denies by WRITING `effect`; a throw there is not a permission decision.
    const permEv = {
      action: "computeruse_control_status",
      agent: "architect",
      sessionID: "ses_cu_perm1",
      resources: ["computeruse_control_status"],
      effect: "allow",
    }
    cg.firePermission(permEv)
    assert.equal(permEv.effect, "deny", "permission 层：被拒角色 ⇒ effect 改写成 deny")
    assert.match(String(permEv.message ?? ""), /architect/, "拒绝语点名角色（问的是「谁在驱动桌面」）")
    assert.match(String(permEv.message ?? ""), /permission\.evaluate/, "说明这条拒绝来自宿主权限层")
    assert.equal(cg.report.refusedByLayer.permission, 1, "按层计数：权限层拒绝 1 次")
    assert.equal(cg.report.refusedByRole.architect, 1, "按角色计数：哪个角色试的")

    // 允许角色在同一层不被改（computeruser 是唯一有桌面控制权的专家）
    const permOk = { action: "computeruse_control_status", agent: "computeruser", sessionID: "ses_cu_perm2", resources: [], effect: "allow" }
    cg.firePermission(permOk)
    assert.equal(permOk.effect, "allow", "允许角色在权限层不被改")
    assert.equal(cg.report.callsAllowed, 1, "允许角色的观测单独计数")

    // 族名匹配是锚定在开头的：用户自己的 my_computeruse_notes 不是这一族
    const permSeenBefore = cg.report.permissionSeen
    const permOther = { action: "my_computeruse_notes", agent: "architect", sessionID: "ses_cu_perm3", resources: [], effect: "allow" }
    cg.firePermission(permOther)
    assert.equal(permOther.effect, "allow", "只匹配族名开头：用户的 my_computeruse_notes 不被误杀")
    assert.equal(cg.report.permissionSeen, permSeenBefore, "…而且不进这道门的计数")

    // 已经被更严的规则拒绝的判定：照样记数与记录，但不改写它的理由
    const permDenied = { action: "computeruse_screenshot", agent: "reviewer", sessionID: "ses_cu_perm4", resources: [], effect: "deny", message: "user said no" }
    cg.firePermission(permDenied)
    assert.equal(permDenied.message, "user said no", "宿主/用户已经拒绝的判定不被我们改写理由")

    // (g2) LAYER 2 — the INNER execute event: `tool` IS the MCP tool name, input EMPTY.
    let innerRefused = ""
    try {
      cg.fireBefore({ tool: "computeruse_control_status", agent: "architect", sessionID: "ses_cu_inner1", input: {} })
    } catch (err) {
      innerRefused = String(err?.message ?? err)
    }
    assert.match(innerRefused, /architect/, "内层事件点名角色")
    assert.match(innerRefused, /computeruse_control_status/, "内层事件点出被拒的具体工具")
    assert.equal(cg.report.innerSeen, 1, "内层事件有自己的计数（上一版就是没人看它）")
    // 完全没有 input 时必须一样拒 —— 实测事件就是 `inputKeys: []`
    let innerNoInput = ""
    try {
      cg.fireBefore({ tool: "computeruse_screenshot", agent: "implementer", sessionID: "ses_cu_inner2" })
    } catch (err) {
      innerNoInput = String(err?.message ?? err)
    }
    assert.match(innerNoInput, /implementer/, "input 完全不存在时同样拒绝（不假设参数在）")
    let innerAllowed = true
    try {
      cg.fireBefore({ tool: "computeruse_screenshot", agent: "computeruser", sessionID: "ses_cu_inner3", input: {} })
    } catch {
      innerAllowed = false
    }
    assert.ok(innerAllowed, "允许角色的内层事件放行")

    // (g3) LAYER 3 — outer program text, the MEASURED key `input.code`.
    let outerRefused = ""
    try {
      cg.fireBefore({
        tool: "execute",
        agent: "architect",
        sessionID: "ses_cu_outer1",
        input: { code: "const r = await tools.computeruse.control_status({})\nreturn r" },
      })
    } catch (err) {
      outerRefused = String(err?.message ?? err)
    }
    assert.match(outerRefused, /architect/, "外层程序文本层点名角色")
    assert.match(outerRefused, /Code Mode/, "说明为什么请求层删不到：工具在 Code Mode 目录里")
    assert.match(outerRefused, /event\.tools/, "…并点名那个删不到它的层")
    assert.match(outerRefused, /不是沙箱/, "自己说出诚实边界：文本级门禁")
    assert.ok(!outerRefused.includes("const r = await"), "拒绝语不回显程序正文（回显会把用户的源码复制进上下文）")
    assert.equal(cg.report.refusedByLayer["execute-outer"], 1, "按层计数：外层拒绝 1 次")
    // `program` 仍然读（兼容旧拼写：只认一种拼写正是这次返工的原因）
    let legacyRefused = ""
    try {
      cg.fireBefore({ tool: "execute", agent: "reviewer", sessionID: "ses_cu_outer2", input: { program: "await tools.computeruse.screenshot({})" } })
    } catch (err) {
      legacyRefused = String(err?.message ?? err)
    }
    assert.match(legacyRefused, /reviewer/, "input.program 这种旧拼写也被读")
    // 没有 input 时不猜着拒
    const seenBeforeNoInput = cg.report.seen
    cg.fireBefore({ tool: "execute", agent: "architect", sessionID: "ses_cu_outer3" })
    assert.equal(cg.report.seen, seenBeforeNoInput + 1, "没有 input 的 execute 只计为看过，不凭空拒绝")

    // 三种拼写在程序文本里都认：只认一种就是 browser_* 那次「什么都没治理」的错。
    for (const spelling of ["computer_use", "computer-use", "mcp__computeruse__screenshot"]) {
      let hit = ""
      try {
        cg.fireBefore({ tool: "execute", agent: "implementer", sessionID: `ses_cg_${spelling}`, input: { code: `await tools.${spelling}({})` } })
      } catch (err) {
        hit = String(err?.message ?? err)
      }
      assert.match(hit, /implementer/, `${spelling} 这种拼写也被拦（双拼写 + mcp__ 形式）`)
    }

    // 直接面（非 execute、非族名）不进这道门：那里由请求层的删除负责，两层职责不重叠。
    const seenBefore = cg.report.seen
    cg.fireBefore({ tool: "read", agent: "architect", sessionID: "ses_cg4", input: { code: "computeruse" } })
    assert.equal(cg.report.seen, seenBefore, "非 execute / 非族名调用不被这道门看（职责不重叠）")

    // 走宿主那条路，不是只调导出的 seam：注册到 ctx.permission.hook("evaluate") 与
    // ctx.tool.hook("execute.before") 上的那两个真的会拒 —— 否则「接缝测试通过、生产
    // 没接上」正是这个仓库最怕的形状。
    const permWired = { action: "computeruse_screenshot", agent: "architect", sessionID: "ses_cu_wire1", resources: ["computeruse_screenshot"], effect: "allow" }
    await gateFake.hook("permission.evaluate").fire(permWired)
    assert.equal(permWired.effect, "deny", "注册在 ctx.permission.hook 上的 evaluate 真的会 deny")
    let wired = ""
    try {
      await gateFake.hook("tool.execute.before").fire({
        tool: "execute",
        agent: "reviewer",
        sessionID: "ses_cu_wire2",
        input: { code: "await tools.computeruse.screenshot({})" },
      })
    } catch (err) {
      wired = String(err?.message ?? err)
    }
    assert.match(wired, /reviewer/, "注册在 ctx.tool.hook 上的 before 真的会拒（不是只有 seam 会）")
    let wiredInner = ""
    try {
      await gateFake.hook("tool.execute.before").fire({ tool: "computeruse_screenshot", agent: "reviewer", sessionID: "ses_cu_wire3", input: {} })
    } catch (err) {
      wiredInner = String(err?.message ?? err)
    }
    assert.match(wiredInner, /reviewer/, "内层事件走 ctx 那条路也真的会拒")

    // 非 Team 会话完全不动，但要记数（scope 先回答「我们有没有资格」）。
    const foreignBefore = cg.report.foreignSkipped
    let foreignThrew = ""
    const foreignPerm = { action: "computeruse_control_status", agent: "build", sessionID: "ses_cu_foreign", resources: [], effect: "allow" }
    cg.firePermission(foreignPerm)
    try {
      cg.fireBefore({ tool: "execute", agent: "build", sessionID: "ses_cu_foreign", input: { code: "tools.computeruse.control_status()" } })
    } catch (err) {
      foreignThrew = String(err?.message ?? err)
    }
    assert.equal(foreignThrew, "", "非 Team 会话的程序完全不动")
    assert.equal(foreignPerm.effect, "allow", "非 Team 会话的权限判定完全不动")
    assert.equal(cg.report.foreignSkipped, foreignBefore + 2, "…而且是记了数的跳过，不是隐形")

    // (h) THE DYNAMIC NAME — the text scan misses BY DESIGN, and that is exactly why
    //     the counting half exists.  What the host's own metadata.toolCalls proves
    //     must land ON DISK at that moment: the previous attempt's counter had only a
    //     20 s-throttled outlet and the decisive round left 0 rows.
    const rowsBefore = cuRows().length
    let dynamicThrew = ""
    try {
      cg.fireBefore({
        tool: "execute",
        agent: "architect",
        sessionID: "ses_cu_dyn",
        input: { code: 'const n = "computer" + "use"\nreturn await tools[n].control_status({})' },
      })
    } catch (err) {
      dynamicThrew = String(err?.message ?? err)
    }
    assert.equal(dynamicThrew, "", "拼出来的名字绕过程序文本层（诚实边界，不是 bug）")
    cg.fireAfter({
      tool: "execute",
      agent: "architect",
      sessionID: "ses_cu_dyn",
      result: { content: [{ type: "text", text: "ok" }], metadata: { toolCalls: [{ tool: "computeruse.control_status" }, { tool: "read" }] } },
    })
    assert.equal(cg.report.bypass, 1, "被拒角色的调用真的跑起来了 ⇒ bypass 计数")
    const cuRowsNow = cuRows()
    assert.ok(cuRowsNow.length > rowsBefore, "旁路当场写进轨迹文件（不是等 surface 快照）")
    const bypassRow = cuRowsNow.find((r) => r.event === "computeruse_bypass")
    assert.ok(bypassRow, "轨迹里有 computeruse_bypass 行")
    assert.equal(bypassRow.agent, "architect", "行里点名角色")
    assert.equal(bypassRow.cu_tool, "computeruse.control_status", "行里点名运行时量到的工具")
    assert.equal(bypassRow.step_id, "v2-computeruse", "行带自己的 step_id（tm_stats / 用户都能搜到）")
    assert.equal(cg.report.leakRows, cuRowsNow.length, "计到几行就真写了几行（报告与磁盘一致）")
    assert.match(PR.computerUseFields([]).computeruse_deny_leak, /architect:computeruse\.control_status/, "同一本账里也有角色 + 名字")
    assert.equal(PR.computerUseFields([]).computeruse_tools, "computeruse.control_status", "名字同时进 computeruse_tools")

    // 允许角色的调用是 intent，不是泄漏。
    PR.resetComputerUseObservation(true)
    const allowedBefore = cg.report.callsAllowed
    cg.fireAfter({ tool: "execute", agent: "computeruser", sessionID: "ses_cg6", result: { metadata: { toolCalls: [{ tool: "computeruse.screenshot" }] } } })
    assert.equal(cg.report.callsAllowed, allowedBefore + 1, "允许角色的 computer-use 调用单独计数")
    assert.equal(PR.computerUseFields([]).computeruse_deny_leak, "", "允许角色不产生泄漏")

    // 没有 metadata.toolCalls ⇒「没看到」，不是「0 次调用」。
    const unreadableBefore = cg.report.unreadable
    cg.fireAfter({ tool: "execute", agent: "architect", sessionID: "ses_cg7", result: { content: [] } })
    assert.equal(cg.report.unreadable, unreadableBefore + 1, "读不到 toolCalls ⇒ 记 unreadable（沉默不算通过）")

    // (h2) OFF-SURFACE：配置声明了、而且确实见到过工具名（权限层报过来的），但
    //      `event.tools` 里一个都没有 —— 这绝不能印成「server 没注册」。
    PR.resetComputerUseObservation(true)
    await cuFake.hook("session.context").fire({ agent: "architect", sessionID: "ses_cu_offsurf", system: [], messages: [], tools: { read: {} } })
    cg.firePermission({ action: "computeruse_control_status", agent: "tester", sessionID: "ses_cu_offsurf", resources: [], effect: "allow" })
    const offFields = PR.computerUseFields([])
    assert.equal(offFields.computeruse_absent, "declared-off-surface", "声明了 + 见到过工具名 + 表面 0 个 ⇒ declared-off-surface")
    assert.match(offFields.computeruse_off_surface, /computeruse_control_status/, "off_surface 字段带名字")
    const offRows = ST.computerUseLines({ ...offFields })
    assert.ok(offRows.some((l) => l.includes("Code Mode")), "tm_stats 说清是 Code Mode 目录")
    assert.ok(offRows.some((l) => l.includes("这不是「server 没注册」")), "…并且明确否认「server 没注册」这句谎")
    assert.ok(!offRows.some((l) => l.includes("多半是装完没重启宿主")), "…不再给出「没重启宿主」那个诊断（它只属于真没注册）")
    // 对照：只声明、什么都没见到 ⇒ 仍然（且只在这时）是 declared-not-seen
    PR.resetComputerUseObservation(true)
    await cuFake.hook("session.context").fire({ agent: "researcher", sessionID: "ses_cu_absent", system: [], messages: [], tools: { read: {} } })
    assert.equal(PR.computerUseFields([]).computeruse_absent, "declared-not-seen", "什么都没见到时仍是 declared-not-seen（两件事分开）")

    // summary 把「没拦住」说成没拦住，把「没写下来」也说出来。
    assert.match(CG.computerUseGateSummary(cg.report), /绕过了代码层门禁/, "summary 明说 bypass 是代码层漏掉的")
    assert.match(CG.computerUseGateSummary(cg.report), /轨迹行/, "summary 带出写了几行轨迹")
    assert.match(
      CG.computerUseGateSummary({
        seen: 0, innerSeen: 0, permissionSeen: 0, refused: 0, refusedByRole: {}, refusedByLayer: {},
        bypass: 0, callsAllowed: 0, unreadable: 0, undecidable: 0, foreignSkipped: 0,
        leakRows: 0, leakRowFailed: 0, permissionSeam: true,
      }),
      /没数据/,
      "没有一次经过时说「没数据」，不是「全部拦住了」",
    )
    // 纯函数：名字从 metadata.toolCalls 里读，读不到给 null（不是空数组）。
    assert.equal(CG.computerUseCallsIn({ metadata: { toolCalls: [{ tool: "computeruse.screenshot" }] } })[0], "computeruse.screenshot", "从 toolCalls 读名字")
    assert.equal(CG.computerUseCallsIn({}), null, "没有 toolCalls ⇒ null，「没看到」≠「0 次」")
    // 程序文本：宿主实测的键是 code，program 作兼容，两样都没有就给空串（不猜）。
    assert.equal(CG.executeProgramText({ code: "x" }), "x", "读 code（宿主实测的键）")
    assert.equal(CG.executeProgramText({ program: "y" }), "y", "program 也读（兼容旧拼写）")
    assert.equal(CG.executeProgramText({}), "", "没有程序文本 ⇒ 空串，不猜")

    // (i) BOM：PowerShell 的 `Set-Content -Encoding utf8` 默认写 BOM，宿主解析同一个文件
    //     完全正常（mcp connected server=computeruse tools=7），所以「声明了却读不出来」
    //     是错的 —— declaration-unread 只留给真正读不了的输入。
    const bomDir = workspace("cuBom")
    const body = '{\n  // 注释也照宿主的写法带上\n  "mcp": { "computeruse": { "type": "local", "command": ["uvx", "x"] } }\n}\n'
    fs.writeFileSync(path.join(bomDir, "opencode.jsonc"), "\ufeff" + body, "utf8")
    assert.equal(PR.readComputerUseDeclared(bomDir), true, "带 BOM 的配置仍然读成「已声明」")
    fs.writeFileSync(path.join(bomDir, "opencode.jsonc"), body, "utf8")
    assert.equal(PR.readComputerUseDeclared(bomDir), true, "没有 BOM 时同样为 true（对照）")
    fs.writeFileSync(path.join(bomDir, "opencode.jsonc"), "{ this is not json", "utf8")
    assert.equal(PR.readComputerUseDeclared(bomDir), null, "真正读不了 ⇒ null（不是 false，也不是 true）")

    await Promise.resolve(cg.registrations.map((r) => r?.dispose?.()))
  }

  await Promise.resolve(cuLayer.registrations.map((r) => r?.dispose?.()))
  console.log("   OK (角色判定/双拼写删除/三计数/权限层 deny + 内层空 input + 外层 input.code 三层各自拒绝、允许角色三层都放行、拼出来的名字绕过时当场写 computeruse_bypass 轨迹行、declared-off-surface 不再冒充「server 没注册」+ BOM)")
}

// 42. 未使用代码闸门 —— tsconfig 必须同时打开两个 flag，且源码在它们之下干净。
console.log("42. noUnusedLocals / noUnusedParameters 闸门 —— flag 在位 + tsc 在双 flag 下零报错")
{
  // 为什么这一条值得单独守：`npm run build` 与 run-tests 的第一步都跑 tsc，所以
  // 「没有未使用的局部变量/参数」本来是编译器负责的；这里负责的是**闸门本身不被
  // 关掉** —— 谁把 flag 关成 false，17 处存量就会重新长回来，而构建照样绿。
  // 闸门覆盖 `tsconfig.json` include 的 `src/**/*`；测试文件自身的未使用变量不在内。
  const here = path.dirname(fileURLToPath(import.meta.url))
  const tsconfigPath = path.join(here, "tsconfig.json")
  const rawCfg = fs.readFileSync(tsconfigPath, "utf8")
  // JSONC：注释先按整行剥掉再解析（宿主的规则，也是本包 config-layers 的规则）。
  const cfg = JSON.parse(rawCfg.replace(/^\s*\/\/.*$/gm, ""))
  assert.equal(cfg.compilerOptions.noUnusedLocals, true, "noUnusedLocals 仍然是 true")
  assert.equal(cfg.compilerOptions.noUnusedParameters, true, "noUnusedParameters 仍然是 true")

  // flag 在位只是声明；真正干净要看 tsc 怎么说。用 `-p` 走同一份 tsconfig，
  // 于是这一条同时也是「新增代码带着未使用变量就过不了测试」的兜底。
  const tscBin = path.join(here, "node_modules", "typescript", "bin", "tsc")
  if (fs.existsSync(tscBin)) {
    let out = ""
    let code = 0
    try {
      out = execFileSync(process.execPath, [tscBin, "--noEmit", "-p", tsconfigPath], {
        cwd: here,
        encoding: "utf8",
        stdio: ["ignore", "pipe", "pipe"],
      })
    } catch (err) {
      const e = err
      code = typeof e?.status === "number" ? e.status : 1
      out = `${e?.stdout ?? ""}${e?.stderr ?? ""}`
    }
    const unused = String(out)
      .split(/\r?\n/)
      .filter((l) => /error TS61(33|96)\b/.test(l))
    assert.equal(code, 0, `tsc 在双 flag 下必须退出 0，实际 ${code}：\n${String(out).slice(0, 600)}`)
    assert.deepEqual(unused, [], `未使用局部变量/参数必须为 0，实际：\n${unused.join("\n")}`)
    console.log("   OK (两个 flag = true · tsc --noEmit -p 零 TS6133/TS6196)")
  } else {
    console.log("   SKIP (没有本地 typescript/bin/tsc，只校验了 tsconfig 的两个 flag)")
  }
}

console.log("43. host 2.4.x 的宿主内建命名空间门禁 — automation_* / opencode_* 在 execute.before 按名字收窄")
{
  const { applyV2HostNsGate, classifyHostNsName, hostNsGateSummary, HOST_NS_PREFIXES } = await import("./dist/host/v2-hostns-gate.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")
  const ROLES = ["team", "architect", "implementer", "reviewer", "tester", "researcher", "computerUser", "brainstorm"]
  const mkGate = (sc) => {
    const hooks = []
    const rows = []
    const ctx = { tool: { hook: (name) => { hooks.push(name); return Promise.resolve({ dispose() {} }) } } }
    return { gate: applyV2HostNsGate(ctx, { scope: sc, onRow: (r) => rows.push(r) }), hooks, rows }
  }
  const attempt = (gate, ev) => {
    try { gate.fireBefore(ev); return "" } catch (e) { return String(e?.message ?? e) }
  }
  assert.deepEqual([...HOST_NS_PREFIXES], ["automation_", "opencode_"], "the roster is the two namespaces with DIRECT evidence of arriving at execute.before")

  // 0 — both hooks attach, and the registrations are held for teardown
  {
    const { gate, hooks } = mkGate(createTeamScope(ROLES))
    assert.deepEqual(hooks, ["execute.before", "execute.after"], "both execute hooks are attached under the names the host calls")
    assert.equal(gate.registrations.length, 2, "…and two disposables are handed back (a leak here means a hook nobody can unhook after a plugin reload)")
  }
  // 1 — a write-shaped name on a specialist is refused, with BOTH exits in the sentence
  {
    const { gate, rows } = mkGate(createTeamScope(ROLES))
    const msg = attempt(gate, { tool: "automation_create", agent: "implementer", sessionID: "ses_impl" })
    assert.ok(msg.length > 0, "automation_create on a specialist is refused (a cron entry a specialist minted keeps running after its round settles, with no card to stop)")
    assert.ok(msg.includes('"automations": false'), `the refusal names the user-side exit — the host's own key: ${msg.slice(0, 80)}`)
    assert.ok(msg.includes("lead"), "…and the delegation exit (T3: only the lead dispatches)")
    assert.ok(msg.includes("不要换写法反复重试"), `the refusal sends the NAME to the lead's roster instead of implying every read shape passes: ${msg.slice(0, 90)}`)
    assert.ok(!/只读探测不在拦截范围内/.test(msg), "…and the retired ABSOLUTE claim 「只读探测不在拦截范围内」 is gone — measured, a noun-shaped read probe had been refused under it, which is a tool overstating itself (goal 6)")
    assert.ok(msg.includes("execute.before"), "…and it says WHO refused, at which seam (not the host permission table)")
    assert.equal(gate.report.refused, 1, "refused is counted")
    assert.equal(gate.report.refusedByRole.implementer, 1, "per role")
    assert.equal(gate.report.refusedByTool.automation_create, 1, "per tool name")
    assert.equal(gate.report.seen, 1, "and the call is in `seen` — a refusal that is not counted reads as silence")
    assert.deepEqual(Object.keys(rows[0]), ["event", "agent", "hostns_tool"], "the trajectory row carries NAMES only, never arguments or cron expressions (R6 binds a diagnostic too)")
    assert.equal(rows[0].event, "hostns_denied", "…under its own event name")
  }
  // 1a — 2.6.0 flat session write verbs take the SAME execute.before path: a
  //      specialist (reviewer / architect) is refused + rowed, the lead passes.
  for (const tool of ["opencode_session_prompt", "opencode_session_rename"]) {
    const { gate, rows } = mkGate(createTeamScope(ROLES))
    for (const agent of ["reviewer", "architect"]) {
      const msg = attempt(gate, { tool, agent, sessionID: `ses_${agent}_${tool}` })
      assert.ok(msg.length > 0, `${tool} on ${agent} is refused at execute.before`)
      assert.ok(msg.includes("execute.before"), `${tool} refusal names the seam`)
    }
    assert.equal(gate.report.refused, 2, `${tool}: reviewer + architect refusals counted`)
    assert.deepEqual(
      rows.filter((r) => r.event === "hostns_denied").map((r) => [r.agent, r.hostns_tool]),
      [["reviewer", tool], ["architect", tool]],
      `${tool}: hostns_denied rows carry role + tool only`,
    )
    assert.equal(attempt(gate, { tool, agent: "Team", sessionID: `ses_lead_${tool}` }), "", `${tool} on the lead passes`)
    assert.equal(gate.report.leadSeen, 1, `${tool}: the lead pass is counted`)
  }
  // 1b — a NOUN-shaped name (no verb in either deciding slot) passes for every role and lands in
  //      its OWN counter and its OWN event. Refusing `opencode_models` as a fake write was the
  //      over-refusal this fixes; passing it silently would hide a naming shape nobody observed.
  {
    const { gate, rows } = mkGate(createTeamScope(ROLES))
    const thrown = ROLES.filter((r) => attempt(gate, { tool: "opencode_models", agent: r, sessionID: `s_${r}` }))
    assert.deepEqual(thrown, [], `a noun-shaped name is refused on no role (refusals: ${thrown.join(",") || "none"})`)
    assert.equal(gate.report.unshapedSeen, ROLES.length, `…all ${ROLES.length} pass through the UNSHAPED counter`)
    assert.equal(gate.report.readSeen, 0, "…and NOT through the read counter: the layer does not claim it recognised a read verb it never saw")
    assert.equal(gate.report.refused, 0, "…nothing refused")
    assert.equal(rows.filter((r) => r.event === "hostns_unshaped").length, ROLES.length, "one trajectory row per unshaped name — the shape is visible in the trail, not only in a counter")
    assert.ok(new RegExp(`形状未识放行 ${ROLES.length}`).test(hostNsGateSummary(gate.report)), "the summary prints the unshaped count (放行 and 拦住 stay different readings of the same row)")
  }
  // 1c — `execute.after` separates 拒了没拦住 from 本来就没拒. The split keys on the CALL ID the
  //      layer refused: a write-shaped call that reaches `after` with no refusal on record is the
  //      fail-open path (no role name, or the analysis threw) — the normal state, never a leak.
  {
    const { gate, rows } = mkGate(createTeamScope(ROLES))
    gate.fireBefore({ tool: "automation_create", sessionID: "ses_noagent" }) // no role → noAgentSkipped, nothing refused
    gate.fireAfter({ tool: "automation_create", agent: "tester", sessionID: "ses_noagent", id: "call_failopen" })
    assert.equal(gate.report.afterUnrefused, 1, "the fail-open arrival lands in afterUnrefused")
    assert.equal(gate.report.afterDeniedSeen, 0, "…and is NOT counted as a leak (charging it there was the misattribution this splits out)")
    assert.ok(!rows.some((r) => r.event === "hostns_after_denied"), "…and no leak row is written for it")
    const g2 = mkGate(createTeamScope(ROLES))
    attempt(g2.gate, { tool: "automation_create", agent: "tester", sessionID: "ses_d", id: "call_refused" })
    g2.gate.fireAfter({ tool: "automation_create", agent: "tester", sessionID: "ses_d", id: "call_refused" })
    assert.equal(g2.gate.report.afterDeniedSeen, 1, "a REFUSED call id that still produced a result IS the leak signal")
    assert.equal(g2.gate.report.afterUnrefused, 0, "…and the two counters never both move for one call")
    assert.ok(g2.rows.some((r) => r.event === "hostns_after_denied"), "…with its own trajectory event")
    const g3 = mkGate(createTeamScope(ROLES))
    attempt(g3.gate, { tool: "opencode_models", agent: "tester", sessionID: "ses_u" })
    g3.gate.fireAfter({ tool: "opencode_models", agent: "tester", sessionID: "ses_u" })
    assert.equal(g3.gate.report.afterUnrefused, 0, "a name that is not write-shaped is not part of the leak accounting at all")
  }
  // 2 — read-shaped names pass for ALL roles (a refused probe costs a guessing round)
  {
    for (const tool of ["automation_list", "opencode_worktree_list", "opencode_list_mcp_events", "automation_get", "automation_status"]) {
      const { gate, rows } = mkGate(createTeamScope(ROLES))
      const thrown = ROLES.filter((r) => attempt(gate, { tool, agent: r, sessionID: `s_${r}` }))
      assert.deepEqual(thrown, [], `${tool} is allowed for every role (got refusals: ${thrown.join(",") || "none"})`)
      assert.equal(gate.report.readSeen, ROLES.length, `${tool}: all ${ROLES.length} reads counted, none refused`)
      assert.equal(gate.report.refused, 0, `${tool}: no refusal happened`)
      assert.equal(rows.length, 0, `${tool}: a pass writes no trajectory line (only decisions are recorded)`)
    }
  }
  // 3 — a foreign session is left COMPLETELY alone, arguments byte-exact
  {
    const scope = createTeamScope(ROLES)
    const { gate, rows } = mkGate(scope)
    const ev = { tool: "automation_create", agent: "build", sessionID: "ses_build", input: { name: "x", cron: "* * * * *" } }
    const before = JSON.stringify(ev)
    assert.equal(attempt(gate, ev), "", "a build session's call is not ours to gate")
    assert.equal(gate.report.foreignSkipped, 1, "…counted as foreign")
    assert.equal(gate.report.seen, 0, "…and NOT counted as seen (the gated denominator stays Team-only)")
    assert.equal(rows.length, 0, "…no trajectory line either")
    assert.equal(JSON.stringify(ev), before, "…and the event's arguments are byte-exact — a guard that mutates what it skips is a second bug")
    assert.equal(scope.report.foreign, 1, "the scope itself recorded the verdict")
  }
  // 3b — `unknown` is NOT ours: no role attributed, no refusal (a guessed refusal lands on the lead)
  {
    const scope = createTeamScope(ROLES)
    const { gate } = mkGate(scope)
    assert.equal(attempt(gate, { tool: "automation_create", sessionID: "ses_never_seen" }), "", "an unattributable call is left alone")
    assert.equal(gate.report.unknownSkipped, 1, "…counted as unknown, in its OWN bucket")
    assert.equal(gate.report.foreignSkipped, 0, "…and never folded into the foreign count")
    assert.equal(scope.report.unknown, 1, "the scope counts it too (没资格治理 is a number, not a rumour)")
  }
  // 4 — the lead passes every write verb (the layer narrows the specialist roles and nothing else)
  {
    const { gate } = mkGate(createTeamScope(ROLES))
    const msgs = ["automation_create", "automation_delete", "automation_pause", "automation_resume", "opencode_worktree_create", "opencode_worktree_remove", "opencode_session_move", "opencode_session_create", "opencode_session_prompt", "opencode_session_rename"]
      .map((t) => attempt(gate, { tool: t, agent: "Team", sessionID: "ses_team" }))
    assert.ok(msgs.every((m) => m === ""), `the lead keeps every verb (refused: ${msgs.filter(Boolean).length})`)
    assert.equal(gate.report.leadSeen, msgs.length, "each is counted as a lead pass")
    assert.equal(gate.report.refused, 0, "…and nothing was refused")
  }
  // 5 — the classifier table, INCLUDING the names this layer must not claim
  {
    const cases = [
      ["automation_list", "read"], ["automation_get", "read"], ["automation_status", "read"], ["opencode_list_mcp_events", "read"],
      ["opencode_worktree_list", "read"], ["opencode_worktree_create", "mutation"], ["automation_create", "mutation"],
      ["automation_delete", "mutation"], ["automation_pause", "mutation"], ["automation_resume", "mutation"], ["opencode_session_move", "mutation"],
      ["opencode_session_create", "mutation"], ["opencode_session_prompt", "mutation"], ["opencode_session_rename", "mutation"],
      ["opencode_session_search", "unshaped"], ["opencode_session_read", "read"],
      // verbs with NO 2.6.0 probe evidence stay out of WRITE_SEGMENTS — the read tail
      // (list) still decides, and a bare speculative verb is unshaped, never a guessed write.
      ["opencode_session_fork_list", "read"], ["automation_archive_list", "read"], ["opencode_session_send", "unshaped"],
      // names with NO evidence at either seam get no rule from memory: `generate_*` never
      // reached execute.before or permission.evaluate on 2.4.4, so it is not this layer's business.
      ["generate_image", ""], ["generate_video", ""], ["browser_tabs_close", ""], ["browser_navigate", ""],
      ["read", ""], ["shell", ""], ["execute", ""], ["automation", ""], ["", ""], ["   ", ""],
    ]
    for (const [name, want] of cases) {
      assert.equal(classifyHostNsName(name), want, `classify(${name || "(blank)"}) is ${want || "not this layer's business"}`)
    }
    assert.equal(classifyHostNsName("AUTOMATION_LIST"), "", "the namespace test is on the host's EXACT id spelling — a case-variant name is not this layer's business (measured 2.4.4; the host never mints one, and refusing on a folded name would mis-gate a foreign tool: recorded as a finding, not a bug)")
    assert.equal(classifyHostNsName(" automation_list "), "read", "a padded name is trimmed, so whitespace is not a bypass either")
    // and a gated name that classify does not recognise is treated as a mutation, i.e. the
    // conservative direction — this is what the 46-anchor lead brief calls 未识别形状.
    assert.equal(classifyHostNsName("automation_whatever_new"), "unshaped", "an unrecognised verb slot is UNSHAPED, not a guessed write: it passes and is counted (measured reversal of the earlier refuse-high default — the refusal text used to assert reads were never blocked, and it lied for noun shapes)")
    for (const [n, want] of [["opencode_models", "unshaped"], ["opencode_github_mcp_resource", "unshaped"], ["automation_output", "unshaped"], ["automation_delete_output", "mutation"], ["opencode_capture_output", "mutation"], ["opencode_status_page", "read"]]) {
      assert.equal(classifyHostNsName(n), want, `classify(${n}) = ${want} (the verb table decides; \`output\` left the read list because delete_output/capture_output are writes)`)
    }
  }
  // 6 — a broken analysis FAILS OPEN: the guard protects a capability, not correctness
  {
    const bad = { names: new Set(), decide() { throw new Error("boom") }, count() { return "ours" }, agentOf() { return "" }, learn() {}, report: { ours: 0, foreign: 0, unknown: 0 } }
    const { gate } = mkGate(bad)
    assert.equal(attempt(gate, { tool: "automation_create", agent: "tester", sessionID: "ses_t" }), "", "a throwing scope never breaks the host's tool call")
    assert.equal(gate.report.threw, 1, "…and the gap is a number, not silence")
    assert.equal(gate.report.refused, 0, "…with no refusal claimed for a decision it did not make")
  }
  // 7 — the leak signal: a REFUSED call that still reaches execute.after (keyed on the call id)
  {
    const { gate, rows } = mkGate(createTeamScope(ROLES))
    attempt(gate, { tool: "automation_create", agent: "reviewer", sessionID: "ses_r", id: "call_a" })
    gate.fireAfter({ tool: "automation_create", agent: "reviewer", sessionID: "ses_r", id: "call_a" })
    gate.fireAfter({ tool: "automation_list", agent: "reviewer", sessionID: "ses_r", id: "call_b" })
    gate.fireAfter({ tool: "automation_create", agent: "team", sessionID: "ses_t", id: "call_c" })
    assert.equal(gate.report.afterDeniedSeen, 1, "only the refused call id counts; a read shape and the lead are not leaks")
    assert.equal(rows.filter((r) => r.event === "hostns_after_denied").length, 1, "…one trajectory line, under its own event name")
    assert.equal(rows.filter((r) => r.event === "hostns_after_denied")[0].agent, "reviewer", "…naming the role whose refusal did not hold")
  }
  // 8 — no role in the event: fall back to the name the scope LEARNED, never a guess
  {
    const scope = createTeamScope(ROLES)
    scope.learn("architect", "ses_arch")
    const { gate } = mkGate(scope)
    assert.ok(attempt(gate, { tool: "automation_create", sessionID: "ses_arch" }).length > 0, "the learned role is used, so an event without `agent` cannot slip a cron entry in")
    assert.equal(gate.report.refusedByRole.architect, 1, "…and the refusal is attributed to that role")
    const legacyScope = { names: new Set(ROLES), isOurs: () => true, decide: () => "ours", learn: () => {}, count: (v) => v, agentOf: () => "", report: { ours: 0, foreign: 0, unknown: 0 } }
    const g2 = mkGate(legacyScope)
    assert.equal(attempt(g2.gate, { tool: "automation_create", sessionID: "ses_never" }), "", "with no name from the event OR the scope, nothing is refused")
    assert.equal(g2.gate.report.noAgentSkipped, 1, "…counted as noAgentSkipped")
    assert.equal(g2.gate.report.seen, 1, "…while still being counted as a gated call seen")
    assert.equal(g2.gate.report.refused, 0, "…and never refused on a guess")
  }
  // 9 — no sink: the refusal still happens, and the failed row is a number
  {
    const ctx = { tool: { hook: () => Promise.resolve({ dispose() {} }) } }
    const gate = applyV2HostNsGate(ctx, { scope: createTeamScope(ROLES) })
    let verdict = "passed"
    try { gate.fireBefore({ tool: "automation_create", agent: "tester", sessionID: "s" }) } catch { verdict = "threw" }
    assert.equal(verdict, "threw", "a refusal does not depend on the trajectory sink")
    assert.equal(gate.report.rowFailed, 1, "…and 「没记下来」 is recorded as its own state")
    assert.equal(gate.report.rows, 0, "…distinct from rows actually written")
  }
  // 10 — the summary says WHICH zero it is
  {
    const empty = mkGate(createTeamScope(ROLES))
    const s0 = hostNsGateSummary(empty.gate.report)
    assert.ok(s0.includes("0 次 execute.before 命中") && s0.includes("别当成已拦截"), "zero observations reads as 「没观测」, never as 「已拦住」")
    const g = mkGate(createTeamScope(ROLES))
    attempt(g.gate, { tool: "automation_create", agent: "tester", sessionID: "s1" })
    attempt(g.gate, { tool: "automation_list", agent: "tester", sessionID: "s1" })
    const s1 = hostNsGateSummary(g.gate.report)
    assert.ok(s1.includes("观测 2 个名字") && s1.includes("拒绝 1 次") && s1.includes("generate_*"), `a non-zero summary lists observed, refused and the unruled family: ${s1.replace(/\n/g, " ").slice(0, 200)}`)
    const leak = mkGate(createTeamScope(ROLES))
    attempt(leak.gate, { tool: "automation_list", agent: "tester", sessionID: "s" })
    attempt(leak.gate, { tool: "automation_create", agent: "tester", sessionID: "s", id: "call_leak" })
    leak.gate.fireAfter({ tool: "automation_create", agent: "tester", sessionID: "s", id: "call_leak" })
    const s2 = hostNsGateSummary(leak.gate.report)
    assert.equal(leak.gate.report.afterDeniedSeen, 1, "a refused call id that still reaches execute.after is the leak")
    assert.ok(/⚠/.test(s2) && s2.includes("execute.after"), `the leak is printed with a warning marker and names the seam, not as a neutral count: ${s2.replace(/\n/g, " ").slice(0, 220)}`)
    const unref = mkGate(createTeamScope(ROLES))
    attempt(unref.gate, { tool: "automation_list", agent: "tester", sessionID: "s" }) // non-zero seen, or the summary prints the 「一次都没见到」 branch
    unref.gate.fireAfter({ tool: "automation_remove", agent: "tester", sessionID: "s" })
    const s3 = hostNsGateSummary(unref.gate.report)
    assert.ok(/fail-open 放行路径，设计内，不是泄漏/.test(s3), `an arrival with no refusal on record is described as the designed fail-open path, never as a leak: ${s3.replace(/\n/g, " ").slice(0, 220)}`)
    assert.ok(!/⚠.*execute\.after/.test(s3), "…and it carries no leak warning")
  }
  // 11 — WIRED: the personality that setup() actually booted refuses a specialist, and the
  //      boot rows carry the counters (a unit pass with a broken wiring is the failure class
  //      this suite was written for).
  {
    const nsDir = workspace("hostns")
    const nf = makeFakeCtx({ directory: nsDir, agents: allAgents })
    const boot = await withCapturedConsole(() => plugin.setup(nf.ctx))
    try {
      // teach the scope this session/agent pair, exactly as a real request would
      nf.hook("session.context").handlers.forEach((h) =>
        h({ sessionID: "ses_ns_impl", agent: "implementer", tools: {}, system: [], options: {}, model: { providerID: "p", modelID: "m" }, messages: [] }),
      )
      const ev = { tool: "automation_create", agent: "implementer", sessionID: "ses_ns_impl", input: { name: "nightly", cron: "0 3 * * *" } }
      const before = JSON.stringify(ev)
      let msg = ""
      for (const h of nf.hook("tool.execute.before").handlers) {
        try { h(ev) } catch (e) { msg += String(e?.message ?? e) }
      }
      assert.ok(msg.includes('"automations": false'), "the booted personality really refuses it (not just the module in isolation)")
      assert.equal(JSON.stringify(ev), before, "…and a refusal is a THROW, never a silent rewrite of somebody's arguments")
      // a foreign session through the SAME wired chain: untouched, no throw
      const fev = { tool: "automation_create", agent: "build", sessionID: "ses_ns_build", input: { name: "x", cron: "* * * * *" } }
      const fbefore = JSON.stringify(fev)
      let fmsg = ""
      for (const h of nf.hook("tool.execute.before").handlers) {
        try { h(fev) } catch (e) { fmsg += String(e?.message ?? e) }
      }
      assert.ok(!/宿主内建命名空间|automations": false/.test(fmsg), `a build session is not gated by this layer (its own config decides): ${fmsg.slice(0, 120)}`)
      assert.equal(JSON.stringify(fev), fbefore, "…and its arguments are byte-exact")
      const st = textOf(await Object.fromEntries(nf.tools.list().map((t) => [t.id ?? t.name, t])).tm_stats.execute({}, { sessionID: "ses_ns_impl", agent: "implementer", messageID: "m", id: "c" }))
      assert.ok(/宿主命名空间门禁|automation_/.test(st), `tm_stats renders the hostns section: ${st.slice(0, 120)}`)
    } finally {
      await boot.value?.()
      fs.rmSync(nsDir, { recursive: true, force: true })
    }
  }
  console.log("   OK (write verbs refused on seven roles with both exits named; reads allowed on eight; foreign/unknown untouched and byte-exact; lead passes; generate_* unruled by evidence; fail-open on a broken analysis; leak + sink-failure counted; wired end to end)")
}

console.log("44. 2.4.4 的传输层观测 — session.hook(\"http.request\") 只读键名与计数，绝不写 event.response")
{
  const { applyV2HttpObserve, httpObserveFields } = await import("./dist/host/v2-http-observe.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")
  const ROLES = ["team", "architect", "implementer", "reviewer", "tester", "researcher", "computerUser", "brainstorm"]
  const hookCtx = (opts = {}) => {
    const seen = []
    return {
      seen,
      ctx: {
        session: {
          hook: async (name, cb) => {
            if (opts.reject && name === "http.request") throw new Error("host refused the hook")
            if (opts.rejectSync && name === "http.request") throw new Error("sync refusal")
            seen.push({ name, cb })
            return { dispose: async () => { if (opts.disposeThrows) throw new Error("already torn down") } }
          },
        },
      },
    }
  }
  // 0 — the seam is absent: reported, not assumed, and the FIELDS are still written
  {
    const o = await applyV2HttpObserve({}, {})
    assert.equal(o.report.seamPresent, false, "no session domain → seamPresent=false (the host fact), not fired=0 (which would read as 「没有模型请求」)")
    assert.equal(o.report.registered, false, "…and nothing was registered")
    assert.deepEqual(o.registrations, [], "…no disposables either")
    const f = httpObserveFields(o.report)
    assert.equal(f.http_seam_present, false, "the row still carries the field — an absent field reads as an old build, which is the wrong answer")
    assert.equal(f.http_hook_fired, 0, "…and a real zero")
    assert.equal(Object.keys(f).length, 13, "all thirteen documented fields, every boot")
  }
  // 1 — the ADR red line: response is compared, never written
  {
    const h = hookCtx()
    const o = await applyV2HttpObserve(h.ctx, {})
    assert.equal(o.report.registered, true, "the hook is taken by a 2.4.4-shaped ctx")
    assert.deepEqual(o.registrations.length, 1, "one registration to dispose")
    const response = { status: 200, headers: { "x-a": "1" }, body: "SECRET-BODY" }
    const event = { sessionID: "ses_ours", agent: "team", model: { providerID: "p" }, response }
    const snapshot = JSON.stringify(event)
    h.seen[0].cb(event)
    assert.equal(event.response, response, "event.response is the SAME OBJECT the host handed us — no substitution")
    assert.equal(JSON.stringify(event), snapshot, "…and the whole event is byte-exact: this layer never answers a model HTTP request")
    assert.equal(o.report.responseInitiallySet, 1, "the pre-set response is COUNTED (that is the baseline evidence a takeover ADR would need)")
    assert.equal(o.report.scopedOurs, 1, "…on a session that is ours")
    assert.ok(o.report.eventKeys.get("model") === 1, "nested key NAMES are tallied at the top level, values never read")
    assert.ok(!JSON.stringify([...o.report.eventKeys.keys()]).includes("SECRET-BODY"), "the record carries key names only — R6 binds a diagnostic")
    const f = httpObserveFields(o.report)
    assert.match(String(f.http_event_keys), /sessionID=1/, "the field renders as name=count")
    // replay: the host re-fires hooks in-process
    h.seen[0].cb(event)
    assert.equal(o.report.fired, 1, "the SAME event object is not counted twice")
    assert.equal(o.report.replaysSkipped, 1, "…and the replay is its own number (「没有地方去读」 ≠ 0 次)")
    // shapes that carry no scope
    h.seen[0].cb("not-an-object")
    h.seen[0].cb(["array"])
    h.seen[0].cb(null)
    assert.equal(o.report.shapeMismatch, 3, "a non-object event is the SHAPE signal, counted three times")
    assert.equal(o.report.fired, 1, "…and NONE of them is a distinct event: a string/array/null carries no scope, so it never inflates `fired`")
    assert.equal(o.report.scopedOurs, 1, "…nor into the ours bucket")
  }
  // 2 — Team-scoped: foreign and unknown are counted and NOTHING else is recorded
  {
    const scope = createTeamScope(ROLES)
    const h = hookCtx()
    const o = await applyV2HttpObserve(h.ctx, { scope })
    h.seen[0].cb({ sessionID: "ses_build", agent: "build", response: { x: 1 }, url: "https://x/y?token=abc" })
    h.seen[0].cb({ sessionID: "ses_never_seen"})
    h.seen[0].cb({ sessionID: "ses_team_x", agent: "team", model: { providerID: "p" } })
    assert.equal(o.report.scopedForeign, 1, "a build session's request is counted in its own bucket")
    assert.equal(o.report.scopedUnknown, 1, "an unattributable one in its own")
    assert.equal(o.report.scopedOurs, 1, "and ours in ours — three states, three numbers")
    assert.equal(o.report.hasSessionField, 1, "the scoping question is answered only for OURS")
    assert.equal(o.report.responseInitiallySet, 0, "a foreign event's response is not even looked at")
    const keys = [...o.report.eventKeys.keys()]
    assert.ok(!keys.includes("url"), "a foreign event's KEY NAMES are never recorded (the leak is the whole point of the isolation rule)")
    assert.ok(keys.includes("model") && !keys.includes("providerID"), "…while ours are")
  }
  // 3 — a refusal at registration is a host fact with the host's own words
  {
    for (const opts of [{ reject: true }, { rejectSync: true }]) {
      const h = hookCtx(opts)
      const o = await applyV2HttpObserve(h.ctx, {})
      assert.equal(o.report.seamPresent, true, "the seam was THERE")
      assert.equal(o.report.registered, false, "…and the host refused it")
      assert.match(o.report.registerError, /refused the hook|sync refusal/, `the refusal carries the host's message (${JSON.stringify(opts)})`)
      assert.ok(o.report.registerError.length <= 80, "…sliced to the same 80-char bound as every other recorded error")
      assert.deepEqual(o.registrations, [], "a refused hook leaves nothing to dispose — claiming a registration the host rejected would make teardown lie about what it freed")
      assert.equal(o.report.fired, 0, "…and no observation is claimed for a hook that was never taken")
    }
    // a dispose that throws must not break teardown
    const h2 = hookCtx({ disposeThrows: true })
    const o2 = await applyV2HttpObserve(h2.ctx, {})
    await Promise.all(o2.registrations.map((r) => r.dispose()))
    assert.ok(true, "a throwing host-side dispose is swallowed (teardown never aborts on a registry already gone)")
  }
  // 4 — the render: four distinguishable states, no silent zero
  {
    const { httpObservationLines } = await import("./dist/tm/stats.js")
    const noSeam = httpObservationLines(httpObserveFields((await applyV2HttpObserve({}, {})).report))
    assert.ok(noSeam.length === 1 && noSeam[0].includes("能力行=missing") && noSeam[0].includes("别读成"), `no seam → missing, said out loud: ${noSeam[0]}`)
    const refused = { http_hook_registered: false, http_seam_present: true, http_register_error: "host refused the hook" }
    assert.ok(httpObservationLines(refused)[0].includes("宿主拒绝了注册"), "registered-but-refused names the refusal instead of the missing seam")
    const idle = { ...httpObserveFields((await applyV2HttpObserve(hookCtx().ctx, {})).report), http_hook_registered: true }
    assert.ok(httpObservationLines(idle)[0].includes("not-seen") && httpObservationLines(idle)[0].includes("没等到"), `registered, 0 fires → 「没等到」, never 「缝坏了」: ${httpObservationLines(idle)[0]}`)
    const fired = { http_hook_registered: true, http_hook_fired: 2, http_scoped_ours: 1, http_scoped_foreign: 1, http_scoped_unknown: 0, http_replays_skipped: 1, http_has_session_field: 1, http_response_initially_set: 1, http_event_keys: "sessionID=1 model=1", http_shape_mismatch: 0, http_threw: 0 }
    const line = httpObservationLines(fired).join(" ")
    assert.ok(line.includes("只读，无接管") && line.includes("本层从不写 event.response") && line.includes("unknown ≠ ours"), `the fired render states the takeover ban AND that unknown is not ours: ${line.slice(0, 200)}`)
    assert.ok(httpObservationLines({}).length === 0, "a row with no fields at all renders nothing (an old build must not be narrated)")
  }
  // 5 — the red line at the source layer: nothing anywhere assigns to a response on this path
  {
    const files = []
    const walk = (dir) => {
      for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
        const p = path.join(dir, ent.name)
        if (ent.isDirectory()) walk(p)
        else if (ent.name.endsWith(".ts")) files.push(p)
      }
    }
    walk(path.join(path.dirname(fileURLToPath(import.meta.url)), "src"))
    const writers = files
      .map((f) => [f, fs.readFileSync(f, "utf8")])
      .filter(([, code]) => /\b(event|evt|payload)\.response\s*=[^=]/.test(code))
      .map(([f]) => path.basename(f))
    assert.deepEqual(writers, [], "no src file ever assigns to event.response (ADR 2026-12-05 candidate 2: observation only; a takeover needs a new ADR)")
    const types = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "src", "host", "v2-types.ts"), "utf8")
    assert.match(types, /readonly "http\.request": V2HttpRequestEvent/, "the hook point is declared so the registration typechecks against the contract")
    assert.match(types, /response\?: unknown/, "…with response declared MUTABLE (the changelog makes it settable) — so the ban is a decision, not a compile error we never hit")
  }
  console.log("   OK (no seam → missing; response same-object + byte-exact across the call; pre-set response counted; replay skipped; shapes counted; foreign/unknown record nothing; refusals carry the host's words sliced to 80; four render states distinct; zero writes to event.response repo-wide)")
}

console.log("45. 工具交付三态 — sent / observed / inferred 各自标来源，缺字段不得渲染成 direct")
{
  const { applyV2Probe, probeSummary } = await import("./dist/host/v2-probe.js")
  const { toolDeliveryBits } = await import("./dist/tm/stats.js")
  const dir = workspace("delivery")
  const mk = async () => {
    const f = makeFakeCtx({ directory: dir, agents: [] })
    const summaries = []
    const p = await applyV2Probe(f.ctx, { env: {}, flushMs: 60_000, onSummary: (s) => summaries.push(s) })
    return { f, p, summaries }
  }
  // ① nothing reached execute → `unobserved`, which is NOT a delivery verdict
  {
    const { p, summaries } = await mk()
    p.flush(true)
    const s = summaries[summaries.length - 1]
    assert.equal(s.delivery, "unobserved", "three zeroes never read as 「no tool is delivered directly」")
    assert.equal(s.delivery_direct, 0, "…with every count explicitly zero")
    assert.equal(s.delivery_tools, "", "…and no per-tool label invented")
    const bits = toolDeliveryBits({ ...s, tools_codemode: "catalog" })
    assert.ok(bits.some((b) => b.includes("发出(sent)=catalog")), "the SENT side is labelled as ours")
    assert.ok(
      bits.some((b) => b.includes("observed)=unknown") && b.includes("探针没收到任何带工具名的 execute 事件") && b.includes("别读成 direct 或 catalog")),
      `the probe's \`unobserved\` prints as unknown PLUS its reason — never as a fifth delivery state: ${bits.join(" | ").slice(0, 260)}`,
    )
    const noField = toolDeliveryBits({ tools_codemode: "catalog", tools_in_request: "unobserved" })
    assert.ok(noField.some((b) => b.includes("observed)=unknown") && b.includes("别读成 direct")), `a line without any delivery reading prints unknown, never direct: ${noField.join(" | ").slice(0, 240)}`)
  }
  // ② the host's own boolean, three ways
  {
    const { f, p, summaries } = await mk()
    f.hook("tool.execute.before").handlers.forEach((h) => h({ tool: "tm_join", sessionID: "ses_d", agent: "team", codemode: true, input: {} }))
    f.hook("tool.execute.after").handlers.forEach((h) => h({ tool: "tm_fetch", sessionID: "ses_d", agent: "team", codemode: false, result: {} }))
    f.hook("tool.execute.before").handlers.forEach((h) => h({ tool: "read", sessionID: "ses_d", agent: "team", input: {} }))
    p.flush(true)
    const s = summaries[summaries.length - 1]
    const labels = String(s.delivery_tools)
    assert.match(labels, /tm_join=catalog/, "codemode:true is the host SAYING catalog")
    assert.match(labels, /tm_fetch=direct/, "codemode:false is the host SAYING direct")
    assert.match(labels, /read=unknown/, "no field at all is unknown — 「nowhere to read」 is not 「a measured no」")
    assert.equal(s.delivery, "mixed", "a host that flags per call is reported as mixed, not as the first reading")
    assert.equal(s.delivery_unknown, 1, "and the un-flagged tool is counted in its own bucket")
    const bits = toolDeliveryBits({ ...s, tools_codemode: "catalog", tools_in_request: "tm-in-request" })
    assert.ok(bits.some((b) => b.includes("observed)=mixed") && b.includes("逐工具")), "the render carries the per-tool reading, not just an aggregate")
    assert.ok(bits.some((b) => b.includes("inferred)=tm-in-request") && b.includes("请求面推断")), "…and the third caliber is labelled an INFERENCE, never a host claim")
  }
  // ③ a host that never answers → no-field, and it must not print as direct
  {
    const { f, p, summaries } = await mk()
    f.hook("tool.execute.before").handlers.forEach((h) => h({ tool: "shell", sessionID: "ses_d", agent: "team", input: {} }))
    f.hook("tool.execute.after").handlers.forEach((h) => h({ tool: "shell", sessionID: "ses_d", agent: "team", result: {} }))
    p.flush(true)
    const s = summaries[summaries.length - 1]
    assert.equal(s.delivery, "no-field", "we watched a tool execute and the host never once answered — that is its own state")
    assert.equal(s.delivery_direct, 0, "…explicitly NOT direct")
    assert.equal(s.delivery_catalog, 0, "…explicitly NOT catalog")
    assert.equal(s.delivery_unknown, 1, "…one tool, unknown")
  }
  // ④ a contract change on the flag is not laundered into a boolean
  {
    const { f, p, summaries } = await mk()
    for (const val of ["true", 1, 0, "false", null, undefined, {}]) {
      f.hook("tool.execute.before").handlers.forEach((h) => h({ tool: "tm_stats", sessionID: "ses_d", agent: "team", codemode: val, input: {} }))
    }
    f.hook("tool.execute.before").handlers.forEach((h) => h(null))
    f.hook("tool.execute.before").handlers.forEach((h) => h("string-event"))
    p.flush(true)
    const s = summaries[summaries.length - 1]
    assert.match(String(s.delivery_tools), /tm_stats=unknown/, `a non-boolean codemode is NO FACT ("true"/1/0/null/undefined/{}): ${s.delivery_tools}`)
    assert.equal(s.delivery, "no-field", "…so the aggregate says the field was never answered, not that it was false")
    assert.equal(s.delivery_direct, 0, "…with no direct claimed for a value the host never sent as a boolean")
    assert.ok(!/catalog/.test(String(s.delivery_tools).replace("no-field", "")), `nothing is promoted to catalog from a non-boolean flag: ${s.delivery_tools}`)
  }
  // ⑤ one tool seen both ways → `both`, because an event replay must stay visible
  {
    const { f, p, summaries } = await mk()
    f.hook("tool.execute.before").handlers.forEach((h) => h({ tool: "tm_join", sessionID: "ses_d", agent: "team", codemode: true, input: {} }))
    f.hook("tool.execute.after").handlers.forEach((h) => h({ tool: "tm_join", sessionID: "ses_d", agent: "team", codemode: false, result: {} }))
    p.flush(true)
    const s = summaries[summaries.length - 1]
    assert.match(String(s.delivery_tools), /tm_join=both/, "a tool flagged both ways is reported as both — the earlier reading is not overwritten")
  }
  // ⑥ the request-side caliber: no assembled request seen ⇒ unobserved, not catalog-only
  {
    const v2src = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "src", "host", "v2.ts"), "utf8")
    const block = v2src.slice(v2src.indexOf("tmInRequestSurface = () =>"))
    assert.match(block.slice(0, 400), /probe\.report\.toolNames\.length === 0\s*\?\s*"unobserved"/, "the three-state surface reader is wired through the probe's evidence, not a default")
    assert.ok(/unobserved/.test(block.slice(0, 400)) && /catalog-only/.test(block.slice(0, 500)), "…and catalog-only remains sayable only when a request surface WAS observed")
    const bits = toolDeliveryBits({ tools_codemode: "catalog", delivery: "unobserved", tools_in_request: "unobserved" })
    assert.ok(bits.some((b) => b.includes("inferred)=unobserved") && b.includes("不等于 catalog-only")), `the render refuses to launder 「没见到」 into a verdict: ${bits.join(" | ").slice(0, 260)}`)
    assert.ok(!bits.some((b) => /工具交付：发出=/.test(b)), "the retired two-state sentence shape is gone from the renderer")
    const empty = toolDeliveryBits({})
    assert.deepEqual(empty, [], "a row from a build that recorded NONE of the delivery fields renders nothing — an absent measurement is not this build's measurement, and narrating it would invent a verdict")
    const nameless = toolDeliveryBits({ delivery: "no-field", delivery_tools: "tm_join=unknown", delivery_nameless: 3 })
    assert.ok(nameless.some((b) => b.includes("3 次 execute 事件没带工具名") && b.includes("不进逐工具表")), `a nameless execute event is its own number, not a phantom tool row: ${nameless.join(" | ").slice(0, 240)}`)
  }
  // ⑦ nameless events never enter the per-tool table as a `?` (the first draft printed
  //    `?=unknown`, which claimed a tool this host does not have)
  {
    const { f, p, summaries } = await mk()
    f.hook("tool.execute.before").handlers.forEach((h) => h({ sessionID: "ses_d", agent: "team", codemode: true }))
    f.hook("tool.execute.before").handlers.forEach((h) => h(null))
    p.flush(true)
    const s = summaries[summaries.length - 1]
    assert.ok(!/\?\s*=/.test(String(s.delivery_tools)), `no question-mark row in the per-tool table: ${s.delivery_tools}`)
    assert.ok(Number(s.delivery_nameless) >= 1, `the nameless events are counted instead (${s.delivery_nameless})`)
    assert.notEqual(s.delivery, "direct", "and an unnamed event never becomes a laundered `direct` reading")
    assert.match(String(s.delivery_tools), /^$|^[a-z_]+=(catalog|direct|unknown|both)( [a-z_]+=(catalog|direct|unknown|both))*$/, `the per-tool table only ever holds real tool names: ${JSON.stringify(s.delivery_tools)}`)
  }
  console.log("   OK (unobserved/no-field/catalog/direct/mixed/both/unknown all distinguishable; a missing codemode never prints as direct; a non-boolean flag is no fact; sent/observed/inferred each carry their source label; the retired two-state shape is gone)")
}

console.log("46. 2.4.4 三处修复的验收锚 — 已落地的钉成契约，未落地的逐条自报")
{
  /* Collected, not short-circuited: one run names every unmet anchor and then the group fails.
     Anchors that the fix packages have since landed are kept here as contract pins, so a
     regression re-opens the same named line instead of going quiet. Nothing in src is touched by
     the tester. */
  const { applyV2HostNsGate, classifyHostNsName, hostNsGateSummary } = await import("./dist/host/v2-hostns-gate.js")
  const { applyV2HttpObserve, httpObserveFields } = await import("./dist/host/v2-http-observe.js")
  const { createTeamScope } = await import("./dist/host/v2-scope.js")
  const { childrenFromParentHistory, hostEnvelopeBody } = await import("./dist/tm/dispatch.js")
  const { httpObservationLines, toolDeliveryBits } = await import("./dist/tm/stats.js")
  const ROLES = ["team", "architect", "implementer", "reviewer", "tester", "researcher", "computerUser", "brainstorm"]
  const fails = []
  const soft = (name, cond, detail = "") => { if (!cond) fails.push(`${name}${detail ? ` — ${detail}` : ""}`) }
  const gateWith = () => {
    const rows = []
    const ctx = { tool: { hook: () => Promise.resolve({ dispose() {} }) } }
    const gate = applyV2HostNsGate(ctx, { scope: createTeamScope(ROLES), onRow: (r) => rows.push(r) })
    const attempt = (ev) => { try { gate.fireBefore(ev); return "" } catch (e) { return String(e?.message ?? e) } }
    return { gate, rows, attempt }
  }
  const srcFile = (rel) => fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "src", rel), "utf8")

  /* P1 — noun-shaped names: NOT refused, and visible in the counts (landed). */
  for (const name of ["opencode_models", "opencode_github_mcp_resource", "opencode_opencode_read_mcp_resource"]) {
    const { gate, attempt, rows } = gateWith()
    const msg = attempt({ tool: name, agent: "tester", sessionID: "ses_t" })
    soft(`P1 ${name} 未被误拒`, msg === "", `classify=${JSON.stringify(classifyHostNsName(name))} refused=${gate.report.refused}`)
    soft(`P1b ${name} 在计数与轨迹里可见`, gate.report.unshapedSeen === 1 && rows.some((r) => r.event === "hostns_unshaped"), `unshapedSeen=${gate.report.unshapedSeen} events=${rows.map((r) => r.event).join(",")}`)
  }
  /* P2 — a trailing `_output` is a write verb's tail, not a read probe (landed: `output` left
          the read list, so the two names below are refused on a specialist and allowed on lead). */
  for (const name of ["automation_delete_output", "opencode_capture_output"]) {
    const { attempt, gate } = gateWith()
    soft(`P2 ${name} 判为写动词、专家被拒`, attempt({ tool: name, agent: "reviewer", sessionID: "ses_r" }).length > 0, `classify=${JSON.stringify(classifyHostNsName(name))}`)
    const { attempt: a2 } = gateWith()
    soft(`P2b ${name} 对 lead 放行`, a2({ tool: name, agent: "Team", sessionID: "ses_team" }) === "", "the layer narrows seven roles, never the lead")
  }
  for (const name of ["automation_list", "opencode_worktree_list"]) {
    const { attempt } = gateWith()
    soft(`P2c ${name} 只读放行`, attempt({ tool: name, agent: "tester", sessionID: "ses_t" }) === "", "the fix may not widen the refusal into the read side")
  }
  /* P3 — the fail-open path is not accused as a leak (landed: afterUnrefused, keyed on the
          refused CALL ID). */
  {
    const { gate } = gateWith()
    gate.fireBefore({ tool: "automation_create", sessionID: "ses_unattributed" })
    gate.fireAfter({ tool: "automation_create", agent: "tester", sessionID: "ses_unattributed" })
    soft("P3 未拒绝的名字不进真泄漏计数", gate.report.afterDeniedSeen === 0, `afterDeniedSeen=${gate.report.afterDeniedSeen}`)
    soft("P3b afterUnrefused 单独计数", gate.report.afterUnrefused === 1, `afterUnrefused=${gate.report.afterUnrefused}`)
    soft("P3c 该事件计入 foreign/unknown 而非 seen", gate.report.seen === 0 || gate.report.unknownSkipped === 1, `seen=${gate.report.seen} unknownSkipped=${gate.report.unknownSkipped}`)
    // and the genuine noAgentSkipped path: a session that IS ours, with no role to attribute
    const oursScope = { names: new Set(ROLES), isOurs: () => true, decide: () => "ours", learn: () => {}, count: (v) => v, agentOf: () => "", report: { ours: 0, foreign: 0, unknown: 0 } }
    const ctxG = { tool: { hook: () => Promise.resolve({ dispose() {} }) } }
    const g2 = applyV2HostNsGate(ctxG, { scope: oursScope })
    g2.fireBefore({ tool: "automation_create", sessionID: "ses_noRole" })
    soft("P3d 无名 ours 事件记 noAgentSkipped", g2.report.noAgentSkipped === 1, `noAgentSkipped=${g2.report.noAgentSkipped} seen=${g2.report.seen}`)
    soft("P3e 无名事件不被拒（不猜角色）", g2.report.refused === 0, `refused=${g2.report.refused}`)
    g2.fireAfter({ tool: "automation_create", agent: "tester", sessionID: "ses_noRole" })
    soft("P3f 之后的到达记 afterUnrefused，不记泄漏", g2.report.afterUnrefused === 1 && g2.report.afterDeniedSeen === 0, `unrefused=${g2.report.afterUnrefused} denied=${g2.report.afterDeniedSeen}`)
  }
  /* P4 — the key-name tally is bounded (landed: 64/char, 32/names, field cap 400+64) and the
          dropped count is stated, not silently cut. */
  {
    const ctx = { session: { hook: async () => ({ dispose: async () => {} }) } }
    const o = await applyV2HttpObserve(ctx, {})
    const wide = { sessionID: "ses_a" }
    for (let i = 0; i < 240; i++) wide[`host_key_${i}_${"z".repeat(70)}`] = i
    o.fireEvent(wide)
    const rendered = String(httpObserveFields(o.report).http_event_keys)
    soft("P4 http_event_keys 有总长封顶", rendered.length <= 512, `实测 ${rendered.length} 字符`)
    soft("P4b 单键名有长度上限", ![...o.report.eventKeys.keys()].some((k) => k.length > 64), `最长 ${Math.max(0, ...[...o.report.eventKeys.keys()].map((k) => k.length))}`)
    soft("P4c 键名数量有上限", o.report.eventKeys.size <= 32, `实测 ${o.report.eventKeys.size}`)
    soft("P4d 被砍掉的数量留在行里", /2\d\d|\+|省略|未计/.test(rendered) || o.report.eventKeysOverflow > 0, `overflow=${o.report.eventKeysOverflow} field 尾部=…${rendered.slice(-60)}`)
    soft("P4e 截断留痕写在渲染里", /省略|未计|\.\.\.|…/.test(rendered), "一行被砍短与一行本来就这么短，必须是两个可读的事实")
  }
  /* P5 — the row tm_stats renders is the row that KNOWS something (landed: fired>0 first). */
  {
    const statsSrc = srcFile(path.join("tm", "stats.ts"))
    const sel = statsSrc.slice(statsSrc.indexOf("const httpRows"), statsSrc.indexOf("httpLines"))
    soft("P5 http 行选取优先 fired>0", /http_hook_fired/.test(sel), `选取片段：${sel.replace(/\s+/g, " ").trim().slice(0, 140)}`)
    const bootRow = { http_hook_registered: true, http_hook_fired: 0 }
    const surfaceRow = { ...bootRow, http_hook_fired: 5, http_scoped_ours: 5, http_scoped_foreign: 0, http_scoped_unknown: 0, http_replays_skipped: 0, http_has_session_field: 5, http_response_initially_set: 0, http_event_keys: "sessionID=5 model=5", http_shape_mismatch: 0, http_threw: 0 }
    soft("P5b fired=5 渲染成「触发 5 次」", /触发 5 次/.test(httpObservationLines(surfaceRow)[0]), httpObservationLines(surfaceRow)[0].slice(0, 110))
    soft("P5c fired=0 才说 not-seen", /not-seen/.test(httpObservationLines(bootRow)[0]), httpObservationLines(bootRow)[0].slice(0, 110))
  }
  /* P6 — a FOURTH spelling must be COUNTED, and a quoted one must be labelled: the two readings
          that used to collapse into one zero (`completion_settled:0` = 「没注入」 vs 「不认识」). */
  {
    const alien = '<bgresult kind="subagent" sessionID="ses_x4" state="completed">第四种写法的正文</bgresult>'
    const asMsg = (text) => [{ info: { role: "user" }, parts: [{ type: "text", text, synthetic: true }] }]
    assert.deepEqual(childrenFromParentHistory(asMsg(alien)), [], "the guarantee that must never regress: an unknown tag settles NOTHING")
    assert.equal(hostEnvelopeBody(asMsg(alien), "ses_x4"), null, "…and lends no body")
    const { unmatchedCompletionTagIn } = await import("./dist/task-offload.js")
    assert.equal(unmatchedCompletionTagIn(alien), "bgresult", "the reader NAMES the unknown tag — a boolean would not tell the next renamer what to add")
    assert.equal(unmatchedCompletionTagIn('<subagent state="completed" sessionID="ses_y">x</subagent>'), null, "…and stays quiet for a roster spelling")
    assert.equal(unmatchedCompletionTagIn("the host sends a subagent tag inside prose"), null, "…and quiet for prose")
    const { applyV2CompletionWatch } = await import("./dist/host/v2-subagent.js")
    const settled = []
    const watcher = await applyV2CompletionWatch({ session: { hook: async () => ({ dispose: async () => {} }) }, event: { subscribe: () => ({ async [Symbol.asyncIterator]() { return { done: true, value: undefined } } }) } }, { registry: { settle: (id, st) => { settled.push([id, st]); return true } } })
    const fireW = (messages) => (watcher?.onContext ?? watcher?.fireContext ?? (() => {}))({ sessionID: "ses_parent", agent: "team", messages })
    if (typeof fireW === "function") {
      try { fireW(asMsg(alien)) } catch { /* the seam shape is the host's; the counters are what matters */ }
    }
    soft("P6 未知信封写法有计数器", (watcher?.report?.unmatchedTag ?? 0) >= 1 || /unmatchedTag/.test(srcFile(path.join("host", "v2-subagent.ts"))), `report=${JSON.stringify(watcher?.report ?? null)}`)
    soft("P6b 计数器写进观测行", /completion_unmatched_tag/.test(srcFile(path.join("host", "v2.ts"))), "v2.ts 未把 unmatchedTag 写进 v2-boot/v2-surface 行 → tm_stats 看不见（实测字段名是 completion_unmatched_tag）")
    soft("P6c 引用型信封与未识别写法分得开", /completion_quoted/.test(srcFile(path.join("host", "v2.ts"))) && /quoted/.test(srcFile(path.join("host", "v2-subagent.ts"))), "quoted（正文里有信封）与 unmatched_tag（不认识标签）不能塌成同一个 0")
    soft("P6d 未知写法不冒充结算", settled.length === 0 && (watcher?.report?.settled ?? 0) === 0, `settle 被调用 ${settled.length} 次（未知标签必须一次都不触发）`)
  }
  /* N1/N2 — findings the lead did NOT commission a fix for: printed, not failed, so the suite's
          red lines stay exactly the mandated ones. Both are one-line fixes if he wants them. */
  {
    const midSlot = ["opencode_worktree_remove_all", "automation_create_job", "automation_pause_task"]
      .filter((n) => classifyHostNsName(n) === "unshaped")
    if (midSlot.length) {
      console.log(`   · 形状缺口（只报告，不判红）：${midSlot.join(", ")} 的动词在中间槽 → 判为 unshaped 放行；动词表只看首/尾槽，带后缀的写动词因此过得了六个专家`)
    }
    const partial = { toolNames: [], messageShapes: [], hooksMissing: [], agentsSeen: [], executed: [], executedAfter: [], actions: [], messages: 0, taskEnvelopes: 0, maxEnvelopeChars: 0 }
    let threw = ""
    try { probeSummary(partial) } catch (e) { threw = String(e?.message ?? e) }
    if (threw) {
      console.log(`   · probeSummary 对不完整报表抛出（${threw.slice(0, 60)}）：onSummary 的抛错被 v2.ts 吞掉 → 整条 v2-surface 行消失，「没有地方去读」打印成「没有」`)
    }
  }
  /* A4 — a name the gate REFUSES must still reach the probe (registration order). */
  {
    const nsDir = workspace("hostns-order")
    const nf = makeFakeCtx({ directory: nsDir, agents: allAgents })
    const boot = await withCapturedConsole(() => plugin.setup(nf.ctx))
    try {
      nf.hook("session.context").handlers.forEach((h) =>
        h({ sessionID: "ses_ord", agent: "reviewer", tools: {}, system: [], options: {}, model: { providerID: "p", modelID: "m" }, messages: [] }),
      )
      let spySaw = 0
      nf.hook("tool.execute.before").handlers.push((ev) => { if (ev?.tool === "automation_create") spySaw++ })
      let threw = false
      for (const h of nf.hook("tool.execute.before").handlers) {
        try { h({ tool: "automation_create", agent: "reviewer", sessionID: "ses_ord", input: {} }) } catch { threw = true }
      }
      soft("A4a 拒绝仍然发生（本锚不要求放宽门禁）", threw, "gate 没拦住就什么都没了")
      soft("A4b 被拒的名字仍被后续观测层记到", spySaw === 1, `抛出后处理链中断，后注册的观测 handler 收到 ${spySaw} 次 → 该名字不进 probe_executed`)
      const v2src = srcFile(path.join("host", "v2.ts"))
      const iGate = v2src.indexOf("applyV2HostNsGate(")
      const iProbe = v2src.indexOf("applyV2Probe(")
      soft("A4c probe 在 hostns 门禁之前注册（或门禁抛出前自记一行）", iProbe >= 0 && iGate >= 0 && iProbe < iGate, `源码顺序 applyV2Probe@${iProbe} / applyV2HostNsGate@${iGate}`)
      soft("A4d 门禁关掉时有痕迹（hostNamespaceGate=off）", /hostNamespaceGate/.test(v2src) && /disabled/.test(srcFile(path.join("host", "v2-hostns-gate.ts"))), "开关落地要在行里说一声，别读成「宿主没发这些名字」")
    } finally {
      await boot.value?.()
      fs.rmSync(nsDir, { recursive: true, force: true })
    }
  }
  console.log(`   · 本组共 ${fails.length} 条未满足：${fails.map((f) => f.split(" ")[0]).join(", ") || "无"}`)
  assert.deepEqual(fails, [], `验收锚未满足（${fails.length} 条）：\n  ${fails.join("\n  ")}`)
  console.log("   OK (every 2.4.4 anchor satisfied: unshaped pass+count, output-verb writes refused, afterUnrefused split, capped key tally, fired>0 row selection, unmatched-tag counter wired, refusal reaches the probe)")
}

// ---------------------------------------------------------------------------
// 47. NESTED-CLI REFUSAL at the host's shell-creation seam — the decision table
//     (pure), the three registration states, fail-open on a thrown analysis, the
//     config key, and the tm_stats sentences that must never collapse.
// ---------------------------------------------------------------------------
console.log("47. 会话内嵌套 CLI 拦截 — create.before 判定表、注册三态、分析抛错放行、配置键、tm_stats 三态文案")
{
  const {
    applyV2ShellCliGuard,
    classifyNestedCliCommand,
    splitCommandSegments,
    shellCliGuardSummary,
    NESTED_CLI_BASENAMES,
  } = await import("./dist/host/v2-shell-cli-guard.js")
  const { nestedCliGuardLines } = await import("./dist/tm/stats.js")
  const { CONFIG_KEYS, RED_LINE_EXEMPT_KEYS } = await import("./dist/tm/config-layers.js")
  const { resolveConfig } = await import("./dist/tm/config.js")

  // ① the roster is ONE list, and it is the five CLIs the product names
  assert.deepEqual(
    [...NESTED_CLI_BASENAMES],
    ["opencode", "opencode-cli", "claude", "codex", "gemini"],
    "the banned-CLI roster is the five documented basenames",
  )

  // ② the decision table — pure, total; a refusal anywhere in the command wins
  const table = [
    ["opencode run --agent team", "refuse", "opencode"],
    ["opencode-cli run --standalone --model nope/nope", "allow-sandbox", "opencode-cli"],
    ['opencode plugin update "@te-river/opencode-team-mode@latest"', "allow-management", "opencode"],
    ["opencode plugin list --builtin", "allow-management", "opencode"],
    ["cmd /c opencode run", "refuse", "opencode"],
    ["npm test && opencode run", "refuse", "opencode"],
    ["claude -p hi", "refuse", "claude"],
    ["echo opencode", "allow", ""],
    ["FOO=1 codex exec", "refuse", "codex"],
    ["opencode --standalone run", "refuse", "opencode"],
    ["opencode run && opencode plugin list", "refuse", "opencode"],
  ]
  for (const [cmd, verdict, cli] of table) {
    const got = classifyNestedCliCommand(cmd)
    assert.equal(got.verdict, verdict, `判定表：${JSON.stringify(cmd)} → ${verdict}（实际 ${got.verdict}）`)
    assert.equal(got.cli, cli, `判定表：${JSON.stringify(cmd)} 的 cli basename`)
  }
  // non-string inputs answer a verdict instead of throwing (the "total" contract)
  for (const weird of [undefined, null, 42, {}, [], true]) {
    assert.equal(classifyNestedCliCommand(weird).verdict, "allow", `非字符串输入 ${String(weird)} 答 allow 而不是抛`)
  }
  // quotes protect separators; an env assignment does not hide the executable
  assert.deepEqual(
    splitCommandSegments('echo "a && b" && opencode run'),
    [["echo", "a && b"], ["opencode", "run"]],
    "引号里的 && 不是分段点（引号包裹不能成为绕过）",
  )

  // ③ the three registration states, each its own fact
  const makeBag = () => {
    const calls = []
    const disposals = []
    return {
      calls,
      disposals,
      ctx: {
        shell: {
          hook: (name, cb) => {
            calls.push({ name, cb })
            return Promise.resolve({ dispose: async () => { disposals.push(name) } })
          },
        },
      },
    }
  }
  const scopeOf = (verdict) => ({
    names: new Set(),
    isOurs: () => verdict === "ours",
    decide: () => verdict,
    learn: () => {},
    agentOf: () => "",
    report: { ours: 0, foreign: 0, unknown: 0 },
    count: (v) => v,
  })
  {
    // config off = register NOTHING (the user exit, never a seam failure)
    const bag = makeBag()
    const g = applyV2ShellCliGuard(bag.ctx, { enabled: false, scope: scopeOf("ours") })
    assert.equal(g.registrations.length, 0, "nestedCliGuard=off：注册数 0")
    assert.equal(bag.calls.length, 0, "…ctx.shell.hook 一次都没被调用（不是注册后失效）")
    assert.equal(g.report.seam, "off", "…seam=off，不冒充 missing/register-failed")
    assert.equal(g.report.disabled, true)
    assert.doesNotThrow(() => g.fire({ command: "opencode run", agent: "team" }), "off 时 fire 是空操作，不拒绝")
    assert.match(shellCliGuardSummary(g.report), /nestedCliGuard=off/, "摘要说清这是用户配置的出口")
  }
  {
    // no ctx.shell.hook = seam missing, and registration must not throw
    for (const ctx of [{}, { shell: {} }, { shell: { hook: "not-a-function" } }, null, undefined]) {
      const g = applyV2ShellCliGuard(ctx, { scope: scopeOf("ours") })
      assert.equal(g.report.seam, "missing", `没有 shell.hook 时 seam=missing（${JSON.stringify(ctx)}）`)
      assert.equal(g.registrations.length, 0, "…没有任何注册")
    }
    const g = applyV2ShellCliGuard({}, { scope: scopeOf("ours") })
    assert.match(shellCliGuardSummary(g.report), /不存在/, "摘要说「不存在」，不是「拦住了 0 次」")
  }
  {
    // a synchronous throw from the host at registration time
    const g = applyV2ShellCliGuard({ shell: { hook: () => { throw new Error("host refuses") } } }, { scope: scopeOf("ours") })
    assert.equal(g.report.seam, "register-failed", "注册抛错 → register-failed")
  }
  {
    // an ASYNC rejection is a write the host did not accept — still reported
    const g = applyV2ShellCliGuard({ shell: { hook: () => Promise.reject(new Error("async nope")) } }, { scope: scopeOf("ours") })
    await new Promise((r) => setTimeout(r, 5))
    assert.equal(g.report.seam, "register-failed", "异步注册被拒也落到 register-failed，不成为未处理 rejection")
  }

  // ④ the hook body: refusal is a THROW, the row carries the basename and never the command line
  {
    const bag = makeBag()
    const rows = []
    const g = applyV2ShellCliGuard(bag.ctx, { scope: scopeOf("ours"), onRow: (r) => rows.push(r) })
    assert.equal(g.report.seam, "ok")
    assert.equal(bag.calls[0]?.name, "create.before", "注册在宿主 shell 的 create.before 缝上")
    assert.throws(
      () => g.fire({ command: "opencode run --agent team", agent: "Team", sessionID: "ses_cli" }),
      /create\.before/,
      "命中被禁 CLI 时抛错拒绝，句子点名他拦在哪一步",
    )
    let msg = ""
    try {
      g.fire({ command: "opencode run --agent team --model secret-model", agent: "team", sessionID: "ses_cli" })
    } catch (e) {
      msg = String(e?.message ?? e)
    }
    assert.match(msg, /--standalone/, "拒绝句给出沙箱 boot 出口")
    assert.match(msg, /opencode plugin (add|list|check|update|remove)/, "拒绝句给出管理命令出口")
    assert.ok(!msg.includes("--agent team"), "拒绝句不回显命令行（R6：诊断只到 basename）")
    assert.deepEqual(rows[0], { event: "refused", agent: "team", cli: "opencode" }, "轨迹行只有 agent + basename")
    assert.ok(!JSON.stringify(rows).includes("secret-model"), "轨迹里也没有命令行")
    assert.equal(g.report.refused, 2, "每次命中都计数")
    await g.registrations[0].dispose()
    assert.deepEqual(bag.disposals, ["create.before"], "dispose 释放的是宿主给的注册")

    // the two allowed classes are counted separately, and plain non-CLI stays quiet
    const g2 = applyV2ShellCliGuard(makeBag().ctx, { scope: scopeOf("ours") })
    g2.fire({ command: "opencode plugin list --builtin", agent: "team", sessionID: "s" })
    g2.fire({ command: "opencode-cli run --standalone --model nope/nope", agent: "team", sessionID: "s" })
    g2.fire({ command: "echo hi", agent: "team", sessionID: "s" })
    assert.equal(g2.report.allowedManagement, 1, "管理命令放行计数")
    assert.equal(g2.report.allowedSandbox, 1, "沙箱 boot 放行计数")
    assert.equal(g2.report.seen, 3, "三次 shell 创建都被看到")
    assert.equal(g2.report.refused, 0)
    assert.match(shellCliGuardSummary(g2.report), /管理命令放行 1/, "摘要分开报两类放行")
  }

  // ⑤ scope first: foreign / unknown / nameless are counted and LEFT ALONE
  {
    const foreign = applyV2ShellCliGuard(makeBag().ctx, { scope: scopeOf("foreign") })
    foreign.fire({ command: "opencode run", agent: "build", sessionID: "s" })
    assert.equal(foreign.report.foreignSkipped, 1, "非 Team 会话只计数")
    assert.equal(foreign.report.seen, 0, "…不判定")
    const unknown = applyV2ShellCliGuard(makeBag().ctx, { scope: scopeOf("unknown") })
    unknown.fire({ command: "opencode run", sessionID: "s" })
    assert.equal(unknown.report.unknownSkipped, 1, "unknown ≠ ours，跳过并计数")
    assert.equal(unknown.report.refused, 0, "…绝不拦")
    const nameless = applyV2ShellCliGuard(makeBag().ctx, { scope: scopeOf("ours") })
    nameless.fire({ command: "opencode run", sessionID: "s" })
    assert.equal(nameless.report.noAgentSkipped, 1, "没有角色名就记无名跳过")
    assert.equal(nameless.report.refused, 0, "…不猜角色，不拦")
  }

  // ⑥ fail-OPEN on a thrown analysis, fail-STRICT on the refusal itself
  {
    const poisoned = { get command() { throw new Error("analysis boom") } }
    const g = applyV2ShellCliGuard(makeBag().ctx, { scope: scopeOf("ours") })
    assert.doesNotThrow(() => g.fire(poisoned), "分析抛错必须放行（fail-open）")
    assert.equal(g.report.threw, 1, "…并计数 threw")
    assert.equal(g.report.refused, 0, "…抛错不是一次拒绝")
    // a broken trajectory sink does not resurrect a refused call
    const g2 = applyV2ShellCliGuard(makeBag().ctx, { scope: scopeOf("ours"), onRow: () => { throw new Error("disk full") } })
    assert.throws(() => g2.fire({ command: "claude -p hi", agent: "tester", sessionID: "s" }), /claude/)
    assert.equal(g2.report.rowFailed, 1, "轨迹写失败单独计数")
    assert.equal(g2.report.refused, 1, "没记下来不是没拒绝")
  }

  // ⑦ the config key drives the registration — through the real setup, not a text read
  {
    const spec = CONFIG_KEYS.find((k) => k.key === "nestedCliGuard")
    assert.ok(spec, "nestedCliGuard 在注册表里")
    assert.equal(spec.default, "on", "默认 on")
    assert.deepEqual(spec.enum, ["on", "off"], "on/off 枚举")
    assert.ok(!spec.redLine && !RED_LINE_EXEMPT_KEYS.includes("nestedCliGuard"), "非红线：项目层可设，出口是配置决定")
    assert.equal(resolveConfig({}).nestedCliGuard, "on", "resolveConfig({}) 默认 on")
    assert.equal(resolveConfig({ nestedCliGuard: "off" }).nestedCliGuard, "off", "…显式 off 生效")
    const v2src = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "src", "host", "v2.ts"), "utf8")
    assert.match(v2src, /enabled:\s*cfg\.nestedCliGuard !== "off"/, "注册由配置键驱动")
    assert.match(v2src, /step_id: "cli-guard"/, "命中写 cli-guard 轨迹行")
    assert.match(v2src, /cli_guard_seen/, "surface/shutdown 行带上计数")

    const bootWith = async (name, cfg) => {
      clearCfg()
      if (cfg) writeCfg(cfg)
      const f = makeFakeCtx({ directory: workspace(name), agents: allAgents })
      const boot = await withCapturedConsole(() => plugin.setup(f.ctx))
      return { f, dispose: boot.value }
    }
    const on = await bootWith("cli-guard-on", null)
    try {
      assert.ok(on.f.hookNames().includes("shell.create.before"), "默认配置下 create.before 真的注册到宿主缝上")
      await assert.rejects(
        on.f.hook("shell.create.before").fire({ command: "opencode run --agent team", agent: "team", sessionID: "ses_cli_e2e" }),
        /拦截|create\.before/,
        "通过真实 setup 装配的钩子拒绝一次会话内 opencode run",
      )
      await on.f.hook("shell.create.before").fire({ command: "opencode plugin list --builtin", agent: "team", sessionID: "ses_cli_e2e" })
    } finally {
      await on.dispose()
    }
    const off = await bootWith("cli-guard-off", { nestedCliGuard: "off" })
    try {
      assert.ok(!off.f.hookNames().includes("shell.create.before"), "nestedCliGuard=off：钩子根本不注册")
    } finally {
      await off.dispose()
      clearCfg()
    }
  }

  // ⑧ tm_stats: 「没有输入 / 拦了 0 次 / 没地方拦 / 用户关掉」 are four different sentences
  {
    const noInput = nestedCliGuardLines({ cli_guard_seen: 0, cli_guard_refused: 0, cli_guard_seam: "ok" }).join(" ")
    const zeroBlocked = nestedCliGuardLines({ cli_guard_seen: 4, cli_guard_refused: 0, cli_guard_seam: "ok" }).join(" ")
    const noSeam = nestedCliGuardLines({ cli_guard_seam: "missing" }).join(" ")
    const offKey = nestedCliGuardLines({ cli_guard_seam: "off", cli_guard_disabled: true }).join(" ")
    assert.match(noInput, /没有输入可判定/, "seen=0 是「没有输入可判定」")
    assert.match(zeroBlocked, /拒绝 0/, "seen>0 且 refused=0 才是「拦了 0 次」")
    assert.match(noSeam, /根本没有地方拦/, "seam=missing 是「没地方拦」")
    assert.match(offKey, /用户配置的出口/, "off 是用户出口，不是故障")
    const all = [noInput, zeroBlocked, noSeam, offKey]
    assert.equal(new Set(all).size, 4, "四种事实四句文案，互不相同")
    assert.deepEqual(nestedCliGuardLines({}), [], "没有 cli_guard 字段的旧行不渲染、不发明判定")
    const summaries = [shellCliGuardSummary({ disabled: true }), shellCliGuardSummary({ seam: "missing", seen: 0 }), shellCliGuardSummary({ seam: "ok", seen: 0 })]
    assert.equal(new Set(summaries).size, 3, "surface/shutdown 的三态摘要也互不相同")
    // the section itself: tm_stats must SHOW the guard's verdict, not only hold the renderer
    const statsSrc = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "src", "tm", "stats.ts"), "utf8")
    assert.match(statsSrc, /### 会话内 CLI 拦截（宿主 shell create\.before）/, "tm_stats 有这个独立小节")
    assert.match(statsSrc, /nestedCliGuardLines\(cliRow\)/, "小节内容来自本行渲染器，而不是另一份手写判断")
  }
  console.log("   OK (roster one list; 11-row decision table + non-string inputs + quote protection; off/missing/register-failed distinct; refusal throws with exits and no command line; foreign/unknown/nameless skipped and counted; analysis throw fail-open; config key drives the boot; tm_stats four-way wording)")
}

console.log("48. computeruse MCP 自动更新（mcpAuto）— off/无缝/缺条目/网络回落/digest/uv/selftest/重放/异常，每态保留原条目；扫描镜像 CU-FindExe/releases 单 GET/env 旋钮/reload 失败文案/二次注册自愈；resolveUvPath PATH 解析/install 失败 uv 出处后缀/1200 截断留尾/runProcess 超时分支")
{
  const {
    applyMcpAutoUpdate,
    resetMcpAutoGuard,
    compareSemver,
    resolveReleasesDir,
    findExeInVersionDir,
    versionFromCommand,
    runProcess,
    resolveUvPath,
    defaultInstallWheel,
  } = await import("./dist/host/v2-mcp.js")
  const { mcpAutoLines } = await import("./dist/tm/stats.js")
  const { CONFIG_KEYS } = await import("./dist/tm/config-layers.js")
  const { resolveConfig } = await import("./dist/tm/config.js")

  // The fake's fidelity choices, both from the 2.7.0 sandbox measurements:
  //  - `transform(cb)` runs the callback immediately and returns a promise (the
  //    real host runs it after setup returns — the module must not depend on
  //    which happened, and nothing here is awaited from setup);
  //  - `reload()` REPLAYS the registered callbacks (measured), and the fake's
  //    `update(name, fn)` counts but does NOT apply (measured: it does not take
  //    effect — the module must never call it).
  const makeMcp = ({ entry }) => {
    const calls = { transform: 0, reload: 0, get: 0, set: 0, update: 0 }
    const cbs = []
    const state = { entry: entry === undefined ? undefined : { ...entry } }
    const editor = {
      list: () => (state.entry ? [{ name: "computeruse", status: { status: "connected" } }] : []),
      get: (name) => {
        calls.get++
        return name === "computeruse" ? state.entry : undefined
      },
      set: (name, config) => {
        calls.set++
        state.entry = { ...config }
      },
      update: (name, fn) => {
        calls.update++
      },
      remove: (name) => {
        state.entry = undefined
      },
    }
    const mcp = {
      list: async () => ({ location: {}, data: [] }),
      transform: async (cb) => {
        calls.transform++
        cbs.push(cb)
        void Promise.resolve(cb(editor)).catch(() => {})
      },
      reload: async () => {
        calls.reload++
        for (const cb of [...cbs]) void Promise.resolve(cb(editor)).catch(() => {})
      },
    }
    return { mcp, calls, state, editor }
  }
  const mkReleases = (versions) => {
    const root = mktmp("mcp-auto")
    for (const v of versions) {
      // The installer's canonical layout: the uv venv is a CHILD of the version dir.
      const exe = path.join(root, v, "computeruse-mcp", "Scripts", "computeruse.exe")
      fs.mkdirSync(path.dirname(exe), { recursive: true })
      fs.writeFileSync(exe, "fake exe")
    }
    return root
  }
  const cfgFor = (root, over = {}) => ({ ...resolveConfig({}), mcpReleasesDir: root, ...over })
  // M4: ONE releases GET (newest-first, assets included) — not the old two-step
  // tags route.  relItem builds one release-list entry.
  const REL_URL = "https://api.github.com/repos/Te-River/Opencode-TeamMode/releases?per_page=100"
  const relItem = (ver, digest, url) => ({
    tag_name: `computeruse-v${ver}`,
    assets: [{ name: `computeruse_mcp-${ver}-py3-none-any.whl`, digest: `sha256:${digest}`, browser_download_url: url }],
  })
  const wheelFor = (bytes) => ({
    bytes,
    digest: crypto.createHash("sha256").update(bytes).digest("hex"),
  })

  // ① the registry: three keys, defaults, enum, NOT red lines, resolveConfig defaults
  {
    const auto = CONFIG_KEYS.find((k) => k.key === "mcpAuto")
    assert.ok(auto, "mcpAuto 在注册表里")
    assert.equal(auto.default, "on")
    assert.equal(auto.type, "string")
    assert.deepEqual(auto.enum, ["on", "off"])
    assert.ok(!auto.redLine, "非红线 —— 出口是配置决定，项目文件可设")
    const nameKey = CONFIG_KEYS.find((k) => k.key === "mcpAutoServerName")
    assert.ok(nameKey && nameKey.default === "computeruse", "mcpAutoServerName 默认 computeruse")
    const dirKey = CONFIG_KEYS.find((k) => k.key === "mcpReleasesDir")
    assert.ok(dirKey && dirKey.default === "", "mcpReleasesDir 默认空（= 按平台自动）")
    assert.equal(resolveConfig({}).mcpAuto, "on")
    assert.equal(resolveConfig({ mcpAuto: "off" }).mcpAuto, "off")
    assert.equal(resolveConfig({}).mcpAutoServerName, "computeruse")
    assert.equal(resolveConfig({ mcpAutoServerName: "cu" }).mcpAutoServerName, "cu")
    assert.equal(resolveConfig({}).mcpReleasesDir, "")
  }

  // ② the pure helpers: semver order, platform defaults, env knob, the CU-FindExe
  //    scan (children first, three spellings), version-from-path
  {
    assert.equal(compareSemver("0.0.10", "0.0.9"), 1, "0.0.10 > 0.0.9（逐段数值，不是字符串序）")
    assert.equal(compareSemver("0.1.0", "0.0.99"), 1)
    assert.equal(compareSemver("0.0.9", "0.0.10"), -1)
    assert.equal(compareSemver("0.0.10", "0.0.10"), 0)
    assert.equal(compareSemver("", "0.0.1"), -1, "缺失版本排在一切真实版本之下")
    assert.ok(resolveReleasesDir("", "win32").endsWith(path.join("te-river", "computeruse", "releases")), "win32 默认以 te-river/computeruse/releases 收尾")
    assert.ok(resolveReleasesDir("", "linux").endsWith(path.join("te-river", "computeruse", "releases")), "POSIX 默认以 te-river/computeruse/releases 收尾")
    const root = mktmp("mcp-auto-helpers")
    const explicit = path.join(root, "explicit-releases")
    assert.equal(resolveReleasesDir(explicit), explicit, "显式绝对值原样使用")
    // M5: the installer's own knob — same variable as CU-ReleasesRoot
    const envDir = path.join(root, "env-releases")
    const prevEnv = process.env.TEAMMODE_CU_RELEASE_DIR
    process.env.TEAMMODE_CU_RELEASE_DIR = envDir
    try {
      assert.equal(resolveReleasesDir("", "win32"), envDir, "空配置 → TEAMMODE_CU_RELEASE_DIR 生效")
      assert.equal(resolveReleasesDir(explicit, "win32"), explicit, "非空配置优先于 env")
    } finally {
      if (prevEnv === undefined) delete process.env.TEAMMODE_CU_RELEASE_DIR
      else process.env.TEAMMODE_CU_RELEASE_DIR = prevEnv
    }
    // M1: the scan mirrors CU-FindExe — not one hardcoded spelling
    const vd = path.join(root, "0.0.10")
    assert.equal(findExeInVersionDir(vd), null, "空版本目录 = 没有可运行的东西")
    const posixExe = path.join(vd, "computeruse-mcp", "bin", "computeruse")
    fs.mkdirSync(path.dirname(posixExe), { recursive: true })
    fs.writeFileSync(posixExe, "fake")
    assert.equal(findExeInVersionDir(vd), posixExe, "子目录里的 POSIX 拼写被找到（任何平台）")
    const vd2 = path.join(root, "0.0.8")
    const shim = path.join(vd2, "Scripts", "computeruse")
    fs.mkdirSync(path.dirname(shim), { recursive: true })
    fs.writeFileSync(shim, "fake")
    assert.equal(findExeInVersionDir(vd2), shim, "shim-only 布局（Scripts/computeruse，无 .exe）被找到")
    // children come BEFORE the version dir itself (uv names the venv after the distribution)
    const vd3 = path.join(root, "0.0.7")
    const childExe = path.join(vd3, "computeruse-mcp", "Scripts", "computeruse.exe")
    const topExe = path.join(vd3, "bin", "computeruse")
    fs.mkdirSync(path.dirname(childExe), { recursive: true })
    fs.mkdirSync(path.dirname(topExe), { recursive: true })
    fs.writeFileSync(childExe, "child")
    fs.writeFileSync(topExe, "top")
    assert.equal(findExeInVersionDir(vd3), childExe, "子 venv 先于版本目录自身的 shim 被扫描")
    assert.equal(versionFromCommand(childExe, root), "0.0.7")
    assert.equal(versionFromCommand("C:/elsewhere/computeruse.exe", root), "", "指向别处 = 空，不猜")
    assert.equal(versionFromCommand(undefined, root), "")
  }

  // ③ off = 零调用（用户出口，不是缝故障）
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.9"])
    const f = makeMcp({ entry: { type: "local", command: [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")] } })
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root, { mcpAuto: "off" }), {})
    assert.equal(row.reason, "disabled")
    assert.equal(row.event, "mcp_auto")
    assert.equal(row.server, "computeruse")
    assert.equal(f.calls.transform, 0, "off：transform 一次都不注册")
    assert.equal(f.calls.reload, 0)
    assert.equal(f.calls.set, 0)
  }

  // ④ 宿主无 ctx.mcp → no-ctx-mcp（每次真实 setup 的 boot 都走这条路：组 1 的
  // errors.length===0 同时钉住了「绝不抛进宿主」）
  {
    resetMcpAutoGuard()
    const row = await applyMcpAutoUpdate({}, cfgFor(mkReleases(["0.0.9"])), {})
    assert.equal(row.reason, "no-ctx-mcp")
  }

  // ⑤ 条目缺失 → entry-missing，零写入
  {
    resetMcpAutoGuard()
    const f = makeMcp({ entry: undefined })
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(mkReleases(["0.0.9"])), {
      fetchJson: async () => {
        throw new Error("must not be asked — the entry is missing")
      },
    })
    assert.equal(row.reason, "entry-missing")
    assert.equal(f.calls.set, 0)
    assert.equal(f.calls.reload, 0)
  }

  // ⑥ releases 目录不存在 → no-releases-dir（在网络之前判，零写入）
  {
    resetMcpAutoGuard()
    const f = makeMcp({ entry: { type: "local", command: ["C:/elsewhere/computeruse.exe"] } })
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(path.join(mktmp("mcp-auto"), "does-not-exist")), {
      fetchJson: async () => {
        throw new Error("must not be asked — there is no releases dir")
      },
    })
    assert.equal(row.reason, "no-releases-dir")
    assert.equal(f.calls.set, 0)
  }

  // ⑦ 网络失败 → 目标=本地最新，set+reload 各一次
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.10"])
    const f = makeMcp({ entry: { type: "local", command: [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe"), "--flag"] } })
    const rows = []
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), {
      fetchJson: async () => {
        throw new Error("network down")
      },
      onEvent: (r) => rows.push(r),
    })
    assert.equal(row.reason, "network-unavailable")
    assert.equal(row.switched, true)
    assert.equal(row.found_local, "0.0.10")
    assert.equal(row.found_remote, "", "远端没查到就是空，不编一个")
    assert.equal(f.calls.set, 1, "set 恰好一次")
    assert.equal(f.calls.reload, 1, "reload 恰好一次")
    assert.deepEqual(f.state.entry.command, [path.join(root, "0.0.10", "computeruse-mcp", "Scripts", "computeruse.exe"), "--flag"], "只改 exe（第 0 位）—— 条目自带的参数原样保留")
    assert.equal(rows.length, 1, "轨迹恰好一行")
    assert.equal(rows[0].event, "mcp_auto")
  }

  // ⑧ 远端==本地且条目已指向本地最新 → 零写入
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.10"])
    const f = makeMcp({ entry: { type: "local", command: [path.join(root, "0.0.10", "computeruse-mcp", "Scripts", "computeruse.exe")] } })
    let fetches = 0
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), {
      fetchJson: async (url) => {
        fetches++
        assert.equal(url, REL_URL, "M4：releases 端点（newest-first、自带 assets）—— 不是旧的 tags 两步路线")
        return [relItem("0.0.10", "deadbeef", "https://example.invalid/wheel"), { tag_name: "v1.6.1", assets: [] }, { tag_name: "computeruse-vnotsemver", assets: [] }]
      },
    })
    assert.equal(row.reason, "up-to-date")
    assert.equal(row.found_local, "0.0.10")
    assert.equal(row.found_remote, "0.0.10", "非 computeruse-v 前缀与非法 semver 的 release 被滤掉")
    assert.equal(fetches, 1, "ONE GET —— assets 随 release 列表一起到，没有第二次请求")
    assert.equal(f.calls.set, 0, "零写入：不 set")
    assert.equal(f.calls.reload, 0, "零写入：不 reload")
  }

  // ⑨ 远端>本地 → 下载+digest 校验+install+selftest+set+reload 各一次，command 指向新路径
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.9"])
    const wheel = wheelFor(Buffer.from("fake wheel bytes"))
    const f = makeMcp({ entry: { type: "local", command: [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe"), "--stdio"], environment: {}, enabled: true, timeout: 60000 } })
    const order = []
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), {
      // 列表顺序故意倒置（0.0.9 在前）：钉住「semver 最大者胜」，不是列表位置
      fetchJson: async (url) => {
        assert.equal(url, REL_URL, "M4：releases 端点")
        return [relItem("0.0.9", "stale", "https://example.invalid/old"), relItem("0.0.10", wheel.digest, "https://example.invalid/wheel"), { tag_name: "v1.6.1", assets: [] }]
      },
      downloadWheel: async (url, dest) => {
        order.push("download")
        const p = path.join(dest, "computeruse_mcp-0.0.10-py3-none-any.whl")
        fs.writeFileSync(p, wheel.bytes)
        return p
      },
      installWheel: async (wheelPath, verDir) => {
        order.push("install")
        const exe = path.join(verDir, "computeruse-mcp", "Scripts", "computeruse.exe")
        fs.mkdirSync(path.dirname(exe), { recursive: true })
        fs.writeFileSync(exe, "fake new exe")
      },
      runSelftest: async (exe) => {
        order.push("selftest")
        assert.ok(fs.existsSync(exe), "selftest 的目标就是刚装出来的 exe")
      },
    })
    assert.deepEqual(order, ["download", "install", "selftest"], "管线顺序：下载 → 校验 → 安装 → selftest")
    assert.equal(row.reason, "updated")
    assert.equal(row.switched, true)
    assert.equal(row.hash_ok, true)
    assert.equal(row.from_version, "0.0.9")
    assert.equal(row.to_version, "0.0.10")
    assert.equal(f.calls.set, 1)
    assert.equal(f.calls.reload, 1)
    assert.equal(f.calls.update, 0, "模块从不用 editor.update（实测它不生效）")
    assert.deepEqual(f.state.entry.command, [path.join(root, "0.0.10", "computeruse-mcp", "Scripts", "computeruse.exe"), "--stdio"], "command 指向新 exe 路径，条目自带参数保留")
    assert.equal(f.state.entry.type, "local", "原条目其余字段原样保留")
    assert.equal(f.state.entry.enabled, true)
    assert.equal(f.state.entry.timeout, 60000)
    assert.deepEqual(f.state.entry.environment, {})
  }

  // ⑩ digest 不符 → 保留原条目 + hash_ok:false，不安装
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.9"])
    const wheel = wheelFor(Buffer.from("fake wheel bytes"))
    const wrong = wheelFor(Buffer.from("other bytes")).digest
    const f = makeMcp({ entry: { type: "local", command: [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")] } })
    let installed = 0
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), {
      fetchJson: async () => [relItem("0.0.10", wrong, "https://example.invalid/wheel")],
      downloadWheel: async (url, dest) => {
        const p = path.join(dest, "w.whl")
        fs.writeFileSync(p, wheel.bytes)
        return p
      },
      installWheel: async () => {
        installed++
      },
      runSelftest: async () => {
        throw new Error("selftest must not run after a hash mismatch")
      },
    })
    assert.equal(row.reason, "hash-mismatch")
    assert.equal(row.hash_ok, false)
    assert.equal(installed, 0, "哈希不符不安装任何东西")
    assert.equal(f.calls.set, 0)
    assert.equal(f.calls.reload, 0)
    assert.deepEqual(f.state.entry.command, [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")], "保留原条目")
  }

  // ⑪ uv 缺失 → 保留原条目 + uv-missing
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.9"])
    const wheel = wheelFor(Buffer.from("fake wheel bytes"))
    const f = makeMcp({ entry: { type: "local", command: [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")] } })
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), {
      fetchJson: async () => [relItem("0.0.10", wheel.digest, "https://example.invalid/wheel")],
      downloadWheel: async (url, dest) => {
        const p = path.join(dest, "w.whl")
        fs.writeFileSync(p, wheel.bytes)
        return p
      },
      installWheel: async () => {
        throw Object.assign(new Error("uv not found"), { code: "uv-missing" })
      },
      runSelftest: async () => {
        throw new Error("must not run")
      },
    })
    assert.equal(row.reason, "uv-missing")
    assert.equal(f.calls.set, 0)
    assert.equal(f.calls.reload, 0)
    assert.deepEqual(f.state.entry.command, [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")], "保留原条目")
  }

  // ⑫ selftest 失败 → 保留原条目 + selftest-failed
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.9"])
    const wheel = wheelFor(Buffer.from("fake wheel bytes"))
    const f = makeMcp({ entry: { type: "local", command: [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")] } })
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), {
      fetchJson: async () => [relItem("0.0.10", wheel.digest, "https://example.invalid/wheel")],
      downloadWheel: async (url, dest) => {
        const p = path.join(dest, "w.whl")
        fs.writeFileSync(p, wheel.bytes)
        return p
      },
      installWheel: async (wheelPath, verDir) => {
        const exe = path.join(verDir, "computeruse-mcp", "Scripts", "computeruse.exe")
        fs.mkdirSync(path.dirname(exe), { recursive: true })
        fs.writeFileSync(exe, "fake new exe")
      },
      runSelftest: async () => {
        throw new Error("selftest exited 1")
      },
    })
    assert.equal(row.reason, "selftest-failed")
    assert.equal(f.calls.set, 0, "selftest 不过不切换")
    assert.equal(f.calls.reload, 0)
    assert.deepEqual(f.state.entry.command, [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")], "保留原条目")
  }

  // ⑬ transform 重放 → 检测只跑一次、reload 不循环；同进程第二次注册 → already-checked
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.9"])
    const wheel = wheelFor(Buffer.from("fake wheel bytes"))
    const f = makeMcp({ entry: { type: "local", command: [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")] } })
    let fetches = 0
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), {
      fetchJson: async (url) => {
        fetches++
        assert.equal(url, REL_URL, "M4：releases 端点")
        return [relItem("0.0.10", wheel.digest, "https://example.invalid/wheel")]
      },
      downloadWheel: async (url, dest) => {
        const p = path.join(dest, "w.whl")
        fs.writeFileSync(p, wheel.bytes)
        return p
      },
      installWheel: async (wheelPath, verDir) => {
        const exe = path.join(verDir, "computeruse-mcp", "Scripts", "computeruse.exe")
        fs.mkdirSync(path.dirname(exe), { recursive: true })
        fs.writeFileSync(exe, "fake new exe")
      },
      runSelftest: async () => {},
    })
    assert.equal(row.reason, "updated")
    assert.equal(fetches, 1, "一次检测 = releases 恰好一次 GET（assets 随列表一起到）")
    assert.equal(f.calls.reload, 1, "切换自己只 reload 一次（重放发生在这一之内）")
    await f.mcp.reload()
    assert.equal(fetches, 1, "重放不重新检测")
    assert.equal(f.calls.set, 1, "重放不再 set")
    assert.equal(f.calls.reload, 2, "手动重放只加它自己这一次 —— 重放内部没有再 reload（不循环）")
    const second = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), {})
    assert.equal(second.reason, "already-checked", "同进程第二次注册被 guard 挡下")
    assert.equal(f.calls.transform, 1, "…且不注册第二个回调")
  }

  // ⑭ 异常 → 保留原条目 + threw:true
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.9"])
    const f = makeMcp({ entry: { type: "local", command: [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")] } })
    f.editor.get = () => {
      throw new Error("host editor exploded")
    }
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), { fetchJson: async () => [relItem("0.0.10", "deadbeef", "https://example.invalid/wheel")] })
    assert.equal(row.reason, "threw")
    assert.equal(row.threw, true)
    assert.equal(f.calls.set, 0)
    assert.equal(f.calls.reload, 0)
    assert.deepEqual(f.state.entry.command, [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")], "异常保留原条目")
  }

  // ⑮ tm_stats 渲染器：没有行是一句话并点名真实原因（M2）；switched 三态文案不同（M3）
  {
    const empty = mcpAutoLines([]).join(" ")
    assert.match(empty, /本窗口没有 mcp_auto 行/, "没有行是一句话，不是 0")
    // M2：旧句列的三个原因（off / 无 ctx.mcp / 已检测过）各自都会发自己的行，
    // 不可能造成空窗口 —— 真实原因是下面这三个
    assert.match(empty, /旧构建/, "…点名旧构建没有此功能")
    assert.match(empty, /轨迹写入失败/, "…或轨迹写入失败")
    assert.match(empty, /窗口边界/, "…或统计窗口边界")
    assert.match(empty, /不是「检测过且无变化」/, "仍然不是「检测过且无变化」")
    const updated = mcpAutoLines([
      { server: "computeruse", reason: "updated", found_local: "0.0.9", found_remote: "0.0.10", switched: true, hash_ok: true, threw: false, from_version: "0.0.9", to_version: "0.0.10" },
    ]).join(" ")
    assert.match(updated, /哈希校验通过/)
    assert.match(updated, /0\.0\.9 → 0\.0\.10/)
    assert.match(updated, /已切换（set\+reload 各一次）/, "M3：reload 真的跑过的行才用这个文案")
    const mismatch = mcpAutoLines([{ server: "computeruse", reason: "hash-mismatch", switched: false, hash_ok: false, threw: false }]).join(" ")
    assert.match(mismatch, /哈希校验未通过/)
    assert.match(mismatch, /保留原条目/)
    assert.notEqual(updated, mismatch, "两态文案互不相同")
  }

  // ⑯ the wiring: setup calls it un-awaited (the host applies transform callbacks
  // after setup returns), the row lands under step_id v2-mcp, and tm_stats has the section
  {
    const srcDir = path.join(path.dirname(fileURLToPath(import.meta.url)), "src")
    const v2src = fs.readFileSync(path.join(srcDir, "host", "v2.ts"), "utf8")
    assert.match(v2src, /applyMcpAutoUpdate\(ctx, cfg/, "setup 在流程末尾接线")
    assert.match(v2src, /void applyMcpAutoUpdate/, "…且不 await（await 会把 boot 停在 transform 回调上）")
    assert.match(v2src, /step_id: "v2-mcp"/, "轨迹行落在 step_id v2-mcp 下")
    const statsSrc = fs.readFileSync(path.join(srcDir, "tm", "stats.ts"), "utf8")
    assert.match(statsSrc, /### computeruse MCP 自动更新（mcpAuto）/, "tm_stats 有独立小节")
    assert.match(statsSrc, /mcpAutoLines\(mcpRows\)/, "小节内容来自共享渲染器，不是另一份手写判断")
  }

  // ⑰ M1：扫描喂给重定向 —— 备选布局（POSIX 拼写 / shim-only）在旧的单一拼写
  //    猜测下会看不见，扫描后找得到
  {
    resetMcpAutoGuard()
    const root = mktmp("mcp-auto-scan")
    const exeA = path.join(root, "0.0.9", "computeruse-mcp", "bin", "computeruse")
    fs.mkdirSync(path.dirname(exeA), { recursive: true })
    fs.writeFileSync(exeA, "fake posix")
    const exeB = path.join(root, "0.0.8", "Scripts", "computeruse")
    fs.mkdirSync(path.dirname(exeB), { recursive: true })
    fs.writeFileSync(exeB, "fake shim")
    const f = makeMcp({ entry: { type: "local", command: ["C:/elsewhere/computeruse.exe"] } })
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), { fetchJson: async () => { throw new Error("network down") } })
    assert.equal(row.reason, "network-unavailable")
    assert.equal(row.found_local, "0.0.9", "扫描挑出有可运行 exe 的最高版本（0.0.9 走 POSIX 拼写）")
    assert.equal(f.calls.set, 1)
    assert.deepEqual(f.state.entry.command, [exeA], "重定向到扫描出的 exe，不是旧的硬编码猜测")
  }

  // ⑱ M1：扫描落空 → found_local 用条目自身路径里的版本兜底 —— 空的
  //    found_local 曾让每个远端版本都「严格更新」，每次 boot 全量重下载
  {
    resetMcpAutoGuard()
    const root = mktmp("mcp-auto-fallback")
    fs.mkdirSync(path.join(root, "0.0.7"), { recursive: true }) // 版本目录在，但里面没有可运行的东西
    const entryExe = path.join(root, "0.0.7", "computeruse-mcp", "Scripts", "computeruse.exe")
    const f = makeMcp({ entry: { type: "local", command: [entryExe] } })
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), { fetchJson: async () => { throw new Error("network down") } })
    assert.equal(row.found_local, "0.0.7", "扫描落空时条目自身的路径兜底 found_local")
    assert.equal(row.reason, "up-to-date", "条目已指向本地最新 —— 零写入")
    assert.equal(f.calls.set, 0)
    assert.equal(f.calls.reload, 0)
  }

  // ⑲ M3：无 reload 缝 —— 配置已写入 + 待重启，tm_stats 不得打「已切换（set+reload 各一次）」
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.10"])
    const state = { entry: { type: "local", command: ["C:/elsewhere/computeruse.exe"] } }
    let sets = 0
    const editor = {
      get: (n) => (n === "computeruse" ? state.entry : undefined),
      set: (n, c) => { sets++; state.entry = { ...c } },
      update: () => {}, remove: () => {}, list: () => [],
    }
    const mcpNoSeam = { list: async () => ({ location: {}, data: [] }), transform: async (cb) => { void Promise.resolve(cb(editor)).catch(() => {}) } }
    const row = await applyMcpAutoUpdate({ mcp: mcpNoSeam }, cfgFor(root), { fetchJson: async () => { throw new Error("network down") } })
    assert.equal(row.switched, true)
    assert.equal(row.reason, "network-unavailable")
    assert.match(String(row.error), /no mcp\.reload seam/)
    assert.equal(sets, 1)
    const line = mcpAutoLines([row]).join(" ")
    assert.match(line, /配置已写入（无 reload 缝，待重启）/)
    assert.doesNotMatch(line, /已切换（set\+reload 各一次）/, "M3：无缝的行不借用切换文案")
  }

  // ⑳ M6：set 成功但 reload 抛 —— switched:true + reload_failed:true：配置已写
  //    （下次 boot 自愈），不是整体 threw
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.9"])
    const wheel = wheelFor(Buffer.from("fake wheel bytes"))
    const f = makeMcp({ entry: { type: "local", command: [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")] } })
    f.mcp.reload = async () => { throw new Error("reload exploded") }
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), {
      fetchJson: async () => [relItem("0.0.10", wheel.digest, "https://example.invalid/wheel")],
      downloadWheel: async (url, dest) => {
        const p = path.join(dest, "w.whl")
        fs.writeFileSync(p, wheel.bytes)
        return p
      },
      installWheel: async (wheelPath, verDir) => {
        const exe = path.join(verDir, "computeruse-mcp", "Scripts", "computeruse.exe")
        fs.mkdirSync(path.dirname(exe), { recursive: true })
        fs.writeFileSync(exe, "fake new exe")
      },
      runSelftest: async () => {},
    })
    assert.equal(row.reason, "updated")
    assert.equal(row.switched, true, "配置已写入 —— 切换发生在配置层")
    assert.equal(row.reload_failed, true)
    assert.equal(row.hash_ok, true)
    assert.match(String(row.error), /reload exploded/)
    assert.deepEqual(f.state.entry.command, [path.join(root, "0.0.10", "computeruse-mcp", "Scripts", "computeruse.exe")])
    const line = mcpAutoLines([row]).join(" ")
    assert.match(line, /配置已写入（reload 失败，待重启生效）/)
    assert.doesNotMatch(line, /已切换（set\+reload 各一次）/)
  }

  // ㉑ 影响面 Nit：二次注册（回调在首次检测结算之后才跑）→ done promise 自愈，
  //    且不重复轨迹行
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.10"])
    const cbs = []
    const state = { entry: { type: "local", command: [path.join(root, "0.0.10", "computeruse-mcp", "Scripts", "computeruse.exe")] } }
    const editor = {
      get: (n) => (n === "computeruse" ? state.entry : undefined),
      set: () => { throw new Error("must not write — up-to-date") },
      update: () => {}, remove: () => {}, list: () => [],
    }
    const deferred = { list: async () => ({ location: {}, data: [] }), transform: async (cb) => { cbs.push(cb) } }
    const rows = []
    const first = applyMcpAutoUpdate({ mcp: deferred }, cfgFor(root), { fetchJson: async () => [relItem("0.0.10", "deadbeef", "https://example.invalid/wheel")], onEvent: (r) => rows.push(r) })
    const second = applyMcpAutoUpdate({ mcp: deferred }, cfgFor(root), { onEvent: (r) => rows.push(r) })
    await cbs[0](editor)
    const row1 = await first
    assert.equal(row1.reason, "up-to-date")
    await cbs[1](editor)
    const raced = await Promise.race([second, new Promise((res) => setTimeout(() => res("HANG"), 200))])
    assert.notEqual(raced, "HANG", "二次注册的 done promise 不悬挂")
    assert.equal(raced.reason, "up-to-date", "它用首次检测的真实结果自愈")
    assert.equal(rows.length, 1, "行只发过一次 —— 自愈不重复发")
  }

  // ㉒ install 失败 → 行契约不变，诊断全进 error；fake error ~296 字符且带独特尾标记，
  //    钉住 errMessage 的 1200 上限（变异 1200→200 会切掉尾部，本例红）
  {
    resetMcpAutoGuard()
    const root = mkReleases(["0.0.9"])
    const wheel = wheelFor(Buffer.from("fake wheel bytes"))
    const f = makeMcp({ entry: { type: "local", command: [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")] } })
    // ~296-char error (head + 260 filler + unique tail marker): longer than the
    // mutated cap (200), shorter than the real cap (1200)
    const tailMark = "TAIL-PIN-7c4e"
    const longErr = `uv exited 2 | stderr: ${"x".repeat(260)}${tailMark}`
    assert.ok(longErr.length > 200, "fixture must outgrow the mutated cap or the case cannot go red")
    const row = await applyMcpAutoUpdate({ mcp: f.mcp }, cfgFor(root), {
      fetchJson: async () => [relItem("0.0.10", wheel.digest, "https://example.invalid/wheel")],
      downloadWheel: async (url, dest) => {
        const p = path.join(dest, "w.whl")
        fs.writeFileSync(p, wheel.bytes)
        return p
      },
      installWheel: async () => {
        throw new Error(longErr)
      },
      runSelftest: async () => {
        throw new Error("must not run")
      },
    })
    assert.equal(row.reason, "install-failed")
    assert.equal(row.error, longErr, "296 字符 < 1200 上限：error 逐字节原样，内层尾标记未被切（变异 1200→200 红）")
    assert.equal(f.calls.set, 0, "安装失败不切换")
    assert.deepEqual(f.state.entry.command, [path.join(root, "0.0.9", "computeruse-mcp", "Scripts", "computeruse.exe")], "保留原条目")
  }

  // ㉓ runProcess 捕获：必写 stderr 且退 2 的命令 → reject message 含 stderr 尾部 + 原 exited 前缀
  {
    let seen = null
    try {
      await runProcess(process.execPath, ["-e", "process.stderr.write('boom');process.exit(2)"], { timeoutMs: 10_000 })
    } catch (err) {
      seen = err
    }
    assert.ok(seen, "退 2 的命令必须 reject")
    assert.match(seen.message, /boom/, "stderr 尾部进 message")
    assert.match(seen.message, /exited 2/, "保留原 exited 前缀")
  }

  // ㉔ resolveUvPath：假 PATH 解析到该路径；PATH 指不到 = "?"；
  //    win32 PATHEXT 序：带扩展名先于无扩展名（裸 uv 只作最后一档）
  {
    const root = mktmp("mcp-auto-uvpath")
    const isWin = process.platform === "win32"
    const eqPath = (got, want, msg) => assert.equal(isWin ? got.toLowerCase() : got, isWin ? want.toLowerCase() : want, msg)
    const binDir = path.join(root, "bin")
    fs.mkdirSync(binDir, { recursive: true })
    const target = isWin ? path.join(binDir, "uv.exe") : path.join(binDir, "uv")
    fs.writeFileSync(target, "fake uv")
    const prevPath = process.env.PATH
    const prevPatheXT = process.env.PATHEXT
    try {
      process.env.PATH = binDir
      if (isWin) process.env.PATHEXT = ".EXE;.CMD;.BAT;.COM"
      eqPath(resolveUvPath(), target, "假 PATH 上的 uv 被解析到（spawn 同一条走法）")
      const emptyDir = path.join(root, "empty")
      fs.mkdirSync(emptyDir, { recursive: true })
      process.env.PATH = emptyDir
      assert.equal(resolveUvPath(), "?", "PATH 指不到任何东西 = ?，不猜")
      if (isWin) {
        // 裸 uv 与 uv.cmd 同目录共存：.CMD 扩展名先于末尾空扩展名（裸拼写）被命中
        const orderDir = path.join(root, "order")
        fs.mkdirSync(orderDir, { recursive: true })
        fs.writeFileSync(path.join(orderDir, "uv"), "bare")
        fs.writeFileSync(path.join(orderDir, "uv.cmd"), "cmd")
        process.env.PATH = orderDir
        process.env.PATHEXT = ".EXE;.CMD;.BAT;.COM"
        eqPath(resolveUvPath(), path.join(orderDir, "uv.cmd"), "PATHEXT 序：带扩展名先于无扩展名")
      } else {
        console.log("   SKIP (PATHEXT 序用例仅 win32 适用)")
      }
    } finally {
      if (prevPath === undefined) delete process.env.PATH
      else process.env.PATH = prevPath
      if (prevPatheXT === undefined) delete process.env.PATHEXT
      else process.env.PATHEXT = prevPatheXT
    }
  }

  // ㉕ defaultInstallWheel 本体失败路径（组 48 其余各例都注入 fake installWheel，绕过了本体）：
  //    fake runner —— --version 成功、tool install 抛错 → 抛出的 message 含 uv exited + stderr 尾部 +
  //    " | uv=" 出处后缀 + 版本串；安装方的 UV_TOOL_DIR/UV_TOOL_BIN_DIR 配方同时保留
  {
    const root = mktmp("mcp-auto-install")
    const wheelPath = path.join(root, "w.whl")
    const verDir = path.join(root, "0.0.10")
    const calls = []
    let seen = null
    try {
      await defaultInstallWheel(wheelPath, verDir, {
        run: async (cmd, args, opts) => {
          calls.push({ cmd, args, env: opts?.env })
          if (args[0] === "--version") return { stdout: "uv 0.9.99-fake\n", stderr: "" }
          throw new Error("uv exited 2 | stderr: fake-uv-tail")
        },
      })
    } catch (err) {
      seen = err
    }
    assert.ok(seen, "install 失败必须抛")
    assert.match(seen.message, /uv exited 2/, "原退出原因带出")
    assert.match(seen.message, /fake-uv-tail/, "stderr 尾部带出")
    assert.match(seen.message, / \| uv=/, "uv 出处后缀被追加（变异：去掉后缀 → 红）")
    assert.match(seen.message, /uv 0\.9\.99-fake/, "版本串来自 --version 探针")
    assert.deepEqual(calls.map((c) => c.args.join(" ")), ["--version", `tool install --force ${wheelPath}`], "先探版本，再 tool install --force <wheel>")
    assert.equal(calls[1].env?.UV_TOOL_DIR, verDir, "UV_TOOL_DIR 钉在版本目录（安装方配方）")
    assert.equal(calls[1].env?.UV_TOOL_BIN_DIR, path.join(verDir, "bin"), "UV_TOOL_BIN_DIR 钉在版本目录的 bin")
  }

  // ㉖ runProcess 超时分支：睡过 timeoutMs 的命令 → reject 含 timed out；
  //    超时前已写 stderr 的命令，尾部同时带出（超时分支带尾此前无测试）
  {
    let seen = null
    try {
      await runProcess(process.execPath, ["-e", "setTimeout(()=>{},2000)"], { timeoutMs: 300 })
    } catch (err) {
      seen = err
    }
    assert.ok(seen, "超时命令必须 reject")
    assert.match(seen.message, /timed out after 300ms/, "超时 message 带超时值")
    let seen2 = null
    try {
      await runProcess(process.execPath, ["-e", "process.stderr.write('slow-tail-marker');setTimeout(()=>{},4000)"], { timeoutMs: 1500 })
    } catch (err) {
      seen2 = err
    }
    assert.ok(seen2, "第二条超时命令必须 reject")
    assert.match(seen2.message, /timed out/, "超时 message")
    assert.match(seen2.message, /slow-tail-marker/, "超时前写入的 stderr 随尾部带出")
  }

  console.log("   OK (registry trio + pure helpers incl. the env knob + the CU-FindExe scan; off zero calls; no-ctx-mcp / entry-missing / no-releases-dir; network falls back to local with set+reload once each and the entry's own args preserved; up-to-date zero writes; remote>local runs download→digest→install→selftest→set→reload once each via the releases endpoint (ONE GET, semver max, args preserved) and update never called; hash mismatch / uv missing / selftest failure all keep the entry; replay re-checks nothing and never loops; second registration refused; throws keep the entry; scan finds alternate layouts + a scan miss falls back to the entry's own version; no-reload-seam and reload-failed rows never print the switched sentence; tm_stats empty-case names the three real reasons; a second registration's promise self-heals without duplicating the row; install failure carries the uv stderr tail in error with the row contract unchanged; runProcess rejects naming the exit code and the captured stderr tail; resolveUvPath resolves a fake PATH / empty = ? / win32 PATHEXT order extension-before-bare; defaultInstallWheel's own failure path carries uv exited + stderr tail + the | uv= provenance suffix + the version + the UV_TOOL_DIR recipe; errMessage's 1200 cap pinned by a ~296-char error (mutation 1200->200 goes red); runProcess timeout branch rejects with timed out and rides a stderr tail written before the kill)")
}

// B5: the group count is DERIVED from the numbered group headers this file
// actually printed, never hand-written — the last hand-written number was
// already stale while the file had more.  The self-scan reads THIS file by its
// own URL, not a repo-relative name: the runner's cwd made "test-v2-adapter.mjs"
// work, and a direct `node test-v2-adapter.mjs` from anywhere else died ENOENT
// AFTER printing all-pass.
const groupCount = fs
  .readFileSync(fileURLToPath(import.meta.url), "utf8")
  .split(/\r?\n/)
  .filter((l) => /^console\.log\("\d+[a-z0-9]*\./.test(l)).length
console.log(`\ntest-v2-adapter.mjs: ALL PASS (${groupCount} groups)`)
