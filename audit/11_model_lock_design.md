# 11 — Global Model Lock: Phase B Design

Date: 2026-12-30
Status: proposed for independent Phase C review (no implementation before review PASS)
Related discovery: `audit/10_model_lock_discovery.md`

## 1. Invariant

`project.model_lock.model_id` is the single authoritative effective model for a project, captured
from the initial runtime session at `init` as `provider/model#variant`. Every configured agent has no
explicit model and inherits the initial session model; the local OpenCode plugin rejects any primary,
compaction, generate, or nested-subagent dispatch whose resolved model differs from the lock.
Role/complexity/risk-based model selection and fallbacks are removed entirely.

## 2. Canonical state schema

Added under `state["project"]` (existing canonical `state.json`; no separate config store):

```json
{
  "project": {
    "model_lock": {
      "model_id": "opencode-go/deepseek-v4.1-flash#default",
      "provider_id": "opencode-go",
      "model": "deepseek-v4.1-flash",
      "variant": "default",
      "version": 1,
      "created_at": "2026-12-30T...",
      "source": "opencode-session-api",
      "source_session_id": "ses_...",
      "plugin_sha256": "<sha256 of .opencode/plugins/model-lock.ts>",
      "context": {
        "entry_point": "orchctl init",
        "opencode_version": "2.7.0",
        "working_directory": "/path/to/repo"
      },
      "migrations": [
        {
          "from_model_id": "...", "to_model_id": "...", "approval_id": "AP-NNN",
          "authorized_by": "human:name", "reason": "...", "at": "...",
          "adr_id": "ADR-NNN", "adr_file": ".autonomous/projects/<id>/DECISIONS/..."
        }
      ],
      "delegation_checks": [
        {
          "id": "MD-001", "at": "...", "stage": "pre-delegation|post-delegation|task-session",
          "task_id": "T-001", "agent": "backend-engineer", "delegation_depth": 1,
          "parent_session_id": "ses_...", "child_session_id": "ses_...",
          "parent_model_id": "...", "configured_model_id": "...", "resolved_model_id": "...",
          "runtime_model_id": "...", "verification_level": "VERIFIED|CONFIGURATION_VERIFIED|UNVERIFIED|MISMATCH",
          "result": "MATCH|MISMATCH", "source": "opencode-session-api|plugin-model-resolve|configuration-inheritance+plugin-enforced"
        }
      ],
      "runtime_observations": [
        {"id": "MO-001", "session_id": "ses_...", "agent": "backend-engineer", "kind": "primary|compaction|generate",
         "model_id": "...", "observed_at": "...", "task_id": "T-001|null", "source": "plugin-model-resolve"}
      ],
      "violations": [
        {"id": "MV-001", "at": "...", "expected_model_id": "...", "actual_model_id": "...",
         "agent": "...", "session_id": "...", "task_id": "T-001|null", "stage": "...",
         "delegation_depth": 0, "kind": "primary|compaction|generate|config|delegation",
         "reason": "...", "status": "OPEN|RESOLVED|SUPERSEDED", "resolution": "...", "evidence": "...", "remediation": "..."}
      ]
    }
  }
}
```

Canonical `model_id` always normalizes a missing/empty variant to `#default`; components must agree
with `model_id` (validate recomputes and rejects drift). Counters use existing `state.counters`
(`delegation_check` → `MD`, `runtime_observation` → `MO`, `model_violation` → `MV`). Every lock/verification
event is appended to existing `state.history` and rendered in `STATE.md`/audit views.

## 3. Model resolution at initialization (fail-closed)

`orchctl init` resolves the model before creating project state:

1. Require `OPENCODE_SESSION_ID` (validated identifier) and call the installed OpenCode CLI
   `opencode api GET /api/session/<id>` (argument array, no shell), parse `data.model`
   (`providerID`, `id`, optional `variant`, normalize missing variant to `default`). Source
   `opencode-session-api`. Any missing context, API/CLI failure, malformed model, or unavailable
   session aborts initialization with exit 2; never infer from agent roles, config defaults, aliases,
   `ORCHESTRATION_SESSION_MODEL`, environment declarations, or previous projects. There is no
   environment-declared-model fallback path.
2. Record `source_session_id`, OpenCode version (best-effort `opencode --version`), initial context,
   and the content hash `plugin_sha256` of `.opencode/plugins/model-lock.ts` as part of the immutable
   lock.
3. Before creating state, static model policy is validated: project-level `opencode.json` must not
   declare a model different from the resolved effective model; no role-model map in config; no
   model in catalog; no `model:` in any of the 29 agent frontmatters; plugin file present and its
   SHA-256 recorded. Any failure aborts init.

The test harness (`OrchTestCase.setUp/_cli` and `smoke_lifecycle.py`) creates a deterministic stub
`opencode` executable (prepended to `PATH`) that implements `api GET /api/session/<id>` (and
`--version`/`models`) with a fixed `OPENCODE_SESSION_ID=ses_test_...`, so every existing
init/limit/config test and smoke run exercises the real session-API resolution path under fail-closed
init without depending on the live parent session. Tests mutate the stub's session model via an
explicit test env (never accepted by `orchctl`) to simulate mismatches.

Operational consequence (documented in README/operations/lifecycle): `orchctl init` is session-only
and requires an active OpenCode session with `OPENCODE_SESSION_ID` and the `opencode` CLI on PATH;
from a raw shell without an OpenCode session it fails closed. Start new projects through
`/autonomous` or inside an OpenCode agent session. The test stub is the only non-OpenCode path and
exists solely in tests/smoke.

## 4. Removal of role-based selection

- `orchestration/config.json`: remove `models` and any `allowed_models`/fallback keys; add
  `"model_policy": {"mode": "project_lock", "runtime_enforcement": "local_plugin", "any_fallback": false}`.
- `orchestration/agent-catalog.json`: remove every `model_role` and any `model`/`model_overrides` key.
- `.opencode/agents/*.md`: remove the `model:` frontmatter line from all 29 agents; no agent may
  declare a model. Roles, prompts, modes, dimensions and delegation capabilities are unchanged except
  explicit shell deny rules for new model commands (`model-migrate`, `model-runtime-record`,
  `model-violation-resolve`, `--model`, and the removed declared-model path).
- `orchctl.py`: remove `default_model_for_task`, `validate_model_ref`, `agent_pinned_model`, the
  `task-assign --model` option and all role/complexity/risk model selection. `task-assign` sets
  `task.model = lock.model_id` and stamps `task.model_lock_version = lock.version` (migration cannot
  run while a task is IN_PROGRESS; retry/assignment stamps the current lock version); model metrics
  become consistency evidence only. Remove the
  `suggested_model` / "Suggested model role" output from `render_task` and the `cmd_insights`
  "escalate ... high-complexity model" role-model heuristic (replace with lock/fit guidance). Rendered
  `TASKS/*.md` and `INSIGHTS.md` contain no role-model language.

## 5. Three verification levels

### Level 1 — Configuration consistency (`orchctl validate`, task-assign preflight, status)

`validate_model_configuration(root, state)` checks and returns errors + summary:

- `project.model_lock` exists, well-formed, canonical, version == 1 + len(migrations), and matches
  recorded `model_lock_created`/`model_migrated` history events.
- `orchestration/config.json` has no role model map/allowlist/fallback; `model_policy.mode == project_lock`.
- `orchestration/agent-catalog.json` has 29 agents and none has `model_role`/`model` fields.
- All 29 `.opencode/agents/*.md` exist and have **no** `model:` frontmatter. (Inheritance verified for
  OpenCode V2.7.0; see audit/10.)
- Project-level `opencode.json` either has no `model` or its model matches the lock (normalize
  provider/model/variant).
- `.opencode/plugins/model-lock.ts` exists, contains expected plugin marker/version, and its
  SHA-256 equals `project.model_lock.plugin_sha256` recorded at init (any edit, even preserving the
  marker, is a blocking tamper error). The plugin is human-maintained repository code; all agents
  have `.opencode/**` edit-denied (recorded in ADR-0005).
- No OPEN `model_lock.violations`.

Any failure is a blocking validation error (`CONFIGURATION_INCONSISTENT` or `MISMATCH`). Static check
counts `configured_agents=29`, `consistent_agents`, and never reports runtime `VERIFIED`.

### Level 2 — Delegation consistency

- `task-assign`: resolves current parent session model through the OpenCode session API (same
  resolver as init; no env fallback), verifies it equals lock if available; verifies static
  configuration; checks the target agent has no model override; records a `MD-*` pre-delegation check
  with `CONFIGURATION_VERIFIED`/`MATCH`; sets task model to lock. Any resolved mismatch records an
  `MV-*` violation, saves state, and blocks assignment. Session-API matches are **resolved-model**
  evidence only: Level 2 checks never become `VERIFIED`.
- `task-session`: records child session, queries child session model when the OpenCode API is
  available (or reconciles runtime observations already recorded by plugin); mismatch records a
  violation and blocks. A `CONFIGURATION_VERIFIED` match may be upgraded to `VERIFIED` only when the
  Level-3 plugin runtime observation for that child session/agent matches the lock.
- `review-add`, `plan-approve`, `wave-accept`, `final-review-start`, `project-accept`: require model
  consistency summary not `MISMATCH`/`CONFIGURATION_INCONSISTENT`; reviewers/reviews carry the same
  agent lock; any plugin/recording violation blocks gates. `review-add --session-id` queries the
  session API for a resolved-model check and records the check.
- Nested child agents (depth ≥2) are enforced by the same plugin hook; every dispatch is recorded
  as a runtime observation keyed by session/agent, and any mismatched dispatch is recorded as MV and
  fails closed.

### Level 3 — Actual runtime verification

- `.opencode/plugins/model-lock.ts` loads automatically for the repository. `ctx.location.directory`
  is the pinned repository-root field (verified with non-default process cwd; event has no directory
  field). If that field is missing, non-title requests fail closed with `MODEL_LOCK_UNAVAILABLE`.
  On every `experimental.model.resolve`:
  - resolves the project lock by session association: walk `ctx.session.get` parent links to collect
    the session chain; match any chain ID (or the root session) against each project state's
    `model_lock.source_session_id`, `model_lock.orchestrator_sessions` (the explicit orchestrator
    session set, appended by `orchctl` whenever that project is resolved with an
    `OPENCODE_SESSION_ID`, bounded/deduplicated), and task/review/observation session IDs. A session
    belonging to project A uses project A's lock even if project B is active. Ambiguous different
    locks fail closed. If no project is associated and no projects exist (pre-init repo) the hook does
    nothing; if projects exist and `ACTIVE_PROJECT` is present, use that project's lock (this covers
    the first request of a newly resumed session before any `orchctl` command binds it); if projects
    exist but `ACTIVE_PROJECT` is missing/unreadable or its lock is missing, fail closed
    (`MODEL_LOCK_UNAVAILABLE`).
  - `init` additionally refuses to switch `ACTIVE_PROJECT` to a new project while another project
    has IN_PROGRESS tasks (single active execution guard), while per-session association still
    selects the correct project for resumed sessions.
  - `kind === "title"`: sets `event.model` to the locked provider/model/variant (same provider in
    normal operation; title failure never blocks primary work and title is not recorded as project
    execution).
  - `primary`/`compaction`/`generate`: canonical model must equal lock; on mismatch synchronously
    invokes `orchctl --project <pid> model-runtime-record` with MISMATCH (argument array via
    `spawnSync`, no shell; model validated against canonical regex before exec), then throws
    `Error("MODEL_LOCK_VIOLATION expected=... got=...")` so the request/agent is blocked before model
    output/tool work. On match records the observation via `model-runtime-record` once per
    session/agent/kind/model/version per plugin lifetime (in-memory dedup; CLI also deduplicates
    exact matches), requiring the recording call to succeed (exit 0 and matching result) before
    allowing dispatch (fail-closed audit). Verified empirically: plugin can spawn Python via
    `spawnSync` (argument array) with ~14 ms stub / ~80 ms CLI cost on first observation per key.
  - Unknown `kind` values throw `MODEL_LOCK_VIOLATION unknown-kind` instead of being ignored. Primary,
    nested-subagent and title hook paths are empirically verified on OpenCode V2.7; `compaction` and
    `generate` are registered under the same hook but their V2.7 routing has not been independently
    triggered in discovery — documented as an explicit residual limitation, with fail-closed
    session-session observation requirements at task-result when a session id exists.
- `model-runtime-record` (internal CLI, shell-denied to orchestrator/implementers): validates lock
  and model; appends `MO-*` observation or `MV-*` violation (expected, actual, agent, session, task,
  stage, delegation depth, kind, reason, remediation) to canonical state/history; when the session
  belongs to a task, upgrades that task's `model_verification` to `VERIFIED` on match or records open
  violation + task `MISMATCH` on mismatch; matching existing delegation checks for that child session
  are likewise upgraded to `VERIFIED` with `runtime_model_id`. The plugin's in-memory first-per-key
  dedup means normal `save_state` (including view rendering) runs at most once per
  session/agent/kind/model/version (not on every model turn); CLI also dedups exact matches. Views
  stay in sync and `STATE.md` drift checks remain valid. `state_integrity_problem` safe-event allowlist is
  extended with `model_runtime_recorded`, `model_runtime_violation`, `model_violation_resolved`,
  `model_delegation_checked`, allowing state keys `project`, `tasks`, `history`, `updated_at`,
  `counters`; mid-task observations must pass `task-result` integrity checks (regression test).
  Runtime metadata available from the plugin hook (and OpenCode session/message API metadata) is the
  strongest reliable evidence; `VERIFIED` means dispatch/runtime metadata matched the lock, not
  provider-side independent attestation (documented residual risk). No runtime observation ⇒
  `CONFIGURATION_VERIFIED` only. A human-only `model-violation-resolve --violation-id MV-NNN
  --resolution ... --evidence ...` records remediation (status RESOLVED, history event preserved,
  shell-denied to agents) so a blocked task can be retried only after the issue is resolved;
  migration supersedes open violations instead.
- `task-result`: accepts completion only when no open violation affects the task/session and
  `task.model == lock.model_id` and `task.model_lock_version == lock.version`. If the task has a
  `session_id`, a matching primary runtime observation for that session/agent/current lock version is
  **required**; absence means fail-closed rejection (`runtime model observation missing for session;
  plugin enforcement not observed`) rather than silent downgrade. If the task has no `session_id`
  (scripted/non-OpenCode harness only), `task.model_verification` is `CONFIGURATION_VERIFIED` and the
  limitation is recorded. With required observation, match sets `VERIFIED`; MISMATCH rejects.
  Missing-observation remediation is distinct from violation remediation: `recover`/STATE/troubleshooting
  instruct the orchestrator to verify the plugin is loaded and hash-valid, check the session ID, then
  `task-abort` + `task-retry`/re-run within attempts (never forge an observation); human
  `model-violation-resolve` applies only to recorded violations.
- `save_state` keeps its existing `render=True` behavior and signature (no new minimal-write flag);
  every mutation renders derived views, so `STATE.md` remains in sync and drift detection stays strict.
  Plugin first-per-key dedup keeps runtime-recording renders bounded; a regression test asserts an
  ordinary mutation still refreshes views.
- No plugin/open-code shell permission is added to the orchestrator for API resolution: the
  orchestrator's allowed `orchctl` subprocess performs the fixed `opencode api GET /api/session/<id>`
  / `opencode models` calls itself. Orchestrator shell denies `*model-migrate*`,
  `*model-runtime-record*`, `*model-violation-resolve*`, `*--model*`, and `*declared-model*`.

## 6. Status, validation, recovery and final report

`orchctl status` adds:

```json
"model_lock": {"model_id": "...", "version": 1, "source": "..."},
"model_consistency": {
  "overall": "VERIFIED|CONFIGURATION_VERIFIED|CONFIGURATION_INCONSISTENT|MISMATCH",
  "pass": true,
  "configured_agents": 29,
  "consistent_agents": 29,
  "delegation_checks": 0,
  "verified_delegations": 0,
  "runtime_observations": 0,
  "runtime_verified_tasks": 0,
  "tasks_with_sessions": 0,
  "runtime_coverage": "UNAVAILABLE|PARTIAL|COMPLETE",
  "mismatches": 0,
  "runtime_status": "VERIFIED|CONFIGURATION_VERIFIED|UNAVAILABLE|MISMATCH"
}
```

Coverage predicate (exact): `tasks_with_sessions` = all tasks whose current `session_id` is non-empty,
regardless of status; `runtime_verified_tasks` = those tasks having >=1 matching primary runtime
observation for the same session, agent and current lock version. `runtime_coverage` is `UNAVAILABLE`
when `tasks_with_sessions == 0` (or no runtime observations), `COMPLETE` when every task with a
session is runtime-verified and at least one observation exists, else `PARTIAL`. `overall` is `MISMATCH` whenever
any OPEN violation exists (`pass=false`); it is `CONFIGURATION_INCONSISTENT` on static/lock failure;
otherwise `VERIFIED` only if `runtime_coverage == COMPLETE` and `runtime_status == VERIFIED`, else
`CONFIGURATION_VERIFIED` (explicitly not complete runtime verification). `runtime_status` is
`MISMATCH` on mismatch, `VERIFIED` when coverage is COMPLETE, else `CONFIGURATION_VERIFIED`
(`UNAVAILABLE` only for the raw runtime-evidence field when no observation exists; never mapped to
overall `VERIFIED`). `validate` includes model errors as failures and returns the model summary; it
does not report runtime VERIFIED without observations; completed tasks with a `session_id` lacking a
matching runtime observation are validation errors. `recover` includes lock/consistency and
remediation guidance. `STATE.md`/`FINAL_ACCEPTANCE.md` show lock, version, migrations, verification
level, coverage and limitations; session identifiers are redacted from rendered Markdown (full IDs
remain in canonical state only, and `.autonomous/**` is documented as non-shareable/not-to-commit).
`status` never says PASS when mismatches exist. `VERIFIED` means dispatch/runtime metadata matched;
provider-side attestation is an accepted residual risk.

## 7. Immutable lock and authorized migration

- No ordinary command accepts a model override or modifies `model_lock`. `task-assign --model` removed;
  orchestrator shell explicitly denies `*model-migrate*`, `*model-runtime-record*`,
  `*model-violation-resolve*`, `*approval-grant*`, `*approval-deny*` and any `--model` flag on
  orchestration commands.
- Add `model_migration` to `autonomy.human_approval_required` in config default; new projects snapshot it.
- Structured approval: `approval-request --action model_migration --new-model <canonical> [--details ...]`
  validates the canonical model and stores a structured `new_model` field on the approval (available
  at request time); `model-migrate` compares that structured field exactly and never parses free-text
  `--details`. Duplicate/ambiguous `new_model=` free text is rejected/ignored. `--granted-by` is
  documented as self-asserted human identity (existing accepted risk); agents remain permission-denied
  from grant/deny/migrate.
- Human-authorized flow:
  1. `orchctl approval-request --action model_migration --new-model <canonical> --details "reason..."`
     (orchestrator may request; human may run directly).
  2. Human runs `approval-grant --approval-id AP-NNN --granted-by "<human>"` outside agent permissions.
  3. Human runs `model-migrate --model <canonical> --approval-id AP-NNN --reason "..."`.
- `model-migrate` fails closed unless: approval exists, GRANTED, action `model_migration`, structured
  `approval.new_model == parsed --model`; no IN_PROGRESS tasks; new model is in `opencode models`;
  static agent/config/plugin consistency holds (including plugin SHA-256); project `opencode.json`
  model absent or equal new lock. It records previous/new model, authorization, reason, timestamp,
  increments version, appends migration entry, creates a decision ADR file + decision register entry,
  marks prior OPEN violations `SUPERSEDED` with migration reference (history preserved), appends
  `model_migrated` history event, and resets runtime coverage basis to the new lock (old observations
  retained under migration history but not counted as verification of the new model). Resumed
  execution requires a new/resumed session using the new locked model; the plugin blocks old-model
  sessions. `.opencode/plugins/model-lock.ts` is human-maintained repository code (all agents edit-denied
  `.opencode/**`); its content hash is pinned per project at init, so unauthorized plugin edits are
  detected and block gates (recorded in `decisions/ADR-0005-model-lock.md`).

## 8. Failure and provider-unavailability behavior

- Plugin blocks any alternate-model dispatch; no fallback/switch logic exists in CLI/config/catalog.
- On provider error/rate limit the plugin still resolves every retried request against the lock; the
  orchestration state stays intact and `model-runtime-record`/session API can verify resumed attempts.
  Orchestrator continues bounded retry policy or records a blocker; it never selects another
  model/provider. (OpenCode's internal retry/fallback outside orchctl is constrained by the plugin and
  the pinned model; this is documented as a runtime limitation.)
- Lock and verification history are in canonical state, surviving compaction/restart/recovery.

## 9. Compatibility and tests

- Existing projects without a lock: `validate` reports blocking error; no active projects exist in the
  repository; tests create fresh projects with lock. (Migration path for external old projects: start
  a new locked project or human-authorized state migration; documented.)
- Existing test harness updates (mandatory, enumerated):
  - `test_orchctl.py` `OrchTestCase.setUp/_cli`: copy `.opencode/plugins/` into temp roots; create a
    deterministic stub `opencode` executable in temp root `bin/` prepended to `PATH` implementing
    `api GET /api/session/<id>` (returns locked session model, overridable by test env `FAKE_OPENCODE_MODEL`),
    `--version`, and `models`; set `OPENCODE_SESSION_ID=ses_test_0001` for every subprocess; no real
    OpenCode session needed. Mismatch tests override stub model/ID explicitly.
  - `smoke_lifecycle.py`: copy `.opencode/plugins/`; use stub `opencode` + `OPENCODE_SESSION_ID`;
    assert lock and `model_consistency.overall == CONFIGURATION_VERIFIED` (no live plugin in scripted
    smoke, no task session ids -> runtime coverage UNAVAILABLE).
  - `test_agent_definitions.py::test_all_agent_files_use_v2_fields_only`: assert NO `model:` frontmatter
    (replace opposite assertion); `test_catalog_agents_exist_with_expected_modes_and_models`: assert
    loaded custom agents have no explicit model pin (`model is None`); replace
    `test_model_roles_align_config_catalog_and_frontmatter` with no-role-model/config/catalog/plugin check;
    add shell denial assertions for `ORCHESTRATION_SESSION_MODEL`/`OPENCODE_SESSION_ID`/`--model`/
    `--declared-model`/`model-migrate`/`model-runtime-record`/`model-violation-resolve`.
  - Plugin content hash, non-default cwd `ctx.location.directory` resolution, session-to-project
    association (session A uses project A lock while project B active), missing/ambiguous lock fail
    closed, and spawnSync recording/get hook capabilities are verified by the real isolated OpenCode
    script `runtime_model_lock_check.py`; discovery addendum records the verified spawn/cwd evidence.
  - `test_orchctl.py::test_assignment_override_model_allowlist_and_worktree_mode`: retain override/worktree
    assertions, replace `--model` allowlist assertions with rejection of removed `--model` (argparse exit 2)
    and lock-model recording; `test_overridden_project_config_model_conflicts_with_frontmatter` becomes
    rejection of a config snapshot containing `models`/role mappings at init.
- New deterministic stdlib tests (`ModelLockTests` in `test_orchctl.py`) cover the mandatory matrix below;
  runtime enforcement is additionally driven deterministically by invoking `model-runtime-record` with
  matching/mismatched models and fake session-API mocks for delegation checks. A separate executable
  check `orchestration/tests/runtime_model_lock_check.py` (not a silently-skipped unittest) is run in
  Phase E with real isolated OpenCode sessions to prove primary mismatch block, nested wrong-child
  block, and matching parent/child observation including that a normal child emits a `primary`-kind
  observation correlated to its session/task; evidence recorded under `audit/verification/`. If the
  child-primary correlation cannot be observed, the fail-closed session-observation requirement is
  downgraded explicitly with a recorded limitation (not silently) before final acceptance.

| Case | Requirement | Test target (`test_orchctl.py::ModelLockTests` unless noted) |
| --- | --- | --- |
| ML-T-01 | Init captures effective model + source via OpenCode session API (stub binary) | `test_init_captures_model_from_session_api` |
| ML-T-02 | Exact model identifier persisted (components canonical, plugin SHA pinned) | `test_init_captures_model_from_session_api` |
| ML-T-03 | Lock immutable under ordinary operations; tamper detected | `test_lock_immutable_and_tamper_detected` |
| ML-T-04 | All 29 agents configured consistently; no role model map | `test_configuration_consistency_and_no_role_models` |
| ML-T-05 | Frontmatter divergence rejected | `test_frontmatter_divergence_blocks_validation_and_assign` |
| ML-T-06 | Role-based config/catalog rejected (init/validate) | `test_configuration_consistency_and_no_role_models` |
| ML-T-07 | Nested subagent inheritance | `test_nested_subagent_inheritance_and_runtime_record` + runtime check |
| ML-T-08 | Delegation parent/session model mismatch blocks | `test_delegation_model_mismatch_blocks_task_assign_and_session` |
| ML-T-09 | Task execution runtime mismatch blocks result/gates | `test_runtime_mismatch_blocks_result_and_gates` |
| ML-T-10 | Missing runtime evidence classified correctly | `test_missing_runtime_evidence_is_configuration_verified` |
| ML-T-11 | Configuration verification not confused with runtime | `test_runtime_match_upgrades_to_verified` |
| ML-T-12 | Provider failure never triggers fallback | `test_no_fallback_policy_and_mismatch_no_alternate` |
| ML-T-13 | Recovery preserves lock | `test_recovery_preserves_lock` |
| ML-T-14 | Resumed session checked against lock | `test_resumed_session_mismatch_and_match_checked` |
| ML-T-15 | Authorized migration audited; unauthorized/multi-condition rejected | `test_authorized_model_migration_audited` |
| ML-T-16 | Status/validate/recover expose lock/consistency correctly | `test_status_validate_recover_model_consistency` |
| ML-N-01 | `task-session` child mismatch blocks and records violation | `test_delegation_model_mismatch_blocks_task_assign_and_session` |
| ML-N-02 | Gates plan/wave/final/project blocked on OPEN violation | `test_runtime_mismatch_blocks_result_and_gates` |
| ML-N-03 | `model-migrate` fail-closed for missing/denied approval, detail mismatch, in-progress task, unavailable model, static inconsistency | `test_model_migrate_fail_closed_preconditions` |
| ML-N-04 | `model-runtime-record` match dedup + task upgrade to VERIFIED | `test_runtime_match_upgrades_to_verified` |
| ML-N-05 | Plugin title handling forces lock; non-title mismatch throws | `runtime_model_lock_check.py` + plugin source/config assertions |
| ML-N-06 | Orchestrator denied `--model`, `model-migrate`, `model-runtime-record`, `model-violation-resolve` | `test_agent_definitions.py` |
| ML-N-07 | Orchestrator/agents cannot inject `ORCHESTRATION_SESSION_MODEL`/`OPENCODE_SESSION_ID` via shell allowlist | `test_agent_definitions.py` |
| ML-N-08 | Plugin content edit (marker preserved) detected by pinned SHA at validate/assign/result/gates | `test_plugin_hash_tamper_blocks_gates` |
| ML-N-09 | Task with session id but no runtime observation fails closed at task-result with distinct remediation guidance; without session id -> CONFIGURATION_VERIFIED; resumed session binding recorded | `test_task_with_session_requires_runtime_observation` |
| ML-N-10 | Mid-task runtime observation passes state-integrity check; validate stays clean; task-result succeeds and task=VERIFIED | `test_runtime_match_upgrades_to_verified` |
| ML-N-13 | Coverage predicate edge cases: FAILED task with session vs PENDING task classification | `test_status_validate_recover_model_consistency` |
| ML-N-11 | Ambiguous/missing active lock fail-closed in plugin; session A uses project A lock while B active | `runtime_model_lock_check.py` |
| ML-N-12 | Structured model_migration approval required; malformed/duplicate free text rejected | `test_model_migrate_fail_closed_preconditions` |

- Smoke lifecycle: use stub OpenCode + `OPENCODE_SESSION_ID` and assert lock exists; plugin not
  executed in scripted temp lifecycle, so classification is CONFIGURATION_VERIFIED (honest; no task
  session ids -> coverage UNAVAILABLE).
- Verification commands: existing suite + smoke + `opencode debug config/agents` + strict verifier +
  governance consistency checker + `runtime_model_lock_check.py` real plugin enforcement test.

## 10. Security and review requirements

- No hidden override path (`--model` removed/denied; config/catalog/agent pins removed/validated; plugin
  blocks runtime mismatch; role selection deleted; env-declared init fallback absent).
- State/lock tamper detection: lock changes only via structured-approved migration command;
  history/migration validation; plugin content SHA-256 pinned at init and rechecked by validate and
  gates; plugin violations cannot be silently removed (state canonical + baseline/meta checks;
  human-only resolve/supersede with preserved history).
- Decision record: `decisions/ADR-0005-model-lock.md` records the global model lock, removal of
  role-based selection, plugin enforcement, plugin hash pinning, and trust boundaries.
- Independent Phase C reviews (architecture, security, feasibility, testing) must PASS before code
  changes; Phase F independent architecture/security/final acceptance reviews must PASS with Low
  findings explicitly dispositioned.

## 11. Implementation addendum after Phase F round-1 reviews (2026-12-30)

The delivered implementation adds/refines the following without changing the single-lock invariant:

- Model IDs support nested slashes (`provider/org/model#variant`) in Python and plugin validation.
- Human-only commands (`approval-grant`, `approval-deny`, `model-migrate`, `model-violation-resolve`)
  reject `OPENCODE_SESSION_ID` contexts and require an interactive TTY; `model-runtime-record`
  requires the plugin invocation marker plus a per-project 0600 `.opencode/plugins/.runtime-token`
  (hash pinned in lock, agents read/edit-deny). Residual same-OS-user arbitrary code is tracked as
  `RISK-017` (no kernel sandbox).
- `review-add --session-id` is mandatory; reviewer session API failure fails closed unless a matching
  plugin observation exists; reviewer observations are reconciled and included in runtime coverage.
- Parent/child session API failure fails closed; gates also verify the current session API model
  against the project lock.
- Exact 29-agent inventory/date-file parity, quoted YAML model-key rejection, recursive agent scan,
  symlink rejection for agents/opencode.json, plugin-token/plugin hash drift checks, observation/
  violation/check schema validation and matched-model checks, rejected ACCEPTED-project migration,
  one-time approval consumption, coverage restricted to current lock-version tasks and reviewer
  sessions, event/record correspondence in mid-task state-integrity checks, and session-ID redaction
  in CHANGELOG/failure Markdown/runtime evidence.
- Runtime check coverage implemented: init session API, matching/mismatched primary, nested
  inheritance/wrong-child pin, multi-project unbound sessions fail closed with `MODEL_LOCK_AMBIGUOUS` and explicit human `session-bind` support,
  missing projects directory fail-closed, root resolution with differing server cwd. Title forcing is
  source-inspected/config-asserted rather than independently runtime-triggered; `compaction`/`generate`
  remain registered-but-not-independently-triggered documented limitations.
- Test matrix now has 25 `ModelLockTests` (90 tests total) incl. failed-task-with-session coverage
  (ML-N-13), quoted frontmatter/inventory, API failure fail-closed, human CLI guards, redaction and
  forged-observation rejection.
