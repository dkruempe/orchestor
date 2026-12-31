# 04 — Persistent State and Recovery Design

Date: 2026-12-29

## 1. Directory layout

```text
.autonomous/
├── .lock                         # flock serialization for state mutations
├── ACTIVE_PROJECT                # convenience pointer (last initialized project)
├── INSIGHTS.md                   # advisory self-improvement output (written by `insights`)
└── projects/
    └── <project-id>/
        ├── config.json           # config snapshot at init (reproducibility)
        ├── state.json            # CANONICAL machine state, atomic writes only via orchctl
        ├── STATE.md              # rendered current-state view (drift-checked)
        ├── RECOVERY.md           # rendered resume protocol and active-session checklist
        ├── CHANGELOG.md          # rendered event history
        ├── README.md
        ├── IDEA.md
        ├── REQUIREMENTS.md
        ├── ASSUMPTIONS.md
        ├── ARCHITECTURE.md
        ├── PLAN.md
        ├── EXECUTION_DAG.md
        ├── WAVES.md
        ├── AGENT_ASSIGNMENTS.md
        ├── DECISIONS.md
        ├── FINAL_ACCEPTANCE.md   # on acceptance
        ├── TASKS/<task-id>.md
        ├── BASELINES/<task>-attempt-N.json  # workspace hash baseline for change verification
        ├── REVIEWS/
        │   ├── index.md
        │   ├── planning/<reviewer>.json
        │   ├── execution/<reviewer>.json
        │   └── final/<reviewer>.json
        ├── QUALITY/{security,performance,ux-ui,testing,architecture,acceptance}.md
        ├── DECISIONS/ADR-NNN-*.md
        ├── PLANNING/
        │   ├── discovery.json
        │   ├── plan-v<N>.json
        │   ├── ALTERNATIVES.md
        │   ├── alternative-ALT-NN.json
        │   └── versions/v<N>/...  # archived earlier plans
        ├── FAILURES/FAIL-NNN.md
        └── RESULTS/<task>-attempt-N-<agent-id>.json
```

## 2. Canonical vs derived state

- `state.json` is the only canonical source. Agents never edit it; they write scoped JSON inputs
  under their permitted directories. The orchestrator mutates state exclusively through `orchctl`.
- Markdown views are derived deterministically and rewritten after every mutation. `validate` fails
  if `STATE.md` differs from the rendering of `state.json`, detecting hand edits or stale views.
- Historical inputs (plan versions, review JSON, result JSON, failure files, ADR files) are evidence
  and are never deleted by normal transitions; old plan views are archived under
  `PLANNING/versions/v<N>/`.

## 3. Integrity mechanisms

- **Locking:** `fcntl.flock` on `.autonomous/.lock` for shared reads and exclusive mutations.
- **Atomic writes:** temp file in the same directory, fsync, `os.replace`; JSON and Markdown.
- **History:** every mutation appends `{at, event, details}`; `CHANGELOG.md` renders it. History is
  never overwritten by later events.
- **No single-writer contest:** only `autonomous-orchestrator` has permission to execute `orchctl`;
  subagents write inputs/results/reviews in disjoint files. Parallel state mutations from a
  misbehaving agent are still serialized by the lock.
- **Validation:** `orchctl validate` checks stage invariants (including blocked_from at any stage),
  required files, generated-view drift, plan coverage of every discovered requirement, hashes of
  discovery/plan/alternative inputs and result files, DAG cycles,
  task/wave membership, result files and test exit codes, actual deliverables, state/result
  consistency, unowned changes, review evidence files, duplicate IDs, open gates, ownership conflicts,
  and accepted/final requirements.
- **Complete render:** `orchctl render` and every mutation regenerate all derived Markdown (IDEA,
  README, REQUIREMENTS, ASSUMPTIONS, ARCHITECTURE, PLAN, WAVES, EXECUTION_DAG, TASKS, STATE, RECOVERY,
  CHANGELOG, AGENT_ASSIGNMENTS, REVIEWS index, DECISIONS, ALTERNATIVES, QUALITY, FINAL_ACCEPTANCE);
  source evidence JSON/ADR/failure files are never rewritten.

## 4. State fields (state.json)

Top-level: schema_version, project_id, idea, created_at, updated_at, profile, stage, plan_version,
approved_plan_version, current_wave, wave_order, waves{}, tasks{}, reviews[], requirements, plan,
discovery, recovery{attempts,max_attempts,problem,alternatives,chosen,rationale}, project{model_lock{...}}, replan_count,
plan_round, final_round, blockers[], approvals[], decisions[], failures[], history[], counters{},
metrics{}, acceptance_summary, accepted_at, blocked_from.

Requirements/discovery fields include `discovery_areas` (twenty required areas); plan task fields
include `covers` (requirement IDs; union must cover all discovered FR/NFR/US).

Task fields: id, wave, title, objective, description, expected_output, inputs, depends_on,
owned_paths, agent_profile, covers, complexity, risk, acceptance_criteria,
testing_required, review_required, status, agent, model, session_id, worktree, attempts,
started_at, completed_at, files_changed, tests (each with `output` and `self_reported: true`),
result_file, baseline_file, assignment_override, failure, summary, deliverables, notes, model_lock_version, model_verification. Model lock state: model_id/provider/model/variant/version, created_at, source, source_session_id, orchestrator_sessions, plugin_sha256, context, migrations[], delegation_checks[], runtime_observations[], violations[].

Wave fields: id, objective, depends_on, tasks, expected_outputs, integration_requirements,
review_gates, completion_criteria, status, generation, failed_review_rounds, started_at,
accepted_at.

Review fields: id, phase, reviewer, dimension, verdict, summary, file, created_at, findings[],
plan_version (planning) / wave+wave_generation (execution) / round (final).
Finding fields: id, review_id, severity, category, description, evidence, component, fix, acceptance,
status, resolution, evidence, resolved_at.

## 5. Transition guard summary

| Command | Allowed from | Required evidence |
| --- | --- | --- |
| `init` | — | non-empty idea |
| `discovery-import` | DISCOVERY | schema-valid discovery JSON; writes REQUIREMENTS/ASSUMPTIONS; → PLANNING |
| `plan-import` | PLANNING / REMEDIATION | schema-valid plan, DAG, profiles, mandatory wave gates; archives previous; → PLAN_REVIEW |
| `plan-approve` | PLAN_REVIEW | 8 planning dimensions PASS for current version + zero open blocking findings; → PLAN_APPROVED |
| `plan-reject` | PLAN_REVIEW | reason; → PLANNING |
| `recovery-start` | PLANNING / PLAN_REVIEW | under max recovery attempts; → PLANNING |
| `alternative-add` / `recovery-conclude` | PLANNING with active recovery | alternative schema / known chosen ID |
| `plan-reject` | PLAN_REVIEW | reason; bounded by max_plan_rounds; → PLANNING |
| `replan` | PLAN_APPROVED / EXECUTING / FINAL_REVIEW / REMEDIATION | no IN_PROGRESS task; replan_count < max_replans; active wave returns to PENDING; preserves accepted work; → PLANNING |
| `block` / `unblock` | any non-accepted / BLOCKED | reason / resolved open blocker; validation respects blocked_from (works at DISCOVERY) |
| `wave-start` | PLAN_APPROVED / EXECUTING | wave PENDING, dependencies ACCEPTED, task deps satisfied; increments generation, resets review-round count; → EXECUTING |
| `task-assign` | EXECUTING with active wave | PENDING task in active wave, deps complete, max attempts/writers, no ownership overlap, profile match or override reason, allowed model, worktree mode; baseline snapshot |
| `task-result` | task IN_PROGRESS | matching agent, actual workspace changes == declared owned files, no protected changes, existing deliverables, captured/passing test evidence for completed |
| `task-abort` | task IN_PROGRESS | orchestrator-observed crash/timeout reason; records observed owned/out-of-scope changes; → FAILED |
| `task-retry` | task FAILED/BLOCKED | under max attempts; → PENDING; clears assignment/baseline |
| `review-add` | matching review stage | valid schema, catalog-designated reviewer for the dimension, independent, verdict consistency, evidence under REVIEWS/<phase>, execution only after all tasks COMPLETED, no duplicate PASS, FAIL rounds < max_wave_review_rounds |
| `finding-resolve` | open finding | resolution + evidence |
| `wave-accept` | active wave | all tasks COMPLETED, current-generation PASS code/testing/security, no open blocking wave findings |
| `final-review-start` | PLAN_APPROVED / EXECUTING with all waves accepted | no open blockers; final_round < max_final_review_rounds; increments final_round → FINAL_REVIEW |
| `final-reject` | FINAL_REVIEW | reason; → REMEDIATION |
| `project-accept` | FINAL_REVIEW | current-round PASS user_acceptance, zero open blocking findings/blockers, all waves accepted, clean validation; → ACCEPTED |

## 6. Recovery protocol

At the start of every session/resume, the orchestrator must:

1. Read `STATE.md` and `RECOVERY.md` (or run `orchctl recover`).
2. Run `orchctl validate`; reconcile every error before continuing.
3. Compare recorded state with repository reality: completed task result files, deliverables,
   changed files, review evidence files, plan source.
4. For each IN_PROGRESS task, check the recorded OpenCode session and worktree. Do not assume work
   completed; if the session is gone/aborted and no result file exists, run `orchctl task-abort`
   (records observed owned/out-of-scope changes as failure), then retry/replan. `validate` warns when
   session_id is missing. Agent crash recovery is covered by a regression test.
5. Resume from the last verified checkpoint: never repeat COMPLETED tasks or ACCEPTED waves.
6. Update state only through guarded `orchctl` transitions and report actions.

## 7. Context loss and restart

- All durable facts live in files; conversation history is not required for recovery.
- `RECOVERY.md` and `STATE.md` are regenerated from state on every mutation, so a fresh session gets
  current next actions.
- Compaction cannot lose orchestration state because state changes are committed to disk by the CLI
  before the orchestrator continues.
- OpenCode sessions may be restarted; uncommitted work is inspected in the working tree before
  retrying tasks.
