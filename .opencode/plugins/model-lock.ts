// MODEL_LOCK_PLUGIN_V1 — mandatory project model lock runtime enforcement.
// Imports only the OpenCode plugin SDK and Node built-ins; no third-party dependencies.
// Human-maintained repository code: all agents are edit-denied under .opencode/**.
import { Plugin } from "@opencode/plugin"
import { existsSync, readFileSync, readdirSync } from "node:fs"
import { join } from "node:path"
import { spawnSync } from "node:child_process"

const MODEL_LOCK_PLUGIN_VERSION = 1
const MODEL_ID_RE = /^[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+(?:\/[A-Za-z0-9._-]+)*(?:#[A-Za-z0-9._-]+)?$/
const EXEC_KINDS = new Set(["primary", "compaction", "generate"])

type WireModel = { providerID?: string; id?: string; variant?: string }
type LockInfo = {
  model_id: string
  provider_id: string
  model: string
  variant: string
  version: number
}

function canonicalModel(model: WireModel | undefined): string {
  const provider = String(model?.providerID ?? "")
  const id = String(model?.id ?? "")
  const rawVariant = model?.variant
  const variant = rawVariant === undefined || rawVariant === null || rawVariant === ""
    ? "default"
    : String(rawVariant)
  return `${provider}/${id}#${variant}`
}

function readJson(path: string): any | null {
  try {
    if (!existsSync(path)) return null
    return JSON.parse(readFileSync(path, "utf8"))
  } catch {
    return null
  }
}

type ProjectState = { projectId: string; lock: LockInfo | null }

function loadProjects(root: string): { projects: ProjectState[]; error: string | null } {
  const base = join(root, ".autonomous", "projects")
  const activePath = join(root, ".autonomous", "ACTIVE_PROJECT")
  if (!existsSync(base)) {
    if (existsSync(activePath)) {
      return { projects: [], error: "MODEL_LOCK_UNAVAILABLE ACTIVE_PROJECT exists but .autonomous/projects is missing" }
    }
    return { projects: [], error: null }
  }
  let names: string[] = []
  try {
    names = readdirSync(base, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name)
  } catch {
    return { projects: [], error: "MODEL_LOCK_UNAVAILABLE cannot read .autonomous/projects" }
  }
  if (names.length === 0 && existsSync(activePath)) {
    return { projects: [], error: "MODEL_LOCK_UNAVAILABLE ACTIVE_PROJECT exists but .autonomous/projects is empty" }
  }
  const projects: ProjectState[] = []
  for (const projectId of names) {
    const state = readJson(join(base, projectId, "state.json"))
    if (!state) return { projects: [], error: `MODEL_LOCK_UNAVAILABLE unreadable state.json for ${projectId}` }
    const lock = state?.project?.model_lock
    projects.push({ projectId, lock: lock && lock.model_id ? lock : null })
  }
  return { projects, error: null }
}

async function sessionChain(ctx: any, sessionID: string): Promise<string[]> {
  const chain: string[] = []
  const seen = new Set<string>()
  let current = sessionID
  for (let i = 0; i < 8 && current && !seen.has(current); i++) {
    chain.push(current)
    seen.add(current)
    try {
      const session: any = await ctx.session.get({ sessionID: current })
      const parent = session?.parentID
      current = typeof parent === "string" && parent ? parent : ""
    } catch {
      break
    }
  }
  return chain
}

async function sessionDepth(ctx: any, sessionID: string): Promise<{ depth: number; parent: string | null }> {
  let current = sessionID
  let depth = 0
  let firstParent: string | null = null
  const seen = new Set<string>()
  for (let i = 0; i < 8 && current && !seen.has(current); i++) {
    seen.add(current)
    try {
      const session: any = await ctx.session.get({ sessionID: current })
      const parent = session?.parentID
      if (typeof parent === "string" && parent) {
        if (!firstParent) firstParent = parent
        depth += 1
        current = parent
      } else {
        break
      }
    } catch {
      break
    }
  }
  return { depth, parent: firstParent }
}

function sessionBelongsToProject(lock: any, chain: string[]): boolean {
  const chainSet = new Set(chain)
  if (lock.source_session_id && chainSet.has(lock.source_session_id)) return true
  for (const sid of Array.isArray(lock.orchestrator_sessions) ? lock.orchestrator_sessions : []) {
    if (typeof sid === "string" && chainSet.has(sid)) return true
  }
  for (const obs of Array.isArray(lock.runtime_observations) ? lock.runtime_observations : []) {
    if (typeof obs?.session_id === "string" && chainSet.has(obs.session_id)) return true
  }
  for (const check of Array.isArray(lock.delegation_checks) ? lock.delegation_checks : []) {
    if (typeof check?.child_session_id === "string" && chainSet.has(check.child_session_id)) return true
  }
  return false
}

function stateBelongsToProject(state: any, chain: string[]): boolean {
  const lock = state?.project?.model_lock
  if (!lock) return false
  if (sessionBelongsToProject(lock, chain)) return true
  const chainSet = new Set(chain)
  for (const task of Object.values(state.tasks ?? {})) {
    const sid = (task as any)?.session_id
    if (typeof sid === "string" && chainSet.has(sid)) return true
  }
  for (const review of state.reviews ?? []) {
    const sid = (review as any)?.session_id
    if (typeof sid === "string" && chainSet.has(sid)) return true
  }
  return false
}

async function resolveProjectLock(ctx: any, root: string, sessionID: string, actualModel: string):
  Promise<{ preInit: true } | { preInit: false; projectId: string; lock: LockInfo } | { preInit: false; error: string }> {
  const loaded = loadProjects(root)
  if (loaded.error) return { preInit: false, error: loaded.error }
  if (loaded.projects.length === 0) return { preInit: true }
  const broken = loaded.projects.find((p) => !p.lock)
  if (broken) {
    // A project exists without a lock: only fail closed if it is the active project or session is unknown.
    // All project states in an initialized repo must have locks; unreadable/missing lock is never allowed.
    return { preInit: false, error: `MODEL_LOCK_UNAVAILABLE project ${broken.projectId} has no model lock` }
  }
  const chain = await sessionChain(ctx, sessionID)
  const base = join(root, ".autonomous", "projects")
  const matched: ProjectState[] = []
  for (const p of loaded.projects) {
    const state = readJson(join(base, p.projectId, "state.json"))
    const lock = state?.project?.model_lock
    if (stateBelongsToProject(state, chain)) matched.push(p)
  }
  if (matched.length > 0) {
    const modelIds = new Set(matched.map((p) => p.lock!.model_id))
    if (modelIds.size > 1) {
      return { preInit: false, error: `MODEL_LOCK_AMBIGUOUS session ${sessionID} matches multiple project locks` }
    }
    const activePath = join(root, ".autonomous", "ACTIVE_PROJECT")
    const activeId = existsSync(activePath) ? readFileSync(activePath, "utf8").trim() : ""
    const chosen = matched.find((p) => p.projectId === activeId) ?? matched[0]
    return { preInit: false, projectId: chosen.projectId, lock: chosen.lock! }
  }
  const distinctModels = new Set(loaded.projects.map((p) => p.lock!.model_id))
  const activePath = join(root, ".autonomous", "ACTIVE_PROJECT")
  if (distinctModels.size > 1) {
    // Fail closed for unbound sessions when multiple distinct project locks exist. A session must
    // be bound explicitly (source/orchestrator/task/review/observation session association or
    // `orchctl session-bind`) before model work; model equality alone is not project identity.
    return {
      preInit: false,
      error: `MODEL_LOCK_AMBIGUOUS unbound session ${sessionID} in multi-project repository with distinct locks; bind session to a project first`,
    }
  }
  if (!existsSync(activePath)) {
    return { preInit: false, error: "MODEL_LOCK_UNAVAILABLE ACTIVE_PROJECT is missing while projects exist" }
  }
  const activeId = readFileSync(activePath, "utf8").trim()
  const active = loaded.projects.find((p) => p.projectId === activeId)
  if (!active || !active.lock) {
    return { preInit: false, error: `MODEL_LOCK_UNAVAILABLE active project ${activeId || "<empty>"} has no readable lock` }
  }
  return { preInit: false, projectId: active.projectId, lock: active.lock }
}

function recordRuntime(root: string, projectId: string, event: any, modelId: string,
  depth: number, parent: string | null): { result: string } {
  const args = [
    join(root, "orchestration", "orchctl.py"), "--json", "--project", projectId,
    "model-runtime-record",
    "--session-id", String(event.sessionID),
    "--agent", String(event.agent),
    "--kind", String(event.kind),
    "--model", modelId,
    "--delegation-depth", String(depth),
  ]
  if (parent) args.push("--parent-session-id", String(parent))
  let token = ""
  try {
    token = readFileSync(join(root, ".opencode", "plugins", ".runtime-token"), "utf8").trim()
  } catch {
    token = ""
  }
  const proc = spawnSync("python3", args, {
    cwd: root,
    encoding: "utf8",
    timeout: 15000,
    env: {
      ...process.env,
      ORCHESTRATION_PLUGIN_INVOCATION: "1",
      ORCHESTRATION_PLUGIN_TOKEN: token,
    },
  })
  if (proc.error) {
    throw new Error("MODEL_LOCK_RECORD_FAILED " + String(proc.error).slice(0, 160))
  }
  if (proc.status !== 0) {
    const detail = String(proc.stderr || proc.stdout || "").trim().replace(/\s+/g, " ").slice(0, 200)
    throw new Error(`MODEL_LOCK_RECORD_FAILED exit=${proc.status} detail=${detail}`)
  }
  let payload: any = null
  try {
    payload = JSON.parse(String(proc.stdout || "{}"))
  } catch {
    throw new Error("MODEL_LOCK_RECORD_FAILED invalid JSON from orchctl model-runtime-record")
  }
  if (!payload || payload.ok !== true || typeof payload.result !== "string") {
    throw new Error("MODEL_LOCK_RECORD_FAILED missing result from orchctl model-runtime-record")
  }
  return payload
}

export default Plugin.define({
  id: "project-model-lock",
  async setup(ctx) {
    const root: string | null = (ctx as any).location?.directory ?? null
    const recorded = new Set<string>()

    await ctx.session.hook("experimental.model.resolve", async (event: any) => {
      if (!root) {
        if (event.kind !== "title") throw new Error("MODEL_LOCK_UNAVAILABLE repository root missing from plugin context")
        return
      }
      const actualAtHook = canonicalModel(event.model)
      const resolved = await resolveProjectLock(ctx, root, String(event.sessionID), actualAtHook)
      if ("preInit" in resolved && resolved.preInit) return
      if (!("lock" in resolved)) {
        if (event.kind === "title") return
        throw new Error(("error" in resolved && resolved.error) || "MODEL_LOCK_UNAVAILABLE")
      }
      const { projectId, lock } = resolved
      const expected = String(lock.model_id)
      if (event.kind === "title") {
        // Title generation is auxiliary; force it onto the locked model (same provider normally).
        event.model = {
          providerID: String(lock.provider_id),
          id: String(lock.model),
          variant: String(lock.variant || "default"),
        }
        return
      }
      if (!EXEC_KINDS.has(String(event.kind))) {
        throw new Error(`MODEL_LOCK_VIOLATION unknown-kind=${String(event.kind)} expected=${expected}`)
      }
      const actual = canonicalModel(event.model)
      if (!MODEL_ID_RE.test(actual)) {
        throw new Error(`MODEL_LOCK_VIOLATION invalid-model=${actual} expected=${expected}`)
      }
      const { depth, parent } = await sessionDepth(ctx, String(event.sessionID))
      const key = `${projectId}:${event.sessionID}:${event.agent}:${event.kind}:${actual}`
      if (actual !== expected) {
        let recordFailure = ""
        if (!recorded.has(`mismatch:${key}`)) {
          try {
            const payload = recordRuntime(root, projectId, event, actual, depth, parent)
            if (payload.result !== "MISMATCH") recordFailure = "unexpected-record-result=" + String(payload.result)
            else recorded.add(`mismatch:${key}`)
          } catch (err) {
            recordFailure = String(err).replace(/\s+/g, " ").slice(0, 200)
          }
        }
        const suffix = recordFailure ? ` record_error=${recordFailure}` : ""
        throw new Error(`MODEL_LOCK_VIOLATION expected=${expected} actual=${actual} agent=${String(event.agent)} session=${String(event.sessionID)} kind=${String(event.kind)}${suffix}`)
      }
      if (!recorded.has(`match:${key}`)) {
        const payload = recordRuntime(root, projectId, event, actual, depth, parent)
        if (payload.result !== "MATCH") {
          throw new Error(`MODEL_LOCK_AUDIT_FAILED expected MATCH got ${String(payload.result)}`)
        }
        recorded.add(`match:${key}`)
      }
    })
  },
})
