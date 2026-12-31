# Autonomous Multi-Agent Engineering Orchestration for OpenCode V2

This repository implements a hierarchical, stateful, autonomous engineering system on top of native
OpenCode V2 capabilities. A user supplies a short idea; the primary **`autonomous-orchestrator`** agent
persists the idea, commissions automated requirements discovery, has a complete plan written and
independently reviewed across eight dimensions, executes dependency-aware waves with specialist
agents, enforces review/test gates, handles failures and replanning, and performs an evidence-based
final acceptance review.

The system is repository-local: it adds no global OpenCode configuration, no third-party Python or
Node packages, and no external orchestration service. One repository-local OpenCode plugin
(`.opencode/plugins/model-lock.ts`, SDK + Node built-ins only) enforces the mandatory model lock.

## Components

| Component | Path | Purpose |
| --- | --- | --- |
| Primary orchestrator | `.opencode/agents/autonomous-orchestrator.md` | Owns lifecycle, state, approvals, delegation, gates and final acceptance; cannot edit production code |
| Specialist agents | `.opencode/agents/*.md` | 28 subagents: discovery, planners, 8 planning reviewers, 11 implementation engineers, 6 execution/final reviewers |
| Entry command | `.opencode/commands/autonomous.md` | `/autonomous <idea>` starts or resumes a project |
| Shared protocol skill | `.opencode/skills/autonomous-orchestration/` | Lifecycle, CLI, schemas, security and output contracts |
| State engine | `orchestration/orchctl.py` | Deterministic stdlib CLI: guarded transitions, validation, ownership checks, atomic state, generated views |
| Dashboard (Phase 2 + 3) | `dashboard/` | Optional local read-only loopback dashboard/API over canonical state: projects, health, model lock, agents, delegations, activity/SSE, documents, workflow DAG/task/review views (Python stdlib + static ES modules) |
| Configuration | `orchestration/config.json` | Limits, immutable model policy (no role map/fallback), review dimensions, autonomy/human-approval boundaries |
| Agent catalog | `orchestration/agent-catalog.json` | Canonical agent inventory, capabilities and allowed delegates (no model fields) |
| Model-lock plugin | `.opencode/plugins/model-lock.ts` | SHA-256-pinned runtime enforcement via OpenCode `experimental.model.resolve`; blocks mismatches/nested violations |
| Project config | `opencode.json` | Default agent, subagent depth 2, worktree directory |
| Tests | `orchestration/tests/` | unittest integration suite + scripted lifecycle smoke test |
| Governance | `PROJECT_*.md`, `audit/`, `docs/`, `logs/`, `HANDOFF.md` | Requirements, design, decisions, evidence, operations and continuity |

## Quick start

From the repository root:

```bash
# 1. Verify the installation
python3 -m unittest discover -s orchestration/tests -v
python3 orchestration/tests/smoke_lifecycle.py
opencode debug agents >/dev/null
opencode debug config >/dev/null

# 2. Start a project through the orchestrator (interactive TUI or CLI)
#    TUI: /autonomous Build a small command-line note taking app with local persistence
opencode run --agent autonomous-orchestrator \
  "Build a small command-line note taking app with local persistence"

# 3. Inspect/resume state at any time
python3 orchestration/orchctl.py list
python3 orchestration/orchctl.py status
python3 orchestration/orchctl.py validate
python3 orchestration/orchctl.py recover
```

The CLI writes state under `.autonomous/projects/<project-id>/`. With one project, `--project` is
optional; with several, pass `--project <id>` before the subcommand or set `ORCHESTRATION_PROJECT`.

The optional local read-only dashboard starts on demand from the repository root with
`PYTHONDONTWRITEBYTECODE=1 python3 -B -m dashboard.server --port 8787` (equivalent no-bytecode form:
`python3 -B -m dashboard.server --port 8787`); see [Dashboard (local read-only)](#dashboard-local-read-only).

## Dashboard (local read-only)

The Phase 2 + Phase 3 dashboard is an optional, on-demand, localhost-only, read-only browser surface
over the same canonical `.autonomous/projects/<id>/state.json` state. It never writes state, creates no
second store, and exposes no lifecycle/control actions; `orchestration/orchctl.py` remains the sole
state writer and gate authority. Only `GET`/`HEAD` are accepted, binds are loopback-only
(`127.0.0.1`/`::1`), and secrets/session IDs are redacted at the boundary.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B -m dashboard.server --port 8787
# equivalent no-bytecode form: python3 -B -m dashboard.server --port 8787
# liveness check from another terminal:
curl -sS http://127.0.0.1:8787/api/health
```

Open the printed loopback URL (default `http://127.0.0.1:8787/`). `--port` selects a port (`0` picks an
ephemeral one) and `--host` accepts only `127.0.0.1` or `::1`; busy ports and non-loopback hosts fail
with clear sanitized errors. Stop with `Ctrl-C` (SIGINT) or SIGTERM. Runtime requires only Python 3.13
standard library and a modern browser — no Node.js/npm, database, container, daemon, system service or
deployment is needed, and starting/stopping/removing the dashboard leaves canonical state untouched.

Documentation and executed evidence:

- `docs/dashboard.md` — dashboard user/maintainer guide (architecture, launch/ops, API/SSE overview,
  security/redaction, freshness taxonomy, accessibility, performance, testing, limitations/non-goals).
- `docs/dashboard-api.md` — authoritative field-level API/SSE contract.
- `dashboard/evidence/` — executed Phase 2/Phase 3 evidence (`phase2-acceptance.md`,
  `phase2-performance.md`, `phase2-accessibility.md`, `phase3-acceptance.md`, `performance.md`,
  `accessibility.md`, `w4-remediation-verification.md`).
- `docs/testing.md` (dashboard backend and Node/restricted-browser-harness commands), `docs/operations.md`
  (dashboard lifecycle) and `docs/troubleshooting.md` (dashboard failure signatures).

## Lifecycle

```text
IDEA
 └─ orchctl init ──► DISCOVERY
      └─ idea-discovery → PLANNING/discovery.json ──► discovery-import ──► PLANNING
           └─ implementation-planner → PLANNING/plan-vN.json ──► plan-import ──► PLAN_REVIEW
                ├─ 8 independent planning reviews ──► plan-approve ──► PLAN_APPROVED
                │        └─ blocking findings ──► plan-reject / replan
                └─ feasibility recovery (alternative-planner + reviews + recovery-conclude)
                     └─ wave-start ──► EXECUTING
                          ├─ task-assign (ownership + dependency + concurrency checks)
                          │    └─ specialist subagent → task-result (evidence validation)
                          ├─ task-retry / replan on failure or blocking review findings
                          └─ code + testing + security reviews ──► wave-accept ──► ...
                               └─ all waves accepted ──► final-review-start ──► FINAL_REVIEW
                                    └─ acceptance-reviewer ──► project-accept ──► ACCEPTED
                                         └─ deficiencies ──► final-reject ──► REMEDIATION ──► replan
```

At every step the state engine enforces:

- discovery schema completeness, plan schema/DAG/agent-profile/mandatory-wave-gate validity;
- all 8 planning review dimensions PASS for the current plan version before approval;
- independent reviewers (planner ≠ planning reviewer, implementer ≠ execution reviewer, final
  reviewer independent of implementers and orchestrator);
- task dependencies, max attempts, max concurrent writers, and non-overlapping owned paths for
  parallel writers in the same tree;
- completed-task result evidence: existing deliverables, changed files inside owned paths, and
  passing test exit codes where tests are required;
- generation-scoped wave reviews (old reviews cannot pass a changed wave), zero open blocking findings
  for wave/final acceptance, zero open blockers for final acceptance;
- plan versioning with preserved accepted waves/completed tasks;
- state/view drift detection, evidence file existence, and path-traversal rejection.

## Agents and the global model lock

The orchestrator selects a specialist from the catalog based only on capabilities/specialty,
language/stack and risk. Model selection is independent of role: **one project has exactly one
immutable model lock**.

- `orchctl init` resolves the actual initial OpenCode session model from
  `opencode api GET /api/session/$OPENCODE_SESSION_ID` and persists
  `project.model_lock.model_id = provider/model#variant` (plus source, timestamp, context and the
  SHA-256 of `.opencode/plugins/model-lock.ts`). Initialization requires an active OpenCode session;
  there is no config/role/env/default fallback.
- All 29 agents have **no `model:` frontmatter** and inherit the session/project model. No
  role-to-model map, allowlist, override, optimizer or fallback remains in config/catalog/CLI.
- `.opencode/plugins/model-lock.ts` enforces the lock at runtime before every model request
  (`primary`, `compaction`, `generate`; `title` is forced to the lock) and for nested delegations;
  mismatches throw `MODEL_LOCK_VIOLATION` before output/tool work and record an `MV-*` violation in
  canonical state via `orchctl model-runtime-record`. Plugin content drift is detected by pinned
  SHA-256 at validate/gates.
- `task-assign` checks parent session resolved model and agent definitions, stamps the locked model,
  and records delegation checks; `task-session` checks the child resolved model; `task-result`
  requires a matching plugin runtime observation whenever a task has a `session_id` (fail-closed) and
  classifies runtime as `VERIFIED` only on actual plugin observation. Session-less scripted harness
  tasks are explicitly `CONFIGURATION_VERIFIED`.
- `status`/`validate`/`recover` expose `model_lock` and `model_consistency` (configured/consistent
  agents, delegation checks, runtime coverage, mismatches, overall status). `VERIFIED` is
  dispatch/runtime-metadata level, not provider-side attestation.
- The lock is immutable. Changing it requires human-authorized structured `model_migration` approval
  (`approval-request --new-model ...`, human `approval-grant`, human `model-migrate`), producing an
  ADR, migration history entry, superseded violations and reset runtime coverage. Human
  `model-violation-resolve` records remediation with evidence; no agent may migrate/resolve.
- Execution agents may delegate only to approved non-reviewer specialists (e.g. `test-engineer`,
  `database-engineer`, `ux-ui-engineer`) at depth 2; phase reviewers are commissioned only by the
  orchestrator. All depths inherit and enforce the same lock.

## Customization

Edit `orchestration/config.json` to change limits, `model_policy` (only the fixed project-lock policy
is valid), required review dimensions, isolation mode or the guarded-action list. Model selection is
never customizable per role; changing a project's locked model requires structured human-approved
`model_migration`. Changes are snapshotted into each new project (`config.json` in the project
directory), so existing projects keep their ratified rules. To add an agent: create its
`.opencode/agents/<id>.md` (V2 frontmatter, **no `model:` field**), add it to
`orchestration/agent-catalog.json` (no model fields), and grant `subagent` access only where needed.
Run `opencode debug agents` and the test suite afterwards.

## Safety boundaries

Ordinary reversible repository work is autonomous. Production deploy, destructive database
operations, deleting user data, external financial transactions, publishing credentials, access-control
changes, external communication, irreversible operations, `git push`, and security-control bypasses
require explicit human approval recorded via `orchctl approval-request` and a human grant. The
orchestrator, planners and reviewers have no production edit or shell access for deployment. See
`docs/operations.md`, `.opencode/skills/autonomous-orchestration/references/security.md`, and
`audit/05_security_and_permissions.md`.

## Limitations (honest summary)

- File ownership, protected paths, symlinks, orchestration evidence/state tampering and source/result
  hashes are enforced at assignment, result registration and validation; this is detection, not kernel
  interception. Allowed build/test code can still alter/restore files on the host; see
  `PROJECT_RISKS.md` and `audit/05_security_and_permissions.md`.
- One wave is active at a time and shared-tree implementation writers are serialized (one active task).
  Parallelism is used for independent read-only planning/review subagents; parallel waves and
  automatic worktree integration for writers are not enabled in the initial version.
- Session liveness cannot be checked by the CLI; the orchestrator verifies in-progress OpenCode
  sessions during recovery. `validate` warns if an in-progress task has no recorded session id.
- A compact real model-driven end-to-end run reached ACCEPTED on an isolated temporary repository
  (plan v3 after 2 rejections, 28 reviews, one task with 29 unit tests). It used a pre-final-hardening
  copy and required resumptions after provider/timeout interruptions; multi-wave/large-application
  model runs remain unbenchmarked. See `docs/testing.md` and `audit/verification/opencode-e2e-*`.
- Prompt compliance is not a security boundary; explicit permissions plus deterministic state gates
  are the primary controls.
- Model lock: no kernel sandbox/provider-side attestation; `VERIFIED` is dispatch/runtime-metadata
  level. `compaction`/`generate` hook routing is registered but not independently triggered in V2.7
  discovery; `experimental.model.resolve` is experimental. `.autonomous/**` (including session IDs
  in canonical state) must not be shared or committed; rendered Markdown redacts session IDs.

## Documentation

- `docs/methodology.md` — lifecycle protocol, review model, replanning, recovery, self-improvement
- `docs/operations.md` — installation, configuration, running, state, worktrees, dashboard operations, maintenance
- `docs/testing.md` — test strategy, executed commands, dashboard backend/frontend tests, evidence and gaps
- `docs/troubleshooting.md` — common errors (including dashboard errors) and recovery steps
- `docs/dashboard.md` — local read-only dashboard user/maintainer guide
- `docs/dashboard-api.md` — authoritative dashboard API/SSE contract
- `dashboard/evidence/` — executed dashboard acceptance, performance and accessibility evidence
- `audit/00`–`audit/14` — discovery, requirements, architecture, agent/state/security models, reviews, implementation, verification, final readiness, and global model-lock discovery/design/implementation evidence
- `PROJECT_STATUS.md`, `HANDOFF.md`, `PROJECT_PLAN.md`, `PROJECT_REQUIREMENTS.md`,
  `PROJECT_RISKS.md`, `PROJECT_DECISIONS.md`, `QUALITY_GATES.md`
- `decisions/` — accepted ADRs; `.agent-system-development/` — development memory
