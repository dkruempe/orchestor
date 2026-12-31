---
name: Autonomous Orchestration
description: Operating protocol for the autonomous multi-agent engineering lifecycle. Use when orchestrating discovery, planning, execution waves, reviews, recovery, or final acceptance with orchestration/orchctl.py.
---

# Autonomous Orchestration Protocol

This skill is the shared operating manual for the orchestrator, planners, specialist engineers, and
reviewers in this repository. Roles and permissions live in `.opencode/agents/`; deterministic state
lives under `.autonomous/projects/<id>/` and is mutated only by `orchestration/orchctl.py`.

## Non-negotiable invariants

1. **State is canonical on disk.** `state.json` is written only by `orchctl`; Markdown views are
   derived. Never hand-edit state or generated views. After any mutation, read the JSON output and
   exit code.
2. **The orchestrator owns the lifecycle; specialists own their work.** The orchestrator never edits
   production code and never reviews its own or a specialist's work as a substitute for independent
   review. Implementers never edit plans/state or review their own deliverables.
3. **No routine user questions.** Resolve ambiguity from the repository, requirements, research, and
   specialist input. Stop only at a genuine safety boundary or required human approval; persist the
   request and continue independent work.
4. **Evidence over claims.** A task is complete only when deliverables exist, the actual workspace
   diff against the assignment baseline matches declared `files_changed` within `owned_paths`, test
   output is recorded (and independently checked by `testing-reviewer`), and `orchctl task-result`
   accepted the result. A review is real only if from the designated catalog reviewer for that
   dimension, independent, and registered with `orchctl review-add`; execution reviews happen only
   after all wave tasks are COMPLETED.
5. **One writer per shared tree.** In the default ownership mode only one shared-tree implementation
   task may be `IN_PROGRESS` at a time; execution writers are serialized. Parallelism applies to
   read-only planning/review subagents (and would require explicit worktree isolation for writers,
   which is disabled by default). Register every writer with `task-assign` before launch; verify
   `task-result` and `validate`.
6. **Quality gates are hard gates.** Unresolved `Blocker`, `High`, or `Mid` findings block wave and
   final acceptance. Low findings are advisory. Required dimensions are configured in the project
   config snapshot. Configured limits (`max_plan_rounds`, `max_recovery_attempts`,
   `max_wave_review_rounds`, `max_final_review_rounds`, `max_replans`, attempts, concurrent writers)
   are hard stops; when reached, replan or block with evidence instead of looping.
7. **Safety boundaries require human approval.** Never self-grant. Never commit, push, deploy, delete
   user data, open external communication, change access controls, or publish secrets without explicit
   authorization recorded through `orchctl approval-request` (and grant by a human).
8. **Recovery is evidence-based.** On resume, read `STATE.md` and `RECOVERY.md`, run `validate` and
   `recover`, verify sessions and files, and resume from the last verified checkpoint. Never repeat
   `COMPLETED` tasks or `ACCEPTED` waves without evidence they are invalid.

## Entry and state commands

In this protocol, `orchctl <args>` is shorthand for the exact invocation
`python3 orchestration/orchctl.py <args>` from the repository root; no `orchctl` binary is installed
and the orchestrator shell allowlist matches the `python3 orchestration/orchctl.py ...` form. Run
state-changing commands only through the CLI (exact reference: `references/cli.md`):

```bash
python3 orchestration/orchctl.py init --idea "<verbatim user idea>"
python3 orchestration/orchctl.py status
python3 orchestration/orchctl.py recover
python3 orchestration/orchctl.py validate
```

A project directory is `.autonomous/projects/<project-id>/`. Unless one project exists or
`ORCHESTRATION_PROJECT` is set, pass `--project <id>` before the subcommand, for example:

```bash
python3 orchestration/orchctl.py --project 20261229-notes-app status
```

## Lifecycle at a glance

| Stage | Orchestrator action | Guarded transition |
| --- | --- | --- |
| `DISCOVERY` | Delegate `idea-discovery` to write `PLANNING/discovery.json` | `discovery-import --file ...` → `PLANNING` |
| `PLANNING` | Delegate `implementation-planner` to write `PLANNING/plan-vN.json`; on infeasibility run recovery | `plan-import --file ...` → `PLAN_REVIEW` |
| `PLAN_REVIEW` | Run eight independent planning reviews; consolidate findings and revisions | `plan-approve --version N` → `PLAN_APPROVED`, or `plan-reject --reason ...` → `PLANNING` |
| `PLAN_APPROVED` | Choose a dependency-ready wave | `wave-start <wave>` → `EXECUTING` |
| `EXECUTING` | Assign/launch parallel ready tasks; register results; run execution reviews | `wave-accept <wave>` when all gates pass; repeat; then `final-review-start` |
| `FINAL_REVIEW` | Delegate `acceptance-reviewer`; register final review | `project-accept --summary ...` → `ACCEPTED`, or `final-reject --reason ...` → `REMEDIATION` |
| `REMEDIATION` | `replan --reason ...`; add remediation wave in new plan version | `plan-import` → `PLAN_REVIEW` → ... |
| `BLOCKED` | Resolve blocker or wait for human approval; continue independent work if safe | `unblock --blocker-id ... --resolution ...` |

Detailed playbooks, failure handling, and recovery: `references/lifecycle.md`.

## Delegation rules

- Subagents have fresh context. Provide: task id, project id, objective, workspace/project paths,
  relevant requirement/plan excerpts or paths, owned paths, dependencies, acceptance criteria,
  verification commands, model/attempt context, and expected output paths/report contract.
- Use the native `subagent` tool with the catalog agent ID (the orchestrator has no `opencode run`
  permission). Independent calls in the same turn run in parallel. Record returned session IDs with
  `orchctl task-session --task-id ... --session-id ...`. Use the task's `agent_profile`; a deliberate
  substitution requires `task-assign --override-reason`. If a session crashes with no result file,
  use `task-abort --reason` (not a forged result), then retry or replan.
- Nested delegation is allowed only for agents whose permissions/catalog allow it and stops at
  OpenCode's `subagent_depth` (2). A parent remains responsible for its delegates' quality and must
  not let a delegate modify state, the global plan, or unowned files.
- Never ask a reviewer to review work they implemented; the CLI rejects known independence
  violations. Reviewers must inspect actual artifacts and give evidence, not blanket approval.

## Model and agent selection

Select the specialist profile from `orchestration/agent-catalog.json` based only on the task's
specialty, language, stack, capability and risk. There is **no role-based model selection**.
`orchctl init` captures the actual initial OpenCode session model (`provider/model#variant`) into an
immutable per-project `model_lock`; all 29 agents have no `model:` frontmatter and inherit it; every
subagent, reviewer, planner, recovery and nested delegation is enforced by the SHA-256-pinned
`.opencode/plugins/model-lock.ts` hook. Never pass/record a model override (there is no `--model`
option), never switch/fallback to another model or provider, and never request a model change in
conversation except through the human-authorized structured `model_migration` approval flow. On a
model mismatch the system fails closed: stop the task, preserve evidence, and follow `recover`/
remediation (`model-violation-resolve` or approved `model-migrate` by a human). Only the orchestrator
commissions phase reviewers; other agents cannot delegate reviewer agents.

## Review contract

Reviewers write one JSON file under `REVIEWS/<phase>/` with a filename starting with
`<dimension>-review` (final: `user-acceptance-review`) and a unique suffix per plan version/wave
generation/final round; registered paths are immutable and cannot be reused. The orchestrator
registers it:

```json
{
  "reviewer": "plan-architecture-reviewer",
  "dimension": "architecture",
  "verdict": "PASS",
  "summary": "Evidence-backed summary",
  "findings": [
    {
      "severity": "High",
      "category": "testing",
      "description": "Missing negative test for ...",
      "evidence": "PLAN.md:...",
      "component": "task T-003",
      "fix": "Add a task ...",
      "acceptance": "Reviewer verifies a failing-first test exists ..."
    }
  ]
}
```

`PASS` requires no Blocker/High/Mid findings; `FAIL` requires at least one. The CLI assigns finding
IDs and enforces independence. Resolve findings with `orchctl finding-resolve --finding-id ...
--resolution ... --evidence ...` only after verifying remediation; a new review round must confirm.

## Task result contract

Implementers write only their own `RESULTS/<task-id>-attempt-<n>-<agent-id>.json` (schema in `references/schemas.md`) and return
the YAML report contract. `files_changed` must equal the actual workspace changes within owned paths;
deliverables must exist; tests require `output` and are marked `self_reported` until independently
checked by `testing-reviewer` (which may re-run canonical tests). The CLI rejects undeclared/unowned/
protected changes, missing deliverables, and missing/failing test evidence.

## Safety and permissions

Read `references/security.md` before any action outside ordinary repository edits and local tests.
Guarded actions are listed in the project config snapshot under `autonomy.human_approval_required`.
When one is needed: request approval, record the blocker/limitation, continue independent work, and
never bypass permissions or security controls.

## Output report contract

All delegated agents end with:

```yaml
task_id: ""
agent_id: ""
status: completed   # completed | failed | blocked
summary: ""
deliverables: []
files_changed: []
tests_executed: []
tests_passed: []
tests_failed: []
findings: []
risks: []
assumptions: []
dependencies: []
recommended_next_actions: []
```

The orchestrator's turn ends with this contract plus current stage/plan/wave, actions executed and
outcomes, delegated sessions, evidence paths, blockers, and next actions.
