/**
 * computeruse MCP auto-update (`mcpAuto`) — the plugin-side half of the upgrade
 * story the installer started (`scripts/install.ps1` pins a wheel, verifies its
 * sha256, runs `--selftest`, then writes `mcp.computeruse`).
 *
 * Measured facts this module is written against (2.7.0 sandbox, 2027-01-01):
 *  - `ctx.mcp` = `{list, transform, reload}`: `list()` → `{location, data:[{name,
 *    status:{status}}]}`; `transform(cb)` → Promise, the callback runs AFTER
 *    setup returns and EVERY `reload()` replays the registered callbacks;
 *    `reload()` → Promise.
 *  - the editor inside `transform` carries `{list, get, set, update, remove}`;
 *    `set` + `get` are the reliable pair — `update(name, fn)` was measured NOT
 *    to take effect, so nothing here calls it.
 *  - `set` + `reload()` repoints a local MCP: measured — the old process exited;
 *    the new process taking over is NOT verified on a real host.
 *
 * Flow: register ONE transform callback; the check runs inside its FIRST
 * invocation (the host applies transforms after setup returns), and the
 * once-per-process guard makes every replay a no-op — so nothing here is ever
 * awaited from `setup()`, and a replay can never loop through `reload()`.
 *
 * Trust anchor: the GitHub Release asset `digest` (sha256) — a download that
 * does not match it installs nothing.  Every failure face KEEPS the current
 * entry (fail-closed toward the version known to work), and every skip,
 * fallback and inference has a name in the trajectory row (`event: "mcp_auto"`).
 *
 * Boundaries, stated: this does not replace the installer (the installer owns
 * the pinned wheel hash and the config write); it keeps an installed MCP from
 * drifting behind the latest release.  `uv` missing, a selftest failure, a hash
 * mismatch or any unexpected throw all leave the running entry untouched.
 */

import { createHash } from "node:crypto"
import { spawn } from "node:child_process"
import * as fs from "node:fs"
import * as https from "node:https"
import * as os from "node:os"
import * as path from "node:path"

import { rmForceSafe } from "../fs-safe.js"
import type { TmConfig } from "../tm/config.js"
import type { MCPEditor, MCPContext, V2Context } from "./v2-types.js"

const REPO = "Te-River/Opencode-TeamMode"
const TAG_PREFIX = "computeruse-v"
const WHEEL_NAME = (ver: string): string => `computeruse_mcp-${ver}-py3-none-any.whl`
const NET_TIMEOUT_MS = 15_000
const INSTALL_TIMEOUT_MS = 300_000
const SELFTEST_TIMEOUT_MS = 120_000
/** How much of a failed child's stdout/stderr TAIL rides the reject message —
 *  the evidence a trajectory row can show when `uv tool install` exits != 0. */
const OUTPUT_TAIL_CHARS = 400
// Anonymous (no credentials anywhere); GitHub's API requires a User-Agent, so
// this is the minimum honest header set.
const USER_AGENT = "opencode-team-mode"

export interface McpAutoDeps {
  /** GET one URL and parse JSON (default: node `https`, 15 s, anonymous). */
  fetchJson?: (url: string, timeoutMs: number) => Promise<unknown>
  /** Download the wheel into `destDir`; resolves the written path. */
  downloadWheel?: (url: string, destDir: string) => Promise<string>
  /** `uv tool install --force` into `<releases>/<ver>` with UV_TOOL_DIR/UV_TOOL_BIN_DIR set. */
  installWheel?: (wheelPath: string, verDir: string) => Promise<void>
  /** `<exe> --selftest` must exit 0. */
  runSelftest?: (exePath: string) => Promise<void>
  /** Clock seam (temp-dir naming). */
  now?: () => number
  /** Trajectory sink (v2.ts wires appendTrajectory). */
  onEvent?: (row: McpAutoRow) => void
}

export interface McpAutoRow {
  event: "mcp_auto"
  server: string
  /** Highest `computeruse-v` tag found ("", when none / network face failed). */
  found_remote: string
  /** Highest local releases version with a runnable exe; when the scan finds
   *  none, the version the entry's own command path names ("" if neither). */
  found_local: string
  switched: boolean
  /** `mcp.reload()` threw AFTER the config was written: the running process
   *  still holds the old exe until a restart.  The no-seam face does NOT set
   *  this — it is named in `error` instead. */
  reload_failed?: boolean
  reason: string
  hash_ok: boolean
  threw: boolean
  target_version: string
  from_version: string
  to_version: string
  /** Short diagnostic when a cause threw (message only — R6 binds diagnostics). */
  error?: string
}

/** Once-per-process: the host reloads plugins in-process, and a reload must not
 *  re-run the whole network check.  A replayed transform callback checks this
 *  flag first, so it can never loop through `reload()`. */
let processChecked = false
/** The row the process-level check produced — a replayed callback (or a second
 *  registration whose callback runs after the first check settled) settles its
 *  own promise with it instead of hanging, and never re-emits it. */
let processRow: McpAutoRow | null = null

/** Test seam: the guard is per-process, so a suite calling this module
 *  repeatedly needs each call to run its own check. */
export function resetMcpAutoGuard(): void {
  processChecked = false
  processRow = null
}

// ---------- pure helpers (exported for the suite) ----------

function parseSemver(v: string): [number, number, number] {
  const m = /^(\d+)\.(\d+)\.(\d+)/.exec(String(v ?? "").trim())
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : [0, 0, 0]
}

/** `x.y.z` compare; a missing version sorts below every real one. */
export function compareSemver(a: string, b: string): number {
  const pa = parseSemver(a)
  const pb = parseSemver(b)
  for (let i = 0; i < 3; i++) {
    if (pa[i] !== pb[i]) return pa[i] > pb[i] ? 1 : -1
  }
  return 0
}

/** Precedence: config > env > platform default.  The env face is the installer's
 *  OWN knob (`TEAMMODE_CU_RELEASE_DIR`, scripts/install.ps1 CU-ReleasesRoot) —
 *  the same variable, so a sandboxed install and the plugin's check can never
 *  disagree about where the releases live. */
export function resolveReleasesDir(raw: string, platform: NodeJS.Platform = process.platform): string {
  const v = String(raw ?? "").trim()
  if (v) return path.isAbsolute(v) ? v : path.resolve(v)
  const env = String(process.env.TEAMMODE_CU_RELEASE_DIR ?? "").trim()
  if (env) return path.isAbsolute(env) ? env : path.resolve(env)
  if (platform === "win32") {
    const localAppData = process.env.LOCALAPPDATA?.trim() || path.join(os.homedir(), "AppData", "Local")
    return path.join(localAppData, "te-river", "computeruse", "releases")
  }
  const xdg = process.env.XDG_DATA_HOME?.trim()
  return path.join(xdg || path.join(os.homedir(), ".local", "share"), "te-river", "computeruse", "releases")
}

/** The three exe spellings both installers try (scripts/install.ps1 CU-FindExe /
 *  scripts/install.sh cu_find_exe — the same candidate set on every platform). */
const EXE_RELATIVES = ["Scripts/computeruse.exe", "bin/computeruse", "Scripts/computeruse"]

/** Mirrors the installer's CU-FindExe SCAN: children first (uv names the venv
 *  after the distribution — measured `computeruse-mcp` — and the version dir
 *  itself only ever holds uv's shim), then the version dir, three spellings each.
 *  A hardcoded single spelling is what let a local install go unseen and made
 *  every boot re-download; null = nothing runnable inside, not a local. */
export function findExeInVersionDir(verDir: string): string | null {
  let tops: string[]
  try {
    const children = fs
      .readdirSync(verDir, { withFileTypes: true })
      .filter((e) => e.isDirectory())
      .map((e) => path.join(verDir, e.name))
    tops = [...children, verDir]
  } catch {
    return null
  }
  for (const top of tops) {
    for (const rel of EXE_RELATIVES) {
      const cand = path.join(top, rel)
      if (fs.existsSync(cand)) return cand
    }
  }
  return null
}

/** The version a current `command` path points at, read out of the releases
 *  layout — "" when it points nowhere near it (an honest empty, not a guess). */
export function versionFromCommand(command0: unknown, releasesDir: string): string {
  if (typeof command0 !== "string" || !command0) return ""
  const rel = path.relative(releasesDir, command0)
  if (!rel || rel.startsWith("..") || path.isAbsolute(rel)) return ""
  const seg = rel.split(path.sep)[0]
  return /^\d+\.\d+\.\d+$/.test(seg) ? seg : ""
}

function samePath(a: string, b: string): boolean {
  if (a === b) return true
  try {
    const ra = path.resolve(a)
    const rb = path.resolve(b)
    return process.platform === "win32" ? ra.toLowerCase() === rb.toLowerCase() : ra === rb
  } catch {
    return false
  }
}

function errMessage(err: unknown): string {
  const msg = err instanceof Error ? err.message : String(err)
  // 1200, not 200: the install-failure message now carries a ~400-char
  // stdout/stderr tail plus the uv provenance, and cutting that away is the
  // diagnosis this change exists to keep (tm_stats renders error verbatim).
  return msg.length > 1200 ? `${msg.slice(0, 1199)}…` : msg
}

function digestHex(digest: string): string {
  const m = /^sha256:([0-9a-fA-F]{64})$/.exec(String(digest ?? "").trim())
  return m ? m[1].toLowerCase() : ""
}

// ---------- local scan ----------

/** Highest version dir whose exe the CU-FindExe scan finds; a version dir
 *  without a runnable exe is not a local.  null = dir exists but nothing valid
 *  is inside. */
function scanLocalReleases(releasesDir: string): { version: string; exePath: string } | null {
  let entries: string[]
  try {
    entries = fs.readdirSync(releasesDir)
  } catch {
    return null
  }
  let best: { version: string; exePath: string } | null = null
  for (const name of entries) {
    if (!/^\d+\.\d+\.\d+$/.test(name)) continue
    const exe = findExeInVersionDir(path.join(releasesDir, name))
    if (!exe) continue
    if (!best || compareSemver(name, best.version) > 0) best = { version: name, exePath: exe }
  }
  return best
}

// ---------- remote query ----------

interface RemoteRelease {
  version: string
  digest: string
  downloadUrl: string
}

/** Highest `computeruse-v` release, then that release's wheel asset.  The
 *  releases list is newest-first AND carries the assets, so ONE request answers
 *  both questions — the old tags-first route needed two and could miss the
 *  highest tag past the first page of `per_page=100`.  The pick is the semver
 *  MAX over the whole list, never the list position.  null = the network worked
 *  but there is nothing usable (no matching release, or no wheel). */
async function queryRemote(fetchJson: (url: string, timeoutMs: number) => Promise<unknown>): Promise<RemoteRelease | null> {
  const releases = await fetchJson(`https://api.github.com/repos/${REPO}/releases?per_page=100`, NET_TIMEOUT_MS)
  const list = Array.isArray(releases) ? (releases as unknown[]) : []
  let best: { version: string; release: Record<string, unknown> } | null = null
  for (const r of list) {
    const rel = r as { tag_name?: unknown }
    const tag = String(rel?.tag_name ?? "")
    if (!tag.startsWith(TAG_PREFIX)) continue
    const ver = tag.slice(TAG_PREFIX.length)
    if (!/^\d+\.\d+\.\d+$/.test(ver)) continue
    if (!best || compareSemver(ver, best.version) > 0) best = { version: ver, release: r as Record<string, unknown> }
  }
  if (!best) return null
  const assets = Array.isArray(best.release.assets) ? (best.release.assets as unknown[]) : []
  for (const a of assets) {
    const asset = a as { name?: unknown; digest?: unknown; browser_download_url?: unknown }
    if (String(asset?.name ?? "") === WHEEL_NAME(best.version)) {
      return { version: best.version, digest: String(asset?.digest ?? ""), downloadUrl: String(asset?.browser_download_url ?? "") }
    }
  }
  return null
}

// ---------- default transports (node built-ins only — no new dependency) ----------

function redirectTarget(from: string, location: string): string {
  try {
    return new URL(location, from).toString()
  } catch {
    return location
  }
}

function defaultFetchJson(url: string, timeoutMs: number, depth = 0): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const req = https.get(
      url,
      { headers: { "User-Agent": USER_AGENT, Accept: "application/vnd.github+json" } },
      (res) => {
        const status = res.statusCode ?? 0
        if (status >= 300 && status < 400 && res.headers.location) {
          res.resume()
          // The same ceiling downloadWheel enforces — a redirect loop must not
          // recurse forever in a process that runs for days.
          if (depth >= 5) {
            reject(new Error("too many redirects"))
            return
          }
          defaultFetchJson(redirectTarget(url, res.headers.location), timeoutMs, depth + 1).then(resolve, reject)
          return
        }
        if (status < 200 || status >= 300) {
          res.resume()
          reject(new Error(`HTTP ${status}`))
          return
        }
        const chunks: Buffer[] = []
        res.on("data", (c: Buffer) => chunks.push(c))
        res.on("end", () => {
          try {
            resolve(JSON.parse(Buffer.concat(chunks).toString("utf8")))
          } catch (e) {
            reject(e instanceof Error ? e : new Error(String(e)))
          }
        })
        res.on("error", reject)
      },
    )
    req.setTimeout(timeoutMs, () => req.destroy(new Error(`timeout after ${timeoutMs}ms`)))
    req.on("error", reject)
  })
}

function defaultDownloadWheel(url: string, destDir: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const get = (target: string, depth: number): void => {
      const req = https.get(target, { headers: { "User-Agent": USER_AGENT } }, (res) => {
        const status = res.statusCode ?? 0
        if (status >= 300 && status < 400 && res.headers.location) {
          res.resume()
          if (depth >= 5) {
            reject(new Error("too many redirects"))
            return
          }
          get(redirectTarget(target, res.headers.location), depth + 1)
          return
        }
        if (status < 200 || status >= 300) {
          res.resume()
          reject(new Error(`HTTP ${status}`))
          return
        }
        let name = ""
        try {
          name = path.basename(new URL(target).pathname)
        } catch {
          name = ""
        }
        const file = path.join(destDir, name || "computeruse-mcp.whl")
        const out = fs.createWriteStream(file)
        res.pipe(out)
        out.on("finish", () => resolve(file))
        // A mid-stream error must CLOSE the file handle before the reject
        // propagates: on Windows rmForceSafe cannot delete a directory holding
        // an open file, and the caller's cleanup is exactly that delete.
        out.on("error", (err: Error) => {
          out.destroy()
          reject(err)
        })
        res.on("error", (err: Error) => {
          out.destroy()
          reject(err)
        })
      })
      req.setTimeout(NET_TIMEOUT_MS, () => req.destroy(new Error(`timeout after ${NET_TIMEOUT_MS}ms`)))
      req.on("error", reject)
    }
    get(url, 0)
  })
}

function sha256OfFile(p: string): string {
  const h = createHash("sha256")
  const fd = fs.openSync(p, "r")
  try {
    const buf = Buffer.alloc(64 * 1024)
    let bytesRead = 0
    while ((bytesRead = fs.readSync(fd, buf, 0, buf.length, null)) > 0) h.update(buf.subarray(0, bytesRead))
  } finally {
    fs.closeSync(fd)
  }
  return h.digest("hex")
}

/** Spawn with stdout/stderr piped: the TAIL of both streams travels with the
 *  failure, because two live `mcp_auto` rows answered `uv exited 2` with no
 *  evidence and the root cause stayed unknown — the row has to be able to say
 *  WHY.  Accumulation keeps only the last OUTPUT_TAIL_CHARS, so a chatty child
 *  cannot grow this process's memory. */
export function runProcess(cmd: string, args: string[], opts: { env?: NodeJS.ProcessEnv; timeoutMs: number }): Promise<{ stdout: string; stderr: string }> {
  return new Promise((resolve, reject) => {
    const child = spawn(cmd, args, { env: opts.env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] })
    let out = ""
    let errOut = ""
    child.stdout?.on("data", (chunk) => {
      out = (out + chunk.toString()).slice(-OUTPUT_TAIL_CHARS)
    })
    child.stderr?.on("data", (chunk) => {
      errOut = (errOut + chunk.toString()).slice(-OUTPUT_TAIL_CHARS)
    })
    const failTail = (): string => {
      const parts: string[] = []
      if (errOut.trim()) parts.push(`stderr: ${errOut.trim()}`)
      if (out.trim()) parts.push(`stdout: ${out.trim()}`)
      return parts.length ? ` | ${parts.join(" | ")}` : ""
    }
    const timer = setTimeout(() => {
      child.kill()
      reject(new Error(`${cmd} timed out after ${opts.timeoutMs}ms${failTail()}`))
    }, opts.timeoutMs)
    child.on("error", (err) => {
      clearTimeout(timer)
      reject(err)
    })
    child.on("close", (code) => {
      clearTimeout(timer)
      if (code === 0) resolve({ stdout: out, stderr: errOut })
      else reject(new Error(`${cmd} exited ${code ?? "null"}${failTail()}`))
    })
  })
}

/** Where the `uv` this process spawns actually resolves from — the same PATH
 *  walk spawn itself applies (win32 checks PATHEXT spellings).  "?" when PATH
 *  names nothing: the failure line then says so instead of guessing. */
export function resolveUvPath(): string {
  const exts = process.platform === "win32" ? [...(process.env.PATHEXT ?? ".EXE;.CMD;.BAT;.COM").split(";"), ""] : [""]
  for (const dir of (process.env.PATH ?? "").split(path.delimiter)) {
    if (!dir) continue
    for (const ext of exts) {
      const cand = path.join(dir, `uv${ext}`)
      try {
        if (fs.statSync(cand).isFile()) return cand
      } catch {
        /* keep walking PATH — one miss is not an answer */
      }
    }
  }
  return "?"
}

/** The installer's own recipe (scripts/install.ps1): UV_TOOL_DIR + UV_TOOL_BIN_DIR
 *  pinned to the version dir, then `uv tool install --force <wheel>`.  A uv that
 *  cannot even print its version is `uv-missing` — the entry stays.  A FAILED
 *  install also names where uv resolved from and which version it is: two live
 *  rows said `uv exited 2` and nothing else, which could not be diagnosed. */
export async function defaultInstallWheel(wheelPath: string, verDir: string, opts: { run?: typeof runProcess } = {}): Promise<void> {
  // The runner seam exists so the suite can exercise THIS function's failure
  // path (the uv provenance suffix) without a real uv on PATH; the default is
  // runProcess, so production behaviour is byte-identical.
  const run = opts.run ?? runProcess
  let uvVersion = "?"
  try {
    const probe = await run("uv", ["--version"], { timeoutMs: 10_000 })
    uvVersion = probe.stdout.trim().split(/\r?\n/, 1)[0] || "?"
  } catch (err) {
    throw Object.assign(new Error(`uv not usable: ${errMessage(err)}`), { code: "uv-missing" })
  }
  fs.mkdirSync(verDir, { recursive: true })
  try {
    await run("uv", ["tool", "install", "--force", wheelPath], {
      env: { ...process.env, UV_TOOL_DIR: verDir, UV_TOOL_BIN_DIR: path.join(verDir, "bin") },
      timeoutMs: INSTALL_TIMEOUT_MS,
    })
  } catch (err) {
    throw Object.assign(new Error(`${errMessage(err)} | uv=${resolveUvPath()} (${uvVersion})`), { code: (err as { code?: string }).code })
  }
}

async function defaultRunSelftest(exePath: string): Promise<void> {
  await runProcess(exePath, ["--selftest"], { timeoutMs: SELFTEST_TIMEOUT_MS })
}

// ---------- the check ----------

interface CheckOpts {
  serverName: string
  releasesDir: string
  fetchJson: (url: string, timeoutMs: number) => Promise<unknown>
  downloadWheel: (url: string, destDir: string) => Promise<string>
  installWheel: (wheelPath: string, verDir: string) => Promise<void>
  runSelftest: (exePath: string) => Promise<void>
  now: () => number
}

async function runCheck(editor: MCPEditor, mcp: MCPContext, o: CheckOpts): Promise<McpAutoRow> {
  const baseRow = (reason: string, over: Omit<Partial<McpAutoRow>, "reason" | "event"> = {}): McpAutoRow => ({
    event: "mcp_auto",
    server: o.serverName,
    found_remote: "",
    found_local: "",
    switched: false,
    hash_ok: false,
    threw: false,
    target_version: "",
    from_version: "",
    to_version: "",
    ...over,
    reason,
  })

  const rawEntry = typeof editor.get === "function" ? await editor.get(o.serverName) : undefined
  if (!rawEntry || typeof rawEntry !== "object") return baseRow("entry-missing")
  if (typeof editor.set !== "function") return baseRow("no-editor", { error: "the transform editor has no set — nothing can be switched" })
  const entry = rawEntry as Record<string, unknown>
  const commandArr = Array.isArray(entry.command) ? entry.command : []
  const currentExe = typeof commandArr[0] === "string" ? (commandArr[0] as string) : ""
  const fromVersion = versionFromCommand(currentExe, o.releasesDir)

  if (!fs.existsSync(o.releasesDir)) return baseRow("no-releases-dir", { from_version: fromVersion })
  const local = scanLocalReleases(o.releasesDir)
  // A scan that misses must not blind the version the entry itself runs from:
  // the entry's own command path is evidence this process can always read, and
  // an empty found_local used to make EVERY remote version "strictly newer" —
  // a full re-download on every boot.
  const foundLocal = local?.version || fromVersion

  let remote: RemoteRelease | null = null
  let networkFailed = false
  try {
    remote = await queryRemote(o.fetchJson)
  } catch {
    networkFailed = true
  }
  const foundRemote = remote?.version ?? ""
  const rowBase: Pick<McpAutoRow, "found_remote" | "found_local" | "from_version"> = {
    found_remote: foundRemote,
    found_local: foundLocal,
    from_version: fromVersion,
  }

  // ---- update branch: the remote tag is strictly newer than the local latest ----
  if (remote && compareSemver(remote.version, foundLocal) > 0) {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), `tm-mcp-auto-${o.now()}-`))
    let wheelPath = ""
    try {
      wheelPath = await o.downloadWheel(remote.downloadUrl, tmpDir)
    } catch (err) {
      // A network face that failed AFTER the tag query still means "target =
      // local latest" — fall through to the local branch with the reason named.
      rmForceSafe(tmpDir, { recursive: true })
      networkFailed = true
    }
    if (!networkFailed && wheelPath) {
      const expected = digestHex(remote.digest)
      const actual = sha256OfFile(wheelPath)
      if (!expected || actual !== expected) {
        rmForceSafe(tmpDir, { recursive: true })
        return baseRow("hash-mismatch", {
          ...rowBase,
          target_version: remote.version,
          error: expected ? "sha256 does not match the release digest" : "the release asset carries no usable digest",
        })
      }
      const verDir = path.join(o.releasesDir, remote.version)
      try {
        await o.installWheel(wheelPath, verDir)
      } catch (err) {
        rmForceSafe(tmpDir, { recursive: true })
        const code = (err as { code?: string }).code
        return baseRow(code === "uv-missing" ? "uv-missing" : "install-failed", { ...rowBase, target_version: remote.version, error: errMessage(err) })
      }
      const newExe = findExeInVersionDir(verDir)
      if (!newExe) {
        rmForceSafe(tmpDir, { recursive: true })
        return baseRow("install-failed", { ...rowBase, target_version: remote.version, error: "the CU-FindExe scan found no runnable exe in the new version dir" })
      }
      try {
        await o.runSelftest(newExe)
      } catch (err) {
        rmForceSafe(tmpDir, { recursive: true })
        return baseRow("selftest-failed", { ...rowBase, target_version: remote.version, error: errMessage(err) })
      }
      rmForceSafe(tmpDir, { recursive: true })
      // The entry's own arguments ride along — only the exe (element 0) is repointed.
      await editor.set(o.serverName, { ...entry, command: [newExe, ...commandArr.slice(1)] })
      if (typeof mcp.reload !== "function") {
        return baseRow("updated", {
          ...rowBase,
          switched: true,
          hash_ok: true,
          target_version: remote.version,
          to_version: remote.version,
          error: "host has no mcp.reload seam — config written, restart still pending",
        })
      }
      try {
        await mcp.reload()
      } catch (err) {
        // The config write SUCCEEDED — the next boot self-heals.  Reporting the
        // whole check as failed would understate what changed.
        return baseRow("updated", {
          ...rowBase,
          switched: true,
          hash_ok: true,
          reload_failed: true,
          target_version: remote.version,
          to_version: remote.version,
          error: `reload failed after config write: ${errMessage(err)}`,
        })
      }
      return baseRow("updated", { ...rowBase, switched: true, hash_ok: true, target_version: remote.version, to_version: remote.version })
    }
  }

  // ---- target = local latest (no remote, remote == local, or a network face failed) ----
  if (!local) {
    if (!foundLocal) return baseRow(networkFailed ? "network-unavailable" : "no-target", { ...rowBase })
    // The entry already runs from the local latest (version from its own path) —
    // there is nothing to repoint to.
    return baseRow("up-to-date", { ...rowBase, target_version: foundLocal })
  }
  if (currentExe && samePath(currentExe, local.exePath)) {
    return baseRow("up-to-date", { ...rowBase, target_version: foundLocal })
  }
  await editor.set(o.serverName, { ...entry, command: [local.exePath, ...commandArr.slice(1)] })
  if (typeof mcp.reload !== "function") {
    return baseRow(networkFailed ? "network-unavailable" : "repointed", {
      ...rowBase,
      switched: true,
      target_version: foundLocal,
      to_version: foundLocal,
      error: "host has no mcp.reload seam — config written, restart still pending",
    })
  }
  try {
    await mcp.reload()
  } catch (err) {
    // The config write SUCCEEDED — the next boot self-heals (same face as the
    // update branch above).
    return baseRow(networkFailed ? "network-unavailable" : "repointed", {
      ...rowBase,
      switched: true,
      reload_failed: true,
      target_version: foundLocal,
      to_version: foundLocal,
      error: `reload failed after config write: ${errMessage(err)}`,
    })
  }
  return baseRow(networkFailed ? "network-unavailable" : "repointed", { ...rowBase, switched: true, target_version: foundLocal, to_version: foundLocal })
}

// ---------- the entry point ----------

/**
 * Register the auto-update check.  Cheap preconditions answer immediately;
 * otherwise ONE transform callback is registered and the returned promise
 * resolves with the check's row when the callback first runs (after setup on
 * the real host — nothing here blocks setup).  Never throws into the host.
 */
export function applyMcpAutoUpdate(ctx: V2Context, cfg: TmConfig, deps: McpAutoDeps = {}): Promise<McpAutoRow> {
  const serverName = String(cfg?.mcpAutoServerName ?? "").trim() || "computeruse"
  const releasesDir = resolveReleasesDir(String(cfg?.mcpReleasesDir ?? ""))
  const fetchJson = deps.fetchJson ?? defaultFetchJson
  const downloadWheel = deps.downloadWheel ?? defaultDownloadWheel
  const installWheel = deps.installWheel ?? defaultInstallWheel
  const runSelftest = deps.runSelftest ?? defaultRunSelftest
  const now = deps.now ?? (() => Date.now())
  const emit = (row: McpAutoRow): void => {
    try {
      deps.onEvent?.(row)
    } catch {
      /* the trajectory is an extra, never a reason to fail the check */
    }
  }
  const baseRow = (reason: string): McpAutoRow => ({
    event: "mcp_auto",
    server: serverName,
    found_remote: "",
    found_local: "",
    switched: false,
    hash_ok: false,
    threw: false,
    target_version: "",
    from_version: "",
    to_version: "",
    reason,
  })

  if (cfg?.mcpAuto === "off") {
    const row = baseRow("disabled")
    emit(row)
    return Promise.resolve(row)
  }
  const mcp: MCPContext | undefined = ctx?.mcp
  if (!mcp || typeof mcp.transform !== "function") {
    const row = baseRow("no-ctx-mcp")
    emit(row)
    return Promise.resolve(row)
  }
  if (processChecked) {
    const row = baseRow("already-checked")
    emit(row)
    return Promise.resolve(row)
  }

  let settled = false
  let finish: (row: McpAutoRow) => void = () => {}
  const done = new Promise<McpAutoRow>((res) => {
    finish = res
  })
  const finishOnce = (row: McpAutoRow): void => {
    if (settled) return
    settled = true
    processRow = row
    emit(row)
    finish(row)
  }

  const callback = async (editor: MCPEditor): Promise<void> => {
    // A replay — or a second registration whose callback runs after the
    // process-level check already settled: settle THIS promise with the row the
    // check produced (emitted once already, so nothing is re-emitted) instead of
    // leaving it hanging.  An in-flight check has no row yet and settles itself;
    // resolving it here would hand the caller a placeholder over the real result.
    if (processChecked) {
      if (!settled && processRow) {
        settled = true
        finish(processRow)
      }
      return
    }
    processChecked = true
    if (!editor || typeof editor.get !== "function") {
      finishOnce(baseRow("no-editor"))
      return
    }
    try {
      finishOnce(
        await runCheck(editor, mcp, {
          serverName,
          releasesDir,
          fetchJson,
          downloadWheel,
          installWheel,
          runSelftest,
          now,
        }),
      )
    } catch (err) {
      finishOnce({ ...baseRow("threw"), threw: true, error: errMessage(err) })
    }
  }

  try {
    const p = mcp.transform(callback)
    if (p && typeof p.catch === "function") {
      p.catch((err: unknown) => finishOnce({ ...baseRow("threw"), threw: true, error: errMessage(err) }))
    }
  } catch (err) {
    finishOnce({ ...baseRow("threw"), threw: true, error: errMessage(err) })
  }
  return done
}
