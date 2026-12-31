# ADR-0003: Explicit deny-all permissions, allowlists, and human-only approval CLI path

Status: ACCEPTED
Date: 2026-12-29
Decision owner: autonomous-orchestrator (principal architect)
Related requirements: FR-003, NFR-006, SEC-001, SEC-002, SEC-006
Related tasks: TASK-002, TASK-004, TASK-005

## Context

OpenCode V2 starts every agent with a base allow-all policy. The initial architecture review found
that deny-lists left shell, `execute`/Code Mode, MCP, skill, external-directory and secret-read gaps,
allowed the orchestrator to invoke `approval-grant` through its broad orchctl shell rule, and allowed
`opencode run` to launch arbitrary agents/`--auto` beyond the subagent allowlist.

## Decision

1. Every custom agent starts with an explicit `*`/`*` deny rule, then allows only required actions.
2. Deny `execute` (Code Mode), MCP tools, web access, external directories, `question`, and unknown
   skills; allow only an explicit skill list (orchestration/governance plus language-quality skills
   for implementers).
3. Deny `*.env*` reads/edits (allow `*.env.example`), common credential extensions and external paths.
4. Orchestrator shell is a narrow allowlist with ordered explicit denies for commands containing
   `approval-grant`/`approval-deny`; remove `opencode run` entirely.
5. Implementers get an explicit canonical test/build/lint shell allowlist instead of a broad
   allow-all with a short deny-list; editing is limited by protected path denials and baseline diff
   validation.
6. `testing-reviewer` is the only reviewer with shell access, limited to the canonical test allowlist
   to independently check self-reported evidence.

## Rationale

- Prompt compliance cannot enforce safety; deny-all plus narrow allowlists materially reduces attack
  surface in the OpenCode permission model.
- Human approval must not be reachable through an agent's own shell allowlist; the CLI path remains
  available to humans outside agent permissions.
- Allowlisting build/test commands is more defensible for generic repositories than arbitrary shell.

## Consequences

- Positive: secret/credential/external/MCP/execute exposures closed; orchestrator cannot self-grant
  approvals or launch arbitrary agents; permission tests cover effective rules.
- Negative: projects needing an unlisted build command require an explicit reviewed permission/config
  change; no Code Mode parallel tool calls for implementers (direct tools remain available).
- Shell remains host-authoritative; malicious test code is residual risk RISK-001.

## Risks

Residual risk that allowed test/build code alters files and restores them; mitigated by baseline
hashing, independent review and documented limitation.

## Verification

`orchestration/tests/test_agent_definitions.py` asserts deny-all presence, env/secret/external/execute/
skill denials, orchestrator approval/opencode-run denials, implementer shell restrictions, and
testing-reviewer exception across all loaded agents. Evidence: `audit/verification/test-report.md`.
