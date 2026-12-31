# JSON Schemas and Examples

All files are UTF-8 JSON. The CLI validates and rejects malformed inputs; do not bypass validation.

## 1. Discovery — `PLANNING/discovery.json`

Required top-level keys: `original_idea`, `interpreted_objective`,
`functional_requirements`, `non_functional_requirements`, `user_stories`, `assumptions`,
`open_questions`, `resolved_questions`, `constraints`, `risks`, `success_criteria`, `out_of_scope`,
`discovery_areas`.

```json
{
  "original_idea": "Short idea exactly as received",
  "interpreted_objective": "What will be built and why",
  "functional_requirements": [
    {
      "id": "FR-001",
      "description": "Users can create a note",
      "priority": "must",
      "acceptance_criteria": ["A created note is returned by the list operation"]
    }
  ],
  "non_functional_requirements": [
    {
      "id": "NFR-001",
      "category": "reliability",
      "description": "Notes survive process restart",
      "acceptance_criteria": ["A note written before restart is readable after restart"]
    }
  ],
  "user_stories": [
    {
      "id": "US-001",
      "role": "user",
      "goal": "store a note",
      "benefit": "remember information",
      "acceptance_criteria": ["User can create and list a note"]
    }
  ],
  "assumptions": ["Single-user local usage", "Python standard library is available"],
  "open_questions": [
    {"id": "Q-001", "question": "Should sync be supported?", "resolution": "Deferred; out of scope for v1"}
  ],
  "resolved_questions": ["Storage: local JSON file; rationale: zero dependencies"],
  "constraints": ["Must run offline", "No third-party packages"],
  "risks": ["Concurrent writes could corrupt the note file"],
  "success_criteria": ["All functional acceptance criteria pass", "No data loss on restart"],
  "out_of_scope": ["Multi-user sync", "Cloud backup"],
  "discovery_areas": {
    "functional_requirements": "FR-001/002 cover create and list; delete is implied by acceptance criteria",
    "non_functional_requirements": "NFR-001 durability",
    "intended_users": "Single local user",
    "user_journeys": "Create, list, delete a note",
    "business_objectives": "Personal note capture",
    "expected_behavior": "CLI prints notes and clear errors",
    "edge_cases": "Empty text, missing note",
    "error_handling": "Non-zero exit and actionable message",
    "security_requirements": "No secret logging; local file permissions",
    "performance_expectations": "N/A: tiny local dataset",
    "scalability": "N/A: single-user local tool",
    "integration_requirements": "N/A: no external integrations",
    "data_requirements": "Local JSON file; corrupt file reported",
    "infrastructure_requirements": "Python standard library",
    "operational_requirements": "No service; notes file is user-managed",
    "ux_ui_expectations": "Simple CLI help and errors",
    "accessibility": "N/A: terminal text output",
    "maintainability": "Small module with tests and README",
    "testing_requirements": "Unit tests for CRUD and errors",
    "deployment_lifecycle": "Local script; no deployment"
  }
}
```

Rules:

- IDs: `FR-NNN`, `NFR-NNN`, `US-NNN`; unique within each list. All required lists must exist;
  FR, NFR, user_stories, assumptions, constraints, risks, success_criteria, and out_of_scope must be
  non-empty. If no constraint/risk exists, state that explicitly as a string.
- `functional_requirements` and `non_functional_requirements` require `acceptance_criteria` (non-empty
  strings); NFR requires `category`; user stories require `role`, `goal`, `benefit`, and
  `acceptance_criteria`.
- `discovery_areas` must be an object with a non-empty string for each of the twenty areas:
  `functional_requirements`, `non_functional_requirements`, `intended_users`, `user_journeys`,
  `business_objectives`, `expected_behavior`, `edge_cases`, `error_handling`,
  `security_requirements`, `performance_expectations`, `scalability`, `integration_requirements`,
  `data_requirements`, `infrastructure_requirements`, `operational_requirements`,
  `ux_ui_expectations`, `accessibility`, `maintainability`, `testing_requirements`,
  `deployment_lifecycle`. Use `N/A: reason` when genuinely irrelevant; never omit an area.
- Put unresolved items in `open_questions` with a resolution plan; never silently omit them.

## 2. Plan — `PLANNING/plan-v<N>.json`

Required top-level keys: `planner`, `summary`, `architecture`, `tasks`, `waves`, `quality_strategy`,
`risks`. `plan_version` is assigned by the CLI (must not be relied upon from the input).

```json
{
  "planner": "implementation-planner",
  "summary": "One-paragraph implementation strategy",
  "architecture": {
    "overview": "Target architecture description",
    "components": [{"name": "notes-store", "responsibility": "Atomic JSON persistence"}],
    "interfaces": ["CLI command contract", "notes.json file schema"],
    "data_flows": ["CLI -> store -> notes.json"],
    "integration_points": ["None external"],
    "dependency_changes": ["None (standard library only)"],
    "decisions": [
      {"title": "Use JSON file storage", "decision": "Atomic JSON file", "rationale": "Small scope, no server", "alternatives": ["SQLite"]}
    ],
    "alternatives_considered": ["SQLite", "In-memory only"]
  },
  "tasks": [
    {
      "id": "T-001",
      "wave": "W1",
      "title": "Implement notes store",
      "objective": "Provide CRUD persistence for notes",
      "description": "Implement atomic JSON store and unit tests.",
      "expected_output": "notes.py with create/list/delete and passing tests",
      "inputs": ["REQUIREMENTS.md", "PLANNING/discovery.json"],
      "depends_on": [],
      "owned_paths": ["notes.py", "tests/test_notes.py"],
      "agent_profile": "backend-engineer",
      "complexity": "medium",
      "risk": "medium",
      "covers": ["FR-001", "FR-002", "NFR-001", "US-001"],
      "acceptance_criteria": ["create/list/delete work", "restart preserves notes"],
      "testing_required": true,
      "review_required": true
    }
  ],
  "waves": [
    {
      "id": "W1",
      "objective": "Deliver the core store",
      "tasks": ["T-001"],
      "depends_on": [],
      "expected_outputs": ["notes.py", "passing unit tests"],
      "integration_requirements": ["Run full unit test suite after wave"],
      "review_gates": ["code", "testing", "security"],
      "completion_criteria": ["All tasks completed", "Required reviews PASS", "No blocking findings"]
    }
  ],
  "quality_strategy": {
    "unit_tests": "python3 -m unittest discover -s tests -v",
    "integration_tests": "CLI smoke test",
    "e2e_tests": "Not applicable: local library/CLI",
    "regression_tests": "Re-run all unit tests after every change",
    "static_analysis": "python3 -m py_compile",
    "security": "security review of input handling and file permissions",
    "performance": "Not applicable for small local data; record measured latency if needed",
    "ux_ui": "CLI help and actionable error messages",
    "documentation": "README with usage examples",
    "verification_commands": ["python3 -m unittest discover -s tests -v"]
  },
  "risks": [
    {"id": "R-001", "category": "technical", "description": "Partial write corrupts notes", "probability": "low", "impact": "high", "mitigation": "Atomic temp-file replace"}
  ]
}
```

Plan rules:

- Task `id` and `wave` must match `[A-Za-z0-9][A-Za-z0-9_-]{0,63}` (no slashes/dots; prevents path
  traversal). IDs are unique.
- Task `agent_profile` must be a subagent in `orchestration/agent-catalog.json`; do not include any
  model field. Every task inherits the immutable project model lock (`task.model = model_lock.model_id`,
  `model_lock_version` stamped at assignment), enforced by the pinned runtime plugin.
- Each task's `owned_paths` are repo-relative globs and must not overlap protected paths
  (`.autonomous/**`, `.opencode/**`, `.git/**`, `orchestration/**`, `scripts/**`, `opencode.json`);
  secret/env files are additionally rejected as actual changed paths. Parallel tasks must not have
  overlapping owned paths. `complexity` ∈ low|medium|high; `risk` ∈ low|medium|high|critical.
  `depends_on` lists task IDs; defaults `testing_required`/`review_required` true if omitted. If
  `quality.require_tests_for_implementation` is true only `documentation-engineer` tasks may set
  `testing_required=false`.
- `covers` is a non-empty list of discovered requirement IDs (`FR-NNN`, `NFR-NNN`, `US-NNN`); the union
  across all tasks must cover every discovered requirement; unknown IDs are rejected. Coverage is
  rendered in PLAN.md and FINAL_ACCEPTANCE.md.
- Each wave needs non-empty `expected_outputs`, `integration_requirements`, `review_gates`,
  `completion_criteria`; `review_gates` must contain every `wave_required_review_dimensions` entry
  from config. Wave/task graphs must be acyclic, and a task may only depend on a task in the same or a
  predecessor wave.
- To replan after accepted waves: keep accepted wave task membership and completed task IDs/waves;
  new plan versions automatically preserve their status/evidence.

## 3. Review — `REVIEWS/<phase>/<name>.json`

```json
{
  "reviewer": "plan-architecture-reviewer",
  "dimension": "architecture",
  "verdict": "PASS",
  "summary": "Architecture is coherent and traceable to requirements.",
  "findings": [
    {
      "severity": "Low",
      "category": "docs",
      "description": "Component responsibility for config validation is implicit.",
      "evidence": "ARCHITECTURE.md:section Components",
      "component": "architecture",
      "fix": "Optionally name the config validation owner.",
      "acceptance": "Component table names an owner."
    }
  ]
}
```

- `findings` must be a list (may be empty). Severity ∈ `Blocker`, `High`, `Mid`, `Low`.
- `PASS` must not contain Blocker/High/Mid findings; `FAIL` must contain at least one.
- `reviewer` and `dimension` values: planning dims `architecture`, `feasibility`, `security`,
  `performance`, `maintainability`, `testing`, `execution-parallelism`, `ux-ui`; execution dims at
  least `code`, `testing`, `security` (plus `performance`, `ux-ui` when relevant); final dim
  `user_acceptance`.
- Reviewer identity/dimension is validated against `agent-catalog.json`: planning reviewers are the
  eight `plan-*-reviewer` agents for their catalog dimension; execution reviewers are `code-reviewer`
  (`code`), `testing-reviewer` (`testing`), `security-reviewer` (`security`),
  `performance-reviewer` (`performance`), `ux-reviewer` (`ux-ui`); final reviewer is
  `acceptance-reviewer` (`user_acceptance`). Unknown reviewers or mismatched dimensions are rejected.
- Independence: planning reviewer ≠ planner/orchestrator; execution reviewer ≠ wave implementers;
  final reviewer ≠ any implementer/orchestrator. Review file must be under `REVIEWS/<phase>/`.
- Each reviewer may edit only its own review filename prefix (e.g. `code-review*.json`,
  `architecture-review*.json`, `user-acceptance-review*.json`); cross-reviewer file edits are denied
  and `review-add` rejects mismatched filenames.
- The review filename must start with `<dimension>-review` (final: `user-acceptance-review`) and be
  unique: a path already registered in state cannot be reused (stored review files are immutable and
  hash-verified by `validate`). Execution reviews are accepted only after every task in the wave is
  COMPLETED; duplicate PASS reviews for the same reviewer/dimension/scope are rejected. Execution FAIL reviews count toward
  `limits.max_wave_review_rounds`; once reached, replan or block instead of adding more reviews.
- Old reviews remain in history; wave generation and plan version/final round determine which
  reviews count for a gate.

## 4. Task result — `RESULTS/<task>-attempt-<n>-<agent-id>.json`

```json
{
  "agent": "backend-engineer",
  "status": "completed",
  "summary": "Implemented atomic notes store and tests.",
  "deliverables": ["notes.py", "tests/test_notes.py"],
  "files_changed": ["notes.py", "tests/test_notes.py"],
  "tests": [
    {"command": "python3 -m unittest discover -s tests -v", "exit_code": 0, "summary": "6 tests passed",
     "output": "Ran 6 tests ... OK"}
  ],
  "findings": [],
  "risks": ["No file locking across processes; documented limitation"],
  "assumptions": ["Single-process CLI usage"],
  "dependencies": [],
  "recommended_next_actions": ["Run code and security review"]
}
```

- `status` ∈ completed|failed|blocked; `agent` must equal the assigned agent. On failure/blocked,
  explain reason and blockers; do not claim completion.
- `deliverables`: existing regular repository files within `owned_paths` that were actually
  created/changed by this attempt; symlinks, protected/unowned paths and `evidence:` shortcuts are
  rejected.
- The result file must use the agent suffix: `RESULTS/<task>-attempt-<n>-<agent-id>.json`.
- `files_changed`: MUST equal the actual workspace changes attributable to this attempt within
  `owned_paths` (the CLI compares a hash/symlink baseline captured at `task-assign`). Omitting actual
  changes, listing unchanged files, symlink changes, or touching unowned/protected paths is rejected.
  Unchanged files are not listed. Orchestration evidence/review/plan/config files and direct
  `state.json` tampering during task execution are detected and rejected.
- `tests`: list of `{command, exit_code, summary, output}` with non-empty captured output. For
  `completed` with `testing_required: true`, at least one test is required and every exit code must
  be 0. Entries are stored with `self_reported: true`; independent `testing-reviewer` review
  (and allowed test re-execution) is required before wave acceptance. Never fabricate runs.
- If a session crashed without producing a result file, the orchestrator uses `task-abort` instead of
  forging a result; it records failure and observed changes.

## 5. Alternative proposal — `PLANNING/alternative-proposal-*.json`

```json
{
  "approach": "Replace external queue with SQLite-backed outbox",
  "summary": "Keeps the same user outcomes while removing unavailable infrastructure",
  "tradeoffs": ["Adds a local schema migration", "Less horizontal scale"],
  "risks": ["Migration must be reversible"],
  "feasibility": "Feasible with the current stack; requires one migration task and a rollback test"
}
```

All five keys are required; `tradeoffs` and `risks` must be non-empty lists.

## 6. Agent YAML report (all delegated agents)

```yaml
task_id: "T-001"
agent_id: "backend-engineer"
status: completed
summary: "Implemented notes store with tests."
deliverables: ["notes.py", "tests/test_notes.py"]
files_changed: ["notes.py", "tests/test_notes.py"]
tests_executed: ["python3 -m unittest discover -s tests -v"]
tests_passed: ["6 tests passed"]
tests_failed: []
findings: []
risks: ["Single-process locking only"]
assumptions: ["Local usage"]
dependencies: []
recommended_next_actions: ["Request independent code/security review"]
```
