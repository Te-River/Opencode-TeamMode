import { normalizeAgentName } from "../identity.js"
import type { V2Registration } from "./v2-types.js"
import type { TeamScope } from "./v2-scope.js"

/**
 * Nested-CLI refusal at the host's shell-creation seam (`ctx.shell.hook("create.before")`,
 * host 2.4.5: registration verified in a zero-token sandbox, the payload is the mutable
 * `{command, cwd, timeout, shell, env}` documented on
 * https://opencode.ai/docs/build/plugins/server).
 *
 * WHY A RUNTIME REFUSAL AND NOT A PROMPT RULE — the rule "never drive the user's host
 * with a real model from inside a session" has lived in the role prompts and has been
 * broken by models anyway.  A prompt rule is advice; this layer makes it a refusal the
 * call cannot walk past.  It is the same construction the hostns gate uses: a THROW from
 * the host's own hook (the existing precedent for `execute.before`), never silent.
 *
 * WHAT IS REFUSED — the FIRST executable token of every command segment (split on
 * `&&` / `||` / `;` / `|` / `&` / newline; `cmd /c …` unwrapped; leading `NAME=value`
 * assignments skipped) whose basename — after stripping `.exe` / `.cmd` / `.bat` — is
 * `opencode`, `opencode-cli`, `claude`, `codex` or `gemini`.  Two documented exits:
 *
 *  ① management only: `<cli> plugin add|list|check|update|remove` builds no session
 *    (`--builtin` and so on are just extra args on `list`);
 *  ② the documented zero-token sandbox boot: the SAME invocation carries `--standalone`
 *    AND `--model nope/nope` (`--model=nope/nope` accepted).
 *
 * Anything else is refused — including a second `opencode run` hiding behind `&&`,
 * which is why the scan covers every segment rather than the first one.
 *
 * SCOPE (#22) — only `ours` sessions.  A `foreign` or `unknown` session is left
 * completely untouched and counted separately; `unknown` is NOT ours, and a guard that
 * guesses the role either blocks a build/plan session or reports a block that never
 * happened.  A Team call whose role cannot be named at all is not guessed at either.
 * The event shape carries no documented `sessionID`/`agent`; both are read
 * defensively and fall back to `scope.agentOf(sessionID)`, and when neither answers the
 * verdict is `unknown` → skip + count.
 *
 * PRIVACY (R6 binds our diagnostics) — the trajectory row records the executable
 * BASENAME and the hit only, never the command line, arguments, cwd or env values.
 * `env` is never read at all.
 *
 * FAIL OPEN ON ANALYSIS ERRORS — a throw from OUR analysis increments `threw` and lets
 * the call run; the refusal throw is issued OUTSIDE the try so an intentional refusal
 * is never swallowed and an accidental one is never reported as a refusal.  A guard
 * that breaks the host's shell tool is worse than the missing rule it tried to add.
 */

/** The closed roster of CLIs this layer refuses.  Basenames only (`.exe` / `.cmd` /
 *  `.bat` are stripped before the comparison, because on Windows they name the same
 *  program).  This is the ONE list — no second copy anywhere. */
export const NESTED_CLI_BASENAMES = ["opencode", "opencode-cli", "claude", "codex", "gemini"] as const

/** The `plugin` subcommands that manage an install without starting a session. */
export const NESTED_CLI_PLUGIN_SUBCOMMANDS = ["add", "list", "check", "update", "remove"] as const

const CLI_SET = new Set<string>(NESTED_CLI_BASENAMES)
const PLUGIN_SUBCOMMAND_SET = new Set<string>(NESTED_CLI_PLUGIN_SUBCOMMANDS)

export type NestedCliVerdict = "allow" | "allow-management" | "allow-sandbox" | "refuse"

export interface NestedCliDecision {
  verdict: NestedCliVerdict
  /** basename of the banned executable that decided the verdict ("" for a plain allow) */
  cli: string
}

/** Split a command line into segments of unquoted tokens.  `&&` / `||` / `;` / `|` /
 *  `&` / newline end a segment; single and double quotes protect separators and
 *  whitespace.  Quote characters are not part of the token.  `>`/`<` stay inside tokens
 *  (a redirection cannot turn a non-CLI head into a CLI head). */
export function splitCommandSegments(command: string): string[][] {
  const segments: string[][] = []
  let tokens: string[] = []
  let cur = ""
  let quote: '"' | "'" | null = null
  let hasToken = false
  const pushToken = (): void => {
    if (hasToken) {
      tokens.push(cur)
      cur = ""
      hasToken = false
    }
  }
  const pushSegment = (): void => {
    pushToken()
    if (tokens.length) segments.push(tokens)
    tokens = []
  }
  for (let i = 0; i < command.length; i++) {
    const ch = command[i]
    if (quote) {
      if (ch === quote) quote = null
      else cur += ch
      hasToken = true
      continue
    }
    if (ch === '"' || ch === "'") {
      quote = ch
      hasToken = true
      continue
    }
    if (ch === "\n" || ch === "\r" || ch === ";") {
      pushSegment()
      continue
    }
    if (ch === "&" || ch === "|") {
      if (command[i + 1] === ch) i++
      pushSegment()
      continue
    }
    if (/\s/.test(ch)) {
      pushToken()
      continue
    }
    cur += ch
    hasToken = true
  }
  pushSegment()
  return segments
}

/** The executable name of a token: quotes stripped, path stripped, lower-cased, and a
 *  Windows executable suffix removed (`.exe` / `.cmd` / `.bat` name the same program). */
function executableNameOf(token: string): string {
  const unquoted = token.trim().replace(/^["']+/, "").replace(/["']+$/, "")
  const parts = unquoted.split(/[\\/]/)
  const base = (parts[parts.length - 1] ?? "").toLowerCase()
  for (const suffix of [".exe", ".cmd", ".bat"] as const) {
    if (base.endsWith(suffix)) return base.slice(0, -suffix.length)
  }
  return base
}

/** Skip leading `NAME=value` environment assignments (POSIX spelling) so
 *  `FOO=1 opencode run` cannot hide the executable behind an assignment. */
function stripAssignments(tokens: string[]): string[] {
  let i = 0
  while (i < tokens.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(tokens[i])) i++
  return tokens.slice(i)
}

/** The documented sandbox boot: the SAME CLI invocation carries `--standalone` and
 *  `--model nope/nope` (or `--model=nope/nope`).  Anything less is not the documented
 *  route and does not qualify. */
function isSandboxBoot(args: string[]): boolean {
  let standalone = false
  let model = false
  for (let i = 0; i < args.length; i++) {
    const a = args[i]
    if (a === "--standalone") standalone = true
    else if (a === "--model" && (args[i + 1] ?? "").trim() === "nope/nope") model = true
    else if (a.startsWith("--model=") && a.slice("--model=".length).trim() === "nope/nope") model = true
  }
  return standalone && model
}

/**
 * Classify ONE command line.  Pure and total: any input shape answers a verdict, and
 * the decision never reads an environment or the filesystem.  A refused segment wins
 * over an allowed one (`opencode plugin list && opencode run` is a refusal), because
 * the caller asked about the COMMAND, not about its politest segment.
 */
export function classifyNestedCliCommand(command: unknown): NestedCliDecision {
  const text = typeof command === "string" ? command : ""
  if (!text.trim()) return { verdict: "allow", cli: "" }
  let bannedSeen = ""
  let refusedCli = ""
  let management = false
  let sandbox = false

  const visit = (tokens: string[]): void => {
    const head = stripAssignments(tokens)
    if (!head.length) return
    // `cmd /c …` / `cmd.exe /c …`: the wrapper is not the executable the user means.
    // A quoted WHOLE tail (`cmd /c "opencode run"`) arrives as one token and is
    // re-split, because otherwise quoting the command would be a bypass.
    if (executableNameOf(head[0]) === "cmd" && (head[1] ?? "").toLowerCase() === "/c") {
      const rest = head.slice(2)
      if (rest.length === 1 && /\s/.test(rest[0])) {
        for (const inner of splitCommandSegments(rest[0])) visit(inner)
        return
      }
      visit(rest)
      return
    }
    const name = executableNameOf(head[0])
    if (!CLI_SET.has(name)) return
    if (!bannedSeen) bannedSeen = name
    const args = head.slice(1)
    if (args[0]?.toLowerCase() === "plugin" && PLUGIN_SUBCOMMAND_SET.has((args[1] ?? "").toLowerCase())) {
      management = true
      return
    }
    if (isSandboxBoot(args)) {
      sandbox = true
      return
    }
    if (!refusedCli) refusedCli = name
  }

  for (const segment of splitCommandSegments(text)) visit(segment)
  if (refusedCli) return { verdict: "refuse", cli: refusedCli }
  if (management) return { verdict: "allow-management", cli: bannedSeen }
  if (sandbox) return { verdict: "allow-sandbox", cli: bannedSeen }
  return { verdict: "allow", cli: "" }
}

export interface ShellCliRow {
  event: "refused"
  agent: string
  /** executable basename only — never the command line (R6 binds a diagnostic) */
  cli: string
}

export interface ShellCliGuardReport {
  /** every shell creation this guard examined on an `ours` session — the liveness
   *  signal: 0 means "nothing to judge", never "nothing was refused" */
  seen: number
  refused: number
  allowedManagement: number
  allowedSandbox: number
  foreignSkipped: number
  unknownSkipped: number
  noAgentSkipped: number
  /** analysis threw and the call was let through (fail-open, counted) */
  threw: number
  disabled: boolean
  /** "ok" = hook registered; "missing" = no ctx.shell.hook; "register-failed" =
   *  the host refused the registration; "off" = `nestedCliGuard: "off"` (user exit) */
  seam: "ok" | "missing" | "register-failed" | "off"
  rows: number
  rowFailed: number
}

export interface ShellCliGuard {
  registrations: V2Registration[]
  report: ShellCliGuardReport
  /** Exported so a test can drive the hook body without a live host. */
  fire: (event: unknown) => void
}

/** The sentence the model reads on a refusal: who, which executable, why, and both
 *  exits.  No environment variable and no command line is printed (R6 binds it). */
export function shellCliRefusal(agent: string, cli: string): string {
  return (
    `${agent} 在会话内调用了 CLI（首个可执行程序 basename = ${cli}），我在宿主 shell 创建（create.before）这一步拦下了。` +
    `为什么：在会话内跑真实模型回合 / 嵌套 CLI 会把回合写进用户的会话列表、污染用户自己的工作区，这条规则现在由运行时拒绝执行，不再是提示词建议。` +
    `出口两条：① 管理本包只用管理命令——opencode plugin add|list|check|update|remove（例如 opencode plugin update "@te-river/opencode-team-mode@latest"，list 可带 --builtin）；` +
    `② 验证本包只需要文档化的零 token 沙箱 boot——同一条命令同时带 --standalone 与 --model nope/nope（也接受 --model=nope/nope）。` +
    `其余 opencode / opencode-cli / claude / codex / gemini 调用一律拒绝；不要换写法重试同一调用，需要真实回合就请用户在自己的终端里执行。`
  )
}

/** The `v2-surface` / `v2-shutdown` sentence: seam state first, then counts — a zero is
 *  never left to be read as "we blocked nothing". */
export function shellCliGuardSummary(r: ShellCliGuardReport): string {
  if (r.disabled) {
    return `nestedCliGuard=off：会话内 CLI 拦截未注册（这是用户配置的出口，不是钩子故障，也不是「没调用」或「已拦截」；管理命令与沙箱 boot 的判定随之不存在）`
  }
  if (r.seam === "missing") {
    return `ctx.shell.hook("create.before") 不存在：会话内 CLI 拦截装不上，opencode / opencode-cli / claude / codex / gemini 仍可能在会话内启动（这是宿主缝事实，不是「拦住了 0 次」）`
  }
  if (r.seam === "register-failed") {
    return `ctx.shell.hook("create.before") 注册失败：会话内 CLI 拦截未生效（同名事实要当故障报，不要读成「拦住了 0 次」）`
  }
  if (!r.seen) {
    return (
      `会话内 CLI 拦截已注册，本进程 0 次观测到 Team 会话的 shell 创建：` +
      `这一格是「没有输入可判定」，既不是「没有会话内 CLI 调用」，也不是「拦住了 0 次」——` +
      `本层没有第二个 seam 能证明宿主仍会触发 create.before` +
      `（非 Team 跳过 ${r.foreignSkipped} · 角色未知 ${r.unknownSkipped} · 无名跳过 ${r.noAgentSkipped} · 分析抛异常放行 ${r.threw}）`
    )
  }
  const rows = r.rowFailed ? ` · ⚠ ${r.rowFailed} 行没写进轨迹（「没记下来」不是「没发生」）` : r.rows ? ` · 轨迹行 ${r.rows}` : ""
  return (
    `会话内 CLI 拦截：观测 Team 会话 shell 创建 ${r.seen} 次 · 拒绝 ${r.refused} · ` +
    `管理命令放行 ${r.allowedManagement} · 沙箱 boot 放行 ${r.allowedSandbox} · ` +
    `其余非 CLI 放行 ${Math.max(0, r.seen - r.refused - r.allowedManagement - r.allowedSandbox)}${rows} · ` +
    `非 Team 跳过 ${r.foreignSkipped} · 角色未知跳过 ${r.unknownSkipped} · 无名跳过 ${r.noAgentSkipped} · 分析抛异常放行 ${r.threw}`
  )
}

export function applyV2ShellCliGuard(
  ctx: unknown,
  opts: {
    scope?: TeamScope
    /** Immediate, unthrottled trajectory sink (v2.ts wires it to the run store). */
    onRow?: (row: ShellCliRow) => void
    /** `false` when `nestedCliGuard` resolves to `off`: register NOTHING — the user's
     *  opt-out, never a seam failure. */
    enabled?: boolean
  } = {},
): ShellCliGuard {
  const report: ShellCliGuardReport = {
    seen: 0,
    refused: 0,
    allowedManagement: 0,
    allowedSandbox: 0,
    foreignSkipped: 0,
    unknownSkipped: 0,
    noAgentSkipped: 0,
    threw: 0,
    disabled: false,
    seam: "missing",
    rows: 0,
    rowFailed: 0,
  }
  const registrations: V2Registration[] = []

  const writeRow = (row: ShellCliRow): void => {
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
    report.disabled = true
    report.seam = "off"
    return { registrations, report, fire: () => {} }
  }

  const fire = (raw: unknown): void => {
    let refuse: { agent: string; cli: string } | null = null
    try {
      const event = raw as { command?: unknown; agent?: unknown; sessionID?: unknown; sessionId?: unknown } | null
      const sessionID =
        typeof event?.sessionID === "string" && event.sessionID
          ? event.sessionID
          : typeof event?.sessionId === "string"
            ? event.sessionId
            : ""
      const decision = classifyNestedCliCommand(event?.command)
      // Scope first, exactly as every other writer: a build/plan session is the user's
      // own business, and a call we cannot attribute is left alone too (`unknown ≠ ours`).
      if (opts.scope) {
        const verdict = opts.scope.count(opts.scope.decide({ agent: event?.agent, sessionID }))
        if (verdict === "unknown") {
          report.unknownSkipped++
          return
        }
        if (verdict === "foreign") {
          report.foreignSkipped++
          return
        }
      }
      report.seen++
      if (decision.verdict === "allow-management") {
        report.allowedManagement++
        return
      }
      if (decision.verdict === "allow-sandbox") {
        report.allowedSandbox++
        return
      }
      if (decision.verdict !== "refuse") return
      const rawAgent = normalizeAgentName(event?.agent)
      const agent =
        rawAgent ||
        (opts.scope && typeof opts.scope.agentOf === "function" && sessionID
          ? normalizeAgentName(opts.scope.agentOf(sessionID))
          : "")
      if (!agent) {
        // With no role there is no name for the row and no answer to "whose session is
        // this" — counted, never guessed at (a guessed refusal lands on the wrong role).
        report.noAgentSkipped++
        return
      }
      refuse = { agent, cli: decision.cli }
    } catch {
      report.threw++
      return
    }
    // The throw is OUTSIDE the try: an intentional refusal must not be swallowed by the
    // fail-open path, and an accidental one must not be counted as a refusal.
    if (refuse) {
      report.refused++
      writeRow({ event: "refused", agent: refuse.agent, cli: refuse.cli })
      throw new Error(shellCliRefusal(refuse.agent, refuse.cli))
    }
  }

  const shellDomain = (ctx as { shell?: { hook?: unknown } } | null | undefined)?.shell
  if (typeof shellDomain?.hook !== "function") {
    report.seam = "missing"
    return { registrations, report, fire }
  }
  try {
    const hook = shellDomain.hook as (name: string, cb: (e: unknown) => void) => Promise<V2Registration>
    const reg = hook("create.before", fire)
    registrations.push({
      dispose: async () => {
        try {
          await (reg as Promise<V2Registration>).then?.((r) => r?.dispose?.())
        } catch {
          /* a host that already tore down its registry has nothing left to free */
        }
      },
    })
    // Registration is a WRITE, not an arrival: an async rejection from the host is
    // turned into a reportable seam state instead of an unhandled rejection.
    try {
      void Promise.resolve(reg).catch(() => {
        report.seam = "register-failed"
      })
    } catch {
      /* a non-thenable registration object is still a registration the host handed back */
    }
    report.seam = "ok"
  } catch {
    report.seam = "register-failed"
  }

  return { registrations, report, fire }
}
