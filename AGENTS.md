# AGENTS.md

This file applies to `/home/dominik/orchestor` in addition to the global rules. It extends the global
Mandatory Project Quality Governance requirements and never weakens them.

**First step in every session:** load `project-quality-governance` with the `skill` tool, then read
`HANDOFF.md` and `PROJECT_STATUS.md` and verify the recorded Git/working-tree state against reality.

## What this is

An autonomous multi-agent engineering orchestration system for OpenCode V2. The primary agent is
`autonomous-orchestrator`; the deterministic state engine is `orchestration/orchctl.py`; agent
definitions live in `.opencode/agents/`; the shared protocol is the project skill
`autonomous-orchestration`; per-project state lives under `.autonomous/projects/<id>/`.

## Mandatory Project Quality Governance

- Canonical skill: `~/.config/opencode/skills/project-quality-governance/SKILL.md`
- **Governance profile:** STRICT (due to autonomous permissions/security risk; implementation
  verification follows the standard/full commands below).
- Persistent artifacts: `PROJECT_STATUS.md`, `PROJECT_PLAN.md`, `PROJECT_REQUIREMENTS.md`,
  `PROJECT_RISKS.md`, `PROJECT_DECISIONS.md`, `QUALITY_GATES.md`, `HANDOFF.md`, `decisions/`,
  `audit/`, `logs/`, `evidence/`, and development memory in `.agent-system-development/`.
- The repository is under Git on branch `master`; `.autonomous/**` is local runtime state and is
  git-ignored. Never invent a commit, and never commit/push without explicit authorization.

## Canonical commands

Run from the repository root.

```bash
# Unit/integration tests for the orchestration state engine (stdlib only)
python3 -m unittest discover -s orchestration/tests -v

# Syntax check for the state engine
python3 -m py_compile orchestration/orchctl.py

# Validate all agent definitions load in OpenCode V2
opencode debug agents >/dev/null

# Validate OpenCode configuration resolves
opencode debug config >/dev/null

# Governance state verifier (read-only; JSON report optional)
python3 scripts/verify_project_state.py --profile strict
python3 scripts/verify_project_state.py --profile strict --json --write-report audit/verification/latest-verification.json
python3 scripts/check_governance_consistency.py

# Scripted lifecycle check in an isolated temporary root
python3 orchestration/tests/smoke_lifecycle.py
```

No Python third-party packages or Node plugins are required. Do not add dependencies without approval.

## Layout

```text
.opencode/agents/              primary orchestrator + 28 specialist/reviewer subagents
.opencode/commands/            /autonomous and /autonomous-status commands
.opencode/skills/              autonomous-orchestration protocol and references
orchestration/orchctl.py       deterministic state engine (authoritative state writer)
orchestration/config.json      limits, models, review dimensions, autonomy boundaries
orchestration/agent-catalog.json  canonical agent inventory and delegation permissions
orchestration/tests/           unittest suite and smoke lifecycle script
.autonomous/projects/<id>/     per-project state, plans, tasks, reviews, results, evidence
.agent-system-development/     persistent development memory for this system
audit/, decisions/, docs/, logs/, evidence/, scripts/   governance and documentation
PROJECT_*.md, QUALITY_GATES.md, HANDOFF.md, README.md   project knowledge and handoff
```

## Orchestration rules for agents

- Load `autonomous-orchestration` before lifecycle work; use `orchctl` to mutate state and never hand-edit
  `state.json` or generated Markdown views.
- The orchestrator never edits production code; specialists own only their task `owned_paths`;
  reviewers write only review JSON under `REVIEWS/`; implementers write results under `RESULTS/`.
- Parallel writers only for dependency-ready tasks with disjoint owned paths. Never run two writers
  on the same path or shared tree.
- Independent reviews are mandatory: planner != planning reviewer; implementer != reviewer; final
  reviewer is independent. Unresolved `Blocker`/`High`/`Mid` findings block acceptance.
- Do not ask routine user questions after initialization. Stop only for a genuine safety boundary or
  human approval and persist it with `orchctl approval-request`.
- Never deploy, push, commit without authorization, delete user data, run destructive commands, or
  bypass permissions/security controls.

## Conventions

- Python standard library only; deterministic, read-only validation except explicit atomic writes.
- YAML frontmatter in OpenCode V2 agent/command/skill files uses only V2 fields (`permissions`,
  `mode`, `model`, `system` via body); no deprecated V1 fields.
- Generated views (`STATE.md`, `RECOVERY.md`, `CHANGELOG.md`, `PLAN.md`, etc.) are not edited by hand.
- Do not edit `~/.config/opencode` as part of this project; everything is repository-local.
