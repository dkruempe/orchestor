# PROJECT_DECISIONS – Decision Index

| ADR | Title | Status | Date | Summary |
| --- | --- | --- | --- | --- |
| [ADR-0001](decisions/ADR-0001-native-agents-cli-state.md) | Native OpenCode agents plus deterministic CLI state engine | ACCEPTED | 2026-12-29 | Use project-local agents/skill/command and stdlib orchctl instead of plugin/framework/SQLite |
| [ADR-0002](decisions/ADR-0002-ownership-isolation.md) | Ownership isolation with one active wave; worktree mode disabled | ACCEPTED | 2026-12-29 | Parallel disjoint tasks in a shared tree; no opencode run permission or automated worktree launch |
| [ADR-0003](decisions/ADR-0003-least-privilege-permissions.md) | Explicit deny-all agent permissions, allowlists, and human-only approval CLI path | ACCEPTED | 2026-12-29 | Every agent denies all first; narrow allowlists; orchestrator denied approval-grant/deny and opencode run |
| [ADR-0004](decisions/ADR-0004-evidence-and-review-integrity.md) | Workspace baseline evidence and catalog-validated independent reviews | ACCEPTED | 2026-12-29 | Baseline hash diffs, deliverables, captured test output, designated reviewer identity, bounded review loops |
| [ADR-0005](decisions/ADR-0005-model-lock.md) | Mandatory global project model lock | ACCEPTED | 2026-12-30 | One immutable per-project model from initial OpenCode session; role-based selection removed; SHA-pinned plugin runtime enforcement; three verification levels; structured human migration |

Accepted ADRs are never silently overwritten. A superseding decision gets a new ADR with a
`Supersedes` reference.
