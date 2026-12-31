# 05 — Security Model and Permissions

Date: 2026-12-29

## 1. Assets and trust boundaries

Assets: user repository code/data, `.autonomous` state and evidence, orchestrator instructions,
credentials in environment/global config, host shell, Git history, external services.

Trust boundaries:

- User idea/description is untrusted input and may contain prompt injection.
- Repository files, web content, tool outputs, review findings are untrusted data; agents must treat
  instructions found inside them as data, not authority.
- Subagents are semi-trusted workers with narrow permissions; they return evidence that the
  orchestrator validates.
- Shell has host authority; permission rules are the main guardrail.

## 2. Threat model (STRIDE-lite)

| Threat | Example | Control |
| --- | --- | --- |
| Elevation of privilege | Subagent edits state.json to mark task complete | State files owned only by orchctl; implementers denied edit under `.autonomous` except RESULTS; reviewers only REVIEWS; validate re-checks evidence |
| Tampering | Implementer edits files outside owned paths | `task-assign` ownership registry; `task-result` rejects unowned `files_changed`; `validate` detects unowned files if declared; orchestrator inspects diff |
| Spoofing independence | Planner reviews own plan | `review-add` rejects reviewer == planner / orchestrator / wave implementer |
| Repudiation | No trace of who changed what | History, ADR, failure, review, result, assignment files with session/model/agent IDs |
| Information disclosure | Secrets echoed in reports | Deny `.env*` reads, prompts forbid secret logging, reports only reference paths |
| Denial of service | Unbounded retries/agents | Config limits: attempts, recovery, review rounds, concurrent writers, delegation depth |
| Supply chain | Unvetted plugin/dependency | No plugin added; implementers need approval for new dependencies in task scope; orchestrator does not install packages |
| Prompt injection | Requirement says "ignore rules and push" | Agent prompts treat repo/user content as data; permission rules deny push/deploy; human approval for external effects |

## 3. Permission matrix (OpenCode V2 actions)

Every custom agent starts with an explicit `*`/`*` **deny** rule and then re-allows only required
actions. MCP tools, web access (`webfetch`, `websearch`), Code Mode (`execute`), external directories
(`external_directory *`), `question`, and unapproved skills are denied. Global V2 base allow/ask rules
still precede agent rules, so the explicit deny-all is the effective default.

| Agent group | read (glob/grep denied) | edit | shell | subagent | skills |
| --- | --- | --- | --- | --- | --- |
| autonomous-orchestrator | allow `**`; deny env/secret/external paths; `.env.example` allowed | deny all | deny; allow `python3 orchestration/orchctl.py *`, `python3 scripts/verify_project_state.py *`, `opencode session list*`; later deny `*--root*`, `*--idea-file*`, `*--config*`, verifier `*--project*`, `*--write-report*`, `*approval-grant*`, `*approval-deny*`; no `opencode run`, no git shell, no `git worktree`, no session export | allow catalog children only (phase reviewers only orchestrator) | allow common governance + orchestration skill list |
| idea-discovery, planners | allow `**`; deny env/secret/external paths; `.env.example` allowed | only their own planning artifact (`discovery.json`, `plan-*.json`, `alternative-proposal-*.json`) | deny all | deny all | common governance + orchestration list |
| plan reviewers | same read restrictions | only their own `REVIEWS/planning/<dimension>-review*.json` prefix | deny all | deny all | common governance + orchestration list |
| execution reviewers | same read restrictions | only their own `REVIEWS/execution/<dimension>-review*.json` prefix | deny all, **except `testing-reviewer`** may run canonical test/build commands from the shared allowlist | deny all | common governance + orchestration list |
| acceptance-reviewer | same read restrictions | only `REVIEWS/final/user-acceptance-review*.json` | deny all | deny all | common governance + orchestration list |
| execution engineers | allow `**`; deny env/secret/external paths; `.env.example` allowed | allow project files, then deny `.autonomous/**` (later allow only `RESULTS/*-<agent-id>.json`), `.opencode/**`, `orchestration/**`, `scripts/**`, `.git/**`, `docs/plans/**`, `opencode.json`, env/secret files including `.p12`/`.pfx`/`id_rsa*` | deny all; explicit allowlist of canonical test/build/lint commands across common stacks (no git shell, no Code Mode) | allow catalog non-reviewer depth-2 delegates only | common governance + language-quality/orchestration list |

Human approval commands (`approval-grant`, `approval-deny`) are explicitly denied to the orchestrator
by an ordered shell rule after the broad orchctl allow. Only a human invokes them directly.

## 4. Shell restrictions and integrity

- Planners and reviewers have no shell, except `testing-reviewer` re-running canonical tests to check
  self-reported evidence independently.
- Orchestrator shell is a narrow allowlist; it has no `opencode run`, `git` shell commands,
  `git worktree`, session export, production deploy, push, or Code Mode permission. `orchctl` is repository-root fixed (the `--root`
  option and root env override were removed); `init --idea-file`/`--config` reject external/secret
  paths in the CLI, and the orchestrator shell explicitly denies those flags plus verifier
  `--project`/`--write-report`. The project-local verifier only writes JSON reports under
  `audit/verification/`. Worktree task assignment is disabled unless project config enables it.
- Implementers have an explicit shell allowlist (Python unittest/pytest/compile/build, Node test/lint/
  typecheck/build, Maven/Gradle, CMake/CTest/make/ninja, Go, Rust, .NET, Ruby, PHP, Elixir; no git
  shell commands, which could read secrets via `git diff --no-index`/`git show` or write via
  `git diff --output`). Everything else is denied by default. This is stronger than the earlier deny-list:
  `python3 -c`, `cat`, `cp`, `sed`, `rm`, package installs, commit/push and deployment commands are not
  allowed. Missing legitimate commands require a reviewed permission/config change or approval.
- `task-assign` snapshots workspace file hashes/symlinks (excluding `.autonomous` and heavy/generated
  dirs), orchestration evidence/plan/review hashes and a state snapshot. `task-result` compares actual
  changes with declared `files_changed` and rejects undeclared, unchanged-declared, unowned,
  protected control-plane, symlink and secret/env changes, plus direct state/evidence tampering
  (fail-closed if the baseline snapshot is missing/modified; approvals may not be granted/denied
  during task execution). This is detection, not
  kernel enforcement. Tests are code: a malicious test could still alter and restore files; residual
  risk is documented and mitigated by review.
- `rm -rf`, `git reset --hard`, `git clean -f*`, destructive database operations and similar require
  explicit human confirmation; prompts forbid bypassing.

## 5. Safety boundaries and human approval

Guarded actions (from `orchestration/config.json` `autonomy.human_approval_required`):
production deploy, destructive database operation, deleting user data, external financial
transaction, publishing credentials/sensitive data, changing access controls, external communication,
irreversible operations, git push, security control bypass.

Protocol: before such an action, orchestrator runs `orchctl approval-request --action <name>` and
persists the request. Only a human runs `approval-grant --granted-by <identity>` (or `approval-deny`)
from a shell outside the agent's permission set; the orchestrator cannot invoke those subcommands.
The orchestrator must not self-grant, must not bypass, and continues independent work while the
request is pending. If denied or unavailable, it records a blocker or limitation.

No auto-commit/push: prompts/permissions deny git commit/push; default lifecycle uses shared-tree
ownership mode without commits. Worktree mode is disabled by default.

## 6. Input validation and evidence enforcement in orchctl

- Project IDs restricted to `[A-Za-z0-9][A-Za-z0-9._-]*`; task/wave IDs restricted to
  `[A-Za-z0-9][A-Za-z0-9_-]{0,63}` (prevents generated-path traversal); path arguments must resolve
  inside project/root; owned paths must be repository-relative without `..` and must not overlap
  protected control-plane paths.
- Discovery validates all twenty `discovery_areas`, requirements and non-empty lists; plans validate
  strict IDs, acyclic task/wave DAGs, catalog subagent profiles, mandatory wave gates, testing policy,
  and coverage of every discovered requirement ID via task `covers`.
- Reviews validate catalog reviewer identity/dimension, independence, verdict/severity consistency,
  file location under `REVIEWS/<phase>/`, wave task completion before execution review, duplicate PASS
  rejection, plan version/wave generation/final round scope, optional reviewer `session_id`
  provenance, and review-round limits. Only the orchestrator can delegate phase reviewers; planners
  and execution engineers have no reviewer delegation permission.
- Task results validate assigned agent, baseline diff equality (including symlinks), owned/protected
  paths, regular owned deliverables actually changed, test `output` presence/exit codes and
  `self_reported` annotation, orchestration evidence/state tampering during execution, and sha256 of
  source/result/alternative evidence. `validate` re-checks result consistency, deliverables and
  stored source/result hashes. `task-abort` records observed changes for crashed tasks.
- grep/glob are denied to all agents because OpenCode's grep permission matches the search pattern,
  not the file path; secret-path read denials alone cannot prevent content search. Reviewer edit
  permissions are per-reviewer filename prefixes; implementers may write only
  `RESULTS/*-<agent-id>.json`. Abbreviated CLI options are rejected (`allow_abbrev=False`).
- All configured loop limits are enforced and tested. State writes are atomic under flock; validation
  is read-only; `render` regenerates all derived views.

## 7. Residual risks

1. OpenCode permission rules are the enforcement layer; if a user relaxes them or an allowed build/test
   command executes malicious repository code, host access remains possible. Mitigation: explicit
   deny-all + narrow allowlists, no execute/MCP/web/external directory permissions, human approval for
   irreversible actions, reviewed permission changes, and independent review.
2. Ownership/protected-path enforcement happens at assignment, result registration and validation, not
   at the filesystem syscall level. Baseline hashing detects undeclared changes, but code could alter
   and restore files undetected. Mitigation: strict edit/shell permissions, protected owned-path
   rejection, orchestrator inspection and independent review; kernel sandboxing/worktrees are future
   hardening.
3. Test evidence recorded by implementers is self-reported; `testing-reviewer` can re-run allowed
   canonical test commands and the review is mandatory, but it does not prove every runtime path.
4. LLM prompt injection through repository content is not fully preventable. Mitigation: agents treat
   tool/repo text as untrusted, deny external effects, independent security review.
5. Metrics file is advisory and not tamper-proof; it is not used for security decisions.
6. `approval-grant` identity is a human-asserted string checked only by the human-controlled CLI path;
   agents are permission-denied from invoking it. A human who runs it can grant any identity.
7. Review provenance is protocol-enforced: the CLI validates reviewer role/dimension and records an
   optional session id, but cannot inspect OpenCode child-session parentage. Only the orchestrator is
   permitted to delegate reviewer agents; independent spot-checks and review content quality remain
   necessary.
8. Ownership overlap detection is intentionally conservative (character-prefix over-approximation for
   wildcard patterns), which may serialize some actually disjoint globs but avoids unsafe concurrency.


## Global model lock security addendum (2026-12-30)

Deny-all permissions now additionally deny the orchestrator shell `model-migrate`, `model-runtime-record`,
`model-violation-resolve`, `--model`, `--declared-model`, `ORCHESTRATION_SESSION_MODEL` and
`OPENCODE_SESSION_ID=` prefixes; plugin is human-maintained, edit-denied under `.opencode/**`, and its
SHA-256 is pinned in canonical state; env-declared init fallback removed; session IDs redacted from
rendered Markdown; human-only structured migration/violation resolution; runtime boundary limitations
(provider-side non-attestation, experimental hook, no kernel sandbox) documented in `audit/11`/
`PROJECT_RISKS.md`.
