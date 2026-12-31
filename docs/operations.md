# Operations Guide

## Installation and requirements

- OpenCode V2.7.0 (verified) with the repository as the project root.
- Python 3.13 (standard library only; no pip packages) and Git 2.47 available.
- No global configuration edits are required. Project discovery picks up `opencode.json`,
  `.opencode/agents/`, `.opencode/commands/`, and `.opencode/skills/` automatically. Use `/reload` in
  the TUI if needed; no OpenCode restart is required after config edits.

Installation is the repository itself. Copy the repository to another project root (or copy
`.opencode/`, `orchestration/`, `opencode.json`, `scripts/`, `AGENTS.md`) when embedding the system;
keep project-local state under `.autonomous/`.

## Invocation

Interactive TUI:

```text
/autonomous Build a small command-line note taking app with local persistence
/autonomous-status
```

CLI / automation:

```bash
opencode run --agent autonomous-orchestrator "Build a small command-line note taking app"
opencode run --agent autonomous-orchestrator --continue          # resume last session
python3 orchestration/orchctl.py --project <id> recover         # deterministic snapshot
```

`/autonomous` switches the session to `autonomous-orchestrator`; the orchestrator runs the lifecycle
through `subagent` calls and `orchctl` state transitions. You can also start the project manually and
ask the orchestrator to continue from state; it reads `STATE.md` and `RECOVERY.md` first.

## Configuration

`orchestration/config.json` (defaults; snapshotted per project at `init`):

- `limits`: max delegation depth (informational mirror of OpenCode's `experimental.subagent_depth`),
  concurrent writers, task attempts, plan rounds, recovery attempts, final/wave review rounds.
- `model_policy`: `mode=project_lock`, `runtime_enforcement=local_plugin`, `plugin_path`, `plugin_version`, `any_fallback=false`. There is no role-to-model map; all agents inherit the immutable project model lock captured at `init` from the actual OpenCode session API (`OPENCODE_SESSION_ID` required; no config/role/env fallback).
- `quality`: blocking severities, required planning/wave/final review dimensions, independence and
  test-evidence requirements.
- `isolation`: mode (`ownership` default) and note.
- `autonomy.allowed` / `autonomy.human_approval_required`: guarded-action list.

Per-project overrides are made by starting with `orchctl init --config <file>`; the snapshot is stored
as `.autonomous/projects/<id>/config.json` and used by all later gates for that project. Changing the
global default affects only new projects.

Agent definitions live in `.opencode/agents/*.md`. The catalog (`orchestration/agent-catalog.json`)
must include every agent ID, capabilities and allowed delegates and no model fields; all agent
frontmatters omit `model:`. `opencode debug agents` shows the loaded view (custom agents have
`model: null` because they inherit the active session model). After editing, run:

```bash
opencode debug agents >/dev/null
python3 -m unittest discover -s orchestration/tests -v
```

`opencode.json` must not declare a model differing from the project lock. The runtime plugin
`.opencode/plugins/model-lock.ts` is human-maintained, SHA-256 pinned at project init, imports only
the OpenCode plugin SDK and Node built-ins, and registers `experimental.model.resolve` for
primary/compaction/generate/title enforcement. All agents are edit-denied under `.opencode/**`;
unauthorized plugin edits fail validation/gates. Model migration requires a structured human-approved
`model_migration` (`approval-request --new-model`, human `approval-grant`, human `model-migrate`);
violations require human `model-violation-resolve`. Start projects inside an active OpenCode session:
`orchctl init` fails closed from a raw shell without `OPENCODE_SESSION_ID`/`opencode`. See
`audit/11_model_lock_design.md` and `audit/12_model_lock_phase_c_reviews.md`.

## Project state operations

All project-local orchestration commands accept `--project <id>` (global option before subcommand)
or resolve via `ORCHESTRATION_PROJECT`, `.autonomous/ACTIVE_PROJECT`, or the single existing project.

Monitoring:

```bash
python3 orchestration/orchctl.py list
python3 orchestration/orchctl.py --project <id> status   # concise JSON
python3 orchestration/orchctl.py show                 # full state
python3 orchestration/orchctl.py recover              # recovery snapshot + next actions
python3 orchestration/orchctl.py validate             # read-only checks (exit 1 on errors)
python3 orchestration/orchctl.py metrics              # aggregate outcomes
python3 orchestration/orchctl.py insights             # write .autonomous/INSIGHTS.md
```

Mutating commands are documented in `.opencode/skills/autonomous-orchestration/references/cli.md`.
Only the orchestrator invokes them. Never hand-edit `state.json` or generated views; `validate` detects
STATE.md drift, and `render` repairs derived views from canonical state.

## Recovery after restart or context compaction

1. `orchctl validate` and `orchctl recover`.
2. Read `.autonomous/projects/<id>/STATE.md` and `RECOVERY.md`.
3. Check each IN_PROGRESS task's `session_id`, `worktree`, `owned_paths` and actual files.
4. Use `opencode session list`/session APIs or the TUI to verify whether the child session still
   exists. Do not assume completion from status alone.
5. Resume at the next action from `recover`; do not repeat COMPLETED tasks or ACCEPTED waves.
6. If a session is gone/aborted with no result file (even if partial deliverables exist), run
   `python3 orchestration/orchctl.py task-abort --task-id <id> --reason "session lost or timeout"`
   while the task is still IN_PROGRESS. It records the failure and observed owned/out-of-scope
   changes without forging a task-result; then use `task-retry` or `replan` as appropriate and
   preserve failure history. `task-result` and `task-retry`/`replan` intentionally reject while a
   task remains IN_PROGRESS.

## Worktrees and isolation

Default mode is `ownership`: one shared working tree, one active wave, and parallel writers only on
disjoint owned paths. `task-assign` captures a workspace hash baseline and `task-result` verifies
actual changes against it. See ADR-0002.

`opencode.json` sets `worktree.directory` for optional native worktrees, but automated worktree
execution is **disabled** in the initial release:

- the orchestrator has no `opencode run` permission;
- `task-assign --worktree` is rejected unless the project config sets `isolation.mode: "worktree"`;
- worktrees require a committed Git baseline and do not contain uncommitted state/plan files;
- a future reviewed wrapper (catalog-only agents, no `--auto`) and serial integration would be needed.

The default tested path is ownership mode; do not enable worktree mode without a reviewed change and
tests. No commits, pushes, deployments or destructive operations are performed by the system.

## Maintenance and governance

Canonical verification commands are in `AGENTS.md` and `docs/testing.md`. After changes run tests,
syntax check, `opencode debug agents/config`, `orchctl validate` on any demo projects, and
`scripts/verify_project_state.py --profile strict --json --write-report audit/verification/<name>.json`
(report writes are restricted to JSON under `audit/verification/`). Update `PROJECT_STATUS.md`,
`HANDOFF.md`, `PROJECT_PLAN.md`, risks, decisions, audit report and session log. Never commit/push
without explicit authorization.

Human-approval requests: `approval-request` only accepts actions listed in
`autonomy.human_approval_required`; only a human grants/denies (`approval-grant --granted-by ...`,
`approval-deny --reason ...`). Pending requests remain in `STATE.md` and can coexist with independent
work; unresolved blockers prevent final acceptance.

## Dashboard operations (on-demand, read-only)

The Phase 2 + Phase 3 dashboard is an optional, on-demand local read-only tool over the canonical
`.autonomous/projects/<id>/state.json` state and read-only `orchctl` output; `orchestration/orchctl.py`
remains the sole state writer and gate authority. Requirements: Python 3.13 standard library and a
modern browser with SSE/ES-module support. Node.js, npm, Docker, a database and external services are not
required at runtime. See `docs/dashboard.md` and `docs/dashboard-api.md` for behavior/contract and
`dashboard/evidence/` for executed evidence.

### Start, stop and host/port selection

From the repository root:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B -m dashboard.server --port 8787
# equivalent no-bytecode form without the environment prefix:
python3 -B -m dashboard.server --port 8787
```

- Startup prints the loopback URL and read-only notice, for example
  `dashboard listening on http://127.0.0.1:8787 (read-only, loopback only)`. Open that URL in a browser
  (`http://127.0.0.1:8787/` by default); static assets load same-origin only.
- **Loopback-only:** `--host` accepts only `127.0.0.1` (default) or `::1`. A non-loopback host is refused
  with exit code `2` and stderr `dashboard: refusing non-loopback host; use 127.0.0.1 or ::1`. There is no
  remote, TLS, auth or multi-user mode.
- **Port selection / busy port:** `--port` accepts an integer `0..65535` (default `8787`; `--port 0`
  selects an ephemeral port). If the port is already bound, startup exits with code `1` and a sanitized
  message such as `dashboard: port 8787 is already in use on 127.0.0.1`; choose a free port
  (`--port <free-port>`) or stop the listener using it. Do not kill unrelated processes.
- There are intentionally no `--project`, `--root` or arbitrary path flags; production data and static
  roots are fixed to the repository root and `dashboard/static` (tests use the `DashboardConfig` seam).
- **Graceful stop:** press `Ctrl-C` (SIGINT) or send SIGTERM. The server cleanly shuts down the listener,
  worker threads and SSE broker connections; no files, daemon state or background process remain, and
  there is no service unit to disable.

### Health and sanitized logging

- `GET /api/health` is the lightweight liveness/readiness check: it never spawns `orchctl` and never
  eagerly reads project state. Example: `curl -sS http://127.0.0.1:8787/api/health` returns `ok: true`
  with `read_only: true`, `loopback_only: true`, `version`, `api_version`, `project_count` and
  `route_phases`.
- Request logs are sanitized stderr lines containing only method, normalized path and status code;
  queries, control characters, session IDs, tokens, secrets and absolute paths are not logged. API
  errors are structured/sanitized envelopes with no tracebacks, raw stderr, absolute paths or secrets.
- Authoritative per-project validation/health comes from `GET /api/projects/{projectId}/health`
  (read-only `orchctl validate`/`recover`/`status` through the bounded adapter); see
  `docs/dashboard-api.md` §6.4 and `docs/dashboard.md` §3.

### Non-deployment boundary, removal and upgrade

- The dashboard is an on-demand local tool, **not a deployed service**: it creates no systemd unit,
  startup script, persistent background process, database/schema, container, cloud resource or broker,
  and performs no git commit/push/deploy. SSE state and caches are in-memory only and lost on restart.
- **No canonical state impact:** starting, reading and stopping the server leaves canonical
  `.autonomous/projects/<id>/state.json`, derived views and project files byte-identical; the dashboard
  never writes state, caches, bytecode or locks and opens a pre-existing `.autonomous/.lock` shared
  read-only only (it never creates `.lock`).
- **Removal and upgrade:** dashboard files are additive (`dashboard/`, `docs/dashboard.md`,
  `docs/dashboard-api.md`, `dashboard/evidence/`). Removing them or upgrading/replacing dashboard-only
  code does not affect orchestration engine behavior, canonical state, config, agent catalog or model
  lock. Restart the server after an upgrade; derived Markdown views remain generated by `orchctl render`.
- For dashboard documentation/test/evidence changes follow `docs/testing.md` and `docs/dashboard.md`
  §11; no protected orchestration or state files are modified by dashboard operations.
