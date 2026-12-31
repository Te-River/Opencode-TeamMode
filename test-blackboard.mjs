/**
 * Blackboard end-to-end verification (run with node after `npm run build`).
 *
 * v1.4.7: sections 1-3 still pin the TTL sweeper semantics (unchanged code).
 * Section 4's prompt assertions now pin the v1.4.7 contract: deterministic
 * routing, count-based approval gate, structured reply skeleton (hybrid
 * blackboard), adaptive review, static verification, MANIFEST/Ultra-Review
 * removal, and the repo-hygiene rule.
 */
import assert from "node:assert"
import * as fs from "node:fs"
import * as os from "node:os"
import * as path from "node:path"
import { execFileSync } from "node:child_process"
import { fileURLToPath } from "node:url"

const repoRoot = path.dirname(fileURLToPath(import.meta.url))
const bb = await import("./dist/blackboard.js")
const plugin = (await import("./dist/index.js")).default
const ep = await import("./dist/envprotect.js")
const v2perm = await import("./dist/host/v2-permissions.js")

/* ---------- 1. resolveTtlMs ---------- */
assert.equal(bb.resolveTtlMs(), bb.DEFAULT_TTL_MS, "default = 5d")
assert.equal(bb.DEFAULT_TTL_MS, 5 * 86400_000)
assert.equal(bb.resolveTtlMs({ ttlDays: 7 }), 7 * 86400_000, "custom ttlDays")
assert.equal(bb.resolveTtlMs({ blackboardTtlDays: 10 }), 10 * 86400_000, "alias")
assert.equal(bb.resolveTtlMs({ ttlDays: 0 }), bb.DEFAULT_TTL_MS, "0 -> default")
assert.equal(bb.resolveTtlMs({ ttlDays: -3 }), bb.DEFAULT_TTL_MS, "neg -> default")
assert.equal(bb.resolveTtlMs({ ttlDays: "7" }), bb.DEFAULT_TTL_MS, "string -> default")
assert.equal(bb.resolveTtlMs({ ttlDays: 999 }), bb.DEFAULT_TTL_MS, "over cap -> default")
console.log("1. resolveTtlMs: OK (default 5d, custom, alias, invalid-guard)")

/* ---------- 2. sweepStale with 5-day TTL ---------- */
const root = fs.mkdtempSync(path.join(os.tmpdir(), "bb-test-"))
const makeTask = (name, idleDays) => {
  const dir = path.join(root, name)
  fs.mkdirSync(dir)
  fs.writeFileSync(path.join(dir, "01-design.md"), "x")
  const t = new Date(Date.now() - idleDays * 86400_000)
  fs.utimesSync(path.join(dir, "01-design.md"), t, t)
  fs.utimesSync(dir, t, t)
}
makeTask("stale-task", 6)      // 6 days idle  -> should be removed
makeTask("fresh-task", 1)      // 1 day idle   -> keep
makeTask("edge-task", 4.9)     // just under   -> keep
fs.writeFileSync(path.join(root, "stray-file.txt"), "ignore me") // non-dir -> untouched

const removed = bb.sweepStale(root)
assert.equal(removed, 1, "exactly 1 removed")
assert.ok(!fs.existsSync(path.join(root, "stale-task")), "stale deleted")
assert.ok(fs.existsSync(path.join(root, "fresh-task")), "fresh kept")
assert.ok(fs.existsSync(path.join(root, "edge-task")), "edge kept")
assert.ok(fs.existsSync(path.join(root, "stray-file.txt")), "stray file kept")

/* file newer than dir counts as activity */
const t2 = path.join(root, "touch-test")
fs.mkdirSync(t2)
const old = new Date(Date.now() - 6 * 86400_000)
fs.utimesSync(t2, old, old)
fs.writeFileSync(path.join(t2, "new-entry.md"), "y") // new file resets activity
assert.equal(bb.sweepStale(root), 0, "recent inner file keeps dir")

/* custom ttl: fresh(1d) + edge(4.9d) exceed 0.5d; touch-test has a just-now file */
assert.equal(bb.sweepStale(root, 0.5 * 86400_000), 2, "0.5d ttl sweeps idle ones, keeps active")
assert.ok(fs.existsSync(path.join(root, "touch-test")), "recently-written dir survives short ttl")
fs.rmSync(path.join(root, "touch-test"), { recursive: true, force: true })

/* session-partitioned layout: root/<session-key>/<task> */
const mkTaskUnder = (sess, name, idleDays) => {
  const dir = path.join(root, sess, name)
  fs.mkdirSync(dir, { recursive: true })
  fs.writeFileSync(path.join(dir, "01-artifact.md"), "x")
  const t = new Date(Date.now() - idleDays * 86400_000)
  fs.utimesSync(path.join(dir, "01-artifact.md"), t, t)
  fs.utimesSync(dir, t, t)
}
mkTaskUnder("sess-dead", "old-a", 6)
mkTaskUnder("sess-dead", "old-b", 6)
{
  const t = new Date(Date.now() - 6 * 86400_000)
  fs.utimesSync(path.join(root, "sess-dead"), t, t) // whole session idle
}
mkTaskUnder("sess-alive", "dead-task", 6)
mkTaskUnder("sess-alive", "live-task", 1) // its creation bumped sess-alive's mtime
assert.equal(bb.sweepStale(root), 3, "2 tasks of fully-idle session + 1 stale task under live session")
assert.ok(!fs.existsSync(path.join(root, "sess-dead")), "fully-idle session folder reclaimed")
assert.ok(!fs.existsSync(path.join(root, "sess-alive", "dead-task")), "stale task pruned in place")
assert.ok(fs.existsSync(path.join(root, "sess-alive", "live-task")), "live task kept")
assert.ok(fs.existsSync(path.join(root, "sess-alive")), "session with live tasks kept")

/* regression (reviewer C2): in-place artifact rewrite under old dirs is the
   ONLY fresh signal — session-level staleness must look 2 levels deep */
mkTaskUnder("sess-edit", "t", 6)
{
  const t = new Date(Date.now() - 6 * 86400_000)
  fs.utimesSync(path.join(root, "sess-edit"), t, t) // session dir as idle as its task
}
fs.writeFileSync(path.join(root, "sess-edit", "t", "01-artifact.md"), "v2") // fresh file, old dirs
assert.equal(bb.sweepStale(root), 0, "live session must NOT be reclaimed wholesale")
assert.ok(fs.existsSync(path.join(root, "sess-edit", "t", "01-artifact.md")), "edited board survives")

/* missing root -> no throw */
assert.equal(bb.sweepStale(path.join(root, "nope")), 0, "missing root safe")
fs.rmSync(root, { recursive: true, force: true })
console.log("2. sweepStale: OK (5d default, activity detection, custom ttl, edge cases)")

/* ---------- 3. path resolution ---------- */
const repo = bb.findRepoRoot(process.cwd())
assert.ok(repo && fs.existsSync(path.join(repo, ".git")), "findRepoRoot finds repo")
assert.ok(bb.teamRootFor(process.cwd()).endsWith(path.join(".git", "opencode-team")), "board under .git")
const nonGit = fs.mkdtempSync(path.join(os.tmpdir(), "bb-nogit-"))
assert.ok(bb.teamRootFor(nonGit).includes("opencode-team"), "non-git falls back to tmpdir")
fs.rmSync(nonGit, { recursive: true, force: true })
console.log("3. paths: OK (.git/opencode-team, tmpdir fallback)")

/* ---------- 4. loader contract: v2-only export + the definition surface ---------- */
// 1.7.0 cut: the v1 personality is deleted, so there is no plugin.server() and no
// v1 `config` hook to run. On 2.x the host receives what scripts/gen-v2-config.mjs
// projects from these SAME dist modules, so the content contract below is pinned at
// the source the generator actually reads — and the export shape is pinned as
// v2-only, because a resurrected `server` would mean the cut was quietly undone.
const { agents } = await import("./dist/agents.js")
const { commands } = await import("./dist/commands.js")
const { blackboardNote } = await import("./dist/host/note.js")
const cfg = { agent: agents, command: commands }
/* The board note is no longer appended to a prompt by a config hook: v2 pushes it
 * into the system context for the lead only (pinned by test-v2-adapter's request
 * layer group), so what this suite owns is the note's own content. */
const note9 = blackboardNote("/board/root", 9)
assert.equal(plugin.id, "@te-river/opencode-team-mode", "display id — the host plugin list shows the npm package name (#45)")
assert.equal(plugin.server, undefined, "the v1 entry point is GONE — this is the cut, not a refactor")
/* #45: the plugin's DISPLAY id is the npm name, but the storage/audit names are
 * DATA keys and must stay the old literals — renaming them would orphan every
 * existing ledger and audit trail.  This pin exists so a future "replace all
 * team-mode" sweep fails HERE instead of silently breaking data. */
{
  const ledgerSrc = fs.readFileSync(path.join(repoRoot, "src", "tm", "ledger.ts"), "utf8")
  assert.ok(
    ledgerSrc.includes('"team-mode/ledger/"'),
    "the ledger storage prefix stays team-mode/ledger/ — renaming it orphans every existing list",
  )
  const patternsSrc = fs.readFileSync(path.join(repoRoot, "src", "envprotect", "patterns.ts"), "utf8")
  assert.ok(
    patternsSrc.includes('"team-mode-env-protect"'),
    "the audit service name stays team-mode-env-protect — it is a data key, not a display name",
  )
}
// The failure this used to guard — a plugin exporting `setup` and no `server`
// loading as NOTHING on the 1.18.x host — is now the product: 2.x is the only host
// and `setup` is the only entry. So the invariant flipped to setup-present,
// server-absent, and a re-added server() has to fail here rather than pass silently.
assert.equal(typeof plugin.setup, "function", "v2 host gate: setup() is the only entry point")
/* cfg2 was v1's second config-hook run (default TTL, no options). On 2.x there is
 * nothing to re-run — the definitions ARE the definitions — so groups 5-7 below keep
 * asserting prompt content against the same surface. That content is this suite's
 * actual subject (the static-date guard, the Han-char scan, the reply skeleton, the
 * ledger rule), and none of it depended on the loader, only on the handle to it. */
const cfg2 = { agent: agents, command: commands }

const lead = cfg.agent["Team"]
const leadPrompt = lead.prompt
assert.ok(note9.includes("/board/root"), "the board note carries the resolved root it was handed")
assert.ok(note9.includes("idle for more than 9 days"), "…and the TTL the sweep promise names")
assert.ok(leadPrompt.includes("Hybrid blackboard"), "hybrid blackboard protocol present")
assert.ok(leadPrompt.includes("LEDGER discipline"), "ledger hard rule stays a prompt mandate")
assert.ok(leadPrompt.includes("## Host goal — `tm_goal`"), "lead: the host's own goal feature is a named section")
assert.ok(
  leadPrompt.includes('tm_goal { action:"status" }'),
  "lead: the read call is spelled out — the goal is read before anything is changed",
)
assert.ok(
  leadPrompt.includes("FIRE-AND-FORGET") && leadPrompt.includes('status:"active"'),
  "lead: a submitted goal is never reported as active — only the host's own status is proof",
)
assert.ok(
  leadPrompt.includes('tm_goal { action:"set"') &&
    leadPrompt.includes("replace:true") &&
    leadPrompt.includes("已提交") &&
    leadPrompt.includes("Never `clear` one unless the user says so"),
  "lead: Step 0 MIRRORS the goal into the host's own goal (set · replace:true only for a new contract · 已提交 never 已生效 · clear only on the user's words)",
)
assert.ok(
  leadPrompt.includes("at most 3000 characters") && leadPrompt.includes("4000"),
  "lead: the mirrored objective is bounded below the host's own cap",
)
/* FIX-P (2026-12-05): the mirror is an AUTHORIZED mirror with a source
   criterion.  The WHEN is three separate branches, `active` replacement is
   gated on a byte-identical objective recorded in the ledger this round,
   `paused` / unknown statuses never replace, and "the user does not want a
   goal" is a legitimate exit.  One assertion per branch — a combined regex
   would pass with two of the three branches deleted.  The block counts
   itself: a passing block nobody can size is indistinguishable from one that
   never ran. */
{
  const flat = (s) => String(s).replace(/\s+/g, " ")
  const goalSec = flat(
    leadPrompt.slice(leadPrompt.indexOf("## Goal directive"), leadPrompt.indexOf("## Brainstorm")),
  )
  let GOAL_PINS = 0
  const G = (cond, msg) => {
    GOAL_PINS++
    assert.ok(cond, msg)
  }

  /* 1. WHEN — gated / 0-1 / pure question are three independent branches */
  G(
    goalSec.includes(
      "work that needs the approval gate (≥2 dispatches) → only AFTER the user approves the plan",
    ),
    "lead goal WHEN: a gated job (≥2 dispatches) mirrors only AFTER the plan is approved",
  )
  G(
    goalSec.includes(
      "a 0-1 dispatch job → at the end of Step 0, and after the align round (if the brainstorm round ran)",
    ),
    "lead goal WHEN: a 0-1 dispatch job mirrors at the end of Step 0, after align when Step 0a runs",
  )
  G(
    goalSec.includes("a pure question → never"),
    "lead goal WHEN: a pure question never mirrors — no acceptance criteria means nothing for the host reviewer to judge",
  )

  /* 2. SOURCE — replacement needs a goal WE mirrored, byte-identical to this
     round's ledger record.  Deleting either half re-opens "replace the user's
     own /goal because some active goal exists". */
  G(
    goalSec.includes(
      "`active` → set with `replace:true` ONLY for a goal you mirrored yourself, and only when its `objective` is byte-identical to the mirror text recorded this round as a `tm_ledger` item",
    ),
    "lead goal SOURCE: replace:true only for our own mirror, byte-identical to the text this round recorded as a tm_ledger item",
  )

  /* 3. paused / unknown / not-ours — a third class that never replaces */
  G(
    goalSec.includes("`paused`, an unknown status, or an objective you did not mirror"),
    "lead goal STATUS: paused / unknown / a not-ours objective is its own class, not replace:true",
  )
  G(
    goalSec.includes(
      "do NOT replace: report the status and objective in one sentence and ask the user to decide",
    ),
    "lead goal STATUS: that class reports + asks the user instead of replacing",
  )

  /* 4. the user may refuse a goal entirely */
  G(
    goalSec.includes("If the user says they do not want a goal, set none") &&
      goalSec.includes("keep the text contract"),
    "lead goal OPT-OUT: a user who does not want a goal gets none — the text contract stays",
  )

  /* 5. the next-turn recheck says still `null`, not a bare `null` that would
     read as step 1's "null → set" */
  G(
    goalSec.includes("still `null` there, or a failed call, means fall back to the text contract"),
    "lead goal RECHECK: still `null` on the next turn falls back to the text contract (distinct from step 1's null → set)",
  )

  /* 7. the same contract advancing is not a new contract */
  G(
    goalSec.includes("a round that only advances the same contract needs no set"),
    "lead goal SAME CONTRACT: advancing the existing contract neither sets nor replaces",
  )

  console.log(
    `   OK (${GOAL_PINS} goal-mirror assertions pinned — WHEN ×3 · source · status ×2 · opt-out · recheck · same-contract)`,
  )
}

/* The segmented-goal rule is PART of the prompt again (user decision
   2026-12-11 rolled the on-demand skills back into the prompts): multi-phase
   work re-sets the host goal per phase, replacing only the objective we
   mirrored — the user's own goal is never touched.  Same source criterion as
   the mirror block above: phase replacement needs the byte-identical ledger
   record. */
{
  const flat = (s) => String(s).replace(/\s+/g, " ")
  const goalSec = flat(
    leadPrompt.slice(leadPrompt.indexOf("## Goal directive"), leadPrompt.indexOf("## Brainstorm")),
  )
  assert.ok(
    goalSec.includes("Segmented goal (multi-phase work)"),
    "lead goal PHASES: segmented (Phase 1..N) work is inlined in the goal directive",
  )
  assert.ok(
    goalSec.includes("phase N: <objective>"),
    "lead goal PHASES: each phase records its objective in the ledger under a stable key",
  )
  assert.ok(
    goalSec.includes("replace:true"),
    "lead goal PHASES: entering a phase re-sets the host goal with replace:true",
  )
  assert.ok(
    goalSec.includes("split without being asked"),
    "lead goal PHASES: splitting is directive, not permissive",
  )
  assert.ok(
    goalSec.includes("one host goal per phase"),
    "lead goal PHASES: each phase carries exactly one host goal",
  )
  assert.ok(
    goalSec.includes("byte-identical to the host's current objective"),
    "lead goal PHASES: the ledger item names the host's current objective byte-identically",
  )
}

/* The same rollback is a closed set in the PROMPT SOURCES: no role prompt may
   point at a `skill <id>` call or at the two removed skill ids — a pointer left
   behind sends the model looking for a skill a fresh install no longer has.
   The SOURCE spelling is a TEMPLATE-LITERAL-escaped backtick:
   `skill \`team-workflow\`` (skill + whitespace + backslash + backtick), so the
   regex must tolerate that backslash — a bare `/skill `team-/` never matches a
   .ts source.  The RENDERED form is covered by the includes() leg below. */
{
  const promptDir = path.join(repoRoot, "src", "prompts")
  for (const f of fs.readdirSync(promptDir).filter((n) => n.endsWith(".ts"))) {
    const source = fs.readFileSync(path.join(promptDir, f), "utf8")
    assert.ok(!/skill\s+\\?`team-/.test(source), `${f}: no prompt points at a removed \`skill team-*\` call`)
    assert.ok(
      !source.includes("team-workflow") && !source.includes("team-goals"),
      `${f}: no prompt names a removed skill id`,
    )
  }
}

/* The lead carries its own copy of the nested-CLI red line (shared.ts's copy
   is pinned per expert below).  These two clauses are lead-only: the invented
   `run` / `--agent` command, and the boundary of the one sandbox exception. */
assert.ok(
  leadPrompt.includes("never invent a `run` / `--agent` command"),
  "lead: the nested-CLI red line forbids an invented `run` / `--agent` command",
)
assert.ok(
  leadPrompt.includes("never against the user's real config"),
  "lead: the sandbox-boot exception is never against the user's real config",
)
assert.ok(leadPrompt.includes("BLACKBOARD WRITE FAILED"), "lead fallback rule")
assert.equal(lead.mode, "primary", "team visible in Desktop switcher")
assert.ok(cfg.command["team-run"].template.includes("Approval gate"), "team-run template updated")
/* The picker lists Team and nothing else: the seven specialists are all `mode: "subagent"`
 * (src/agents.ts — Team is the only `mode: "primary"`), so a
 * command naming one of them in `agent:` could not run it in the main session at all.
 * Every specialist command therefore runs as the LEAD and opens with a dispatch order
 * naming its specialist.  A template that loses the verb silently becomes a self-run —
 * which is what the two assertions per command below exist to catch. */
const SPECIALIST_COMMANDS = {
  "team-plan": "architect",
  "team-implement": "implementer",
  "team-review": "reviewer",
  "team-test": "tester",
  "team-research": "researcher",
}
assert.equal(cfg.command["team-run"].agent, "Team", "the full-workflow command runs as the lead")
for (const [name, specialist] of Object.entries(SPECIALIST_COMMANDS)) {
  const cmd = cfg.command[name]
  assert.equal(cmd.agent, "Team", `${name} runs as the lead — its specialist is subagent-only`)
  assert.ok(cmd.template.includes(specialist), `${name}: the brief names the ${specialist} specialist it must dispatch`)
  assert.ok(/dispatch/i.test(cmd.template), `${name}: the template orders a dispatch, so it cannot quietly become a self-run`)
}

/* the definition shapes gen-v2-config.mjs projects into agents/*.md */
for (const [name, a] of Object.entries(cfg.agent)) {
  assert.equal(typeof a.prompt, "string", name + ": prompt is a string (the generator writes it as the file body)")
  assert.equal(a.system, undefined, name + ": no stray system field — the body IS the prompt")
  assert.ok(a.permission && typeof a.permission === "object", name + ": permission map present (becomes action/resource/effect triples)")
}
const EXPERTS = ["architect", "implementer", "reviewer", "tester", "researcher", "brainstorm"]
/* T2.1 whitelist (as revised by the T2.1 review): edit/write granted only
 * to implementer + tester; bash granted to the execution roles
 * (implementer / reviewer / tester, plus the team lead) so npm test / tsc /
 * --help probes actually run; architect + researcher stay bash-free —
 * intentional trimming, their work is pure reading.  Roles without
 * edit/write ride the BLACKBOARD WRITE FAILED inline fallback for
 * oversized board artifacts. */
const EDIT_GRANTED = ["implementer", "tester"]
const BASH_GRANTED = ["implementer", "reviewer", "tester"]
// v1 escalated the bash slot here to a pattern OBJECT so the host's dialog gated
// the R6 env face + R2 danger face while the default `*` stayed allow. The v1
// loader is cut; on 2.x the same protection is the guard's per-command classifier
// plus one coarse `shell -> ask` triple when that hook is not installed (both
// pinned by test-v2-adapter, the pattern builder itself by test-envprotect). So
// the definition matrix carries the plain grant and asserting the ask-object here
// would assert a shape the product no longer produces.
for (const expert of EXPERTS) {
  const a = cfg.agent[expert]
  // `mode: "subagent"` means "runs ONLY in a child session" (v2 docs, 2026-10-25), so
  // the agent picker shows Team alone; the /team-* commands name `agent: "Team"` and
  // dispatch the specialist (asserted above).  T3 ("only the lead dispatches") is NOT
  // held by mode: it is the `subagent: deny` triple asserted below, which every
  // specialist keeps EXCEPT brainstorm (one nested dispatch level, user-approved
  // 2026-12-15; its children are the six deny specialists) — narrowing the mode
  // neither grants nor removes it.
  assert.equal(a.mode, "subagent", expert + " is subagent-only — the picker must list Team alone")

  assert.ok(a.prompt.includes("## Blackboard rules"), expert + " has blackboard rules")
  // The board used to require a file tool, so for architect/researcher (no
  // write, no edit, not even bash) every oversized deliverable was forced
  // inline.  The writer is now named in every role's own rules.
  assert.ok(a.prompt.includes("tm_board_write"), expert + " is told how to reach the board without a file tool")
  assert.ok(!a.prompt.includes("(architect / reviewer)"), expert + ": the stale 'who cannot write' list is gone — it named the wrong roles")
  assert.ok(a.prompt.includes("STATUS:"), expert + " reply skeleton opener")
  assert.ok(a.prompt.includes("HANDOFF:"), expert + " handoff field")
  assert.ok(a.prompt.includes("Never hand the full deliverable back"), expert + " blocks transcribe-escape")
  assert.equal(
    a.permission.edit,
    EDIT_GRANTED.includes(expert) ? "allow" : "deny",
    expert + " edit slot matches whitelist (WORKSPACE edits only where granted; the board has its own writer)",
  )
  assert.equal(
    a.permission.bash,
    BASH_GRANTED.includes(expert) ? "allow" : "deny",
    expert + " bash slot matches the execution-role matrix (the ask escalation lives in the v2 permission layer now)",
  )
  assert.equal(a.permission["tm_*"], "allow", expert + " governed tm_* tools whitelisted")
}
assert.equal(cfg.agent["architect"].permission.bash, "deny", "architect stays bash-denied")
assert.equal(cfg.agent["Team"].permission.bash, "allow", "lead bash granted — the R6/R2 gate is the guard's job, not the definition's")
/* dead-popup guard retired with the v1 config hook. The rule it protected (never
 * promise a dialog that cannot arm) is alive on 2.x in a different place: the
 * guard fails CLOSED with a v2-worded refusal instead of asking, and the R6/R2
 * classification itself is pinned per command line in test-envprotect §7. */
console.log("4b. dead-popup guard: SKIPPED — v1 config hook removed; 2.x fails closed (test-envprotect §7, test-v2-adapter consent group)")
assert.equal(cfg.agent["Team"].permission.edit, "allow", "lead edit allowed (<=10-line non-product edits)")
assert.equal(cfg.agent["Team"].permission.task, "allow", "lead task dispatch allowed")
assert.equal(
  cfg.agent.brainstorm.permission.task,
  "allow",
  "brainstorm carries `task` — the ONE specialist allowed one nested dispatch level (T3 exception, 2026-12-15)",
)
for (const expert of ["architect", "implementer", "reviewer", "tester", "researcher", "computerUser"]) {
  assert.equal(
    cfg.agent[expert].permission.task,
    "deny",
    expert + " keeps the T3 task deny — brainstorm's children cannot dispatch further",
  )
}
assert.deepEqual(cfg.agent["Team"].permission.tm_webfetch, { "*": "ask" }, "lead: web channel carries the ask-map (out-of-allowlist targets pop the official dialog)")
assert.equal(cfg.agent["implementer"].permission.tm_webfetch, "deny", "implementer is NOT a network role")
assert.deepEqual(cfg.agent["researcher"].permission.tm_webfetch, { "*": "ask" }, "researcher: web channel carries the ask-map")
assert.equal(cfg.agent["Team"].permission.browser, undefined, "lead: the native browser catalog is left to the host (no blanket deny)")
assert.equal(cfg.agent["implementer"].permission.browser, "deny", "implementer is NOT a network role (native browser denied)")
assert.equal(cfg.agent["implementer"].permission.tm_memory, "allow", "memory store: all roles (not a network channel)")
assert.equal(cfg.agent["Team"].permission.tm_ledger, undefined, "the ledger is NOT named in the matrix — v2-permissions grants tm_ledger by role name, so a second source of the rule would drift")
assert.equal(cfg.agent["Team"].permission.question, "allow", "lead: question granted (batched blocking questions)")
assert.equal(cfg.agent["implementer"].permission.question, "deny", "specialists: question denied (lead-only)")
assert.equal(Object.keys(cfg.agent).length, 8, "exactly 8 agents injected")
assert.equal(cfg.agent.computerUser.mode, "subagent", "ComputerUser is a subagent only — the lead dispatches it, the picker never shows it")
assert.equal(cfg.agent.brainstorm.mode, "subagent", "Brainstorm is a subagent only — the lead dispatches it, the picker never shows it")
assert.equal(cfg.agent.brainstorm.permission.edit, "deny", "Brainstorm is read-only — no edit grant")
assert.equal(cfg.agent.brainstorm.permission.bash, "deny", "Brainstorm is read-only — no bash grant")
assert.equal(cfg.agent.brainstorm.permission["tm_*"], "allow", "Brainstorm keeps the governed tm_* set")
assert.equal(cfg.agent.brainstorm.permission.tm_webfetch, "deny", "Brainstorm has no web grant")
assert.equal(cfg.agent.brainstorm.permission.tm_search, "deny", "Brainstorm has no search grant")
assert.equal(cfg.agent.brainstorm.permission.browser, "deny", "Brainstorm has no browser grant")
assert.ok(
  cfg.agent.brainstorm.prompt.includes("deliberately wild option"),
  "Brainstorm's prompt names the deliberately wild option",
)
assert.ok(
  cfg.agent.brainstorm.prompt.includes("ONE nested specialist via the `subagent` tool"),
  "Brainstorm's prompt states its one-level nested dispatch and that it runs synchronously",
)
assert.ok(
  cfg.agent.brainstorm.prompt.includes("your children cannot dispatch further"),
  "Brainstorm's prompt states the depth stops at its children",
)
assert.ok(
  cfg.agent.brainstorm.prompt.includes("only allows the six Team specialists as subagent targets"),
  "Brainstorm's prompt names the guard's whitelist seal (only the six Team specialists are allowed targets)",
)
assert.ok(
  cfg.agent.brainstorm.prompt.includes("any other target (team, brainstorm, general, explore, unknown) is refused"),
  "Brainstorm's prompt names the refused targets (everything beyond the six-specialist whitelist)",
)
assert.ok(
  !cfg.agent.brainstorm.prompt.includes("refuses `team` or `brainstorm` as subagent targets"),
  "Brainstorm's prompt no longer carries the old team/brainstorm-only refusal wording",
)
assert.ok(
  cfg.agent.computerUser.prompt.includes("the only specialist allowed to drive the user's real desktop"),
  "ComputerUser's prompt states the monopoly explicitly",
)
assert.ok(
  cfg.agent.Team.prompt.includes("ComputerUser` needs a real computer-use server"),
  "the lead is told to dispatch ComputerUser only when such an MCP is actually present",
)
/* computeruse v3 P0: the session bracket (start/stop) and the conditional `window`
 * property.  Every line below is a behaviour the Python side enforces or refuses —
 * a prompt that still says "Pass `window:` on every call" trains the model to send
 * an argument three tools reject, and one that never calls `start` gets
 * `session-not-started` for every tool. */
{
  const cu = cfg.agent.computerUser.prompt
  assert.ok(cu.includes("Call `start` first on every task"), "ComputerUser: `start` is step one")
  assert.ok(cu.includes("session-not-started"), "ComputerUser: the refusal that follows a missing start is named")
  assert.ok(cu.includes('role: "observer"') && cu.includes("never inject"), "ComputerUser: an observer role only observes")
  assert.ok(
    cu.includes("execution_mode") && cu.includes("coexist") && cu.includes("virtual-desktop") &&
      cu.includes("user-input-busy"),
    "ComputerUser: fallback execution modes carry the shared-screen cautions",
  )
  assert.ok(
    cu.includes("coord_map") && cu.includes('coord_space:"image"') && cu.includes("inspect") &&
      cu.includes("click_element") && cu.includes("set_value") && cu.includes("(up to 16 steps"),
    "ComputerUser: observation/element/batch tool selection is named",
  )
  assert.ok(
    cu.includes("screenshot(region=[x0,y0,x1,y1], include_image=true, max_width=3840)") &&
      cu.includes("image-to-capture scale"),
    "ComputerUser: the zoom recipe names the region crop and the coord_map scale",
  )
  assert.ok(
    cu.includes("`window` is accepted only by the tools whose schema carries it"),
    "ComputerUser: `window` is conditional on the tool schema, not on every call",
  )
  assert.ok(!cu.includes("Pass `window:"), "ComputerUser: the stale every-call window rule is gone")
  assert.ok(
    cu.includes("Ctrl+Alt+Shift+F7") && cu.includes("session.handoff: true") &&
      cu.includes('stop(reason="need_human" | "abort")'),
    "ComputerUser: human takeover keeps the bracket and stops polling on handoff",
  )
  assert.ok(
    cu.includes('stop(reason="done")') && cu.includes("child-session-unavailable") &&
      cu.includes("child-session-starting"),
    "ComputerUser: normal completion calls stop, and child-session refusals relay the hint",
  )
  assert.ok(
    cfg.agent.Team.prompt.includes("One desktop-driving child at a time") &&
      cfg.agent.Team.prompt.includes("no concurrent `computeruse_*` calls") &&
      cfg.agent.Team.prompt.includes("`maxRounds` is fixed") &&
      cfg.agent.Team.prompt.includes("require `stop` before it delivers"),
    "lead: one desktop-driving child at a time, no concurrent direct calls, no /goal loop, stop before delivery",
  )
}
assert.equal(Object.keys(cfg.command).length, 6, "exactly 6 commands injected")

/* v1's config-hook idempotence and default-agent promotion retired with the
 * loader. The 2.x equivalents are real and pinned where they now live: the
 * generator refuses files it did not write (marker check, --force to override) and
 * `editor.default("Team")` owns the default slot — test-v2-adapter's generation and
 * default-slot groups. What stays here is this suite's own subject: the note. */
assert.ok(blackboardNote("/board/root", 5).includes("idle for more than 5 days"), "default TTL 5d in the note the lead is handed")
console.log("4c. default-agent promotion (v1 config hook): SKIPPED — 2.x promotion is editor.default(\"team\"), pinned by test-v2-adapter")

/* v1.4.3 (kept): triage gate + user boundaries */
assert.ok(leadPrompt.includes("Triage — classify before acting"), "lead: triage gate")
assert.ok(
  leadPrompt.includes("Divergence is bounded and one-shot"),
  "lead: divergence is bounded — three readings, one recorded choice, never re-opened after approval",
)
assert.ok(
  leadPrompt.includes("A child id is a link, but only if you print it whole"),
  "lead: a child id is printed whole so the desktop renders it as a chip (an abbreviated id is a dead reference)",
)
assert.ok(
  cfg.agent.architect.prompt.includes("two or three candidate designs"),
  "architect: candidates before the recommendation, and convergence is one-way",
)
assert.ok(
  leadPrompt.includes("A goal dies two ways"),
  "lead: the host's reviewer can end a goal from the last message — a confident 'done' is how a user's contract dies",
)
assert.ok(
  leadPrompt.includes("complete") && leadPrompt.includes("never your acceptance"),
  "lead: the host's complete is a verdict, not an acceptance",
)
assert.ok(leadPrompt.includes("Question ≠ work order"), "lead: question-not-workorder rule")
assert.ok(leadPrompt.includes("USER-STATED BOUNDARIES ARE SUPREME"), "lead: user boundary supremacy")

/* v1.4.7: deterministic routing table */
assert.ok(leadPrompt.includes("## Routing table"), "lead: routing table present")
assert.ok(leadPrompt.includes("PRODUCT BEHAVIOR CHANGE"), "lead: product-change definition")
assert.ok(leadPrompt.includes("implementer → tester → reviewer"), "lead: fixed minimum pipeline")
assert.ok(leadPrompt.includes("FIXED MINIMUM PIPELINES"), "lead: pipeline minimums")
assert.ok(leadPrompt.includes("ANTI-SPLITTING"), "lead: anti-splitting rule")
assert.ok(leadPrompt.includes("Discovery gate"), "lead: pre-implementation discovery (kept)")
assert.ok(leadPrompt.includes("Brevity discipline"), "lead: <=5-line planning text")
assert.ok(
  leadPrompt.includes("| Open-ended ideation / option exploration | brainstorm (subagent) → then the fitting row |"),
  "lead: the routing table carries a brainstorm dispatch row (no dead-end role)",
)

/* T3: delegation guidance + pre-commit hygiene (lead side) */
assert.ok(leadPrompt.includes("## Delegation"), "lead: delegation section present")
assert.ok(
  leadPrompt.indexOf("## Routing table") < leadPrompt.indexOf("## Delegation") &&
    leadPrompt.indexOf("## Delegation") < leadPrompt.indexOf("## Approval gate"),
  "lead: delegation section sits between routing table and approval gate",
)
// The removal itself has to be pinned: a model that remembers tm_dispatch from
// a previous session must find the door closed in writing.
assert.ok(leadPrompt.includes("You do not spawn sub-agents"), "lead: the plugin-side dispatcher is closed by rule, not left to preference")
assert.ok(leadPrompt.includes("governed, visible, killable"), "lead: WHY the host's task is the only delegation channel")
assert.ok(leadPrompt.includes("Pick the shape by rule"), "lead: background vs synchronous task is a rule, not a coin flip")
assert.ok(
  leadPrompt.includes("you would only park waiting for it"),
  "lead: background is only for work the lead actually keeps following up on",
)
assert.ok(leadPrompt.includes("the host wakes you with the result"), "lead: the background contract says who delivers the answer")
// A dispatch that carries a stale/foreign sessionID hard-fails at the host with
// "Subagent session not found" — the model has to be told to OMIT it for a new
// child and to take a reuse id only from the host ack or tm_join.
assert.ok(
  leadPrompt.includes("New child = omit `sessionID`") &&
    leadPrompt.includes("Subagent session not found"),
  "lead: a new dispatch omits sessionID; a stale id hard-fails with the host's own error",
)
assert.ok(leadPrompt.includes("Write a SELF-CONTAINED brief"), "lead: dispatch briefs must stand alone (child sees no history)")
assert.ok(leadPrompt.includes("quick / standard /"), "lead: the brief carries an expected thoroughness level")
assert.ok(leadPrompt.includes("While they run, keep working — on lead work only"), "lead: the leader works during the wait, and only on lead work")
assert.ok(leadPrompt.includes("Do NOT pull big payloads into your\n  own context while waiting"), "lead: leader context discipline — delegated bulk stays delegated")
assert.ok(leadPrompt.includes("Slow shell work is parallel too"), "lead: the background shell is named as the shell-side parallel lever")
assert.ok(leadPrompt.includes("Collect with **tm_join**"), "lead: tm_join is the collection path")
assert.ok(leadPrompt.includes("Never end a turn with a child still uncollected"), "lead: no orphaned children at end of turn")
assert.ok(leadPrompt.includes("cancel: true"), "lead: a runaway child is abortable")
assert.ok(leadPrompt.includes("Say who is running"), "lead: a turn that ends with work open must name the live children")
assert.ok(
  leadPrompt.includes("line the user cannot expand"),
  "lead: WHY the tool card cannot be trusted to speak for itself",
)
assert.ok(leadPrompt.includes("your context is the team's scarce"), "lead: division of labour framed as context economy")
assert.ok(
  leadPrompt.includes("A wait is not\n  parallelism"),
  "lead: chained tm_join waits are named as the pattern that throws the parallelism away",
)
assert.ok(
  leadPrompt.includes("OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true"),
  "lead: the host flag that decides whether background is real is named where the choice is made",
)
assert.ok(
  leadPrompt.includes("Say that you are waiting"),
  "lead: a wait must be announced — the user cannot tell a blocked turn from a finished task",
)
assert.ok(
  leadPrompt.includes("is NOT a finished task"),
  "lead: the announcement says explicitly that the task is not finished",
)
assert.ok(leadPrompt.includes("Parallel-safe"), "lead: what may run at once stays enumerated")
assert.ok(leadPrompt.includes("Must serialize"), "lead: what must not stays enumerated")
/* The truncation rule (user decision 2026-10-22): a stop is a SCOPE CHANGE, and the
   handoff is a FIXED four-section shape.  Pinned because "land first, verify later"
   is exactly the instruction a model softens back into "stop and summarise", and
   because the four section names are the only Chinese a specialist prompt carries —
   a fifth section name would therefore be a real defect, not a style choice. */
assert.ok(leadPrompt.includes("## Truncation"), "lead: the truncation section is there")
assert.ok(
  // whitespace-tolerant: the section is hard-wrapped, so "land its files" may sit
  // across a line break — the RULE is what must be present, not the wrap.
  leadPrompt.includes("cancel:true") &&
    leadPrompt.includes("runaway") &&
    /land\s+its\s+files/.test(leadPrompt),
  "lead: a user stop never cancels a child mid-write — cancel is for a runaway child only",
)
assert.ok(leadPrompt.includes("No fifth section"), "lead: the four sections are a closed set")
{
  const leadLabels = ["已落盘：", "未开始：", "验证：", "提交与发布："]
  for (const label of leadLabels) assert.ok(leadPrompt.includes(label), `lead: the handoff carries the fixed section ${label}`)
  assert.ok(!leadPrompt.includes("下一步："), "lead: no fifth section name leaked into the handoff")
  assert.ok(
    leadPrompt.indexOf("## Delegation") < leadPrompt.indexOf("## Truncation") &&
      leadPrompt.indexOf("## Truncation") < leadPrompt.indexOf("## Approval gate"),
    "lead: the truncation rule sits between Delegation and the approval gate",
  )
  // The specialists get the same discipline through REPLY_CONTRACT; their labels are
  // the bare section names (the shared sentence lists them with slashes, not colons).
  const specialistLabels = ["已落盘", "未开始", "验证", "提交与发布"]
  const specialists = Object.entries(cfg2.agent).filter(([n]) => n.toLowerCase() !== "team")
  assert.equal(specialists.length, 7, "seven specialist prompts were scanned (a vacuous loop is not a pass)")
  for (const [name, a] of specialists) {
    const p = String(a.prompt ?? "")
    assert.ok(p.includes("## Truncation handoff"), `${name}: the stop handoff section is appended`)
    for (const label of specialistLabels) assert.ok(p.includes(label), `${name}: the stop handoff carries ${label}`)
  }
}
// async dispatch makes multi-in_progress normal, and order is negotiable
assert.ok(leadPrompt.includes("SEVERAL items"), "lead: parallel dispatch explicitly licenses several in_progress items")
assert.ok(leadPrompt.includes("ORDER IS A DEFAULT, NOT A LAW"), "lead: todo-list order yields to parallelism")
assert.ok(leadPrompt.includes("fire every package whose inputs already exist"), "lead: scan the whole list for dispatchable work each round")
assert.ok(leadPrompt.includes("Partition before you parallelize"), "lead: file-ownership partition is the precondition for parallel work")
assert.ok(leadPrompt.includes("never let two agents edit one file"), "lead: children must not collide")
assert.ok(leadPrompt.includes("Reuse before you build"), "lead: existing dependencies are checked before designing a new module")
// goal directive: the user's own ask is the contract, and it decides when the
// run may end
assert.ok(leadPrompt.includes("Goal directive — the user's own ask is the contract"), "lead: goal directive section present")
assert.ok(leadPrompt.includes("ACCEPTANCE:"), "lead: the goal is stated as checkable acceptance criteria")
assert.ok(leadPrompt.includes("The run ends when the criteria are met, not when it is convenient"), "lead: stopping is gated on evidence, not on effort spent")
assert.ok(leadPrompt.includes("reframing a partial"), "lead: partial-as-final is named as the failure mode")
assert.ok(leadPrompt.includes("Do not shrink the goal, and do not grow it"), "lead: scope is the user's call in both directions")
assert.ok(leadPrompt.includes("USER-STATED BOUNDARIES STILL OUTRANK THE GOAL"), "lead: a goal never licenses crossing a user-set limit")
assert.ok(leadPrompt.includes("EVERY NEW ASK BECOMES A LIST ITEM"), "lead: a new request enters the ledger before the work starts")
assert.ok(leadPrompt.includes("INSERTION, not a replacement"), "lead: an interruption keeps the interrupted item alive")
assert.ok(leadPrompt.includes("Blocked is a state, not an exit"), "lead: blocked items stay in the list with a reason")
assert.ok(leadPrompt.includes("re-read the list FIRST"), "lead: after a resume/compaction the unfinished items come first")
assert.ok(cfg2.agent["implementer"].prompt.includes("Multi-part briefs"), "implementer: the ledger habit reaches the specialist reply contract")
assert.ok(cfg2.agent["tester"].prompt.includes("not done: <part>"), "tester: an unfinished part must be named, not dropped")
assert.ok(leadPrompt.includes("already available,"), "lead: 'already available, use it' is stated as the better outcome")
assert.ok(leadPrompt.includes("The team exists to be FASTER"), "lead: throughput is the justification for the team")
assert.ok(leadPrompt.includes("Slow shell work is parallel too"), "lead: slow independent shell steps go to the host's background shell, not one chained call")
assert.ok(cfg2.agent["implementer"].prompt.includes("Presentation (the host renders Markdown"), "implementer: presentation-shape section present")
// The renderer's supported set was MEASURED on the host, not inferred from
// CommonMark — and the first version of this section got it backwards in both
// directions (it promised footnotes and $-math, which arrive as literal text,
// and it forbade mermaid, which draws).  So the negative half is pinned as
// loudly as the positive: a prompt that names an unsupported shape is a defect
// the user has to find.
assert.ok(cfg2.agent["implementer"].prompt.includes("```mermaid```"), "implementer: mermaid offered as a shape the host draws")
assert.ok(!/Mermaid is NOT drawn/.test(cfg2.agent["implementer"].prompt), "implementer: the stale 'mermaid is not drawn' claim is gone")
assert.ok(!/KaTeX/.test(cfg2.agent["implementer"].prompt), "implementer: no unmeasured KaTeX promise left in the supported list")
assert.ok(!/block quotes, footnotes/.test(cfg2.agent["implementer"].prompt), "implementer: footnotes are no longer promised as a supported shape")
for (const lit of ["footnotes", "==highlight==", "<hr>", "definition lists", ":short_code:", "LITERAL TEXT"]) {
  assert.ok(cfg2.agent["implementer"].prompt.includes(lit), `implementer: the unsupported-shape list names ${lit}`)
}
assert.ok(cfg2.agent["implementer"].prompt.includes("markdown\n  TABLE with stable\n  columns") || /TABLE with stable/.test(cfg2.agent["implementer"].prompt), "implementer: findings/reports use a table shape")
assert.ok(
  !/run it through `shell` with\s+`background:true`/.test(cfg2.agent["implementer"].prompt),
  "implementer: the old background-shell recommendation is gone — the time budget now points at ## No background execution",
)
/* The v1 cut ends at the prompt layer: a role may not be told to reach for a
 * tool this package no longer registers.  The banned set is DERIVED from
 * `V1_ONLY_TOOLS` (src/host/v2-permissions.ts, the one source — five names as
 * of this writing, and a hand-written copy here is exactly how this suite once
 * scanned four while five were retired) plus `todowrite`, which a 2.x host
 * never had.  `task tool` is the v1 name for what v2 calls `subagent`, so it is
 * banned by pattern, and BARE `task` / `bash` are deliberately NOT: they are
 * ordinary prose in these prompts and a word-level ban would only manufacture
 * red.  The scan runs on BOTH layers, because they are not the same text:
 * `V2_TEXT` lives only in the projection, so a source-only scan cannot see a
 * stale sentence that the fork table failed to rewrite — that is precisely how
 * "via the Task tool" reached agents/team.md while this group stayed green.
 * Banned by assertion, not left to chance, because a stale sentence loads fine
 * and costs the round it points at.  And the batching red line must name the
 * tool that replaced it, or the mandate cannot be walked. */
// `tm_browser` is added EXPLICITLY: it is not in V1_ONLY_TOOLS (it was a v2
// tool), but it retired with the native-browser-only route (2026-10-06), so a
// prompt that still names it points at a tool this package no longer ships.
const RETIRED_TOOL_NAMES = [...v2perm.V1_ONLY_TOOLS, "todowrite", "tm_browser"]
const BANNED_RES = [
  ...RETIRED_TOOL_NAMES.map((n) => new RegExp(n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i")),
  /task\s+tool/i,
]
/** Whitespace-folded + case-insensitive: the projection re-wraps every line. */
const bannedHit = (text) => {
  const flat = String(text ?? "").replace(/\s+/g, " ")
  const hit = BANNED_RES.find((re) => re.test(flat))
  return hit ? `/${hit.source}/i` : null
}
for (const [id, agent] of Object.entries(cfg2.agent)) {
  const hit = bannedHit(agent.prompt)
  assert.ok(!hit, `${id}: prompt never names a retired tool (${hit ?? ""})`)
  assert.ok(String(agent.prompt ?? "").includes("execute"), `${id}: the batching mandate names the host's Code Mode tool`)
}
for (const [id, cmd] of Object.entries(cfg2.command)) {
  const hit = bannedHit(cmd.template)
  assert.ok(!hit, `${id}: command template never names a retired tool (${hit ?? ""})`)
}
console.log("4d. the v2 projection ON DISK — a retired name may not survive the fork")
{
  const genRoot = fs.mkdtempSync(path.join(os.tmpdir(), "bb-gen-"))
  try {
    execFileSync(
      process.execPath,
      [path.join(repoRoot, "scripts", "gen-v2-config.mjs"), "--dir", genRoot],
      { cwd: repoRoot, stdio: "pipe" },
    )
    const md = ["agents", "commands"].flatMap((sub) =>
      fs.readdirSync(path.join(genRoot, sub)).map((f) => path.join(genRoot, sub, f)),
    )
    assert.equal(md.length, 14, "the generator wrote 8 roles + 6 commands (a vacuous scan is not a pass)")
    for (const file of md) {
      const hit = bannedHit(fs.readFileSync(file, "utf8"))
      assert.ok(!hit, `${path.basename(file)}: the generated markdown on disk never names a retired tool (${hit ?? ""})`)
    }
    console.log("   OK (14 generated .md files scanned for the DERIVED retired set + `task tool`)")
  } finally {
    fs.rmSync(genRoot, { recursive: true, force: true, maxRetries: 3 })
  }
}
assert.ok(cfg2.agent["reviewer"].prompt.includes("backslash") || cfg2.agent["reviewer"].prompt.includes("\\("), "reviewer: the math delimiters that ACTUALLY render are named")
assert.ok(leadPrompt.includes("## Output shape (the host renders Markdown"), "lead: presentation discipline present")
assert.ok(leadPrompt.includes("```mermaid``` diagrams, which this host draws"), "lead: mermaid offered, per the measurement")
assert.ok(!/Mermaid is\nNOT drawn/.test(leadPrompt), "lead: the stale 'mermaid is not drawn' claim is gone")
assert.ok(leadPrompt.includes("it is a defect you shipped"), "lead: guessing at the renderer is named as shipping a defect")
assert.ok(leadPrompt.includes("Pre-commit hygiene"), "lead: hygiene check before ANY commit")

/* v1.4.7: approval gate + uncertainty policy + no-ceremony fast path */
assert.ok(leadPrompt.includes("## Approval gate"), "lead: approval gate present")
assert.ok(leadPrompt.includes("≥2 dispatches"), "lead: gate triggers at 2 dispatches")
assert.ok(leadPrompt.includes("END YOUR TURN"), "lead: waits for user approval")
assert.ok(leadPrompt.includes("MID-RUN UPGRADE"), "lead: mid-run escalation to the gate")
assert.ok(leadPrompt.includes("ask early, ask once"), "lead: batched blocking questions")
assert.ok(leadPrompt.includes("Skip the ceremony"), "lead: verified root cause goes straight to fix")
assert.ok(leadPrompt.includes("≤30 lines"), "lead: plan length cap")

/* v1.4.7: adaptive review replaces fixed Ultra Review */
assert.ok(leadPrompt.includes("## Adaptive review"), "lead: adaptive review present")
assert.ok(leadPrompt.includes("ONE reviewer dispatch"), "lead: single-reviewer default")
assert.ok(leadPrompt.includes("EXACTLY 3 parallel reviewer dispatches"), "lead: 3-dim escalation count")
assert.ok(!leadPrompt.includes("Ultra Review"), "lead: fixed ultra review removed")

/* v1.4.7: reply-skeleton enforcement loop */
assert.ok(leadPrompt.includes("PROTOCOL_VIOLATION"), "lead: skeleton enforcement retry")
assert.ok(leadPrompt.includes("Relay the HANDOFF content verbatim"), "lead: handoff passthrough")

/* v1.4.7: hybrid blackboard (JSON first, files only oversized) */
assert.ok(leadPrompt.includes("NO MANIFEST"), "lead: MANIFEST.md removed")
assert.ok(!leadPrompt.includes("MANIFEST.md is"), "lead: no MANIFEST state board")
assert.ok(leadPrompt.includes("<session-key>"), "lead: session layer in board paths")
/* No absolute date in anything the model reads.  A desktop plugin lives in a
   process that runs for days (the README's restart section is the proof), so a
   "current month" or "as of 2026-09" baked into a prompt/description goes stale
   silently — and the stale one is worse than none, because the model trusts it.
   Recency therefore has exactly one legal home: strings rendered per call
   (tm_search's date line, searchDateLine), never a constant. */
{
  const dated = /20\d{2}-\d{2}-\d{2}|20\d{2}年\d{1,2}月|as of 20\d\d/i
  const offenders = [
    ...Object.entries(cfg2.agent).filter(([, a]) => dated.test(String(a.prompt ?? ""))).map(([n]) => `${n}.prompt`),
    ...Object.entries(cfg2.command).filter(([, c]) => dated.test(String(c.template ?? ""))).map(([n]) => `${n}.template`),
  ]
  assert.deepEqual(offenders, [], "no injected prompt or command template carries an absolute date")
  /* The prompts are English, and the ONLY legal Chinese in one is a verbatim tool
     string.  The user's rule (2026-09-25): nothing in a prompt may prescribe Chinese
     wording for what the agent writes — reply language follows the REQUEST.  The
     verbatim strings stay because they ARE the evidence a later reader can grep for
     (goal 6 / principle 10): a translated close verdict is a claim nobody can re-check.
     So the set is CLOSED: a new Chinese token in a prompt fails here and names itself,
     which is the difference between a rule and a hope. */
  {
    const VERBATIM_TOOL_STRINGS = [
      "已确认关闭", "进程未核验", "警告", "关闭未完全成功", "无人应答", "已合并",
      "个可寻址节点", "域名不在白名单", "需批准", "在白名单内", "静态白名单",
      "你刚批准的窗", "宿主按已记住的", "始终允许", "秒回", "该",
      "个子资源请求被拦截",
      /* The truncation-handoff labels (user decision 2026-10-22).  These are the
         SECTION NAMES of a scripted four-part handoff the user mandated, not a
         licence for the agent to write Chinese prose of its own — the set stays
         CLOSED, which is why each label is listed as a literal run and nothing
         else was added.  A new Chinese token still fails this scan by name. */
      "已落盘", "未开始", "验证", "提交与发布", "未进行", "已进行", "已做", "未做",
      "未提交", "未发布", "未安装",
      /* Settled ≠ stopped (user measurement 2026-10-25, exported session): the lead
         read a tm_join 「全部已结算」 as an OS fact and wrote 「现在没有任何进程在跑」.
         These four runs are the USER-VISIBLE wording the rule has to quote verbatim —
         a settlement verdict plus the unverified-process caveat — not a licence for
         Chinese prose.  Same closed set as above: a new token still fails here. */
      "已结算", "未核验进程", "没有进程在跑", "没有运行中的子代理可停",
      /* The mirror rule (user decision 2026-12-05): tm_goal's own reply word
         states submitted-vs-active, and the rule must say it instead of
         translating it.  Same closed set as above. */
      "已提交",
    ]
    const strayByRole = []
    for (const [name, a] of Object.entries(cfg2.agent)) {
      const stray = [...new Set(String(a.prompt ?? "").match(/[一-鿿]+/g) ?? [])].filter((t) => !VERBATIM_TOOL_STRINGS.includes(t))
      if (stray.length) strayByRole.push(`${name}: ${stray.join("、")}`)
    }
    for (const [name, c] of Object.entries(cfg2.command)) {
      const stray = [...new Set(String(c.template ?? "").match(/[一-鿿]+/g) ?? [])].filter((t) => !VERBATIM_TOOL_STRINGS.includes(t))
      if (stray.length) strayByRole.push(`command ${name}: ${stray.join("、")}`)
    }
    assert.deepEqual(strayByRole, [], "no prompt prescribes Chinese wording — the only Chinese left is a quoted tool verdict")
  }
  // and the one place a date IS stated is rendered from the clock, per call
  const wfDate = await import("./dist/tm/webfetch.js")
  assert.notEqual(
    wfDate.searchDateLine(new Date(2026, 0, 31)),
    wfDate.searchDateLine(new Date(2026, 1, 1)),
    "the recency line is a function of the clock, not a constant",
  )
}
// The lead names the session folder and the task; the WRITER chooses the file.
// Passing the folder down is load-bearing, because a bash-less role cannot
// invent a timestamp of its own.
assert.ok(
  leadPrompt.includes("tm_board_write") && /PASS IT in every\s+dispatch/.test(leadPrompt),
  "lead: dispatches carry the session folder to the roles that cannot stamp one",
)
assert.ok(!leadPrompt.includes("DELETE the task directory"), "lead: no manual-delete instruction left")
assert.ok(leadPrompt.includes("TTL sweeper"), "lead: TTL sweeper is sole cleanup path")
assert.ok(leadPrompt.includes("VERBATIM CONTRACTS"), "lead: api-contract verbatim rule (kept)")
assert.ok(leadPrompt.includes("## Evidence standard"), "lead: evidence standard (kept)")
/* Settled ≠ stopped (user measurement 2026-10-25).  tm_join reports the HOST'S
   session state; the lead read 全部已结算 as an OS fact and wrote 「现在没有任何
   进程在跑」, then only checked after the user pushed back.  The rule has to name
   all three: the section, the caveat it obliges, and checking BEFORE answering. */
assert.ok(leadPrompt.includes("## Settled is not stopped"), "lead: settled ≠ stopped is a named section")
assert.ok(leadPrompt.includes("未核验进程"), "lead: the unverified-process caveat is spelled out (not 「没有进程在跑」)")
assert.ok(leadPrompt.includes("CHECK FIRST"), "lead: a challenged conclusion is re-checked, not restated")
assert.ok(leadPrompt.includes("is an IDLE verdict"), "lead: an idle cancel answer is not read as a confirmation of work done or stopped")
assert.ok(leadPrompt.includes("## Docs sync"), "lead: docs-sync rule (CHANGELOG + AGENTS.md)")
assert.ok(leadPrompt.includes("## Efficiency first"), "lead: the efficiency mandate is there, spelled in English like the rest of the prompt")
assert.ok(leadPrompt.includes("## Reply language"), "lead: output language follows the USER, not the tool output")
assert.ok(
  leadPrompt.indexOf("## Efficiency first") < leadPrompt.indexOf("## Routing table"),
  "lead: the efficiency mandate is stated BEFORE the table it justifies (a rule after its exception cannot bind)",
)
// #49 feature 4: the split discipline.  The section must name the ONE property
// that separates splitting from chopping — each piece is independently
// verifiable — because a rule that only says "split big tasks" invites the
// model to cut a deliverable into pieces that only make sense together.
assert.ok(leadPrompt.includes("## Task splitting"), "lead: the task-splitting discipline is a named section")
assert.ok(
  leadPrompt.includes("independently verifiable"),
  "lead: splitting names the property that separates it from chopping (each piece stands on its own)",
)
assert.ok(
  leadPrompt.indexOf("## Task splitting") < leadPrompt.indexOf("## Routing table"),
  "lead: the split rule sits with the efficiency mandate, before the routing table",
)
// The split rule's two load-bearing halves: the >3-criteria trigger and the
// price of ignoring it.  A section that only says "split big tasks" leaves
// the oversized dispatch looking like a saving.  (Both sentences predate the
// speed-lever change — these two are PRE-EXISTING pins, not new ones.)
assert.ok(leadPrompt.includes("more than three acceptance criteria"), "lead: >3 acceptance criteria is the named split trigger (pre-existing pin)")
assert.ok(leadPrompt.includes("paid back with interest"), "lead: the anti-pattern prices the oversized dispatch (pre-existing pin)")
// The architect is conditional, and the routing table has to say so: the
// "Skip the ceremony" fast path and a table that mandates the architect for
// every multi-module change cannot both be true.
assert.ok(leadPrompt.includes("architect (only when the design is genuinely unknown)"), "lead: the routing table makes the architect conditional")
assert.ok(leadPrompt.includes("The architect is CONDITIONAL"), "lead: the conditional-architect rule is stated, not implied")
assert.ok(leadPrompt.includes("dispatch architect/researcher/reviewer"), "lead: the skip-the-ceremony list names the architect too")
assert.ok(
  leadPrompt.includes("if the fix moves a contract or the strategy is undecided, keep the\n  architect"),
  "lead: a proven root cause does not skip the architect when the fix moves a contract",
)
// Verification and review are independent, so they may share a round; the
// serialize rule survives only for the case where a fix invalidates both.
assert.ok(leadPrompt.includes("Tester and\n  reviewer may run in the SAME round"), "lead: tester + reviewer may share a round")
assert.ok(leadPrompt.includes("serialize them only when a fix\n  invalidates both"), "lead: the serialize rule survives for the invalidating-fix case")
// The lead's own recon is rounds too — the measured failure is named, and the
// rule names the SHAPE per tool family, version-gated: host 2.6.0+ lets
// `execute` call catalog and offered direct tools as `tools.<name>(...)`, while
// hosts ≤ 2.5 answered `Unknown tool 'read'` (measured on 2.0.23) and `typeof`
// was never evidence — so unconfirmed native probes batch as parallel calls in
// one message; governed tm_* probes fold into a program.
assert.ok(leadPrompt.includes("≥3 native recon probes"), "lead: native recon batches as parallel calls in one message")
assert.ok(leadPrompt.includes("PARALLEL calls in ONE message"), "lead: the native half of the batching rule names the shape")
assert.ok(
  leadPrompt.includes("calls catalog and host-offered tools on 2.6.0+"),
  "lead: the batching rule states the 2.6.0+ fact (catalog and host-offered tools callable via tools.<name>)",
)
assert.ok(
  !leadPrompt.includes("the native file/shell tools are not callable there"),
  "lead: the old unconditional 'not callable there' claim is gone",
)
assert.ok(!leadPrompt.includes("when ≥3 of your own reads / greps"), "lead: the old (wrong) batching sentence is gone")
assert.ok(leadPrompt.includes("collapse into ONE `execute` (Code Mode)"), "lead: governed tm_* probes collapse into one Code Mode program")
assert.ok(leadPrompt.includes("~400 narrow calls"), "lead: the batching rule carries the measured failure it prevents")

assert.ok(leadPrompt.includes("update AGENTS.md"), "lead: AGENTS.md sync duty")
assert.ok(leadPrompt.includes("Repo hygiene applies to you too"), "lead: repo hygiene rule (temp files deleted / OS temp dir)")
assert.ok(leadPrompt.includes("Tool-first, memory-second"), "lead: tool-first lookup rule (scan tool surface, concrete call, no simulation)")
assert.ok(leadPrompt.includes("colloquial/abbreviated/aliased terms"), "lead: term-expansion rule (generic, no baked-in examples)")
assert.ok(leadPrompt.includes("CHANGELOG.md"), "lead: changelog maintenance (kept)")
assert.ok(leadPrompt.includes("read the project's README"), "lead: README-first (kept)")
assert.ok(leadPrompt.includes("the host usually injects them"), "lead: AGENTS.md/CLAUDE.md dedup vs host injection")

/* v1.4.7: specialist prompts */
const reviewerP = cfg2.agent["reviewer"].prompt
assert.ok(reviewerP.includes("EXACTLY ONE dimension"), "reviewer: single-dimension role")
assert.ok(reviewerP.includes("completeness") && reviewerP.includes("correctness") && reviewerP.includes("impact"), "reviewer: three dimensions named")
assert.ok(reviewerP.includes("review correctness and say so"), "reviewer: default-dimension fallback")
assert.ok(reviewerP.includes("## Dimension checklists"), "reviewer: per-dimension checklists")

/* 1.9.8 anti-rot: a rule with no failing test behind it is a hope (the repo's own
   rule), so each clause below is pinned by the exact wording a deletion would have
   to remove — not by the section heading alone.  Matching is whitespace-flattened:
   prompts wrap, and a test that pins a wrapped line breaks on a re-flow while a
   real removal passes.  The group counts its own assertions and prints the number,
   because a passing block nobody can size is indistinguishable from a block that
   never ran (the unclosed-catch failure this file already documents). */
console.log("8b. anti-rot rules — implementer ladder · reviewer rot signals · lead standing criteria")
let ROT_PINNED = 0
{
  const flat = (s) => String(s).replace(/\s+/g, " ")
  const A = (cond, msg) => {
    ROT_PINNED++
    assert.ok(cond, msg)
  }
  const implP = flat(cfg2.agent["implementer"].prompt)
  A(implP.includes("## Before you write anything — the ladder, in this order"), "implementer: the pre-work ladder is a named section")
  A(
    implP.indexOf("the ladder, in this order") < implP.indexOf("## Standard mode"),
    "implementer: the ladder runs BEFORE any implementation rule, so it is not a footnote",
  )
  const ladder = ["**YAGNI**", "Standard library", "This repo already", "An installed dependency", "**Only then** new code"]
  for (let i = 0; i < ladder.length; i++) {
    A(implP.includes(ladder[i]), `implementer: ladder step ${i + 1} (${ladder[i]}) present`)
    if (i > 0) {
      A(
        implP.indexOf(ladder[i - 1]) < implP.indexOf(ladder[i]),
        `implementer: ${ladder[i - 1]} is consulted before ${ladder[i]} — the ORDER is the rule`,
      )
    }
  }
  A(implP.includes("grep for an existing helper"), "implementer: reuse-the-repo step names the check, not just the virtue")
  A(implP.includes("**Rule of three**"), "implementer: rule of three present")
  A(implP.includes("One caller = write it inline"), "implementer: the rule of three states its consequence")
  A(implP.includes("No speculative generality"), "implementer: speculative generality banned by name")
  A(implP.includes("## Delivery self-check"), "implementer: a delivery self-check is mandated")
  A(implP.includes("Delete what YOUR change made unused"), "implementer: must delete its OWN dead code")
  A(implP.includes("No `TODO` / `FIXME` / commented-out code"), "implementer: no markers handed over")
  A(implP.includes("which acceptance criterion needs this"), "implementer: every added line answers to an acceptance criterion")

  const rotP = flat(reviewerP)
  A(rotP.includes("## Structural rot"), "reviewer: structural rot is a named section")
  A(
    rotP.includes("every dimension's duty"),
    "reviewer: rot is exempted from the single-dimension rule — the exemption itself is asserted",
  )
  for (const signal of [
    "Reimplemented what the repo already has",
    "A new abstraction with exactly one caller",
    "Dead code in the diff",
    "Responsibility drift",
    "A new dependency for what stdlib",
  ]) {
    A(rotP.includes(signal), `reviewer: rot signal present — ${signal}`)
  }
  A(rotP.includes("Report only what this diff introduced"), "reviewer: rot findings are scoped to the diff, not the repo's history")
  A(rotP.includes("drift apart silently; that is 🟠 Major"), "reviewer: a duplicate implementation is graded Major, so it becomes a fix task")

  const leadP = flat(leadPrompt)
  A(leadP.includes("Product code carries standing criteria"), "lead: the anti-rot criteria are standing, not per-dispatch")
  A(
    leadP.indexOf("Product code carries standing criteria") < leadP.indexOf("## Triage"),
    "lead: the standing criteria sit in Step 0 BEFORE triage, so they cannot be re-litigated per dispatch",
  )
  for (const crit of [
    "exported without an importer, no parameter nothing reads",
    "no new dependency for what stdlib or the repo's existing set already covers",
    "no `TODO` / `FIXME` left behind",
    "no second implementation of an operation the repo already performs",
  ]) {
    A(leadP.includes(crit), `lead: acceptance criterion present — ${crit}`)
  }
  A(leadP.includes("Each one is greppable"), "lead: the criteria are justified as checkable, which is what makes them criteria")
}
console.log(`   OK (${ROT_PINNED} anti-rot assertions pinned — every one goes red if its clause is deleted)`)

/* Step 0a (the user's own ask: a stated goal gets a brainstorm round, information is
   aligned, THEN a plan, THEN approval).  A heading-only assertion could pin neither of
   the two properties that make this rule real — POSITION (a section after the triage
   table is a footnote the model re-litigates per dispatch) and SCOPE (it fires on an
   objective, not on every message, or one-line fixes pay for a meeting).  Both are
   asserted below, whitespace-flattened like 8b so a re-flow cannot fake a failure. */
console.log("8c. lead Step 0a — brainstorm the goal · align in one message · plan · wait for approval")
let BRAINSTORM_PINNED = 0
{
  const flat = (s) => String(s).replace(/\s+/g, " ")
  const A = (cond, msg) => {
    BRAINSTORM_PINNED++
    assert.ok(cond, msg)
  }
  const leadP = flat(leadPrompt)
  const SEC = "## Brainstorm the goal before planning (Step 0a)"
  A(leadP.includes(SEC), "lead: the Step 0a brainstorm section exists by its own name")
  A(
    leadP.indexOf(SEC) > leadP.indexOf("## Goal directive") && leadP.indexOf(SEC) < leadP.indexOf("## Triage"),
    "lead: POSITION — Step 0a sits after the goal directive and BEFORE Triage, where an ask becomes work",
  )
  const sec = leadP.slice(leadP.indexOf(SEC), leadP.indexOf("## Triage"))
  A(sec.length > 200, "lead: the section is not empty — it ends where Triage begins")
  A(sec.includes("When the user states a GOAL"), "lead: SCOPE — the trigger is a stated goal / desired end state, named as such")
  A(
    sec.includes("does NOT trigger this") && sec.includes("routes straight to Triage"),
    "lead: SCOPE — an explicit one-line fix, a question or a plain 'fix X' is excluded and goes straight to Triage",
  )
  A(sec.includes("Never turn every message into a meeting"), "lead: the anti-meeting consequence is stated in its own words")
  A(sec.includes("at most 3 readings or paths"), "lead: divergence is bounded at three candidates")
  A(sec.includes("one line each with its cost and consequence"), "lead: each candidate carries its cost and consequence")
  A(sec.includes("Quantity is not the goal"), "lead: the brainstorm is explicitly not a volume exercise")
  A(
    sec.includes("the unknowns") && sec.includes("the user's constraints") && sec.includes("the evidence that counts as done"),
    "lead: the brainstorm must surface unknowns, constraints and success evidence — that is what aligning information means here",
  )
  A(
    sec.includes("Alignment is ONE message") && sec.includes("Never drip-feed"),
    "lead: every clarifying question batches into ONE message — the repo's existing no-drip-feed rule, reused",
  )
  const iBS = sec.indexOf("brainstorm → align")
  const iPlan = sec.indexOf("→ Plan")
  const iWait = sec.indexOf("wait for approval")
  const iDispatch = sec.indexOf("then dispatch")
  A(
    iBS > -1 && iPlan > iBS && iWait > iPlan && iDispatch > iWait,
    "lead: ORDER — brainstorm → Plan → wait for approval → dispatch, in that word order",
  )
  A(sec.includes("the existing ≤30-line shape"), "lead: the plan reuses the existing ≤30-line shape rather than inventing one")
  A(
    leadP.includes("## Approval gate (mechanical, count-based)") &&
      leadP.includes("RESEARCH first, then PRESENT THE PLAN, then END TURN") &&
      leadP.includes("Questions never enter the gate."),
    "lead: the count-based approval gate section is still there and unchanged — Step 0a ADDS a step, it does not replace the gate",
  )
  A(
    sec.includes("does not replace it") && sec.includes("0-1 dispatch"),
    "lead: Step 0a names the gate it precedes and keeps the 0-1 dispatch path intact",
  )
  A(
    /pre-authorization/i.test(sec) && sec.includes("skips this step for the rest of the session"),
    "lead: a user pre-authorization ('just do it' / 'self-iterate') exempts the rest of the session from Step 0a",
  )
  A(
    sec.includes("`tm_goal set`") && sec.includes("come BEFORE the set"),
    "lead: brainstorm + approval precede a persistent goal — both come BEFORE the set",
  )
  A(sec.includes("`question` tool"), "lead: the brainstorm offer goes through the question tool (backticked name)")
  A(
    sec.includes("the one allowed non-blocking ask"),
    "lead: the Step 0a ask is carved out as the one allowed non-blocking ask — it does not contradict the Uncertainty rule",
  )
  A(sec.includes("a lot of tokens and time"), "lead: the offer states the real price — a lot of tokens and time")
  A(sec.includes("deliberately wild option"), "lead: one bounded candidate is the deliberately wild option")
  A(
    sec.includes("Yes → run the round; no → proceed"),
    "lead: the ask has an explicit yes/no branch — no silent default",
  )
  A(
    sec.includes("or a substantial answer") && sec.includes("a one-line question"),
    "lead: SCOPE — plan-needing asks and substantial answers trigger the offer; a one-line question does not",
  )
  A(sec.includes("ask → brainstorm → align"), "lead: ORDER starts with the ask before brainstorm → align")
}
console.log(
  `   OK (${BRAINSTORM_PINNED} Step 0a assertions pinned — position, scope, order, gate-untouched, pre-auth exemption)`,
)

/* The ≤5-line cap and Step 0a contradicted each other by construction: a cap that read
   as covering EVERY planning line forces the model to answer the goal round in fewer
   lines than the three lists need, so Step 0a gets pressed out of existence; a cap with
   no scope left standing after an unbounded exemption is no cap at all. The fix scopes
   the cap to routing/dispatch text, names Step 0a as the ONE exception INSIDE the brevity
   section, bounds that exception (3 readings, 3 bullets per list, one message, one round),
   and declares it non-contagious. Every clause below is pinned by the wording a deletion
   would have to remove. Matching runs on the SECTION SLICE, not the whole prompt: the
   Step 0a heading lives earlier in the same prompt, so a full-prompt includes() would pass
   even if the brevity section named nothing. Whitespace-flattened like 8b/8c — prompts
   wrap, and a test that pins a wrapped line breaks on a re-flow while a real removal passes. */
console.log(
  "8d. lead brevity cap — scoped to routing text · Step 0a the one named exception · the exception does not travel",
)
let BREVITY_PINNED = 0
{
  const flat = (s) => String(s).replace(/\s+/g, " ")
  const A = (cond, msg) => {
    BREVITY_PINNED++
    assert.ok(cond, msg)
  }
  const leadP = flat(leadPrompt)
  const SEC = "## Brevity discipline"
  const STEP0A = "## Brainstorm the goal before planning (Step 0a)"
  const NEXT = "## Root cause already known?"
  A(leadP.includes(SEC), "lead: the brevity section exists by its own name")
  const iSec = leadP.indexOf(SEC)
  const iNext = leadP.indexOf(NEXT)
  const bsec = iSec > -1 && iNext > iSec ? leadP.slice(iSec, iNext) : ""
  A(iNext > -1, `lead: the section has a real end — '${NEXT}' follows it`)
  A(bsec.length > 300, "lead: the brevity section is non-trivial — the slice actually carried its body")
  A(
    leadP.indexOf(STEP0A) > -1 && leadP.indexOf(STEP0A) < iSec,
    "lead: the Step 0a heading sits EARLIER in the prompt than the brevity section — which is why the naming check below runs on the slice, not on leadP",
  )
  // ① the cap still exists — the fix scoped it, it did not delete it
  A(bsec.includes("≤5-line"), "lead: the ≤5-line cap is still stated in the brevity section")
  A(
    !bsec.includes("planning text stays ≤5 lines"),
    "lead: the unscoped form ('planning text stays ≤5 lines') is gone — that exact wording is what contradicted Step 0a",
  )
  // ② the cap's scope is named
  A(
    bsec.includes("ROUTING AND DISPATCH TEXT"),
    "lead: the cap names the text it governs — ROUTING AND DISPATCH TEXT, not every line",
  )
  A(
    bsec.includes("table lookup, not deliberation") && bsec.includes("never re-derive them in prose"),
    "lead: the section keeps its original purpose — routing is a lookup, and the decided shape is not re-argued in prose",
  )
  // ③ the exception is exactly one, and it names Step 0a verbatim INSIDE this section
  A(bsec.includes("ONE explicit exception"), "lead: exactly one exception is declared, and says so")
  A(
    bsec.includes(STEP0A),
    "lead: the exception names Step 0a's section title VERBATIM inside the brevity section itself",
  )
  A(bsec.includes("may run past 5 lines"), "lead: the exception says out loud what it permits — running past the cap")
  A(bsec.includes("its deliverable IS lists"), "lead: the exception states WHY the round is exempt: its deliverable is lists")
  // ④ the exception is bounded, and the bounds match Step 0a's own numbers
  A(
    bsec.includes("at most 3 candidate readings") && bsec.includes("one line each"),
    "lead: the exempt round is bounded at 3 candidate readings, one line each",
  )
  A(bsec.includes("no more than 3 bullets each"), "lead: the three lists are bounded at 3 bullets each — no open cheque")
  A(
    bsec.includes("three lists") &&
      bsec.includes("unknowns") &&
      bsec.includes("the user's constraints") &&
      bsec.includes("the evidence that counts as done"),
    "lead: the bounded lists are Step 0a's own three — unknowns, the user's constraints, the evidence that counts as done",
  )
  A(
    bsec.includes("SAME message") && bsec.includes("One message"),
    "lead: the round's questions batch into that same one message — the no-drip-feed rule, reused not re-stated",
  )
  A(bsec.includes("bounded lists"), "lead: the bound is restated as a shape, not left to inference")
  A(bsec.includes("no second round"), "lead: the exception is ONE round — it cannot become a recurring meeting")
  // ⑤ non-contagion: the caps it quotes are the prompt's real ones
  A(bsec.includes("travels nowhere else"), "lead: the exception declares itself non-transferable")
  A(
    bsec.includes("≤30-line") && bsec.includes("1-2 line"),
    "lead: the plan's ≤30-line shape and the 0-1 notice's 1-2 lines are named as still capped inside the exemption",
  )
  A(
    bsec.includes("every other user-visible line"),
    "lead: the cap still holds for every other user-visible line — the exemption did not void the section",
  )
  A(leadP.includes("Plan (≤30 lines)"), "lead: the ≤30-line plan the exemption defers to is the prompt's real plan shape")
  A(leadP.includes("1-2 line notice"), "lead: the 1-2 line notice the exemption defers to is the prompt's real 0-1 notice")
  // ⑥ cross-check Step 0a itself, so the two sections cannot drift apart
  const s0a = leadP.slice(leadP.indexOf(STEP0A), leadP.indexOf("## Triage"))
  A(
    s0a.includes("at most 3 readings or paths"),
    "lead: Step 0a still bounds readings at 3 — the same number the exemption quotes",
  )
  A(
    s0a.includes("the existing ≤30-line shape"),
    "lead: Step 0a still hands off to the ≤30-line plan the exemption says keeps its cap",
  )
  A(
    s0a.includes("Alignment is ONE message"),
    "lead: Step 0a still asks for one aligned message — the exemption's 'SAME message' is not a new rule",
  )
}
console.log(
  `   OK (${BREVITY_PINNED} brevity-cap assertions pinned — cap present, scoped to routing text, Step 0a named in-section, bounded, non-contagious)`,
)
/* The no-background rule for specialists (user standing rule): SHARED_RULES lands on
   EVERY specialist, while the lead gets a self-awareness clause and NOT the ban.  The
   negative half is as load-bearing as the positive — a future edit that copied the
   prohibition into the lead prompt would strip the lead of the lever the whole
   dispatch design relies on, and one that deleted the ban from a specialist would
   silently keep backgrounding work that no session ever receives. */
console.log("8e. no-background execution — specialists banned, lead briefed, the ban must not travel")
let NOBG_PINNED = 0
{
  const flat = (s) => String(s).replace(/\s+/g, " ")
  const A = (cond, msg) => {
    NOBG_PINNED++
    assert.ok(cond, msg)
  }
  const SEC = "## No background execution (hard rule)"
  const BAN = "Never pass `background: true` to any tool"
  const specialists = Object.entries(cfg2.agent).filter(([n]) => n.toLowerCase() !== "team")
  A(specialists.length === 7, `8e: seven specialist roles expected, found ${specialists.length} — the ban must reach every one`)
  for (const [name, a] of specialists) {
    const p = flat(a.prompt)
    A(p.includes(SEC), `${name}: the no-background section is present`)
    A(p.includes(BAN), `${name}: the ban sentence is present, in its own words`)
    A(p.includes("does NOT apply to you"), `${name}: the host/lead background advice is explicitly disclaimed for the role`)
    A(p.includes("a settled child's later wake-up has no receiver"), `${name}: the WHY names the no-receiver mechanism`)
    A(p.includes("no receiver"), `${name}: the phrase 'no receiver' is in the WHY`)
    A(p.includes("silently dropped work"), `${name}: the silent-drop consequence is stated`)
    A(p.includes("FOREGROUND with an explicit `timeout`"), `${name}: the foreground+timeout alternative is offered`)
    A(p.includes("tee the half you need not read"), `${name}: the tee-to-log alternative is offered`)
    A(p.includes("enforced by the 2.x guard"), `${name}: a guard-rewritten background is named as enforcement, not failure`)
  }
  const leadP = flat(leadPrompt)
  A(leadP.includes("Background is a lead-only lever"), "lead: the self-awareness clause is present")
  A(leadP.includes("never reaches your side"), "lead: the clause states the no-receiver mechanism as fact")
  A(leadP.includes("rewrites `background`"), "lead: the clause names the 2.x rewrite it will see reported")
  A(leadP.includes("stay forced to `true`"), "lead: subagent dispatches stay the existing force's — the mirror does not fight it")
  A(leadP.includes("that is enforcement, not a defect"), "lead: a forced-foreground report is labelled enforcement, not a bug to fix")
  A(!leadP.includes(SEC), "lead: the specialist prohibition does NOT travel into the lead prompt")
  A(!leadP.includes(BAN), "lead: no self-directed ban — the lead keeps its own background lever")
  A(leadP.includes("task { background: true }"), "lead: the lead's own background task shape is still taught")
  A(leadP.includes("shell {background:true}"), "lead: the lead's own background shell shape is still taught")
}
console.log(
  `   OK (${NOBG_PINNED} no-background assertions pinned — deleting the section, or moving the ban into the lead, goes red)`,
)
const testerP = cfg2.agent["tester"].prompt
assert.ok(testerP.includes("## Verification stack"), "tester: static verification stack")
assert.ok(testerP.includes("typecheck"), "tester: typecheck layer")
assert.ok(testerP.includes("## Prohibited improvisation"), "tester: no improvised environment hacks")
assert.ok(testerP.includes("headless"), "tester: headless ban explicit")
assert.ok(!testerP.includes("UI verification mode"), "tester: old UI automation mode removed")
assert.ok(testerP.includes("UI NOT VERIFIED:"), "tester: honest no-tooling fallback")
for (const expert of EXPERTS) {
  assert.ok(cfg2.agent[expert].prompt.includes("STATUS: done | blocked | failed"), expert + ": skeleton status line")

  assert.ok(cfg2.agent[expert].prompt.includes("Do not re-open"), expert + ": no README/AGENTS.md re-reading")
  assert.ok(cfg2.agent[expert].prompt.includes("## Evidence rule"), expert + ": evidence rule")
  /* The same rule for every specialist: a child's 已结算 is the HOST'S record,
     not a physical fact — only a verified verdict licenses 「没有进程在跑」. */
  assert.ok(cfg2.agent[expert].prompt.includes("## Settled is not stopped"), expert + ": settled ≠ stopped is shared with every role")
  assert.ok(
    cfg2.agent[expert].prompt.includes("NOT verified evidence that the process stopped") && cfg2.agent[expert].prompt.includes("未核验进程"),
    expert + ": the shared rule separates settled (host record) from verified (the only licence for 「没有进程在跑」)",
  )
  assert.ok(cfg2.agent[expert].prompt.includes("## Efficiency first"), expert + ": the efficiency mandate is shared by every role, not just the lead")
  assert.ok(cfg2.agent[expert].prompt.includes("## Reply language"), expert + ": output language follows the user, not the tool output")
  // A Chinese tool string must not drag an English conversation into Chinese,
  // and the fix must not cost the evidence its exact wording — the two rules
  // live in the same section for that reason.
  const lang = cfg2.agent[expert].prompt.slice(cfg2.agent[expert].prompt.indexOf("## Reply language"))
  assert.ok(/verbatim/i.test(lang.split("## ")[1] ?? ""), expert + ": quoted tool strings stay verbatim (evidence precision survives translation)")

  assert.ok(cfg2.agent[expert].prompt.includes("File reads / searches / enumeration go through the built-in read / grep /\nglob tools"), expert + ": the file ladder routes reads/search/enumeration to the host's own tools")
  assert.ok(cfg2.agent[expert].prompt.includes("they ARE the governed path"), expert + ": the native ladder is stated as governed, not as an ungoverned fallback")
  assert.ok(cfg2.agent[expert].prompt.includes("## Project conventions"), expert + ": README conventions rule")
  assert.ok(cfg2.agent[expert].prompt.includes("## Repo hygiene (temp files)"), expert + ": repo hygiene rule present")
  assert.ok(cfg2.agent[expert].prompt.includes("DELETED before you report done"), expert + ": scratch/temp files deleted before done (repo never polluted)")
  assert.ok(cfg2.agent[expert].prompt.includes("Prefer the OS temp dir"), expert + ": throwaway work goes to the OS temp dir")
  assert.ok(cfg2.agent[expert].prompt.includes("not owned by the plan"), expert + ": one-off verification tests never enter the repo (plan ownership)")
  assert.ok(cfg2.agent[expert].prompt.includes("## Pre-commit hygiene"), expert + ": pre-commit hygiene section present")
  assert.ok(cfg2.agent[expert].prompt.includes("to `.gitignore` in the same commit"), expert + ": untracked noise auto-ignored before commit")
  assert.ok(cfg2.agent[expert].prompt.includes("Never stage a `.env`-class file without explicit user confirmation"), expert + ": .env git-add guard needs user consent (separate from R6 reads)")
  assert.ok(cfg2.agent[expert].prompt.includes("## Use your tools first"), expert + ": tool-first lookup rule present")
  assert.ok(cfg2.agent[expert].prompt.includes("never answer unverified from memory"), expert + ": memory-second rule explicit")
  assert.ok(cfg2.agent[expert].prompt.includes("Expand colloquial, abbreviated, or aliased terms"), expert + ": term-expansion rule (generic, no baked-in examples)")
  assert.ok(cfg2.agent[expert].prompt.includes("never simulate"), expert + ": removed-tool capability reported as a gap, never simulated")
  assert.ok(cfg2.agent[expert].prompt.includes("## Layered memories (project + global)"), expert + ": layered memory rule present")
  assert.ok(cfg2.agent[expert].prompt.includes("run tm_memory search"), expert + ": memory pull-model instruction (search before assuming)")
  assert.ok(cfg2.agent[expert].prompt.includes("project entries take precedence"), expert + ": layered memories — project entries take precedence over global")
  /* T1: three-tier memory + near-duplicate merge + compaction runbook (shared.ts) */
  assert.ok(cfg2.agent[expert].prompt.includes("## Memory tiers, dedup and compaction"), expert + ": memory tiers/dedup/compaction section present")
  assert.ok(cfg2.agent[expert].prompt.includes("precedence session > project > global"), expert + ": three-tier retrieval precedence spelled out (session > project > global)")
  assert.ok(cfg2.agent[expert].prompt.includes("已合并"), expert + ": near-duplicate add folds and answers 已合并 (do not re-add)")
  assert.ok(cfg2.agent[expert].prompt.includes("apply:true"), expert + ": compact is dry-run by default, apply:true performs it")
  assert.ok(cfg2.agent[expert].prompt.includes(".compact-backup"), expert + ": .compact-backup tree is the compaction rollback path")
  assert.ok(
    cfg2.agent[expert].prompt.includes("Web lookups are NOT yours unless tm_search / tm_webfetch"),
    expert + ": web boundary rule (network roles are lead + researcher only)",
  )
  assert.ok(
    cfg2.agent[expert].prompt.includes("the host's native browser tools for UI verification"),
    expert + ": web boundary rule names the tester's browser-only exception",
  )
  assert.ok(cfg2.agent[expert].prompt.includes("1. The user's OWN tools"), expert + ": priority ladder rung 1 (the user's own MCP/plugin tools come first)")
  assert.ok(
    cfg2.agent[expert].prompt.includes("## Never spawn a CLI to test something (red line)") &&
      cfg2.agent[expert].prompt.includes("nope/nope") &&
      cfg2.agent[expert].prompt.includes("OPENCODE_CONFIG_DIR") &&
      cfg2.agent[expert].prompt.includes("TM_STORE_RECLAIM=off"),
    expert + ": spawning a CLI to test something is a named red line, with the ONE sandbox-boot exception and its env redirects",
  )
  assert.ok(cfg2.agent[expert].prompt.includes("2. TeamMode governed tools (tm_*)"), expert + ": priority ladder rung 2 (tm_* is the governed default, not the shadow)")
  assert.ok(cfg2.agent[expert].prompt.includes("3. Your own reasoning"), expert + ": priority ladder rung 3 (reasoning, never fabricate)")
  assert.ok(
    cfg2.agent[expert].prompt.includes("ONE exception, on the web channel"),
    expert + ": the web channel keeps tm_* first (allowlist + dialog + offload are the reason)",
  )
  assert.ok(
    cfg2.agent[expert].prompt.includes("ONE-LINE card with no body") && cfg2.agent[expert].prompt.includes("tm_stats { recent: 20 }"),
    expert + ": the un-openable tool card is named, and tm_stats recent is the way to show details",
  )
  assert.ok(
    cfg2.agent[expert].prompt.includes("Plan-time rule: the moment your plan lists ≥3") &&
      cfg2.agent[expert].prompt.includes("Inside `execute` (Code Mode) on host 2.6.0+ you may call the tools its") &&
      cfg2.agent[expert].prompt.includes("catalog lists AND the host's offered direct tools as `tools.<name>(...)`") &&
      !cfg2.agent[expert].prompt.includes("The native tools are NOT callable inside `execute`"),
    expert + ": the batch trigger is plan-time and states the version-gated shape (2.6.0+ callable via tools.<name>, older hosts not; unconfirmed native probes stay parallel calls in one round)",
  )
  assert.ok(
    cfg2.agent[expert].prompt.includes("On 2.6.0+ the host caps a foreground wait at about") &&
      !cfg2.agent[expert].prompt.includes("The host stops a shell command after 120 s"),
    expert + ": the shell time budget is version-gated (2.6.0+ ~10-min foreground cap; the old unconditional 'stops a shell command after 120 s' sentence is gone)",
  )
  assert.ok(cfg2.agent[expert].prompt.includes("PARALLEL tool"), expert + ": independent native probes are batched as parallel tool calls in one message")
  assert.ok(cfg2.agent[expert].prompt.includes("typeof tools.read"), expert + ": the `typeof` false positive is named, so a role cannot trust it")
  assert.ok(cfg2.agent[expert].prompt.includes("ITS CATALOG lists"), expert + ": `execute` is scoped to the tools the Code Mode catalog actually lists")
  assert.ok(cfg2.agent[expert].prompt.includes("read / grep / glob / shell alike"), expert + ": the batch trigger counts the host's own tool calls, not only tm_* ones")
  assert.ok(cfg2.agent[expert].prompt.includes("ONE compound `shell`"), expert + ": plain-shell batches prescribe one compound command, not N round-trips")
  assert.ok(cfg2.agent[expert].prompt.includes("aggregated value at the end of the program"), expert + ": the return-data rule (unreturned inline results are lost)")
  assert.ok(
    cfg2.agent[expert].prompt.includes('tm_goal { action:"status" }') &&
      cfg2.agent[expert].prompt.includes("Never set, pause, resume or clear a goal"),
    expert + ": the host goal is READ-ONLY for a specialist, and a child sees the parent's goal",
  )
assert.ok(cfg2.agent["researcher"].prompt.includes("Recon batching (parallel calls first)"), "researcher: the parallel-calls recon section is present")
assert.ok(
  cfg2.agent["researcher"].prompt.includes("On host 2.6.0+ `execute` (Code Mode)") &&
    !cfg2.agent["researcher"].prompt.includes("catalog lists the governed tm_* calls only"),
  "researcher: execute's catalog is version-gated — the old 'catalog lists the governed tm_* calls only' claim is gone",
)
assert.ok(cfg2.agent["researcher"].prompt.includes("## Web lookups (two channels)"), "researcher: two-channel web policy (governed tools first, MCP fallback)")
assert.ok(cfg2.agent["researcher"].prompt.includes("tm_search (open-ended lookups)"), "researcher: tm_search is the open-ended lookup front")
assert.ok(cfg2.agent["researcher"].prompt.includes("engine:\"auto\" (the default)"), "researcher: tm_search auto fan-out is the documented default")
assert.ok(cfg2.agent["researcher"].prompt.includes("stackoverflow · hn · github · npm · moegirl"), "researcher: the LIVE engine roster is documented")
for (const dead of ["bing-int", "sogou", "baidu", "360"]) {
  assert.ok(
    !new RegExp(`Engines[^\\n]*${dead}`).test(cfg2.agent["researcher"].prompt),
    `researcher: dead engine ${dead} is no longer listed as a selectable engine`,
  )
}
assert.ok(cfg2.agent["researcher"].prompt.includes("never build a search URL there"), "researcher: dead CN SERPs are named as dead ends, not options")
assert.ok(cfg2.agent["researcher"].prompt.includes("ONE SEARCH IS A SAMPLE, NOT A SEARCH"), "researcher: multi-query refinement loop is mandatory (no one-shot search)")
// A thin/empty snapshot is a claim about the page, never about the site being
// empty — and a human-verification wall is a different
// fact again whose move is another source.
assert.ok(
  cfg2.agent["researcher"].prompt.includes("human-verification wall"),
  "researcher: a human-verification wall is a different fact, and its move is another source",
)
assert.ok(
  cfg2.agent["tester"].prompt.includes("never about the site being empty"),
  "tester: the same reading of an empty snapshot, on the UI-verification side",
)
assert.ok(/independent web calls: two unrelated tm_search queries belong in/.test(cfg2.agent["researcher"].prompt), "researcher: independent web calls batch into one round")
assert.ok(cfg2.agent["researcher"].prompt.includes("Command time budget"), "researcher: command time budget section present")
assert.ok(cfg2.agent["researcher"].prompt.includes("does not make anything finish"), "researcher: a big timeout is explained as dead air, not speed")
assert.ok(cfg2.agent["researcher"].prompt.includes("compound form is for CHEAP probes only"), "researcher: slow independent steps must NOT be chained into one serial command")
assert.ok(cfg2.agent["implementer"].prompt.includes("Independent calls in the SAME round"), "implementer: same-round independent-call rule is shared")
assert.ok(cfg2.agent["implementer"].prompt.includes("never a 120-second command"), "implementer: probes must not carry a 120s timeout")
assert.ok(cfg2.agent["implementer"].prompt.includes("Never wait inside a command"), "implementer: no sleep/polling inside a bash command")
assert.ok(cfg2.agent["researcher"].prompt.includes("registry.npmjs.org/-/v1/search"), "researcher: npm search endpoint documented")
assert.ok(cfg2.agent["researcher"].prompt.includes("mobile.moegirl.org.cn"), "researcher: seeded web hosts documented")
assert.ok(cfg2.agent["Team"].prompt.includes("tm_search"), "lead: governed search front referenced")
assert.ok(cfg2.agent["Team"].prompt.includes("tm_webfetch"), "lead: governed web fallback referenced")
assert.ok(cfg2.agent["tester"].prompt.includes("## UI verification (the host's native browser tools"), "tester: governed UI verification section present")
assert.ok(cfg2.agent["tester"].prompt.includes("UI NOT VERIFIED"), "tester: honest-gap fallback kept alongside the browser grant")
assert.ok(cfg2.agent["Team"].prompt.includes("tm_memory search"), "lead: memory consulted during research phase")
assert.ok(cfg2.agent["Team"].prompt.includes("project layer first, global layer for cross-repo conventions"), "lead: memory layering (project layer first, global for cross-repo conventions)")
assert.ok(cfg2.agent["Team"].prompt.includes("Batch the recon as parallel read / grep calls in one round"), "lead: research-phase recon batches as parallel native calls, not inside `execute`")
}
/* v1.4.6 fix (kept): fix-mode append contradiction stays dead, round files stay */
assert.ok(!cfg2.agent["implementer"].prompt.includes("append to the same file"), "implementer: fix-mode append contradiction removed")
assert.ok(cfg2.agent["implementer"].prompt.includes("round-suffixed"), "implementer: fix mode writes new round file")

/* v1.4.7: /team-run template mirrors the new workflow */
const teamRun = cfg.command["team-run"].template
assert.ok(teamRun.includes("routing table"), "team-run: deterministic routing")
assert.ok(teamRun.includes("Approval gate"), "team-run: approval gate step")
assert.ok(teamRun.includes(">=2 sub-agent dispatches"), "team-run: gate trigger count")
assert.ok(teamRun.includes("END TURN"), "team-run: waits for approval")
assert.ok(teamRun.includes("batched into ONE message"), "team-run: uncertainty batching")
assert.ok(teamRun.includes("Skip"), "team-run: no-ceremony fast path")
assert.ok(teamRun.includes("HANDOFF"), "team-run: skeleton handoff relay")
assert.ok(teamRun.includes("PROTOCOL_VIOLATION"), "team-run: contract enforcement")
assert.ok(teamRun.includes("Adaptive review"), "team-run: adaptive review step")
assert.ok(teamRun.includes("UI NOT VERIFIED"), "team-run: honest UI relay")
assert.ok(teamRun.includes("CHANGELOG.md"), "team-run: changelog step")
assert.ok(teamRun.includes("update AGENTS.md"), "team-run: docs sync step")
assert.ok(teamRun.includes("TTL sweeper"), "team-run: TTL-only cleanup")
assert.ok(cfg.command["team-review"].template.includes("Dimension"), "team-review: dimension selector")

console.log("4. loader contract + definition surface: OK (v2-only export, 8 agents, 6 commands, note TTL)")
console.log("5. v1.4.7 contract: OK (routing, approval gate, skeleton, hybrid board, adaptive review, static verify)")
console.log("6. opt-out default-agent promotion + triage/boundaries: OK")
console.log("7. TTL-only reclamation + session-partitioned boards: OK")

// The doc-maintenance rule (user requirement 2026-09-26): README / CHANGELOG /
// AGENTS edits go through the write/edit tool, never through a generated throwaway
// patch script.  It is a prompt rule, so it needs a prompt assertion — a rule with no
// failing test behind it is a hope, and this one exists because a script did in fact
// corrupt a file the way the rule describes.
{
  const { agents } = await import("./dist/agents.js")
  const lead = agents.Team.prompt
  const specialists = Object.entries(agents).filter(([id]) => id !== "Team")
  assert.match(lead, /Docs and business context are maintained with the file write\/edit tool/,
    "the lead carries the rule for the record it owns")
  assert.match(lead, /never by\s+a generated throwaway script/, "and names the forbidden mechanism")
  // Two rules that came out of the live desktop session: a host-injected completion
  // notice must never be reported as tm_join's answer, and a tool card is plain text,
  // so any table the user should read has to be relayed into the reply body.
  assert.match(lead, /answers for itself/, "the lead must quote what tm_join actually returned")
  assert.match(lead, /NOT evidence that/, "and must not pass the host's injection off as collection")
  assert.match(lead, /The chat bubble DOES render GFM tables/, "the lead knows the bubble renders tables (measured, not guessed)")
  assert.match(lead, /a code fence does/, "and knows a fence is what makes a table show as raw pipes")
  for (const [id, cfg] of specialists) {
    assert.match(cfg.prompt, /Editing documentation is a WRITE, not a shell job/, `${id} carries the doc-write rule`)
    assert.match(cfg.prompt, /never by generating a throwaway script/, `${id} is told not to script the edit`)
  }
}

// The host's background ack tells the model "do not poll, or end your response". On v2
// that advice and the GOAL directive collide — the plugin forces background, so a sync
// dispatch is not available — and a lead that follows the ack ends the turn with the
// user's deliverable still in flight (measured in a live round: it wrote 「任务尚未结束」
// and stopped). The lead prompt must therefore own the collection rule explicitly.
{
  const { agents } = await import("./dist/agents.js")
  const lead = agents.Team.prompt
  assert.match(lead, /The host's ack is advice for the general case, not for yours/,
    "the lead is told the host's ack is not the rule for its own task")
  assert.match(lead, /ending the turn is a broken delivery/, "and why: the user re-prompts for work already dispatched")
  assert.match(lead, /tm_join \{ waitMs: … \}` once, bounded/, "with the concrete collection move, bounded")
}

// A5: on a host that delivers the tm_* family only inside Code Mode, a TOP-LEVEL
// call to tm_board_write is not a capability — the answer is `No tool named
// "tm_board_write" is currently available`, and the role that hits it recovers by
// hand-writing the file, which forfeits the three guarantees the writer exists to
// keep (never-overwrite, the NN-<role> ordinal with its -rN revision family, the
// role name read off the host's own context). So the contract names the catalog
// shape, guarded by a clause a role whose surface DOES list the tool never acts
// on — the v1 statement stays the primary one.
// A8: the tool-less roles lack a WRITER, not every tool (measured on the v2
// request surface: architect still carries four tools, without write/edit/shell).
console.log("\n8. board-write call shape (A5) + write-capable wording (A8)")
{
  const { agents } = await import("./dist/agents.js")
  const { commands } = await import("./dist/commands.js")
  const { blackboardNote } = await import("./dist/host/note.js")
  const note = blackboardNote("/board/root", 5)
  const texts = [
    ...Object.entries(agents).map(([id, cfg]) => [id, String(cfg.prompt)]),
    ["board note", note],
  ]
  for (const [id, raw] of texts) {
    const p = raw.replace(/\s+/g, " ")
    assert.match(p, /tools\.tm_board_write\(\{ task, topic, content \}\)/,
      `${id}: names the Code Mode call shape for a tm_* tool that is not top-level`)
    assert.match(p, /Code Mode catalog/, `${id}: says WHERE that tool lives`)
    assert.match(p, /tool list does not name it/,
      `${id}: the catalog move is a guard, so a role that lists the tool keeps the plain call`)
    assert.match(p, /write-capable file tool/, `${id}: the no-file-tool claim is scoped to writing`)
    assert.ok(!/no file tool at all|without a file tool|with no file tool/.test(p),
      `${id}: no prompt claims a role owns no file tool at all`)
  }
  // A5 generalised (2026-10-13): the catalog rule is not board-writer-only.
  // Every role's prompt states that a tm_* tool absent from its surface is
  // reached through `execute` → tools.<name>({...}), and names the host's
  // failure sentence for a top-level call.
  for (const [id, cfg] of Object.entries(agents)) {
    const p = String(cfg.prompt).replace(/\s+/g, " ")
    assert.match(p, /execute\` → \`tools\./,
      `${id}: a tm_* tool absent from the surface is reached through the Code Mode catalog`)
    assert.match(p, /No tool named "(<name>|tm_ledger)" is currently available/,
      `${id}: names the host's failure sentence for a top-level tm_* call`)
  }
  // The v1 statement is not polluted: the tool-call shape is still what a role
  // with a top-level tm_board_write is told to use.
  for (const [id, raw] of texts.filter(([id]) => id !== "Team")) {
    assert.match(raw.replace(/\s+/g, " "), /`tm_board_write \{ task, topic, content/,
      `${id}: the plain tool-call shape is still the primary instruction`)
  }
  // The board note is NOT forked (both personalities append it verbatim), so it
  // may not name a tool one of them does not have.
  assert.ok(!/no bash/.test(note),
    "board note: host-neutral wording — it never names `bash`, which v2 calls `shell`")
  for (const [name, c] of Object.entries(commands)) {
    assert.ok(!/no file tool at all|without a file tool/.test(String(c.template)),
      `command ${name}: carries no tool-less overstatement`)
  }
  // The same overstatement lived in CODE-adjacent text too — the board tool's own
  // DESCRIPTION, its file header, the args-schema notes, and the per-role
  // comments in agents.ts. Nothing pinned those, so A8 fixed the prompts twice (and
  // P2 the descriptions) while the next refactor was free to write it back. Scan the
  // SOURCE, not dist/: dist can be stale, and a test that reads a stale artifact
  // passes while the shipped text is wrong.
  {
    const read = (rel) => fs.readFileSync(new URL(`./${rel}`, import.meta.url), "utf8").replace(/\s+/g, " ")
    const TOOLLESS = /own no file tools|no file tool at all|without a file tool|with no file tool|carry none[^.]{0,40}tool-less/
    const sources = {
      "src/tm/board.ts": read("src/tm/board.ts"),
      "src/tm/args-schema.ts": read("src/tm/args-schema.ts"),
      "src/agents.ts": read("src/agents.ts"),
    }
    for (const [name, body] of Object.entries(sources)) {
      assert.ok(!TOOLLESS.test(body), `${name}: no "role owns no file tools" claim (the writer is what they lack)`)
    }
    assert.match(sources["src/tm/board.ts"], /write-capable file tool/,
      "src/tm/board.ts: states the scoped claim positively, not just the absence")
    // The role comments used to hand-count the tm_* family ("tm_* x4") after TM_TOOLS
    // grew to seven; a number in prose is a number that goes stale.
    assert.ok(!/tm_\* x\d/.test(sources["src/agents.ts"]),
      "src/agents.ts: role comments name TM_TOOLS rather than a hand-written count")
    assert.match(sources["src/agents.ts"], /const TM_TOOLS = \[/, "src/agents.ts: TM_TOOLS is the single source the comments can point at")
  }
  console.log("   OK (catalog shape + guard in all eight roles and the board note, v1 call shape intact, no tool-less overstatement left)")
}

/* The computer-use install contract lives in docs/installation-v2.md, and that page
   is an INSTRUCTION SHEET handed to the installing agent — so its load-bearing
   sentences are pinned like a prompt is.  Nothing here adds Chinese to an injected
   prompt: the page is documentation, and the Han-char scan above scans cfg2.agent /
   cfg2.command only, which is why the whitelist did not move for this feature. */
{
  const guide = fs.readFileSync(new URL("./docs/installation-v2.md", import.meta.url), "utf8")
  const must = [
    ["both language halves exist", "### Optional — computer use (real desktop)"],
    ["…and the Chinese half", "### 可选 —— 计算机使用（真实桌面）"],
    ["detect BOTH container spellings the host reads", "mcp.servers.computeruse"],
    ["…the second spelling too", "mcp.computeruse"],
    ["an already-configured user is never re-asked (EN)", "already configured (skipping the question)"],
    ["…and the same rule in Chinese", "跳过询问"],
    ["the two hard boundaries are named", "UAC"],
    ["…typed text bypasses this project's classifiers", "R2/R6"],
    ["yes runs the Windows installer flag", "install.ps1 -ComputerUse"],
    ["…and the POSIX one", "install.sh --computer-use"],
    ["no persists a refusal that cannot start anything", "team-mode.computeruse-declined"],
    ["undo: remove the tool", "uv tool uninstall computeruse"],
    ["undo: remove the config key", "mcp-remove computeruse"],
    ["the researcher risk is stated, not implied", "researcher"],
    ["the real tool name is measured at runtime, never assumed", "measured at runtime"],
  ]
  for (const [why, needle] of must) assert.ok(guide.includes(needle), `installation guide: ${why} (${needle})`)
  assert.ok(
    !/mcp-set computeruse/.test(guide),
    "the guide never asks the agent to write a disabled MCP entry through the shared helper — that shape cannot start nothing AND the helper refuses a spec without a command array",
  )
  assert.ok(
    /ask NOTHING|什么都不问/.test(guide),
    "the detect-first rule is stated as an instruction, not a suggestion",
  )
  console.log("   OK (computer-use install contract: detect-first, ask once, boundaries, installer flags, decline marker, undo)")
}

/* 2.4.4's host-namespace roster is a TOOL-NAME list enforced at `execute.before`, and the AGENTS.md
   red line says a permission triple for an action the host never evaluates CLAIMS A CAPABILITY THAT
   DOES NOT EXIST (measured on 2.4.4: `automation_*` never reaches permission.evaluate; `opencode_*`
   only for `opencode_list_mcp_events`). So the role definitions, the projected files and the
   permission translator must all stay silent about those names, and the roster must live in exactly
   one file — the same one-drift-per-copy rule that keeps `TM_TOOLS` and `V1_ONLY_TOOLS` single. */
{
  const read = (rel) => fs.readFileSync(new URL(`./${rel}`, import.meta.url), "utf8")
  const { agents: ag } = await import("./dist/agents.js")
  const v2p = await import("./dist/host/v2-permissions.js")
  const gateSrc = read("src/host/v2-hostns-gate.ts")
  const agentsSrc = read("src/agents.ts")
  const permSrc = read("src/host/v2-permissions.ts")
  const v2src = read("src/host/v2.ts")
  assert.match(gateSrc, /export const HOST_NS_PREFIXES = \[/, "src/host/v2-hostns-gate.ts: the roster is defined once, in the layer that enforces it")
  for (const [name, body] of [["src/agents.ts", agentsSrc], ["src/host/v2-permissions.ts", permSrc]]) {
    assert.ok(
      !/permission\[[`"'](?:automation|opencode)_/.test(body) && !/["'](automation|opencode)_[a-z_]+["']\s*:\s*["'](allow|ask|deny)/.test(body),
      `${name}: no permission key names a host-namespace tool (an allow/deny for an action the host never evaluates is a fabricated capability)`,
    )
  }
  for (const [role, a] of Object.entries(ag)) {
    const ns = Object.keys(a.permission ?? {}).filter((k) => /^(automation|opencode)_/.test(k))
    assert.deepEqual(ns, [], `${role}: the role definition carries no host-namespace permission key`)
  }
  // and the v2 action table declares no host-namespace action either — the translator can only
  // write triples for names it knows, and a name the host never evaluates must not be on it.
  const rawActions = v2p.V2_ACTION_NAMES
  const actions = Array.isArray(rawActions)
    ? rawActions.map(String)
    : rawActions instanceof Set
      ? [...rawActions].map(String)
      : Object.entries(rawActions ?? {}).flatMap(([k, v]) => [String(k), String(v)])
  assert.ok(actions.length > 5, `the action table is the real one (got ${actions.length} entries) — an empty list would pass the next line by accident`)
  assert.ok(actions.some((a) => /^(shell|subagent|browser|edit)$/.test(a)), "…it names the actions the host does evaluate")
  assert.deepEqual(actions.filter((n) => /^(automation|opencode)_/.test(n)), [], "no host-namespace tool family is declared as a v2 permission action (it would claim a capability the host never offers)")
  // both 2.4.4 layers are actually wired, or the gate is a file nobody calls
  assert.match(v2src, /applyV2HostNsGate\(/, "src/host/v2.ts: the namespace gate is attached at setup")
  assert.match(v2src, /applyV2HttpObserve\(/, "src/host/v2.ts: the transport observer is attached at setup")
  assert.match(v2src, /hostNsGateSummary\(/, "…and its summary rides the observation rows (a zero must say which zero it is)")
  // the ADR's red line, stated at the source layer: observation only, never an answer
  const httpSrc = read("src/host/v2-http-observe.ts")
  assert.ok(!/\b(event|evt|payload)\.response\s*=[^=]/.test(httpSrc), "src/host/v2-http-observe.ts assigns nothing to event.response")
  assert.match(httpSrc, /event\.response !== undefined/, "…while it does READ the presence, which is the baseline evidence a takeover ADR would need")
  console.log("   OK (host-namespace roster lives in one file; no permission key or projected triple claims an action the host never evaluates; both 2.4.4 layers wired; the transport layer assigns nothing to event.response)")
}

console.log("\nALL BLACKBOARD TESTS PASSED ✅")
