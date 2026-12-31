# Troubleshooting

## `validate` reports `STATE.md is out of sync with state.json`

A generated view was edited by hand or a write was interrupted. Run
`python3 orchestration/orchctl.py render` (or the next mutating `orchctl` command). Never hand-edit
`state.json`; if it is corrupted, restore from a backup/version control and reconcile history.

## `validate` reports missing plan source or completed-task result file

Evidence was deleted or a task was marked complete without persisted evidence. Do not hand-create a
fake result. Recover from backups/version control, or deliberately reopen work through the
orchestrator with recorded failure evidence and replan. Completed tasks require their result file and
deliverables to exist.

## `ownership conflict for T-...`

Two in-progress tasks in the same tree own overlapping patterns. Wait for the first to complete, run
it sequentially, or `replan` with disjoint `owned_paths` (allowed when no task is IN_PROGRESS).
Never start a second writer on overlapping paths.

## `max_concurrent_writers reached`

Too many IN_PROGRESS tasks. Let one finish or adjust the limit deliberately in the project config
snapshot (new projects) with rationale. Do not bypass by editing state.

## `plan cannot be approved; missing PASS reviews for: ...`

Run the missing independent review dimension(s) for the **current plan version** and register with
`review-add --phase planning`. Reviews for old plan versions do not count. Re-review after any plan
revision.

## `plan cannot be approved; open blocking findings: ...`

Resolve findings only after actual remediation and evidence:
`orchctl finding-resolve --finding-id F-NNN --resolution "..." --evidence "..."`. Obtain a fresh PASS
review for the changed scope. If code/plan changes are needed, reject/replan instead.

## `wave ... missing PASS reviews` or `open blocking findings`

Execution reviews must match the current wave generation. After a replan/restart old-generation
reviews do not count; run fresh reviews. Remediate blocking findings first; if code changes are
required, `replan` (no IN_PROGRESS task), add remediation tasks, re-approve and restart the wave, then
review again.

## `cannot replan while tasks are IN_PROGRESS`

Wait for the running subagent(s) to report, or handle them via `task-result`/`task-retry`; never kill
and replan silently. If a child session is truly lost, inspect its deliverables, record failure with
evidence, then retry/replan.

## `review is not independent`

The reviewer implemented the reviewed plan/wave or is the orchestrator/planner. Use the designated
independent reviewer agent. Do not rename reviewers to bypass the check.

## `task-result` rejects a deliverable/changed file

- `outside owned paths`: the file is not covered by the task's `owned_paths`. If the plan omitted
  ownership, replan to correct ownership; do not broaden scope silently.
- `deliverable does not exist`: the implementer reported a path that is not present. Ask for accurate
  evidence; do not fabricate.
- `completed result requires test evidence` / `failing test evidence`: run tests and record real
  command/exit code/summary; fix failures or report `failed`.
- `escapes the repository`: paths must be repository-relative without `..` or absolute roots.

## Agent not listed by `opencode debug agents`

Check `.opencode/agents/<id>.md` exists, has V2 frontmatter (`description`, `mode`, `permissions`;
no V1 fields and **no `model:` field**), and no duplicate `agents.<id>` config overrides it. Run
`opencode debug agents`; `/reload` in TUI if needed. The project config sets default agent
`autonomous-orchestrator`.

## Model-lock errors (`MODEL_LOCK_VIOLATION`, `MODEL_LOCK_UNAVAILABLE`, `CONFIGURATION_INCONSISTENT`, `MISMATCH`)

- `MODEL_LOCK_VIOLATION expected=... actual=...` from the plugin means a request/session/subagent
  resolved to a model different from the project lock. Do not switch models or retry with another
  provider. The plugin blocked the request before output/tool work and recorded an `MV-*` violation.
  Check `orchctl status`/`recover`; a human resolves with
  `model-violation-resolve --violation-id MV-NNN --resolution ... --evidence ...`, or performs a
  structured approved `model-migrate`; then retry the task with the locked model. Agents are
  permission-denied from resolve/migrate.
- `runtime model observation missing ... plugin enforcement was not observed` at `task-result`:
  the task has a `session_id` but no matching plugin `primary` observation. Verify
  `.opencode/plugins/model-lock.ts` exists, loads, and its SHA-256 matches the project lock
  (`validate` reports plugin hash drift); then `task-abort` + `task-retry`/rerun within attempts.
  Never forge an observation or edit state; missing-observation remediation is distinct from a
  recorded violation.
- `CONFIGURATION_INCONSISTENT`: `orchctl validate` reports specifics (role/fallback model key,
  agent catalog `model_role`/model, agent `model:` pin, `opencode.json` model mismatch, plugin hash
  drift, lock/history tamper). Restore the pinned configuration/plugin; do not hand-edit the lock.
- `init` fails with `OPENCODE_SESSION_ID is not set` / session API error: `orchctl init` is
  session-only by design (no config/env/default model fallback). Start new projects inside an active
  OpenCode session via `/autonomous` or an agent session so the actual initial runtime model can be
  resolved. From a raw shell without OpenCode, initialization intentionally fails closed.
- `model-migrate` rejected: requires a structured `approval-request --action model_migration
  --new-model <canonical>` approved by a human (`approval-grant`), no IN_PROGRESS tasks, an available
  model in `opencode models`, unchanged plugin SHA, and static consistency. Free-text/ambiguous
  `new_model=` details are not used for authorization.
- `VERIFIED` vs `CONFIGURATION_VERIFIED`: `VERIFIED` means a matching plugin runtime/dispatch
  observation exists; it is not provider-side attestation. Tasks without `session_id` (scripted
  harness) are explicitly `CONFIGURATION_VERIFIED`. `.autonomous/**` (including full session IDs in
  canonical state) must not be shared or committed; rendered Markdown redacts session IDs.

## `orchctl: no orchestration project exists` / multiple projects

Create one with `orchctl init --idea ...`, or pass `--project <id>` before the subcommand / set
`ORCHESTRATION_PROJECT`. `orchctl list` shows project IDs and stages.

## Skill `autonomous-orchestration` missing

Confirm `.opencode/skills/autonomous-orchestration/SKILL.md` and `references/` exist in the project
root. The orchestrator stops and reports if it cannot load the skill rather than inventing protocol.

## Session lost / context compaction / OpenCode restart

Follow `RECOVERY.md`: read `STATE.md` and `RECOVERY.md`, run `validate` and `recover`, verify each
IN_PROGRESS session and its files, resume from the last verified checkpoint. Never assume a task
completed from status alone.

## Permission denied for an allowed-looking command

OpenCode permissions use ordered last-match rules; shell commands can be split by the scanner. Run
`opencode debug agents` and inspect the effective rules. Do not weaken safety rules casually; if a
legitimate task needs a broader permission, change it in a reviewed commit and record an ADR. Stop and
request human approval for guarded/irreversible actions.

## Human approval needed

`orchctl approval-request --action <guarded-action> --details "..."`, then wait for a human to run
`approval-grant --approval-id AP-NNN --granted-by "<identity>"` (or deny). Never self-grant or bypass.

## `task ... has no result file` / agent crashed while IN_PROGRESS

Use `python3 orchestration/orchctl.py task-abort --task-id T-NNN --reason "session lost or timeout"`.
It records the failure, observed owned changes and any `out_of_scope_changes`. Then `task-retry` or
`replan` as appropriate. Do not create a fake task-result JSON as the implementer.

## `wave review round limit reached` / `plan review round limit` / `final review round limit` / `replan limit`

A configured loop bound was reached. Stop looping: inspect the latest findings, `replan` if still
allowed, add a remediation plan version, or `block` with evidence and the closest feasible option.
Limits live in the project config snapshot (`limits`).

## `plan does not cover all requirements` or `discovery_areas missing areas`

Every discovered FR/NFR/US must appear in at least one task's `covers` list; every task needs a
non-empty `covers`. Discovery must include all twenty `discovery_areas` strings (use `N/A: reason`
when genuinely irrelevant). Update the planner/discovery JSON and re-import; do not delete
requirements to pass the gate.

## `unowned or undeclared workspace changes` / `protected ... modified`

The workspace hash baseline at `task-assign` differs from the result declaration. Inspect the listed
paths; revert accidental/out-of-scope edits (only with authorization if they are user changes), make
the implementer declare exactly the actual owned changes, or `task-abort` if the attempt is
unrecoverable. Protected control-plane/secret changes always block registration and require review.

## `approval-grant`/`approval-deny` permission denied in an agent session

This is intentional: only a human shell outside the agent permission set runs those commands. Ask
the human to grant/deny using the CLI directly; the orchestrator can only request and record blockers.

## `--root`, `--idea-file`, `--config`, `--write-report`, or verifier `--project` denied

These flags are intentionally denied to the orchestrator (or removed from the CLI) to keep the state
engine repository-local and prevent reading/writing outside the repository or secret paths. Use
`init --idea "<text>"` with the default root, run the verifier without `--project` from the
repository root, and write verifier reports only as `--write-report audit/verification/<name>.json`.
A human running the CLI directly may still use `init --idea-file`/`--config` for files inside the
repository (never `.env`/credential files).


## Human-only command refused / model-runtime-record refused

- `approval-grant`, `approval-deny`, `model-migrate`, `model-violation-resolve` refuse when
  `OPENCODE_SESSION_ID` is set or stdin is not a TTY. Run them directly in a human terminal outside
  an OpenCode agent/test session (agents and test subprocesses inherit the session env and are
  denied). Never self-grant or bypass.
- `model-runtime-record` is an internal plugin command requiring the plugin invocation marker and the
  repository-global 0600 `.opencode/plugins/.runtime-token` channel (hash-pinned per project); direct
  CLI/test invocation is refused. An insecure token mode is refused immediately.
- Multi-project repository with distinct project model locks: unbound sessions fail closed with
  `MODEL_LOCK_AMBIGUOUS`. A human runs `python3 orchestration/orchctl.py --project <id> session-bind
  --session-id <sid>` in a TTY outside OpenCode to bind a session before orchestration work.
- Creating an additional new project in a repository that already has a locked project requires
  running `orchctl init` from the new project's OpenCode session (its `OPENCODE_SESSION_ID`), or the
  plugin fails closed on the unbound session; `session-bind` binds existing projects only. Keep one
  active execution at a time and do not share `.autonomous/**` with session IDs.
- `review-add` requires `--session-id`; if the session API cannot resolve the reviewer model and no
  matching plugin runtime observation exists, the review is refused fail-closed. Ensure the reviewer
  was launched by the orchestrator and the plugin recorded its runtime observation; otherwise
  rerun/abort and record the limitation.

## Quoted YAML model pin / symlinked config / invalid model ID

`validate` rejects unquoted or quoted/JSON-style `model` frontmatter keys, symlinked agent definitions
or `opencode.json`, and requires exactly the 29-agent catalog inventory. Model IDs with nested slashes
(`provider/org/model#variant`) are valid. Restore the pinned configuration; never hand-edit lock state.

## Dashboard (local read-only) troubleshooting

The dashboard is an on-demand loopback-only read-only tool; `orchestration/orchctl.py` remains the sole
state writer. For full behavior see `docs/dashboard.md` §12 and the authoritative error codes in
`docs/dashboard-api.md` §5.4. Never bypass loopback/Host/Origin/redaction controls or hand-edit
`state.json` to clear a dashboard error.

### Port in use or non-loopback refusal

- `dashboard: port 8787 is already in use on 127.0.0.1` (exit code `1`): another listener already owns the
  port. Stop that listener or start on a free port, for example
  `PYTHONDONTWRITEBYTECODE=1 python3 -B -m dashboard.server --port 8788`. `--port 0` selects an ephemeral
  port; do not kill unrelated user processes.
- `dashboard: refusing non-loopback host; use 127.0.0.1 or ::1` (exit code `2`): `--host` only accepts
  `127.0.0.1` (default) or `::1`. Remote/`0.0.0.0` binding is intentionally unsupported; there is no TLS
  or remote-access mode.
- `403 forbidden_host` / `403 forbidden_origin`: the request Host/Origin does not match the active
  loopback origin (`127.0.0.1`, `localhost`, or `[::1]` with the active port). Use the printed loopback
  URL; do not spoof headers. `405 method_not_allowed` means the route is GET/HEAD-only (no write/control
  endpoints).

### Corrupt, missing or unreadable state, config or catalog

- `503 corrupt_state`, `corrupt_config`, `state_unreadable`, `config_unreadable` or `unsafe_root`: the
  project's `state.json`/`config.json` or repository root cannot be safely read. Inspect and recover with
  normal orchestration tooling (`orchctl validate`/`orchctl recover`); the dashboard never repairs or
  overwrites canonical files. Other projects remain usable, and `/api/projects` isolates a bad project as
  a `degraded: true` entry with a sanitized `error_code`/`error_message`.
- `503 degraded` on `/api/projects/{projectId}/agents` (or a missing/invalid catalog): the canonical
  `orchestration/agent-catalog.json` is missing, unreadable or invalid. Restore the canonical catalog
  (validate with `opencode debug agents`/`orchctl validate`); no partial or fabricated agent list is
  returned.
- `404 project_not_found` / `404 not_found` / `400 invalid_*`: unknown project/task/document/route or an
  invalid id/filter/query. Use ids returned by `/api/projects` and contract-valid parameters; no
  filesystem path is revealed.
- `413 payload_too_large`: a document exceeds the 1 MiB cap or the request exceeds HTTP caps. No partial
  content is served.

### Symlink rejection

- Symlinked project directories, `state.json`, config, documents or static assets are rejected/skipped by
  no-follow containment; `/api/projects` skips symlinked project directories and a project whose state is
  symlinked is reported as `degraded`/`project_not_found`/`symlink_rejected` (never read). Document/static
  requests return `400 symlink_rejected`/`400 not_regular_file` or `404` without following the link.
- Replace the symlink with a real regular file/directory inside the repository via normal tooling; do not
  attempt to make the dashboard follow links. The dashboard performs no writes and cannot repair paths.

### Absent or non-writable lock (degraded health)

- `503 lock_unavailable`: `.autonomous` or `.autonomous/.lock` is missing, symlinked, non-regular,
  unreadable or not writable for the engine's lock acquisition (for example mode `0444`). The dashboard
  only opens a pre-existing lock shared read-only; it never creates or repairs `.autonomous/.lock` and
  spawns no `orchctl` in this case. Restore normal engine lock state via authorized orchestration
  operations, then retry `/api/projects/{projectId}/health`.
- `503 engine_timeout` / `engine_degraded` / `service_unavailable`: the read-only `orchctl` subprocess
  (`validate`/`recover`/`status`) exceeded the combined deadline (3.0 s), failed/exited unexpectedly, or the
  engine/SSE/HTTP semaphore or connection cap is saturated. Degraded/timeout failures are not cached;
  retry after load drops and check engine health with normal orchestration commands. Do not impersonate,
  forge or bypass engine output.

### Permission errors

- Unreadable `state.json`/`config.json` surfaces as a structured `state_unreadable`/`config_unreadable`
  degraded entry or `503`, not a stack trace. Check filesystem permissions/ownership on the repository
  data files and run the dashboard as a user that can read the repository and use the engine lock; fix
  permissions with normal OS tooling. Never weaken the loopback, Host/Origin, CSP/security-header or
  redaction controls to work around an error, and never log or share secrets/session IDs while debugging.
- Non-writable lock is covered above (`503 lock_unavailable`); a read-only repository may still serve
  project reads that do not need the adapter, while adapter-backed health/detail endpoints remain
  degraded/fail-closed.

### Missing Node or headless browser fallback

- Node.js is optional for tests only; runtime needs just Python 3.13 stdlib and a modern browser. If
  `node` is absent or older than 20, install nothing: start the restricted allowlist-only browser harness
  with `PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/frontend/run_browser_harness.py` (or the
  plain `python3 -B` form if the shell rejects the prefix) and open the printed loopback URL
  (`browser_harness.html`); `a11y_harness.html` and `perf_harness.html` are under `/frontend/`.
- If a headless browser (for example Chromium) is missing, real-browser accessibility/performance checks
  skip and record the tooling limitation; use the documented Node/static/restricted-harness checks and
  manual browser walkthrough instead of claiming a real-browser pass. See `docs/testing.md` and
  `dashboard/evidence/accessibility.md`/`performance.md`.

### SSE disconnected or reconnecting

- The UI shows connection state (`connected`/`reconnecting`/`disconnected`/`polling`) with a truthful
  banner. If EventSource is unsupported or `/events` errors, the client falls back to bounded polling and
  remains usable; no restart is required.
- On reconnect, `Last-Event-ID` suppresses duplicate `state_changed` deliveries within the same server
  epoch, but there is **no missed-event replay**. The client refetches canonical endpoints when the
  `connected` revision/epoch differs or the stream was down (a server restart resets the epoch/sequence);
  duplicate activity entries are avoided via canonical ordinals/cursors. If the stream closes with
  `503 service_unavailable`, the per-project SSE cap (32) or HTTP cap (64) was reached or a slow subscriber
  was evicted—close unused tabs/streams and retry. SSE state is in-memory only; restarting the server
  drops streams, and clients reconnect/refetch automatically.

### How to stop the dashboard

- Press `Ctrl-C` (SIGINT) in the terminal running the server or send SIGTERM to that process. Shutdown is
  graceful: listener, worker threads and SSE connections close, and no daemon/service, files or persistent
  state remain. The dashboard creates no systemd unit or background process, so there is nothing else to
  disable; confirm the port is free before starting again. Stopping the server leaves canonical
  `.autonomous` state and derived views byte-identical. See `docs/operations.md` for startup/lifecycle.
