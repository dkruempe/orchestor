# Lifecycle Playbook

> Convention: `orchctl ...` below is shorthand for `python3 orchestration/orchctl.py ...` run from
> the repository root. The orchestrator shell allowlist matches the full `python3 ...` form.

## 1. Initialization and resume

**New idea:**
1. `python3 orchestration/orchctl.py list` — check for an obvious existing project; do not duplicate.
2. `python3 orchestration/orchctl.py init --idea "<verbatim short idea>"`.
3. Record returned project id; use `--project <id>` on all later CLI calls (or set
   `ORCHESTRATION_PROJECT`).
4. Delegate `idea-discovery` with the project path and repository context.

**Resume / restart / compaction:**
1. Read `STATE.md` and `RECOVERY.md` in the project directory.
2. Run `orchctl validate` and `orchctl recover`. Fix validation errors first (they indicate state
   drift, missing evidence, or guard inconsistencies).
3. Inspect each IN_PROGRESS task: verify recorded session id, worktree, owned files, and actual
   deliverables. Use `opencode session` tools if available; never assume a session still runs.
4. Compare state with repository (`git status`/`git diff` or file listing) and reconcile:
   - completed task with missing deliverables/result -> validation error; recreate evidence or
     reopen deliberately via orchestrator (documented in history).
   - in-progress task whose session is gone/aborted and no result file exists -> run
     `orchctl task-abort --task-id ... --reason "session lost"` (records observed owned changes and
     out_of_scope_changes, sets FAILED), then `task-retry` or `replan` as appropriate. Do not forge a
     task-result file as the implementer.
   - stale lock artifacts are impossible due to flock; never delete `.autonomous` data.
5. Resume at the next action from `recover`; never repeat accepted waves.

## 2. Discovery (Grill-Me)

Delegate `idea-discovery` with: project id, idea, repo paths, existing docs, constraints, and any
domain hints. The agent generates and answers the twenty-area questionnaire, persists
`PLANNING/discovery.json`, and returns a report.

Orchestrator checks:
- All 20 areas are represented or explicitly N/A/deferred.
- Requirements are testable (acceptance criteria), assumptions are explicit, unknowns are not
  converted silently to facts, out-of-scope is stated, security/performance/accessibility/ops are
  addressed proportionally.
- No production code or plan was written.

Then run `orchctl discovery-import --file ...`; on validation error, send the exact error to
`idea-discovery` for correction (do not hand-edit its file unless no agent available; document
delegation failure). After import, stage is PLANNING. Record key scope decisions via `decision-add`
when material.

## 3. Planning

Delegate `implementation-planner` with: project id, requirements/assumptions paths, repo survey
instructions, plan schema, project config snapshot, existing constraints, and any ADRs. It must write
`PLANNING/plan-v<N>.json`.

Orchestrator pre-check before import: architecture clear and not overengineered; tasks atomic,
assignable, profile-valid, owned paths disjoint for parallel tasks; waves have required gates;
quality strategy includes exact commands and mandatory review; risks have mitigations; no code was
written. Then `orchctl plan-import --file ...`.

If planner reports infeasibility:
1. Request detailed constraints: which requirement, why, what would change it.
2. `orchctl recovery-start --problem "<precise problem>"`.
3. Commission at least two genuinely different `alternative-planner` proposals when feasible
   (different architecture/technology/scope/incremental strategy).
4. Register each with `orchctl alternative-add --file ... --planner alternative-planner --strategy ...`.
5. Obtain an independent feasibility review of the alternatives (write a review JSON under
   REVIEWS/planning or use plan-feasibility reviewer; register via `plan-import`/planning review
   is not available in PLANNING stage, so record feasibility review JSON as evidence and include in
   `decision-add`/rationale; the formal plan review happens after the revised plan is imported).
6. `orchctl recovery-conclude --choice ALT-NN --rationale "..."`; ask planner for revised plan.
7. If attempts reach `max_recovery_attempts`, `orchctl block --type feasibility --reason ...` and
   document the closest feasible alternative and exact blocker. Do not spin.

## 4. Plan review

After import, launch **all required planning review dimensions** independently and in parallel:
`architecture`, `feasibility`, `security`, `performance`, `maintainability`, `testing`,
`execution-parallelism`, `ux-ui`. Each reviewer reads the plan/repo and writes
`REVIEWS/planning/<dimension>-review-<unique-suffix>.json`. Register each with:

```bash
orchctl review-add --phase planning --file .autonomous/projects/<id>/REVIEWS/planning/<dimension>-review.json --session-id <reviewer-session-id>
```

Consolidate findings:
- **Blocking (Blocker/High/Mid) or FAIL verdict:** do not approve. Options:
  1. `plan-reject --reason "..."`; send consolidated findings to a fresh `implementation-planner`
     subagent (or continue the exact previously returned planner sessionID; never pass a placeholder
     like `ses`); planner writes next plan version; re-import (stage returns to PLAN_REVIEW) and
     re-run reviews for the new version.
  2. If the plan is otherwise correct and only small evidence/resolution gaps exist, resolve
     findings only after actual correction + evidence (`finding-resolve`) and obtain a fresh PASS
     review for the dimension (new review record). Merely resolving without a new review for
     changed scope is insufficient.
- Resolve old planning findings with evidence referencing the new plan version and review IDs, so
  `plan-approve` sees no open blocking findings.
- When all 8 dimensions have PASS for the current plan version and no open blocking findings:
  `orchctl plan-approve --version <N>`.
- `max_plan_rounds` caps plan-reject cycles; once reached, escalate to recovery or block with
  evidence. A new review round needs new information/changes, not repeated identical prompts.
- Reviewers are validated against the catalog role/dimension and must be independent; duplicate PASS
  reviews for the same scope are rejected. `max_wave_review_rounds`, `max_final_review_rounds` and
  `max_replans` bound execution/final/replanning loops. Reaching a limit requires replan/block, not
  spinning.

## 5. Wave execution

1. Pick a PENDING wave whose `depends_on` are all ACCEPTED (topological order). `orchctl wave-start W-N`.
2. Compute ready tasks: PENDING tasks whose task dependencies are COMPLETED. In default ownership
   mode assign one shared-tree writer at a time (`max_concurrent_writers` applies to worktree
   isolation); owned paths must still be disjoint.
3. For each ready task:
   - Choose the specialist agent: task `agent_profile` is the default and must match unless a
     deliberate substitution is recorded with `--override-reason`. There is **no model selection**:
     every agent inherits the immutable project model lock; do not use `--model` (removed) or switch
     models/fallback. Only the orchestrator launches phase reviewers.
   - `orchctl task-assign --task-id ... --agent ... [--override-reason ...]
     [--worktree ...]`. A parent session model mismatch blocks assignment and records an MV
     violation. A baseline workspace hash snapshot is captured automatically; the task result must
     account for actual changes. `--worktree` is rejected unless the project config
     `isolation.mode` is `"worktree"` (default `"ownership"`).
   - Launch subagent with full task packet (see SKILL.md delegation rules), including exact result
     path `RESULTS/<task-id>-attempt-<n>-<agent-id>.json`. Do not assign dependent tasks yet. Record
     the returned session id with `orchctl task-session` immediately; the plugin records a runtime
     observation for the task session. If task-result rejects due to a missing runtime observation,
     verify plugin load/hash, then task-abort + task-retry/rerun within attempts (never forge).
   - In default ownership mode shared-tree implementation writers are serialized: only one task may
     be IN_PROGRESS at a time. Parallel `subagent` launches apply to independent read-only
     planning/review work (or explicitly enabled worktree tasks); never run concurrent shared-tree
     writers.
4. As each subagent reports:
   - Inspect deliverables and changed files (read/diff). Reject claims without evidence.
   - Confirm result JSON path/attempt; run `orchctl task-result --task-id ... --file ...`. The CLI
     rejects omitted/undeclared workspace changes, unchanged listed files, unowned/protected changes,
     missing deliverables, missing captured test output, and failing required tests. Tests are marked
     `self_reported` and independently checked by `testing-reviewer` (including allowed test re-runs).
   - If `completed`: task moves to COMPLETED. If failed/blocked: failure recorded; then:
     - crashed/timed-out agent with no result: `task-abort --reason ...` (allowed while IN_PROGRESS;
       records observed changes/out-of-scope changes), then retry/replan;
     - minor issue: `task-retry --reason ...` (attempts bounded), provide extra context/reduced
       scope or split/reassign the task via replan (never switch models);
     - plan defect: `replan`, add/replace tasks in new version, re-review plan;
     - no responsible fix within limits: `block` with failure evidence.
5. When all tasks in the active wave are COMPLETED:
   - Run independent execution reviews only after **all** wave tasks are COMPLETED: `code`,
     `testing`, `security` mandatory; add `performance` and `ux-ui` when relevant. Reviewers use
     their catalog identity/dimension; unknown/mismatched reviewers, premature reviews, duplicate PASS
     reviews and execution reviews after `max_wave_review_rounds` FAIL reviews are rejected.
     `testing-reviewer` may re-run allowed canonical tests to independently check self-reported test
     evidence. Register with `orchctl review-add --phase execution --wave W-N --file ... --session-id <reviewer-session-id>`.
   - On blocking findings that require code changes: `orchctl replan --reason "..."` is allowed
     when no task is `IN_PROGRESS`. It returns the current wave to `PENDING`, preserves completed
     tasks, and enters `PLANNING`. Add remediation task(s) (same wave or a new wave) in the next plan
     version, re-import, re-review/approve the plan, start the wave again (generation increments),
     execute the new tasks, and run fresh execution reviews. Old findings stay in history until
     resolved with evidence. Never accept a wave with open blocking findings.
   - For findings that need evidence/clarification only, obtain a new PASS review after the
     evidence exists, resolve old findings via `finding-resolve --evidence ...`, and re-register.
     Old findings stay in history until resolved.
   - `orchctl wave-accept W-N` only when all tasks are COMPLETED, current-generation PASS reviews
     exist for required dimensions, and no blocking wave findings are open.

6. After all waves are ACCEPTED and no current wave: `orchctl final-review-start`.

## 6. Final acceptance

1. `final-review-start` increments `final_round` and moves to FINAL_REVIEW.
2. Delegate `acceptance-reviewer` with original idea, spec, plan, all waves, quality/review/result/
   test evidence, docs, and delivered files. It answers the 12 acceptance questions and writes
   `REVIEWS/final/user-acceptance-review.json`.
3. Register with `orchctl review-add --phase final --file ... --session-id <reviewer-session-id>`.
4. If any blocking finding or FAIL:
   - `final-reject --reason "..."` → REMEDIATION.
   - `replan --reason "..."` → PLANNING; add remediation tasks/wave in new plan version; re-import;
     re-run planning reviews; execute remediation; re-run wave reviews; `final-review-start` again.
   - Resolve prior findings with evidence, not by deletion.
5. If PASS and no open blocking findings/blockers and validation clean:
   `orchctl project-accept --summary "..."`.
6. Report in German/appropriate user language (per user request): architecture, agent inventory,
   lifecycle, measurements/evidence, verified vs unverified, limitations, next actions.

## 7. Recovery and failure matrix

| Situation | Detection | Recovery |
| --- | --- | --- |
| Agent crash/timeout/incomplete | missing result/deliverable, session gone, validation error | collect actual files, `task-result` failed or retry with context; verify session before retry |
| Repeated task failure | attempts at max | replan (split/replace task) or block with evidence |
| Plan infeasible | planner report or feasibility review FAIL | bounded alternative planning + independent feasibility review + revised plan |
| Conflicting planning results | review findings conflict | orchestrator decides, records `decision-add` ADR; revise plan; re-review |
| Ownership conflict | `task-assign` rejection / validation error | do not launch second writer; sequence or replan disjoint tasks |
| State inconsistency | `validate` errors | reconcile with actual repo; rerun guarded import/result; never hand-edit state |
| Interrupted session/context loss | new session / compaction | read STATE/RECOVERY, recover, validate, verify sessions/files |
| Failed review gate | FAIL verdict/open blocking finding | remediate, resolve with evidence, new PASS review |
| Failed final acceptance | `final-reject` | remediation wave via replan; repeat final review |

## 8. Worktree mode (optional, disabled by default)

The orchestrator does **not** have permission to run `opencode run` or arbitrary agents; all default
delegation uses the native `subagent` tool with the catalog allowlist and depth limit. Default
isolation mode is `ownership` (shared tree, disjoint owned paths). `--worktree` assignment is rejected
unless the project config sets `isolation.mode: "worktree"`.

If a human enables worktree mode, a safe implementation must provide a reviewed wrapper that allows
only catalog subagents and forbids `--auto`; worktrees require a committed Git baseline and do not
contain uncommitted state/plan files, so task packets/state must be copied or read via absolute paths.
Integration must be serial with review and no push. Until such a wrapper exists and is tested, worktree
execution is out of scope of the automated lifecycle.
