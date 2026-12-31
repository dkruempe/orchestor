# orchctl CLI Reference

Run from the repository root with the full command (there is intentionally no installed `orchctl`
binary):

```bash
python3 orchestration/orchctl.py [--project ID] [--json] <command> ...
```

- Root is fixed to the repository containing `orchestration/orchctl.py`; there is no `--root` option
  or root environment override. `init --idea-file`/`--config` resolve inside the repository and reject
  secret/env paths; the orchestrator shell additionally denies those flags.
- Project resolution: `--project` (before the subcommand), `ORCHESTRATION_PROJECT`,
  `.autonomous/ACTIVE_PROJECT`, or the single existing project. With multiple projects, pass
  `--project`.
- **Model lock:** `init` requires an active OpenCode session (`OPENCODE_SESSION_ID` + real
  `opencode api GET /api/session/<id>`) and stores an immutable `project.model_lock`
  (`provider/model#variant`, source, timestamp, plugin SHA-256). There is no env/config/default model
  fallback; raw shells without a session fail closed. All agents inherit the lock. `status` shows
  `model_lock` and `model_consistency`; `validate` fails on configuration inconsistency, plugin hash
  drift, open violations, or a completed task with `session_id` lacking a matching runtime
  observation. `VERIFIED` means OpenCode dispatch/runtime metadata matched the lock (not
  provider-side attestation); session-less scripted harnesses are `CONFIGURATION_VERIFIED`.
- All commands print JSON to stdout. Guard failures print `{"ok": false, "error": "..."}` to stderr
  and exit `2`. `validate` exits `1` when errors exist and prints the result JSON to stdout.
- **Only the orchestrator runs state-mutating commands.** Subagents write input/result/review files.
  The orchestrator's shell allowlist permits `python3 orchestration/orchctl.py *`, but explicitly
  denies approval-grant/deny, model-migrate, model-runtime-record, model-violation-resolve, `--model`,
  `--root`, `--idea-file`, `--config`, and env-prefix injection; only a human can grant/deny approvals,
  resolve violations, or migrate the model.
- Paths for `--file` are repository-relative (or absolute inside the repository); if not found at
  the repository root they are also tried relative to the project directory. Discovery/plan/
  alternative inputs must stay inside the project directory. Task results must stay inside the
  project directory; review files must stay inside `REVIEWS/<phase>/`.

## Initialization and read-only commands

```bash
python3 orchestration/orchctl.py init --idea "<text>" [--project-id ID] [--profile basic|standard|strict] [--config FILE]
# Human-only for model change: approval-request --action model_migration --new-model <canonical> --details "reason"
# then human approval-grant, then human model-migrate --model <canonical> --approval-id AP-NNN --reason "...".
# Human-only: session-bind --session-id SES (bind a session to a project in multi-project repos
# with distinct model locks; unbound sessions fail closed with MODEL_LOCK_AMBIGUOUS).
# (or human model-violation-resolve --violation-id MV-NNN --resolution "..." --evidence "...").
python3 orchestration/orchctl.py list
python3 orchestration/orchctl.py --project <id> status
python3 orchestration/orchctl.py --project <id> show        # full state.json
python3 orchestration/orchctl.py --project <id> validate    # read-only; JSON errors/warnings
python3 orchestration/orchctl.py --project <id> recover     # read-only recovery snapshot
python3 orchestration/orchctl.py config-show
python3 orchestration/orchctl.py --project <id> render      # re-render ALL derived Markdown
python3 orchestration/orchctl.py metrics
python3 orchestration/orchctl.py insights                   # writes .autonomous/INSIGHTS.md
```

`render` regenerates IDEA/README/REQUIREMENTS/ASSUMPTIONS/ARCHITECTURE/PLAN/WAVES/EXECUTION_DAG/
TASKS/STATE/RECOVERY/CHANGELOG/AGENT_ASSIGNMENTS/REVIEWS index/DECISIONS/ALTERNATIVES/QUALITY
views and (if accepted) FINAL_ACCEPTANCE from canonical state and plan/discovery JSON. It does not
rewrite source evidence (review/result JSON, ADR files, failure files).

## Discovery and planning

```bash
python3 orchestration/orchctl.py discovery-import --file .autonomous/projects/<id>/PLANNING/discovery.json
# DISCOVERY -> PLANNING; requires all 20 discovery_areas and required non-empty lists; writes
# REQUIREMENTS.md and ASSUMPTIONS.md.

python3 orchestration/orchctl.py plan-import --file .autonomous/projects/<id>/PLANNING/plan-v<N>.json
# PLANNING/REMEDIATION -> PLAN_REVIEW; version = previous + 1; validates schema, strict task/wave IDs,
# DAG, catalog profiles, protected owned paths, requirements coverage (every FR/NFR/US covered),
# mandatory wave gates and testing policy; archives previous plan views; preserves completed tasks
# and accepted waves; writes plan docs.

python3 orchestration/orchctl.py plan-approve --version <N>
# PLAN_REVIEW -> PLAN_APPROVED; requires designated-reviewer PASS reviews for all 8 planning
# dimensions on the current plan version and zero open blocking findings in any review.

python3 orchestration/orchctl.py plan-reject --reason "..."
# PLAN_REVIEW -> PLANNING; bounded by limits.max_plan_rounds.

python3 orchestration/orchctl.py recovery-start --problem "..."
# PLANNING/PLAN_REVIEW -> PLANNING; bounded by limits.max_recovery_attempts.

python3 orchestration/orchctl.py alternative-add --file <alternative-proposal.json> --planner <agent> --strategy "<name>"
# Requires active recovery problem; validates keys: approach, summary, tradeoffs, risks, feasibility.

python3 orchestration/orchctl.py recovery-conclude --choice ALT-NN --rationale "..."
# Selects a registered alternative; planner then writes the revised main plan.

python3 orchestration/orchctl.py replan --reason "..."
# PLAN_APPROVED/EXECUTING/FINAL_REVIEW/REMEDIATION -> PLANNING; requires no IN_PROGRESS task and
# replan_count < limits.max_replans. A direct plan-import from REMEDIATION also consumes one replan
# from the same budget. An active wave with only COMPLETED tasks returns to PENDING;
# accepted waves/completed tasks are preserved on the next plan-import; wave restart increments
# generation so old execution reviews cannot pass the new generation.
```

## Blockers, approvals, ADRs, failures

```bash
python3 orchestration/orchctl.py block --reason "..." [--type technical|feasibility|human_approval|...]
python3 orchestration/orchctl.py unblock --blocker-id B-NNN --resolution "..."
python3 orchestration/orchctl.py approval-request --action <guarded-action> --details "..."
# HUMAN-ONLY (the orchestrator is permission-denied):
python3 orchestration/orchctl.py approval-grant --approval-id AP-NNN --granted-by "<human identity>"
python3 orchestration/orchctl.py approval-deny --approval-id AP-NNN --reason "..."
python3 orchestration/orchctl.py decision-add --title "..." --status ACCEPTED --context "..." --decision "..." \
  --rationale "..." --consequences "..."
python3 orchestration/orchctl.py failure-add --reason "..." [--type ...] [--task-id T-NNN]
```

Guarded actions are listed in the project `config.json` under `autonomy.human_approval_required`
(e.g. `production_deploy`, `destructive_database_operation`, `git_push`, `change_access_controls`).
`approval-request` rejects actions not on that list. Only a human runs grant/deny; the orchestrator
records the human's stated identity if the user explicitly grants in conversation.

## Execution

```bash
python3 orchestration/orchctl.py wave-start W-N
# PLAN_APPROVED/EXECUTING -> EXECUTING; wave PENDING, all wave deps ACCEPTED, cross-wave task deps
# accepted; increments generation (invalidating earlier-generation execution reviews). The failed
# review round counter is reset only when a new plan version recreates the wave via replan/plan-import.

python3 orchestration/orchctl.py task-assign --task-id T-NNN --agent <agent-id> \
  [--override-reason "..."] [--session-id SES] [--worktree NAME]
# Requires PENDING task in active wave, deps COMPLETED, attempts < max_task_attempts, active writers
# < max_concurrent_writers, known catalog subagent, and no owned-path overlap in same tree. In
# default ownership mode shared-tree writers are serialized: only one non-worktree task may be
# IN_PROGRESS at a time (review/planning subagents still run in parallel).
# Agent defaults to task.agent_profile; a different agent requires --override-reason (recorded).
# There is no --model option: task.model is the immutable project lock model_id and
# task.model_lock_version is stamped; parent session mismatch (and agent model pins) block delegation.
# --worktree requires project config isolation.mode == "worktree" (default is ownership).
# Captures a workspace hash baseline (excluding state/heavy dirs) under BASELINES/ and increments attempts.

python3 orchestration/orchctl.py task-session --task-id T-NNN --session-id SES
# Record the OpenCode child session id returned by the subagent launch; child session model is checked
# via the session API (resolved-model CONFIGURATION_VERIFIED), mismatch blocks and records MV.

python3 orchestration/orchctl.py task-result --task-id T-NNN --file .autonomous/projects/<id>/RESULTS/T-NNN-attempt-K-<agent-id>.json
# Requires task IN_PROGRESS, model consistency pass, task.model/model_lock_version current, no open
# violation. If task.session_id exists a matching plugin primary runtime observation is REQUIRED
# (fail-closed; missing observation rejected with remediation; never forge). Session-less harness
# tasks are CONFIGURATION_VERIFIED. Compares the workspace against the assignment baseline:
# - symlink creation/modification and protected control-plane/secret changes are rejected;
# - orchestration evidence/plan/config changes and direct state.json tampering during the task are
#   detected and rejected;
# - every actual owned change must be declared and every declared file must have actually changed;
# - unowned/undeclared changes are rejected (no cross-task attribution bypass);
# - deliverables must be existing regular files within owned paths that were actually changed;
# - tests entries require {command, exit_code, summary, output}; completed+testing_required requires
#   at least one test with all exit_code == 0; test evidence is stored as self_reported and must be
#   independently checked by testing-reviewer (which may re-run allowed test commands).
# failed/blocked records failure; completed sets COMPLETED.

python3 orchestration/orchctl.py task-abort --task-id T-NNN --reason "..."
# Recovery for a crashed/timed-out IN_PROGRESS task with no result file: records FAILED with a
# failure record, actual owned changes, and any out_of_scope_changes observed. Does not pretend a
# result was submitted. Then task-retry or replan.

python3 orchestration/orchctl.py task-retry --task-id T-NNN --reason "..."
# FAILED/BLOCKED -> PENDING if attempts < max_task_attempts; clears assignment/baseline for a new attempt.

python3 orchestration/orchctl.py review-add --phase planning|execution|final [--wave W-N] --file <review.json> --session-id SES
# Enforces stage/phase, current plan/wave/final round, reviewer identity/dimension against the catalog,
# filename matching <dimension>-review*.json and unique/unregistered, independence, verdict/severity consistency, evidence under REVIEWS/<phase>/, duplicate-PASS
# rejection, execution reviews only after all wave tasks are COMPLETED, and wave failed-review-round
# limit (limits.max_wave_review_rounds). Assigns review/finding IDs; --session-id is REQUIRED:
# the reviewer session model is checked via the session API or a matching plugin runtime observation
# (fail-closed if unresolved); only the orchestrator can commission reviewer agents.

python3 orchestration/orchctl.py finding-resolve --finding-id F-NNN --resolution "..." --evidence "..."
# Marks an open finding RESOLVED with evidence. Old findings stay in history; blocking findings must
# be resolved (or superseded by a new reviewed plan/generation) before gates open.

python3 orchestration/orchctl.py wave-accept W-N
# Active wave -> ACCEPTED; all tasks COMPLETED, current-generation PASS reviews for required wave
# dimensions, no open blocking findings for the wave.

python3 orchestration/orchctl.py final-review-start
# All waves ACCEPTED, no active wave/blockers, final_round < limits.max_final_review_rounds ->
# FINAL_REVIEW; increments final_round.

python3 orchestration/orchctl.py final-reject --reason "..."
# FINAL_REVIEW -> REMEDIATION; use replan/plan-import to add remediation work.

python3 orchestration/orchctl.py project-accept --summary "..."
# FINAL_REVIEW -> ACCEPTED; current-round designated PASS user_acceptance review, zero open blocking
# findings (all phases), zero open blockers, all waves ACCEPTED, clean validation (including
# deliverables and coverage). Writes FINAL_ACCEPTANCE.md via render.
```

## Practical orchestration snippets

```bash
# Create and inspect (capture JSON in your own tooling; do not rely on jq being installed)
python3 orchestration/orchctl.py init --idea "..."
python3 orchestration/orchctl.py --project <project-id> status
python3 orchestration/orchctl.py --project <project-id> validate
python3 orchestration/orchctl.py --project <project-id> recover
```
