# Autonomous Orchestration Dashboard

This is the user and maintainer guide for the local, loopback-only, read-only dashboard and API
that surfaces Phase 2 project/agent/health/model-lock/activity data and Phase 3 DAG/task/wave/
review-gate workflow data for the autonomous orchestration system.

**Authoritative contract:** [`docs/dashboard-api.md`](dashboard-api.md) is the field-level contract
(contract version `1`, API `v1`, dashboard `1.0.0`, state schema `1`, phase tags `phase2`/`phase3`).
This guide explains how to run, test, operate, and reason about the implementation; endpoint shapes,
status codes, error codes, constants, and redaction rules are normatively defined in the contract.
Where implementation and contract disagree, `dashboard/config.py` is the single source of truth and
both must be corrected. Normative words in the contract (`MUST`, `MUST NOT`, `SHALL`, `MAY`) apply.

**Implementation and evidence status:** the dashboard is implemented under `dashboard/` with
frontend assets under `dashboard/static/` and tests/fixtures under `dashboard/tests/`. Measured and
executed evidence lives in `dashboard/evidence/` and is linked from the relevant sections below.
This document does not self-certify independent review or final acceptance; it describes the
implemented behavior and points to the evidence artifacts recorded by the owning tasks.

---

## 1. Purpose and non-goals

### Purpose

- Provide one local browser surface over canonical orchestration state without reading `state.json`
  by hand or opening generated Markdown directly.
- Phase 2 views: projects overview, project overview, health, model lock, agents, delegations,
  activity, and allowlisted derived documents.
- Phase 3 views: visual workflow DAG with waves, task nodes, dependency edges, filters/search,
  task detail drawer, synchronized accessible table, zoom/pan/fit/reset, and derived review-gate
  summaries.
- Read-only observability with deterministic, evidence-based session freshness (nine states),
  sanitized errors, strict loopback/security headers, recursive redaction, and no mutation controls.
- Zero third-party runtime dependencies: Python 3.13 standard library for the server/tests and
  vanilla ES modules/CSS/SVG for the browser.

### Non-goals (strict out-of-scope)

- **No state or lifecycle control:** no start/stop/retry/approve/deny/block/unblock/replan/migrate,
  no task assignment/result registration, no worktree operations, no mutation HTTP methods, and no
  control/action endpoints. `orchestration/orchctl.py` remains the sole state writer and gate
  authority.
- **No second orchestration service or store:** no database, broker, queue, persistent SSE event
  store, telemetry, or analytics. SSE state is in-memory and lost on restart.
- **No deployment surface:** no daemon, systemd unit, container, cloud resource, database migration,
  TLS/auth/multi-user access control, or remote binding. The dashboard is an on-demand local tool
  started and stopped by the operator.
- **No model selection or migration:** the dashboard never selects, overrides, falls back, or
  migrates the immutable project model lock.
- **No live process-liveness detection:** the dashboard does not call the OpenCode session API for
  liveness. Freshness is evidence-age based; `ACTIVE` never proves a process is alive.
- **No raw state or arbitrary file browser:** `state.json` is never served, and only an explicit
  document allowlist under the requested project is readable.
- **No secret detection beyond the documented rules:** the redaction module implements the contract's
  key/prefix/path rules and is not a general-purpose secret scanner (see §6 and contract §9.1.1).
- **No scheduling or parallel execution claims:** waves, `wave_order`, and dependency edges do not
  prove parallel execution. Shared-tree writers are serialized in the engine's default ownership mode,
  and the dashboard cannot schedule or parallelize work.
- **No third-party runtime build chain:** no `package.json`, npm, pip install, bundled framework, CDN,
  external font, or external script/style/image/telemetry request at runtime.

---

## 2. Architecture, module boundaries and read-only guarantees

### 2.1 Module boundaries

| Module / area | Responsibility |
| --- | --- |
| [`dashboard/config.py`](../dashboard/config.py) | Single source of constants, limits, budgets, phase route allowlists, document allowlist, security headers/CSP, and the `DashboardConfig` test seam (`data_root`, `static_root`, injectable `clock`, `port`, `host`). Production paths are fixed; there are no arbitrary-path CLI flags. |
| [`dashboard/server.py`](../dashboard/server.py) | CLI entry point: `--port`, `--host`, loopback validation, sanitized startup/busy-port errors, signal handling (SIGINT/SIGTERM), clean shutdown. |
| [`dashboard/http.py`](../dashboard/http.py) | Loopback threaded HTTP transport: Host/Origin checks, GET/HEAD admission, request bounds/timeouts/connectivity caps, security headers/CSP, cache/ETag/304, static serving with O_NOFOLLOW containment, JSON/SSE response framing, sanitized errors/logs. |
| [`dashboard/logging.py`](../dashboard/logging.py) | Sanitized request logging (method, normalized path, status only; queries/control chars/sensitive values scrubbed). |
| [`dashboard/paths.py`](../dashboard/paths.py) | Project/task/wave/document/path validation, secret-path rejection, no-follow component containment, residual TOCTOU note. |
| [`dashboard/store.py`](../dashboard/store.py) | Atomic read-only canonical snapshots, `state.json` byte revision (`sha256:<hex>`), immutable snapshot index, safe project listing, read-only shared lock only when a regular lock pre-exists (never creates a lock). |
| [`dashboard/errors.py`](../dashboard/errors.py) | Envelope/error codes/status mapping, sanitized messages/details, linear-time error text/token-path scrubbing. |
| [`dashboard/redaction.py`](../dashboard/redaction.py) | Pure, deterministic, idempotent recursive redaction and text/Markdown/engine-output scrubbing. |
| [`dashboard/orchctl_adapter.py`](../dashboard/orchctl_adapter.py) | The only sanctioned `orchctl` bridge: read-only subcommands, fixed argv/no shell, sanitized env, lock usability pre-check, lstat/no-follow input fingerprint cache, per-project debounce, global semaphore, bounded deadline/output, scrubbed output. |
| [`dashboard/freshness.py`](../dashboard/freshness.py) | Pure nine-state evidence-age classifier, evidence-timestamp derivation, thresholds/reasons, injected clock. |
| [`dashboard/gates.py`](../dashboard/gates.py) | Pure derived gate summaries and effective open-blocking-finding scoping (the sole gate helper). |
| [`dashboard/projects_api.py`](../dashboard/projects_api.py), [`health_api.py`](../dashboard/health_api.py), [`model_lock_api.py`](../dashboard/model_lock_api.py), [`agents_api.py`](../dashboard/agents_api.py), [`delegations_api.py`](../dashboard/delegations_api.py), [`activity.py`](../dashboard/activity.py), [`documents.py`](../dashboard/documents.py) | Phase 2 read models: project list/detail, health, model lock, agent catalog/usage, delegation projections, activity pagination, allowlisted documents. |
| [`dashboard/workflow.py`](../dashboard/workflow.py) | Phase 3 read models: workflow DAG/waves/freshness/gate summaries, task detail with related reviews/findings, filtered reviews endpoint; indexed `O(T+H+R)` snapshot reuse. |
| [`dashboard/routes.py`](../dashboard/routes.py), [`dashboard/routes_phase3.py`](../dashboard/routes_phase3.py) | One phase-tagged route registry (`ROUTE_SPECS` for Phase 2; `register_phase3_routes` for the three Phase 3 routes) and handler dispatch. |
| [`dashboard/sse.py`](../dashboard/sse.py) | Per-server epoch, per-project monotonic sequence broker, shared per-project poller, bounded subscriber queues/caps, heartbeat, `Last-Event-ID` handling, cleanup. |
| [`dashboard/static/index.html`](../dashboard/static/index.html), [`dashboard/static/js/`](../dashboard/static/js), [`dashboard/static/css/`](../dashboard/static/css) | Same-origin shell, hash router, views, pure workflow/DAG/filter/drawer/viewport modules, safe Markdown renderer, SSE client, styles loaded via `styles.mjs`. |
| [`dashboard/tests/`](../dashboard/tests) | Python unittest suites, fixtures/builders, restricted browser harness, performance benchmarks, accessibility checks, preflight probe. |

### 2.2 Canonical data sources

- **Authoritative state:** `.autonomous/projects/<projectId>/state.json` (schema `1`), read
  atomically through `dashboard/store.py`. The canonical revision is
  `sha256:<hex>` over the exact `state.json` bytes; it is stable while bytes are unchanged and changes
  on mutation. `orchestration/orchctl.py` is the sole writer.
- **Authoritative project configuration:** `.autonomous/projects/<projectId>/config.json`, falling
  back to `orchestration/config.json` when the project snapshot is absent; read-only.
- **Authoritative catalog:** `orchestration/agent-catalog.json` (read-only; canonical 29-agent
  inventory).
- **Authoritative engine read output:** read-only `orchctl validate`, `recover`, `status` through
  `dashboard/orchctl_adapter.py` only.
- **Derived views/artifacts:** freshness, gate summaries, workflow/review projections, and allowlisted
  project Markdown are derived and labeled (`derived: true`, `authoritative: false` where
  applicable). They are never authoritative enforcement and never used as structured state input.
- **Observational in-memory state:** SSE epoch/sequence/revision cache, adapter cache/fingerprints,
  request metrics/logs. Not persisted; lost on restart.

Derived Markdown files are generated by `orchctl render` and can briefly lag `state.json` during an
atomic replace (Q-006). The API labels documents derived, serves them independently with the current
project revision, and keeps structured endpoints authoritative on `state.json`/`config.json`.

### 2.3 Read-only guarantees

- Only `GET` and `HEAD` are accepted; every other method (including `OPTIONS`) returns `405`
  `method_not_allowed` with `Allow: GET, HEAD` and no state change.
- No request path writes, creates, deletes, renames, truncates, or chmods repository files, locks,
  caches, bytecode, or evidence. Read-only access opens a pre-existing regular `.autonomous/.lock`
  with `LOCK_SH` only; the dashboard never creates `.lock`.
- No mutating `orchctl` subcommand, shell invocation from user input, worktree operation, approval/
  model-migration action, or control endpoint is reachable from the server or frontend.
- The route allowlist is the complete API surface; unknown routes are `404`, and static/HTML has no
  mutation controls, forms for write actions, or lifecycle action buttons.
- Tests exercise read-only behavior with temp-root fixtures, in-process write-isolation guards, and
  stable-repository snapshots; see [`dashboard/evidence/phase2-acceptance.md`](../dashboard/evidence/phase2-acceptance.md)
  §2.4 and [`dashboard/evidence/w4-remediation-verification.md`](../dashboard/evidence/w4-remediation-verification.md).

---

## 3. Sanctioned engine/token boundary and adapter behavior

The dashboard itself **never directly opens, reads, serves, proxies, hashes, or stats** secret/env/
token paths, including `.opencode/plugins/.runtime-token`, `.env*`, key files (`.pem`, `.key`,
`.p12`, `.pfx`, `.p8`, `.jks`, `id_rsa*`, `id_ed25519*`, `id_ecdsa*`, `id_dsa*`), `.netrc`,
`.npmrc`, `secrets.yaml|yml`, `credentials.json`, `.aws/credentials`, `.opencode/**` contents, or
`.git/**` contents.

Non-secret metadata checks (`lstat`/no-follow) are allowed only for validation inputs: project/root
config, agent catalog, `.opencode/agents` definitions, `.opencode/plugins/model-lock.ts`, and
`opencode.json`. Secret paths, symlinks, and unsafe path components are rejected before any
filesystem read.

The **sanctioned engine bridge** is the read-only `orchctl` subprocess invoked only by
`dashboard/orchctl_adapter.py`:

- **Allowed subcommands only:** `validate`, `recover`, `status` (exactly
  `ORCHCTL_READONLY_SUBCOMMANDS`).
- **Fixed invocation:** fixed argv with the validated project id, `cwd=data_root`, `shell=False`, no
  user-controlled arguments/extra flags, and a minimal sanitized environment (no
  `OPENCODE_SESSION_ID`, `ORCHESTRATION_PROJECT`, token env vars, or other secrets).
  (The exact argv is `["python3", "-B", "orchestration/orchctl.py", "--project", <validated id>, <subcommand>]`
  in the contract; implementations use the equivalent interpreter executable.)
- **Lock usability pre-check (cold, before spawn):** `.autonomous` must exist as a real directory
  (not symlink) and `.autonomous/.lock` must exist as a regular non-symlink file that is readable/
  writable for `orchctl`'s append lock acquisition (`os.access(..., W_OK)` plus lstat/non-symlink
  check). The dashboard performs no write/create/chmod during the pre-check. If absent, non-regular,
  symlinked, unreadable, non-writable (for example mode `0444`), or otherwise unusable, the adapter
  returns a structured `503 lock_unavailable` **without spawning `orchctl` and with zero filesystem
  creation/modification**.
- **Bounded execution and concurrency:** combined deadline `3.0 s`, output bound `256 KiB`
  stdout/stderr, global semaphore max `2` concurrent engine processes, per-project debounce `5.0 s`,
  short cache TTL `10.0 s`, max `128` cache entries, single-flight per key.
- **Input-fingerprint cache:** keyed by project id + observed canonical state revision + an
  `lstat`/no-follow metadata-only fingerprint of validation inputs (project/root config, catalog,
  agent definition metadata, model-lock plugin metadata, `opencode.json` metadata). It never reads
  content of secret files and rejects secret/symlink inputs. Degraded, transient, timeout,
  lock-unavailable, and failed results are **never cached**; only successful canonical results are
  cacheable.
- **Scrubbing:** all stdout/stderr/error text is scrubbed with `scrub_engine_text` before any
  response or log: token path/hash/value, `plugin_token_sha256`, absolute paths (including
  `data_root`), traceback frames/raw stderr, and session IDs are removed. Engine failures map to
  sanitized `503` codes (`engine_timeout`, `engine_degraded`, `lock_unavailable`,
  `service_unavailable`); no traceback or raw stderr is exposed.
- **Engine token-hash boundary:** the read-only `orchctl` subprocess itself is sanctioned by the
  orchestration engine to hash the runtime token internally for model-lock consistency checks. The
  dashboard never reads the token to reproduce that logic and never exposes the token path, value,
  `plugin_token_sha256`, or runtime token hashes. `plugin_sha256` (the non-secret plugin integrity
  fingerprint) is preserved per contract.

Other read-only rules:

- `/api/projects` never spawns `orchctl validate`; it derives lightweight readiness from canonical
  state only (`readiness.lightweight=true`, `lightweight_note` present). Authoritative validation is
  served lazily from `/api/projects/{projectId}/health`, and `/api/projects/{projectId}` uses
  adapter `status` for model-lock summary/next actions.
- No active OpenCode session is required for dashboard reads; the adapter environment is sanitized
  and does not require `OPENCODE_SESSION_ID`.

---

## 4. Launch, host/port options and on-demand lifecycle

Requirements: Python 3.13 standard library only for the server (no pip packages), and a modern
evergreen browser with SSE/ES modules. The server runs offline on localhost; Node.js, npm, Docker, a
database, and external services are not required at runtime.

### Start and stop

From the repository root:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B -m dashboard.server --port 8787
```

The equivalent server form without the environment prefix is
`python3 -B -m dashboard.server --port 8787`. Defaults: host `127.0.0.1`, port `8787`, data root fixed
to the repository root, static root fixed to `dashboard/static`.

- **Host option:** `--host` accepts only `127.0.0.1` (default) or `::1`. Example:
  `python3 -B -m dashboard.server --port 8787 --host ::1`.
- **Port option:** `--port` accepts an integer `0..65535`; `--port 0` selects an ephemeral port.
  There is intentionally no `--project`, `--root`, or arbitrary path flag; tests use the
  `DashboardConfig` seam.
- **Startup output:** prints the loopback URL and read-only notice, for example
  `dashboard listening on http://127.0.0.1:8787 (read-only, loopback only)`.
- **Non-loopback refusal:** a non-loopback `--host` exits with code `2` and prints
  `dashboard: refusing non-loopback host; use 127.0.0.1 or ::1` to stderr.
- **Busy port:** if the port is already bound, the CLI exits with code `1` and a sanitized message
  such as `dashboard: port 8787 is already in use on 127.0.0.1`. Choose a free port or stop the
  listener using it.
- **Shutdown:** `Ctrl-C` (SIGINT) or SIGTERM triggers clean shutdown of the listener, worker
  threads, and SSE broker connections. No files or daemon state are left behind.
- **Logging:** sanitized stderr lines contain only method, normalized path, and status; queries,
  control characters, session IDs, tokens, and absolute paths are not logged.
- Open the printed URL in a browser (for example `http://127.0.0.1:8787/`). The shell loads static
  assets only from the same origin.

### On-demand, non-deployment boundary

The dashboard is an on-demand local tool, not a deployed service. It creates no system service unit,
startup script, database schema, container, cloud resource, or persistent background process.
Stopping the server leaves canonical state, derived views, and project files byte-identical; removing
dashboard-only files does not affect orchestration engine behavior. No commit, push, or deployment is
performed by the dashboard.

### Quick manual smoke examples

All examples use placeholder project ids and no real session IDs or token values. Replace
`example-project` with a project id returned by `/api/projects`.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B -m dashboard.server --port 8787
# in another terminal:
curl -sS http://127.0.0.1:8787/api/health
curl -sS http://127.0.0.1:8787/api/projects

PROJECT_ID=example-project
curl -sS "http://127.0.0.1:8787/api/projects/$PROJECT_ID"
curl -sS "http://127.0.0.1:8787/api/projects/$PROJECT_ID/health"
curl -sS "http://127.0.0.1:8787/api/projects/$PROJECT_ID/workflow"
```

Read-only and transport checks:

```bash
# Mutating methods are rejected with 405 and Allow: GET, HEAD
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "http://127.0.0.1:8787/api/projects"   # 405
# Foreign Host or Origin is rejected with 403
curl -sS -o /dev/null -w '%{http_code}\n' -H 'Host: evil.example:8787' \
  "http://127.0.0.1:8787/api/health"                                                    # 403
curl -sS -o /dev/null -w '%{http_code}\n' -H 'Origin: http://evil.example' \
  "http://127.0.0.1:8787/api/health"                                                    # 403
curl -sS -D - -o /dev/null "http://127.0.0.1:8787/api/projects/$PROJECT_ID/activity?limit=100"
```

For the complete runnable endpoint/header/SSE example set, see [`docs/dashboard-api.md`](dashboard-api.md)
§13. Those examples are the authoritative examples and use the same loopback-only, same-origin,
no-secret conventions.

---

## 5. API and SSE overview

### 5.1 HTTP/JSON model

- **Contract:** [`docs/dashboard-api.md`](dashboard-api.md) is authoritative for every route,
  parameter, field, status code, error code, constant, ordering rule, and redaction rule.
- **Envelope:** every JSON response has exactly five top-level keys: `ok`, `data`, `error`,
  `generated_at`, `revision` (`error.details` is optional inside `error`). `generated_at` is
  server-generated UTC ISO-8601 with `+00:00` on the injectable clock. `revision` is the canonical
  `sha256:<hex>` project revision for project-scoped endpoints (or `null` where the contract says
  server-level/untied), and list entries carry their own revision.
- **Methods and caching:** only `GET`/`HEAD`; API JSON and SSE use `Cache-Control: no-store`; static
  assets use `public, max-age=60`. Successful `200` responses emit a strong `ETag` over canonical
  response bytes and support `If-None-Match` → `304` with headers preserved; representations are
  rebuilt from the current snapshot before comparison so state changes never serve stale data.
  Error responses and SSE emit no ETag; SSE has no `304`.
- **Deterministic ordering:** documented per resource in contract §3.4 (for example project list
  by `project_id`, agents by `id`, workflow nodes/edges by id/`(source,target)`, activity newest-first
  by canonical history ordinal, reviews by `(created_at, id)`). JSON serialization is canonical
  (`UTF-8`, `ensure_ascii=False`, `sort_keys=True`, compact separators).
- **Errors:** structured sanitized envelopes with stable `error.code`/message (no tracebacks, paths,
  tokens, secrets, or session IDs). Main statuses: `400` invalid request/id/filter/path/allowlist/
  symlink/secret path, `403` Host/Origin only, `404` unknown route/project/task/document/static,
  `405` method, `413` oversize, `415` unsupported media type, `500` sanitized internal error, `503`
  degraded/service/lock/engine/corrupt/unreadable/unsafe-root. See contract §5.3–5.4.

Route overview (complete allowlist; fields in contract §6):

| Phase | Route | Purpose |
| --- | --- | --- |
| `phase2` | `GET/HEAD /` | Static HTML shell (`dashboard/static/index.html`), CSP-compliant, same-origin assets. |
| `phase2` | `GET/HEAD /static/{assetPath}` | Allowlisted static asset from `dashboard/static/**` (no directory listing, no dotfiles/symlinks; MIME list in contract §2.10). |
| `phase2` | `GET/HEAD /api/health` | Lightweight server liveness/readiness/read-only/version/project count/route phases; never spawns `orchctl` and never eagerly reads state. |
| `phase2` | `GET/HEAD /api/projects` | Deterministic project list with lightweight readiness/degraded isolation. |
| `phase2` | `GET/HEAD /api/projects/{projectId}` | Canonical project detail, counts, blockers/approvals/decisions/failures, model-lock summary, next actions. |
| `phase2` | `GET/HEAD /api/projects/{projectId}/health` | Authoritative read-only validation/model consistency/blockers/approvals/findings/freshness/next actions via adapter; cached by revision+fingerprint. |
| `phase2` | `GET/HEAD /api/projects/{projectId}/model-lock` | Lock identity, migrations, consistency summary, violations, delegation checks, limitations; missing lock → `200` degraded `UNKNOWN`. |
| `phase2` | `GET/HEAD /api/projects/{projectId}/agents` | Canonical 29-agent catalog joined with project usage, profile-vs-override, reviews, delegation checks, observations, verification levels, activity counts. |
| `phase2` | `GET/HEAD /api/projects/{projectId}/delegations` | Flat chronological delegation records and parent/child redacted tree with protocol-evidence note. |
| `phase2` | `GET/HEAD /api/projects/{projectId}/activity` | Canonical history newest-first; `limit` (1..500, default 100), `before` (`h:<ordinal>`), `type` filter; stable cursor, redacted details. |
| `phase2` | `GET/HEAD /api/projects/{projectId}/documents` | Existing allowlisted derived Markdown list with size/hash/derived labels. |
| `phase2` | `GET/HEAD /api/projects/{projectId}/documents/{docId}` | Allowlisted redacted Markdown (≤1 MiB) with derived/non-authoritative labels. |
| `phase2` | `GET/HEAD /api/projects/{projectId}/events` | SSE stream (`GET`), or headers-only `HEAD` with no subscription; connection cap 32/project → structured `503`. |
| `phase3` | `GET/HEAD /api/projects/{projectId}/workflow` | Deterministic derived DAG, waves, edges, assignments, freshness/gate summaries, `node.objective`; no-plan empty state; ≤1 MiB and p95 budget on 300-task/20-wave fixture. |
| `phase3` | `GET/HEAD /api/projects/{projectId}/tasks/{taskId}` | Full task detail, dependencies, freshness, redacted tests/files/notes, related reviews/findings; ≤128 KiB budget. |
| `phase3` | `GET/HEAD /api/projects/{projectId}/reviews` | Filtered review/finding projections plus derived planning/execution/final gate summaries and effective blocking findings. |

Query parameters are allowlisted only for `activity` (`limit`, `before`, `type`) and `reviews`
(`phase`, `wave`, `dimension`, `reviewer`, `verdict`); all other routes reject query parameters
(`400 invalid_request`). See contract §2.11, §4, and §6.

### 5.2 Phase-tagged route registry and fail-visible loading

- `dashboard/routes.py` owns one `ROUTE_SPECS` registry; each spec carries a phase tag
  (`phase2`/`phase3`), path pattern, allowed methods (`GET`/`HEAD`), query allowlist, and handler.
  `build_registry()` exposes the loaded specs/phases and expected allowlists filtered by phase.
- `dashboard/routes_phase3.py` registers exactly the three Phase 3 patterns through
  `register_phase3_routes(registry)`. During Phase 2, absence of that module is the only condition
  under which Phase 3 routes are omitted (so Phase 2 tests filtering by phase stay green).
- **Fail-visible:** if `dashboard/routes_phase3.py` exists but fails to import, is missing the
  register function, raises during registration, registers malformed/duplicate/extra specs, or the
  final allowlist drifts, startup/build fails visibly with a structured route-registry error; routes
  are never silently dropped. Unknown paths are `404`; there is no mutation/control route.
- Final allowlist must equal the union of the Phase 2 and Phase 3 tables above with no extras.

### 5.3 SSE contract: epoch, sequence, `Last-Event-ID`, refetch, fallback

Full normative framing is in contract §8. Operational summary:

- **Headers/stream:** `GET` only; `text/event-stream; charset=utf-8`, `Cache-Control: no-store`, all
  security headers, no ETag/Content-Length, no CORS/cookies. `HEAD` returns `200` headers and no
  subscription.
- **Per-server epoch + per-project sequence:** each server instance has an opaque epoch included
  in every event id; each project has a monotonic `sequence` starting at `0`, incremented per
  emitted `state_changed`. Project streams are isolated and have independent sequence/caps.
- **`connected` first:** every new `GET` stream always receives a `connected` event with current
  project `epoch`, `sequence`, observed canonical `revision` (or `null`), timestamp, and
  `retry: 2000` (`SSE_RETRY_MS`).
- **`state_changed` only on revision change:** emitted when the observed canonical `state.json`
  revision differs from the last broadcast revision for that project; duplicate revisions are
  suppressed. Payload has `project_id`, `epoch`, `sequence`, new `revision`, advisory
  `changed_domains` tags (`project`, `stage`, `tasks`, `waves`, `reviews`, `history`, `model_lock`,
  `approvals`, `blockers`, `decisions`, `failures`; empty if unknown/first change), `history_length`,
  and `timestamp`. It never contains full state, session IDs, tokens, or paths.
- **Heartbeat:** comment line `: heartbeat <utc-iso>` every `15.0 s` when idle.
- **Shared poller and caps:** one poller per subscribed project polls the project revision once per
  `1.0 s` and fans out to all subscribers; polling stops and cached metadata is released after the
  last subscriber leaves. Per-project cap is `32` concurrent streams; write timeout `5.0 s` evicts
  slow subscribers; HTTP cap is `64` connections/workers. No persistent event store or background
  poller after unsubscribe.
- **`Last-Event-ID` and reconnect:** event id format is `<epoch>:<sequence>`. On reconnect with a
  `Last-Event-ID` from the current epoch, duplicate `state_changed` deliveries with sequence `<=`
  the supplied sequence are skipped; `connected` is still always sent with the current
  revision/sequence. **No missed-event replay exists.** The client must compare the
  `connected.revision` and epoch with its last known values and refetch canonical endpoints when
  the revision differs, the epoch changed (server restart resets sequence), or the stream was down.
  Old-epoch `Last-Event-ID` values are ignored for deduplication.
- **Client behavior:** `EventSource` lifecycle exposes connected/reconnecting/disconnected/polling;
  bounded backoff uses `retry` guidance; reconnect refetches affected/all data; refresh preserves
  current view, filters, selection, and focus and never closes an open task drawer; activity merge
  uses canonical ordinals/cursors to avoid duplicates; announcements are polite and coalesced.
  When SSE is unsupported or errors, the client falls back to bounded polling (default
  `DEFAULT_POLL_INTERVAL_MS = 2000`) with a distinct truthful polling banner and remains usable.
- **Propagation budget:** a canonical mutation via `orchctl` must emit `state_changed` within
  `2000 ms`; measured evidence is linked in §11.

SSE example (values observed from the stream, not secrets):

```bash
curl -sS -N -H 'Accept: text/event-stream' \
  "http://127.0.0.1:8787/api/projects/$PROJECT_ID/events"
curl -sS -N -H 'Last-Event-ID: <epoch>:<sequence>' \
  "http://127.0.0.1:8787/api/projects/$PROJECT_ID/events"
```

---

## 6. Security model

### 6.1 Transport and browser hardening

- **Loopback only:** binds only `127.0.0.1` or `::1`; non-loopback is refused.
- **Host allowlist:** exactly one Host header; must be `127.0.0.1:<active_port>`,
  `localhost:<active_port>`, or `[::1]:<active_port>`. Absent, empty, duplicated, wrong-port, or
  foreign Host → `403 forbidden_host` with no data.
- **Origin check:** if present, must be same-origin `http://<allowed-host>:<active_port>`; foreign,
  `null`, `file:`, or cross-port Origin → `403 forbidden_origin`. Absent Origin is allowed for direct
  GET/HEAD.
- **No CORS/cookies/auth:** no `Access-Control-Allow-Origin`, no `Set-Cookie`, no
  `Authorization`/`WWW-Authenticate`, no cookies/auth state, no redirects; `OPTIONS` is `405`.
- **Headers on every response (including errors, 304, SSE, static):**
  `Content-Security-Policy` (`default-src 'self'; script-src 'self'; style-src 'self';
  img-src 'self'; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self';
  frame-ancestors 'none'; form-action 'self'`), `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`,
  `Cross-Origin-Resource-Policy: same-origin`, `X-Permitted-Cross-Domain-Policies: none`.
- **Request bounds/slow clients:** request line ≤8192 B, header bytes ≤16384 B, headers ≤100, path
  ≤2048, query ≤2048, query params ≤32, body ≤65536 B; socket read/write timeout 5.0 s; 64
  workers/connections; excess returns structured `503 service_unavailable` or closes the connection
  without leaking threads. Oversize/malformed/unsupported content type map to `413`/`400`/`415`.
- **Static assets:** only allowlisted extensions/MIME types from `dashboard/static`; no directory
  listing; dotfiles, traversal, encoded paths, backslashes, NUL, duplicate slashes, symlinks, and
  non-regular files are rejected before reading; containment is rechecked; same-origin assets only,
  no inline script/style/event-handler attributes or external URLs in the shell.

### 6.2 Path containment, document allowlist and symlink protection

- **Identifiers:** project id `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$` (rejects secret-like names);
  task/wave id `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$` (no dots); quality doc
  `^QUALITY/[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.md$`; task doc `TASKS/<validTaskId>.md`; documents
  maximum 256 chars; relative paths max 512 chars with no NUL/control chars, `%`, backslash,
  absolute/drive paths, `//`, `.`/`..`, or trailing slash.
- **Containment:** paths resolve under the repository/data root and static root; project dirs,
  `state.json`, config, documents, and static assets are opened with no-follow component traversal
  (`O_NOFOLLOW`/`lstat`/`fstat`) and post-resolution containment checks. Symlinked project dirs/
  state/documents/static assets are rejected or skipped as specified; cross-project access is
  impossible because every request is scoped to the validated project id.
- **Document allowlist:** fixed documents `IDEA.md`, `REQUIREMENTS.md`, `ASSUMPTIONS.md`,
  `ARCHITECTURE.md`, `PLAN.md`, `WAVES.md`, `EXECUTION_DAG.md`, `STATE.md`, `RECOVERY.md`,
  `DECISIONS.md`, `REVIEWS/index.md`, and optional `FINAL_ACCEPTANCE.md` when present; dynamic
  `QUALITY/*.md` and `TASKS/<taskId>.md` for validated/canonical task ids only. Everything else is
  rejected: raw `state.json`, review/result JSON, other `REVIEWS/**`, `.env*`, token files, source/
  config/other files, arbitrary `TASKS` names, symlinks, traversal/encoded/NUL/backslash/duplicate-
  slash paths, and absolute paths. Documents are capped at `1 MiB` (`413 payload_too_large` over
  cap), decoded UTF-8, redacted, and labeled `derived: true`, `authoritative: false`.
- **Residual OS boundary:** no-follow/fstat containment removes symlink-redirection races, but
  same-UID in-place tampering and shared-tree OS permission isolation remain an OS permission
  boundary (`dashboard/paths.py: RESIDUAL_TOCTOU_NOTE`). The dashboard does not claim kernel
  isolation from a same-user process.

### 6.3 Recursive redaction, canary policy and accepted residuals

Server-side redaction (`dashboard/redaction.py`) runs before serialization for every API JSON,
SSE data frame, document content, error, and stderr log line; it is pure, deterministic, idempotent,
and performs no I/O/subprocess/env access. Rules (normative detail in contract §9.1):

- **Sensitive keys omitted entirely at any depth:** token/secret/password/credential/API-key/private-
  key fields including `plugin_token_sha256`, `token_sha256`, `runtime_token_sha256`,
  `plugin_token`/`runtime_token`/`token`/`tokens`, token value/hash/path/file fields, `secret(s)`,
  `password`, `credential(s)`, `api_key`, `private_key`, and keys containing these substrings.
  Non-secret integrity `plugin_sha256` is preserved.
- **Session-like keys redacted at any depth:** `session`, `session_id`, `source_session(_id)`,
  `parent_session(_id)`, `child_session(_id)`, `orchestrator_sessions`, `session_ref`, and keys ending
  `_session`/`_session_id`/`_session_ref`, starting `session_`, or containing an underscore-separated
  `session` segment after case-folding and `-`→`_` normalization. Non-empty values beginning `ses_`
  become `ses_<redacted>`; other non-empty session-like values become `<redacted-session>`; empty/
  null preserved; lists replaced per element.
- **Strings/keys anywhere:** every `ses_[A-Za-z0-9_-]+` → `ses_<redacted>`; runtime token paths
  (`.opencode/plugins/.runtime-token` in relative/absolute/dotted/Windows forms) → `<token-path>`;
  token field values/hashes in token context → `<redacted-token>`; traceback frames/raw stderr/raise
  lines removed (`<traceback removed>`); generic absolute filesystem paths → `<path>` while
  preserving repository-relative paths and `/api/...`/`/static/...` routes; control characters
  removed; engine/error/log single-line output whitespace-collapsed while Markdown/body text keeps
  structure.
- **Errors/logs:** sanitized single-line messages (≤500 chars), recursively sanitized optional
  details, sanitized stderr logs (method/normalized path/status only). No stack traces, exception
  reprs, env vars, absolute paths, tokens, or session IDs.
- **Canary policy:** tests use synthetic temp-root fixtures with readable canary tokens and session
  IDs (never the real `.runtime-token` or real project state) and assert neither canary value nor
  token path/hash appears in API payloads, SSE frames, documents, errors, logs, or rendered pages.
  Performance/concurrency/http tests snapshot only fixed non-secret dashboard/config/fixture paths
  and temp-root sentinels; the shared fixture builder copies only non-secret engine/agent/plugin/
  config source into temporary roots and writes synthetic tokens there. The corrected isolation model
  is recorded in [`phase2-acceptance.md`](../dashboard/evidence/phase2-acceptance.md) §2.4 and
  [`w4-remediation-verification.md`](../dashboard/evidence/w4-remediation-verification.md) §4.
- **Linearity and accepted residuals (contract §9.1.1):** scrubbing uses monotonic-cursor scanners
  with bounded windows and idempotent token-path handling; adversarial long-line tests cover prefix-
  ordered and repeated separated token-path inputs at 16 KiB, 64 KiB, and near 1 MiB. Accepted
  residuals documented in the contract: unlabeled standalone 64-hex values outside token context are
  preserved (not a general secret detector); error sanitizer scrubs named token-hash fields, exact
  runtime-token paths, generic absolute paths, and session IDs, but does not scrub generic free-text
  `token=<placeholder>` assignments, a bare `.runtime-token` fragment lacking the
  `.opencode/plugins/` prefix, or unlabeled hex in token context; free-text session/token parsing is
  bounded (128-char session identifiers, 256-char token value prefix, 5–517-char token key
  identifier window).

Frontend rendering treats all state/Markdown text as untrusted: safe text DOM primitives, escaped
output, no `innerHTML`/`eval`/unsafe sinks, dangerous URL schemes rejected, raw HTML not inserted as
live DOM, no external resources, and CSP as defense-in-depth. See
[`accessibility.md`](../dashboard/evidence/accessibility.md) §6 for FR-011 payload evidence.

---

## 7. Freshness taxonomy, evidence timestamps and injected clock

Freshness is a **derived, evidence-age** classification in `dashboard/freshness.py`; it is not live
process liveness and is never authoritative for lifecycle enforcement. All age calculations use
`DashboardConfig.clock` (injectable; production `utc_now`), and summary objects carry
`evaluated_at` from the same clock. Thresholds are configurable and reported in every freshness
object: `active_ttl_seconds = 120`, `stale_ttl_seconds = 600`.

### 7.1 Output shape

Each task/node `freshness` retains the core keys:

```json
{
  "state": "ACTIVE",
  "reason": "fresh_evidence_within_active_ttl",
  "evidence_at": "2026-12-30T12:04:30+00:00",
  "thresholds": {"active_ttl_seconds": 120, "stale_ttl_seconds": 600}
}
```

`state` is one of the nine values below; `reason` is a stable snake_case code rendered as text by the
UI; `evidence_at` is the maximum parseable UTC evidence timestamp normalized to `+00:00`, or `null`.
Summary objects add `evaluated_at`, `total_tasks`, and all nine `counts` keys with zero defaults.
Project/task freshness summary counts are deterministic and all nine keys are always present.

### 7.2 Evidence timestamp derivation

For an `IN_PROGRESS` task, take the maximum parseable timestamp among: `project.updated_at` (or
`state.updated_at`), `task.started_at`, matching history event timestamps, matching runtime
observation `observed_at`, and matching delegation check timestamps. Missing/unparseable values are
ignored. If no source yields a parseable timestamp, `evidence_at` is `null` and an `IN_PROGRESS`
task is `UNKNOWN` (`missing_or_invalid_evidence_timestamp`). `age = now - evidence_at`; a future
timestamp yields a negative age (clock skew), which is `<= active_ttl_seconds` and treated as fresh
evidence when the other `ACTIVE` conditions hold, with a skew reason code.

### 7.3 Nine states and rule precedence

Evaluate per task in order; first match wins (normative detail in contract §7.2):

1. **UNKNOWN** — task not interpretable (missing/invalid status, identification, or referenced data).
2. **FAILED** — `task.status == "FAILED"`.
3. **BLOCKED** — `task.status == "BLOCKED"`, or `model_verification == "MISMATCH"`, or an OPEN
   model-lock violation applies to the task (matching task id or recorded session id, never exposing
   the raw id).
4. **REVIEWING** — project stage `PLAN_REVIEW` or `FINAL_REVIEW`, or a `COMPLETED` task whose wave's
   current-generation required review gates are incomplete, failed, or have effective open blocking
   findings (not all required dimensions PASS).
5. **COMPLETED** — `COMPLETED` task with no pending/failed review gate in its wave scope.
6. **WAITING** — `PENDING` task, or a `PENDING` wave awaiting non-ACCEPTED dependencies, or a project
   with a `REQUESTED` human approval (unless a higher rule already matched).
7. **IN_PROGRESS sub-rules:** (a) missing/empty session id → `UNKNOWN` (`missing_session_id`);
   (b) no current assignment (`agent` absent) → `IDLE` (`no_current_assignment`); (c) missing/
   unparseable evidence timestamp → `UNKNOWN`; (d) `age <= active_ttl` → `ACTIVE`; (e)
   `active_ttl < age <= stale_ttl` → `IDLE`; (f) `age > stale_ttl` → `STALE`.
8. **UNKNOWN (fallback)** — any other unrecognized/uninterpretable case.

Boundary semantics are exact: `age == 120s` → `ACTIVE`; `120s < age <= 600s` → `IDLE` (including
`age == 600s`); `age > 600s` → `STALE`; negative/future age → `ACTIVE` when all other conditions
hold. `IN_PROGRESS` by itself never implies `ACTIVE`.

### 7.4 UI presentation and ACTIVE-not-liveness limitation

Every freshness surface (project cards, overview rows, health, agents usage, workflow DAG nodes,
accessible table cells, task drawer, ARIA labels) renders **state + reason + last-evidence/summary
timestamp** with non-color cues (icon + text + ARIA) and displays all nine states in the shared
legend. Aggregate timestamps are worded `Summary evaluated at:`; individual rows use `Last evidence:`
or `No evidence timestamp`. An adjacent visible limitation states that `ACTIVE` means fresh evidence
within the active window, **not proven process liveness**, and that `IN_PROGRESS` alone never implies
`ACTIVE`. Freshness is derived; `orchestration/orchctl.py` remains authoritative for enforcement.
No OpenCode session-API liveness check is performed (Q-003 out of scope).

---

## 8. Review gates: derived scopes, effective blockers and orchctl authority

Review-gate summaries are a **derived view** produced by the single helper `dashboard/gates.py` and
consumed by `/reviews`, `/workflow` wave/task gate summaries, task detail, and freshness `REVIEWING`
logic. They are labeled `derived: true` / `authoritative: false` with an authority note; filters on
`/reviews` never change the gate summaries, which always describe the current canonical scopes.
`orchestration/orchctl.py` remains the sole enforcement authority; the dashboard does not duplicate
enforcement decisions and never mutates state.

| Gate | Dimension/review scope | Required dimensions (from project config; canonical values) | Effective open blocking findings scope |
| --- | --- | --- | --- |
| Planning | `phase == "planning"` AND `plan_version == state.plan_version` | 8 planning dimensions (`architecture`, `feasibility`, `security`, `performance`, `maintainability`, `testing`, `execution-parallelism`, `ux-ui`) | **Global**: all reviews in state (any phase), OPEN findings with severity in `blocking_severities`; `effective_scope: "global"` |
| Execution (one per wave in `wave_order`) | `phase == "execution"` AND `wave == wave.id` AND `wave_generation == current wave generation` | 3 wave dimensions (`code`, `testing`, `security`) | **Wave-id-wide across generations**: all reviews with `review.wave == wave.id` regardless of generation, OPEN blocking findings; `effective_scope: "wave_id_wide_across_generations"` |
| Final | `phase == "final"` AND `round == state.final_round` | 1 final dimension (`user_acceptance`) | **Global**: all reviews in state (any phase), OPEN findings with severity in `blocking_severities`; `effective_scope: "global"` |

Blocking severities come from project config `quality.blocking_severities` (fallback root config;
canonical `Blocker`, `High`, `Mid`).

- **Dimension verdict:** `PASS` if a scoped review for that dimension has verdict `PASS`; else
  `FAIL` if any scoped review has `FAIL`; else `MISSING`. `present_dimensions` = required dims with
  PASS; `missing_dimensions` = required dims MISSING; `failed_dimensions` = required dims FAIL.
- **Findings:** `scoped_open_findings` are OPEN findings of the scoped reviews (all severities);
  `effective_open_blocking_findings` are OPEN findings with severity in blocking severities in the
  **effective scope** above. Both list redacted
  `{id, review_id, severity, status, component, description}` sorted by `id`, with matching counts.
  This matches `orchctl`: `plan-approve`/`project-accept` check open blocking findings globally and
  `wave-accept` checks the wave across generations.
- **`gate_status`:** `FAIL` if any required dimension FAILs or an effective open blocking finding
  exists; else `PASS` if all required dimensions PASS with no effective blocker; else `PENDING`
  (some required dimension MISSING). A PASS dimension with an unrelated effective open blocker makes
  the gate `FAIL`.
- **Wave/task interplay:** a completed task in a wave whose current-generation required gates are
  incomplete/failed is `REVIEWING`, not `COMPLETED`. `/workflow` wave `gate_summary` uses the current
  generation execution scope; `/reviews` returns `gate_summary.planning`,
  `gate_summary.execution[]` per `wave_order`, and `gate_summary.final`.
- **Parity evidence:** planning/execution/final gate parity is tested against the copied real
  `orchctl` commands in `dashboard/tests/test_phase3_integration.py` (`Phase3GateParityIntegrationTests`);
  see [`phase3-acceptance.md`](../dashboard/evidence/phase3-acceptance.md) §4.2 FR-014. A residual
  Low notes that final-scope parity asserts the blocked outcome but does not call `project-accept`
  for the accept outcome after blocker resolution; this does not change the implemented gate rules.

---

## 9. Accessibility, interaction model and information architecture

### 9.1 Accessibility approach

The UI is built toward WCAG 2.2 AA for a complex data/DAG dashboard: semantic landmarks/headings,
keyboard-only operation, visible focus, no keyboard traps, reflow and 200%-zoom/320 CSS px usability,
sufficient contrast, non-color status cues, accessible names/roles/states, a complete synchronized
table/text alternative for the DAG, polite coalesced live announcements, ≥24 CSS px target-size
token/rules, reduced-motion CSS guards, clear error identification, and labels/instructions.

- **Shell:** persistent Read-only and Localhost-only badges; skip link first; `header`/`main#main-content`
  (`tabindex="-1"`)/labelled `nav`s/aside/footer; persistent visually hidden
  `#shell-live-region` (`role=status`, `aria-live=polite`, `aria-atomic=true`); project switcher,
  project-scoped tabs, and breadcrumb set `aria-current="page"`; no mutation controls/forms for write
  actions; no positive `tabindex`.
- **Keyboard model:** Tab/Shift+Tab across shell, project switcher, tabs/breadcrumb, filters,
  viewport/collapse controls, DAG nodes, synchronized task table/grid, drawer, pager, documents, and
  retry/refetch controls; visible 3px `:focus-visible` outline; skip link focuses main without route
  change. Workflow graph supports roving tabindex/arrow navigation and Enter/Space selection via
  Node/static cases and browser table-row Enter activation; viewport shortcuts are scoped to focused
  graph/node and documented by controls/`aria-keyshortcuts` (zoom in with `+`/`=`; zoom out with
  `-`; reset with `0`/`R`; fit with `F`; arrow keys pan or move node focus). The task drawer is a modal dialog (`role=dialog`,
  `aria-modal=true`, labelled/described), contains focus, makes background `inert`/`aria-hidden`,
  closes via Escape or close control, and returns focus to the originating node/row.
- **Filters/search and state preservation:** labelled search and select filters, active chips,
  result counts, clear/empty-result messaging, keyboard operability, and synchronized graph/table
  results. Search is debounced/coalesced (~120 ms); filter state, selection, open drawer, node
  positions, and focus survive SSE refreshes without duplicate entries or focus steal.
- **Project switcher and routing:** keyboard-operable project switcher links plus project tabs and
  breadcrumb with `aria-current`; route changes preserve shell context.
- **Reflow/responsive:** breakpoints at 1024/768/480/320 with internal scroll containers for wide
  tables/code and `overflow-wrap:anywhere`/`min-width:0`; no page-level horizontal scroll in tested
  320 px and 200%-zoom-equivalent (640×450@DPR2) modes; 1024 px is statically checked as a CSS
  breakpoint only (not a browser mode). Reduced-motion guards disable/reduce transitions and
  animations; real-browser reduced-motion execution was not driven (static/Node verified).
- **aria-live coalescing:** `#shell-live-region` is the single persistent polite announcement queue:
  initial load is suppressed, bursts/refreshes are coalesced and throttled, connection changes are
  announced once, and views route announcements through the shell queue. Activity renders no duplicate
  connection banner or live region when mounted in the shell. Residual Low: `#connection-status` and
  `#connection-banner` still carry live semantics alongside the shell region (documented advisory).
- **Safe rendering:** Markdown is rendered by a dependency-free safe renderer (headings/lists/code/
  emphasis/tables/safe links; raw HTML inert; dangerous/obfuscated URL schemes rejected; no external
  resources). Document reader headings stay monotonic below the page heading (reader title/content
  h4–h6; `Document content` is a non-heading label), with derived/revision labels visible. Full FR-011
  payload evidence is in [`accessibility.md`](../dashboard/evidence/accessibility.md) §6 and
  [`phase3-acceptance.md`](../dashboard/evidence/phase3-acceptance.md) §4.1.

### 9.2 Hash route grammar and view mapping

Client-side hash routes only (the server serves `/` and `/static/*`):

```text
#/projects
#/projects/<projectId>/overview
#/projects/<projectId>/health
#/projects/<projectId>/model-lock
#/projects/<projectId>/agents
#/projects/<projectId>/delegations
#/projects/<projectId>/activity
#/projects/<projectId>/documents
#/projects/<projectId>/workflow
```

| View | API consumers |
| --- | --- |
| Projects overview | `/api/health`, `/api/projects` |
| Project overview | `/api/projects/{id}` |
| Health | `/api/projects/{id}/health` |
| Model lock | `/api/projects/{id}/model-lock` |
| Agents | `/api/projects/{id}/agents` |
| Delegations | `/api/projects/{id}/delegations` |
| Activity | `/api/projects/{id}/activity`, `/api/projects/{id}/events` |
| Documents | `/api/projects/{id}/documents`, `/api/projects/{id}/documents/{docId}` |
| Workflow | `/api/projects/{id}/workflow`, `/api/projects/{id}/tasks/{taskId}`, `/api/projects/{id}/reviews`, `/api/projects/{id}/events` |

Route parsing is pure (`dashboard/static/js/routes.mjs`) and rejects whitespace, control characters,
`?`, `%`, `\`, `//`, trailing slashes, duplicate hash prefixes, traversal-like segments, secret-like
project names, unknown views, and invalid project ids. Invalid routes render an accessible recovery
state and do not blank the page. The hash router ignores non-route fragments such as `#main-content`
(skip link) and Markdown `#section` hashes so they do not become unknown routes. Workflow filters
persist in view state/shareable-hash helpers; the hash router and server contract reject `?` query
strings on workflow routes.

### 9.3 Shared visual legend and serialization legend

The shared status legend (`#status-legend` in `index.html` plus `STATUS_LEGEND` in `app.mjs`) has
five groups and 28 key/group pairs:

- **Freshness (9):** ACTIVE, WAITING, IDLE, COMPLETED, FAILED, BLOCKED, REVIEWING, STALE, UNKNOWN.
- **Task/wave statuses (6):** PENDING, IN_PROGRESS, COMPLETED, FAILED, BLOCKED, ACCEPTED.
- **Review gates (4):** PASS, FAIL, PENDING, MISSING.
- **Context/data (4):** derived view, lightweight overview, degraded, verified (dispatch-level).
- **Connection states (5):** idle, connected, polling, reconnecting, disconnected.

Every status/freshness/gate cue uses text + icon/ARIA + color (never color alone) and meets AA
contrast on checked token pairs. Legend/footer/contextual notes state the limitations: ACTIVE is
evidence-based not live liveness; VERIFIED is dispatch/runtime-metadata level not provider-side
attestation; derived views/gates are not authoritative (`orchestration/orchctl.py` remains authority);
overview indicators are lightweight; delegation parentage is protocol-recorded evidence; derived
documents are not authoritative; the dashboard is read-only/local-only.

The workflow dependency-vs-serialized-writer legend states that waves, lane grouping, `wave_order`,
and dependency edges are not proof of parallel execution: the dashboard cannot schedule or parallelize
work, and the engine's default ownership mode serializes shared-tree writers (one active writer).
The workflow view provides a visible, discoverable synchronized semantic table/grid alternative with
caption, headers, `aria-rowcount`, windowed rows, a focusable skip target (`#workflow-task-table`),
and a skip link; the graph and table stay synchronized under filters, collapse/expand, selection, and
SSE refresh. No-plan and empty states are explicit.

### 9.4 Accessibility evidence

- **Phase 2:** [`dashboard/evidence/phase2-accessibility.md`](../dashboard/evidence/phase2-accessibility.md)
  — 475 passed / 0 failed / 0 gaps / 0 skipped checks; real Chromium served-shell checks across
  desktop 1280×900, 200%-zoom-equivalent 640×450@DPR2, and 320 px reflow (124 harness assertions per
  mode); keyboard walkthrough (33 assertions); zero target-size gaps after T-055; contrast ≥5.23:1;
  Node 121/121; honest tooling limits recorded (no axe/pa11y/Playwright, Firefox detected but not
  driven, no human screen-reader session, Chromium CDP checks are the real-browser evidence, some
  Node/browser fake-DOM limits).
- **Phase 2 + Phase 3 full evidence:** [`dashboard/evidence/accessibility.md`](../dashboard/evidence/accessibility.md)
  — 20 accessibility tests, 102 reported real-browser checks = **98 failing-capable assertions + 4
  unconditional observations** (served 85, harness 17), 168/168 shared harness cases, Node 192/192,
  keyboard walkthrough (skip/table skip/filters/collapse/pan/node shortcuts/table-row Enter drawer/
  Escape/focus return/pager/documents/aria-live), reflow at 1280×900@1, 640×450@2, 320×800@1 with zero
  page horizontal overflow, contrast ≥5.41:1, 300/300 DAG labels `maxOverflow=0`, WCAG 2.2 AA
  checklist with explicit gaps, and honest limitations (no axe/pa11y/Playwright/Firefox/human
  screen-reader; 200% emulated; 1024 px static breakpoint only; 23.5 px real-browser target
  tolerance vs 24 px CSS token; headless EventSource settled to truthful polling fallback; freshness
  browser sample is all 20 rendered rows + first 60 of 300 nodes; drawer loading/error/retry,
  DAG-node Enter/Space, project-switcher link activation, and reduced-motion not driven in Chromium;
  residual W6/W7 UX/security/testing Low advisories listed in evidence). Formal WCAG 2.2 AA
  conformance is not claimed.
- **W4 remediation verification:** [`dashboard/evidence/w4-remediation-verification.md`](../dashboard/evidence/w4-remediation-verification.md)
  — verbatim fresh Phase 2 verification outputs, write-isolation guard, cleanup and stress evidence.

---

## 10. Performance fixtures, commands and measured results

### 10.1 Fixtures

Fixtures are deterministic temporary-root fixtures built by `dashboard/tests/fixtures.py` (T-006)
with copied real `orchestration/orchctl.py` validation; they validate with `orchctl validate`
(`ok:true`, `errors: []`) and never touch real `.autonomous` state or real token/secret files.
The checked-in canonical scale fixture is `dashboard/tests/fixtures/scale-300.json`.

| Fixture | Projects | Tasks | Waves | Events | Reviews | Total state bytes | Max state bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Healthy | 1 | 20 | 4 | 120 | — | — | — |
| 20-project aggregate | 20 | 395 | 39 | 2,513 | 217 | 2,332,040 | 1,563,604 |
| Large / `scale-300-project` | 1 | 300 | 20 | 2,000 | 65 | 1,563,604 | 1,563,604 |

Large fixture facts: 300 tasks, 20 waves, 2,000 history events, 299 task edges, 19 wave edges,
300 agent assignments, 22 overrides; checked-in `scale-300.json` matches. Phase 2/3 evidence
artifacts contain status distributions and per-metric details.

### 10.2 Commands

All benchmark scripts print one JSON report to stdout and write only inside isolated temporary roots;
they never modify repository, state, or evidence files. Use no-bytecode Python prefixes and isolated
temp bases when needed.

```bash
# Phase 2 benchmark (default full mode; --quick for bounded validation; --temp-base OUTSIDE repo)
PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/phase2_perf_bench.py --json
PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/phase2_perf_bench.py --json --quick

# Phase 2 + Phase 3 full benchmark (default 20-sample mode; --quick is not acceptance evidence)
PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/perf_bench.py --json
PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/perf_bench.py --json --quick

# Pure Node layout/integrated-render harness (when Node >= 20 is available)
node dashboard/tests/frontend/measure_layout.mjs --json

# Restricted browser harness page (perf_harness.html) via the allowlist-only server
PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/frontend/run_browser_harness.py
# open the printed loopback URL for /frontend/perf_harness.html
```

`perf_bench.py` and `phase2_perf_bench.py` accept `--json`, `--quick`, `--samples N`, and
`--temp-base <dir outside repository>`; `measure_layout.mjs` accepts `--json`, `--quick`,
`--samples N`, and `--warmup N`. They have no `--fixture` flag; the benchmark builds the 20-project
and large 300-task/20-wave/2000-event fixtures internally.

### 10.3 Measured results

The authoritative measured reports and methodology are:

- **Phase 2:** [`dashboard/evidence/phase2-performance.md`](../dashboard/evidence/phase2-performance.md)
  (T-054 fresh default report `2026-12-31T11:57:07+00:00`, runtime 28,026.376 ms, **27 metrics: 27
  pass, 0 miss, 0 unverified**). Representative measured results: `/api/projects` p95 158.446 ms
  (<250), project detail p95 70.373 ms (<300), activity limit=100 p95 60.922 ms / 19,479 B and
  limit=500 p95 125.706 ms / 107,040 B, `/api/health` p95 1.968 ms / 1.596 ms with zero eager state
  reads, agents view p95 23.115 ms (max 653 initial DOM nodes; cap 3,000), documents view p95
  21.352 ms, SSE state-change propagation p95 836.919 ms / max 836.940 ms (<2000), SSE polling
  fallback p95 70.663 ms (<250), Markdown adversarial 64 KiB p95 6.934 ms (<50) and near-1 MiB p95
  106.609 ms (<500). Previous agents-view miss resolved without weakening thresholds.
- **Phase 2 + Phase 3:** [`dashboard/evidence/performance.md`](../dashboard/evidence/performance.md)
  (T-064 fresh default report `2026-12-31T20:05:47+00:00`, runtime 40,536.614 ms, **35 metrics: 35
  pass, 0 miss, 0 unverified**; 3 HTTP warmup + 20 measured HTTP requests, ≥20 samples per frontend
  budget, nearest-rank percentiles, temp-root fixtures only). Representative Phase 3/retained results:
  `/workflow` p95 418.241 ms (<500 ms) / body 454,653 B (≤1 MiB); task detail T-001 5,696 B (≤128 KiB,
  latency informational); filter transform p95 1.722 ms (<50); selective filter UI update p95 29.293
  ms (<100) with alternating 150/60 matches, increasing `graphRenderCount`/`tableUpdateCount`/
  `viewStateUpdates` (3→23, 3→23, 6→46) and max graph DOM 514 (≤1200), task+wave table DOM 881
  (≤3000), table host 892, full view 1,933; workflow view render p95 77.341 ms (<3000) with graph DOM
  964, table 1,051, host 1,062, full view 2,551; layout 300 nodes p95 4.760 ms (<150); integrated
  render worst-mode p95 56.626 ms (expanded DOM 965, collapsed 106, progressive 189; cap 1,200); SSE
  state-change propagation max 827.545 ms (<2000); polling fallback p95 68.817 ms (<250); retained
  Phase 2 health p95 1.734/1.623 ms with zero eager state reads; activity limit=100/500 p95 64.242/
  149.639 ms; Markdown 64 KiB/near-1 MiB p95 7.396/106.972 ms. The previous cache-skipped all-300
  `fixture` filter-update false pass was removed and is not claimed; the current benchmark asserts
  changed matched counts and real rebuild counters/DOM per iteration.
- **Real-browser layout/integrated-render harness:** `dashboard/tests/frontend/perf_harness.html` was
  executed headlessly in preinstalled Chromium via stdlib CDP in `test_performance.py`: T-064 recorded
  PASS with layout p95 9.0 ms, render worst-mode p95 68.9 ms, expanded/collapsed/progressive DOM
  965/106/189; fresh T-065 run recorded layout p95 10.3 ms, render worst 60.5 ms, same DOM counts.
  This is real-browser DOM/SVG timing for the shared `measure_layout.mjs` layout/integrated-render
  path only; no real-browser filter-inclusive full-view paint timing is claimed.
- **Long-objective residual:** `WorkflowNode.objective` is returned verbatim with no server-side
  length cap. A bounded 300-task × 400-char objective workload measured 560,553 / 1,048,576 bytes and
  p95 488.906 ms (mean 338.405, max 510.775 ms); much longer objectives could exceed the 1 MiB/500 ms
  budgets (documented residual limitation).
- **Miss policy:** a missed budget is recorded honestly as `status: miss` with concrete failures and
  mitigation; unverified tooling is `unverified` with no pass. `test_performance.py` rejects silent
  passes and requires failure+mitigation fields. The only allowed default-mode miss allowance is an
  explicit honest `workflow_endpoint` p95 miss with failures+mitigation (environment load); all other
  misses/unverified metrics fail. No threshold was relaxed; recorded default runs had 0 miss / 0
  unverified.
- **Q-004 note:** measurement is complete in `performance.md` (`measurement_complete: true`,
  `all_budgets_met: true`, 35/35 pass, 0 miss), while `PLANNING/discovery.json` remains
  `PENDING_MEASUREMENT` because discovery is immutable/not edited by benchmark tasks; final
  governance should reconcile that status after review without editing discovery in the benchmark.

### 10.4 Budgets reference

Central constants live in `dashboard/config.py` and contract §2.3–2.4: `/api/projects` p95 <250 ms;
project detail <300 ms; `/api/health` p95 <50 ms with no eager state reads; activity limit=100/500
p95 <150/300 ms and body ≤256/512 KiB on 2000 events; workflow p95 <500 ms and body ≤1 MiB on
300 tasks/20 waves; task detail ≤128 KiB; filter transform <50 ms and filter UI update <100 ms;
layout 300 nodes <150 ms; initial integrated render <3000 ms; graph DOM ≤1200 and task+wave table
DOM ≤3000; SSE state-change delivery <2000 ms; SSE polling fallback <250 ms; Markdown adversarial
64 KiB <50 ms and near-1 MiB <500 ms; agents/documents view render <200 ms; health cache/debounce/
semaphore (TTL 10 s, debounce 5 s, semaphore max 2, deadline 3 s); activity view retained ≤1000 and
rendered/DOM ≤200. Budgets are acceptance targets measured on fixtures; misses are recorded honestly
and never justify weakening correctness or redaction.

---

## 11. Testing and verification

All runtime code is Python standard library + browser ES modules; no npm/pip installs or network are
required. Node.js >=20 is optional for the built-in `node:test` runner; when unavailable, use the
zero-dependency restricted browser harness.

### 11.1 Environment preflight

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/preflight.py --json
```

Read-only probe reports Python/Node/browser/accessibility-tool availability and Q-001..Q-006 evidence;
it performs no installs, network, or writes. Q-001 (Node availability), Q-002 (preinstalled browser/
a11y tools), Q-003 (live liveness out of scope), Q-004 (budgets measured in evidence; discovery status
caveat), Q-005 (overview no per-project spawn), Q-006 (state/Markdown race presentation) are defined
in contract §12 and evidence artifacts. The restricted browser harness also serves
`a11y_harness.html`, `browser_harness.html`, and `perf_harness.html`; see §11.3 for its
allowlist and interactive scope.

### 11.2 Canonical Python commands (no bytecode)

Run from the repository root. Canonical form uses `PYTHONDONTWRITEBYTECODE=1 python3 -B ...`.

```bash
# Full dashboard Python unittest discovery (backend/integration/security/freshness/gates/
# redaction/SSE/contract/frontend-harness/accessibility/performance)
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s dashboard/tests -t . -v

# Phase 3 target suites
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_workflow_api \
  dashboard.tests.test_phase3_routes dashboard.tests.test_phase3_integration \
  dashboard.tests.test_phase3_security -v

# Performance validation (quick suite skips 3 default-only evidence cases; run explicit default below)
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_performance -v
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_performance.DefaultPerformanceEvidenceTests -v

# Accessibility checks
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_phase2_accessibility -v
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.phase2_accessibility_checks -v
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_accessibility_static -q

# Fixtures/preflight tests
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_fixtures.PreflightTests -v

# Read-only AST syntax check (replaces compileall/py_compile; writes no bytecode)
PYTHONDONTWRITEBYTECODE=1 python3 -B -c "import ast,pathlib; [ast.parse(p.read_text(encoding='utf-8'), filename=str(p)) for p in list(pathlib.Path('dashboard').rglob('*.py')) + [pathlib.Path('orchestration/orchctl.py')]]"
```

Notes:

- Python test modules set `sys.dont_write_bytecode = True` and use process-scoped bytecode cleanup;
  still use the no-bytecode prefix. After runs, verify no `__pycache__`, `.pyc`, or `.pyo` remains
  under `dashboard/`/`dashboard/tests/` if using a fallback form.
- **Restricted-shell fallback:** if a shell rejects the `PYTHONDONTWRITEBYTECODE=1 python3 -B`
  prefixed form, record the rejection exactly and never claim the prefixed command ran. Per the
  documented fallback, run the plain allowed command only after deleting/verifying no
  `__pycache__`/unowned bytecode remains; test modules perform process-scoped cleanup.
- The full discovery suite includes the discovered accessibility wrapper; the explicit
  `DefaultPerformanceEvidenceTests` are intentionally skipped in quick discovery and run separately
  against the T-064 default report. The 3 skips belong to that class; no skip is an automated pass.

### 11.3 Node wrappers and restricted browser harness fallback

When preflight finds Node.js >=20 (`node --version` major >=20; built-in `node:test` available):

```bash
node --test dashboard/tests/frontend/node/*.test.mjs
node dashboard/tests/frontend/run_node_tests.mjs
node dashboard/tests/frontend/measure_layout.mjs --json
```

When Node is absent or older than 20, install nothing and use the zero-dependency restricted browser
harness (it serves only loopback allowlisted test assets — `dashboard/static/**`,
`dashboard/tests/frontend/**`, and explicit fixture JSON under `dashboard/tests/fixtures/**`; it
never serves the repository root):

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/frontend/run_browser_harness.py
# Optional loopback options:
PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/frontend/run_browser_harness.py --host 127.0.0.1 --port 0
# Open the printed loopback URL in a browser (browser_harness.html);
# a11y_harness.html and perf_harness.html are served under /frontend/.
```

The harness loads `testkit.mjs` and `cases/*.cases.mjs`, displays explicit PASS/FAIL counts, and
enforces allowlist-only reads with negative tests for traversal, encoded paths, backslashes, NUL,
dotfiles, secret/token/state paths, symlinks, and directory listings. The browser harness is a
fallback with reduced automation compared with Node; record its PASS/FAIL counts as evidence and
note the limitation. `a11y_harness.html` is a real-CSS demo/check page with limited interactive
scope (shared cases, DOM/payload/landmark checks, first Tab/Enter skip link, reflow); its written
walkthrough list is largely static markup — see [`accessibility.md`](../dashboard/evidence/accessibility.md)
§8.1.

### 11.4 Repository regression and governance verifiers

These read-only/isolated checks are part of the repository's canonical verification (existing
orchestration suite, smoke lifecycle, OpenCode definition/config checks, governance consistency, and
strict project-state verification). Use the no-bytecode prefix exactly:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s orchestration/tests -v
PYTHONDONTWRITEBYTECODE=1 python3 -B orchestration/tests/smoke_lifecycle.py
opencode debug agents >/dev/null
opencode debug config >/dev/null
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/verify_project_state.py --profile strict
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/check_governance_consistency.py
```

Read-only state verification may also emit a JSON report under `audit/verification/` when explicitly
requested by governance; the dashboard itself never writes it. Tests never require a live OpenCode
session or external network; fixtures run in temporary roots with synthetic canary data.

**Numeric-count compatibility with `docs/testing.md`:** `scripts/check_governance_consistency.py`
scans checked governance files (including `docs/testing.md`, `QUALITY_GATES.md`,
`PROJECT_STATUS.md`, `HANDOFF.md`, `PROJECT_PLAN.md`, `FINAL_REPORT_DE.md`, and
`audit/verification/performance-measurements.md`) for `<number>[- ]tests?` phrasing and fails if a
mentioned count differs from the current orchestration suite count. `docs/testing.md` keeps its
existing orchestration-suite count wording and does not add dashboard test totals; dashboard
evidence artifacts carry fresh command results and exact counts under `dashboard/evidence/`. This
guide likewise links evidence instead of embedding a conflicting numeric test total.

### 11.5 Evidence map

- Contract: [`docs/dashboard-api.md`](dashboard-api.md)
- Phase 2 acceptance: [`dashboard/evidence/phase2-acceptance.md`](../dashboard/evidence/phase2-acceptance.md)
- Phase 2 performance: [`dashboard/evidence/phase2-performance.md`](../dashboard/evidence/phase2-performance.md)
- Phase 2 accessibility: [`dashboard/evidence/phase2-accessibility.md`](../dashboard/evidence/phase2-accessibility.md)
- Phase 2 W4 remediation verification: [`dashboard/evidence/w4-remediation-verification.md`](../dashboard/evidence/w4-remediation-verification.md)
- Phase 3 acceptance: [`dashboard/evidence/phase3-acceptance.md`](../dashboard/evidence/phase3-acceptance.md)
- Full Phase 2 + Phase 3 performance: [`dashboard/evidence/performance.md`](../dashboard/evidence/performance.md)
- Full Phase 2 + Phase 3 accessibility: [`dashboard/evidence/accessibility.md`](../dashboard/evidence/accessibility.md)
- Broader repository testing guide: [`docs/testing.md`](testing.md), with final W8 updates tracked
  separately; dashboard evidence artifacts remain the source of fresh executed outputs.

---

## 12. Troubleshooting pointer

General orchestration troubleshooting lives in [`docs/troubleshooting.md`](troubleshooting.md);
orchestration operations/configuration are in [`docs/operations.md`](operations.md). Dashboard-specific
failure signatures and first steps:

| Symptom | Meaning / safe action |
| --- | --- |
| `dashboard: port 8787 is already in use on 127.0.0.1` (exit 1) | Another listener uses the port. Stop it or start with `--port <free-port>`; do not kill unrelated user processes. |
| `dashboard: refusing non-loopback host; use 127.0.0.1 or ::1` (exit 2) | Bind only a loopback host; remote/0.0.0.0 binding is intentionally unsupported. |
| `403 forbidden_host` / `403 forbidden_origin` | Request Host/Origin does not match the active loopback origin (`127.0.0.1`, `localhost`, or `[::1]` with the active port). Use the printed loopback URL; do not bypass with spoofed headers. |
| `405 method_not_allowed` | Only `GET`/`HEAD` exist; there are no write/control endpoints. |
| `/api/projects` shows a degraded entry | That project's state/config is corrupt/missing/unreadable/symlinked; other projects remain usable. Use structured error context and normal orchestration tooling to inspect/recover; the dashboard never repairs state. |
| `503 corrupt_state`, `corrupt_config`, `state_unreadable`, `config_unreadable`, `unsafe_root` | Project data cannot be safely read. Check the project's state/config with normal orchestration tooling; do not hand-edit canonical state. |
| `503 lock_unavailable` | `.autonomous` or `.autonomous/.lock` is missing, symlinked, non-regular, or not usable/writable by the engine. The dashboard does not create or repair locks and spawns no `orchctl`; restore normal engine lock state via authorized orchestration operations. |
| `503 degraded` on `/agents` | Agent catalog is missing/unreadable/invalid; restore canonical `orchestration/agent-catalog.json`. No partial/fabricated agent list is returned. |
| `503 engine_timeout` / `engine_degraded` / `service_unavailable` | Read-only `orchctl` timed out/failed, or semaphore/SSE/HTTP caps are saturated. Retry after load drops; check engine health with normal orchestration commands. Failures are not cached. |
| `404 project_not_found` / `404 not_found` / `400 invalid_*` | Unknown project/task/document/route or invalid path/id/filter/query; no filesystem path is revealed. Use ids returned by `/api/projects` and contract-valid query parameters. |
| `413 payload_too_large` | Document exceeds the 1 MiB cap or request exceeds HTTP caps; no partial content is served. |
| SSE status `polling` / banner “Live stream unavailable; polling for updates automatically.” | The client fell back to bounded polling (EventSource unsupported/errored); data remains usable and reconnect attempts are bounded. |
| SSE stream closes or `503 service_unavailable` | Per-project connection cap (32) or HTTP cap (64) reached, or a slow subscriber was evicted; close unused tabs/streams. |
| Document reader shows derived warning / revision lag | Markdown documents are derived artifacts and may briefly lag `state.json` during engine atomic replace; structured endpoints/gates remain authoritative. |
| Restricted shell rejects `PYTHONDONTWRITEBYTECODE=1 python3 -B ...` | Record the rejection; use the documented plain fallback only with verified bytecode cleanup; never claim the prefixed command ran. See §11.2. |

For dashboard code/API behavior, start with the contract [`docs/dashboard-api.md`](dashboard-api.md)
and the evidence files in [`dashboard/evidence/`](../dashboard/evidence). For environment/tooling
failures (`opencode debug agents/config`, model-lock violations, missing skills, approvals), follow
[`docs/troubleshooting.md`](troubleshooting.md) and
[`docs/operations.md`](operations.md).

---

## 13. Limitations, accepted residuals and out-of-scope summary

### Known limitations

1. **Same-user OS boundary:** no-follow/fstat containment blocks symlink-redirection and traversal,
   but a same-UID process can still tamper with files in place or exploit shared-tree permissions.
   The dashboard is not a kernel sandbox or multi-tenant isolation boundary (contract §1.2, §9;
   `dashboard/paths.py` residual TOCTOU note).
2. **Freshness is evidence-age, not liveness:** `ACTIVE` means fresh corroborating evidence within
   the active TTL (120 s default), not a live process. No OpenCode session-API liveness call is made
   (Q-003 out of scope). Missing session id/timestamp/state yields `UNKNOWN`, never a fabricated
   active state. Future timestamps are handled deterministically as clock skew.
3. **Derived Markdown can lag state:** `orchctl render` artifacts are labeled derived/
   non-authoritative and fetched independently; during an atomic state replace, a document may
   briefly reflect the previous content. Structured endpoints and revision/hash metadata are
   authoritative.
4. **Engine token-hash boundary:** the dashboard never reads the runtime token or its path/hash;
   the read-only `orchctl` subprocess itself is permitted by the engine to hash the runtime token
   internally for model consistency. `VERIFIED` is dispatch/runtime-metadata level, not provider-side
   attestation; no kernel sandbox/provider attestation is claimed.
5. **Performance/a11y tooling limits:** benchmark frontend timings use deterministic Node fake DOM,
   not real browser layout/paint; `perf_harness.html` measures only the shared layout/integrated
   render path in headless Chromium; no real-browser filter-inclusive full-view timing is claimed.
   No axe/pa11y/Playwright scanner is installed; Firefox was detected but not driven; no human
   screen-reader session was performed; 200% zoom is emulated (640×450@DPR2), 1024 px is a static
   CSS breakpoint only; real-browser target checks use a 23.5 px failure tolerance versus the 24 px
   CSS token; headless EventSource settled to truthful polling fallback; freshness browser sampling
   covers all 20 rendered rows and the first 60 of 300 DAG nodes; drawer loading/error/retry,
   DAG-node Enter/Space, project-switcher link activation, and reduced-motion were not driven in
   the served Chromium session. Chromium test harness uses `--no-sandbox` (test-only). A leftover
   diagnostic `/tmp/opencode/node-test.tap` outside the repository is acknowledged in evidence.
   Formal WCAG 2.2 AA conformance is not claimed.
6. **Performance residuals:** `WorkflowNode.objective` has no server-side length cap; bounded
   300×400-char objective workload stayed within 1 MiB/500 ms p95, but much longer objectives can
   exceed budgets. `workflow_endpoint` latency has documented environment-sensitive variance (T-064
   observed earlier misses before the recorded pass; honest-miss allowance exists with failures+
   mitigation). Q-004 discovery status remains `PENDING_MEASUREMENT` in immutable discovery while
   measurement is complete in `performance.md`.
7. **Accepted redaction residuals (contract §9.1.1):** standalone unlabeled 64-hex outside token
   context is not treated as secret; error sanitizer does not cover generic free-text
   `token=<placeholder>`, bare `.runtime-token` lacking the `.opencode/plugins/` prefix, or
   unlabeled hex in token context; free-text session/token parsing is length-bounded. This is not a
   general secret detector.
8. **Residual Low advisories:** evidence records non-blocking Low advisories in production/test
   files (for example duplicate live semantics on `#connection-status`/`#connection-banner`
   alongside the shell live region; shell legacy `IN_PROGRESS` legend wording; filter instruction
   wording vs debounce; agents disclosure refresh resetting expanded/focused state and per-agent
   expansion DOM; pager focus drop when disabled and missing row `aria-rowindex`; error/retry focus
   recovery; selection live-region chattiness; redundant `aria-activedescendant` and collapse
   `aria-controls` semantics; empty/no-plan visual walkthrough; nested history canary via direct
   redaction; final-gate accept-outcome parity; worst-case task-detail payload; `_assert_selected`
   per-fragment assertion; Chromium sandbox note). These are documented in
   [`accessibility.md`](../dashboard/evidence/accessibility.md) §8 and
   [`phase3-acceptance.md`](../dashboard/evidence/phase3-acceptance.md) §7; none is claimed fixed.

### Strict out-of-scope

- Any state mutation, lifecycle execution/control, approval/denial, model migration/violation
  resolution, worktree operation, task assignment/result/review registration, or state repair.
- Any deployment/daemon/service/database/container/cloud/TLS/auth/multi-user/remote-access feature,
  or persistent event store/broker/queue/index.
- Any secret scanning/detection beyond the documented redaction rules, or reading/serving `.env`/
  key/token/`.opencode/**`/`.git/**` contents or raw `state.json`.
- Live OpenCode session liveness checks; scheduling/parallel execution or claim that dependencies/
  waves imply parallelism; worktree automation.
- Third-party runtime dependencies, npm/pip installs, CDN/fonts/telemetry/external network calls.
- Editing/replacing the orchestration engine or reimplementing gate enforcement in the dashboard;
  `orchestration/orchctl.py` remains the sole state writer and gate authority.
- Git commit/push/deploy operations by the dashboard or its tests (state/doc changes require
  explicit authorization under repository governance).

---

## 14. Related documentation

- [`docs/dashboard-api.md`](dashboard-api.md) — authoritative field-level API/SSE contract, constants,
  errors, redaction, freshness/gate rules, route tables and runnable examples.
- [`README.md`](../README.md) — repository overview and quick start (updated by W8 documentation
  tasks).
- [`docs/operations.md`](operations.md) — orchestration operations, configuration and recovery.
- [`docs/testing.md`](testing.md) — repository test strategy and evidence (numeric-count compatible).
- [`docs/troubleshooting.md`](troubleshooting.md) — common orchestration/dashboard failure recovery.
- [`docs/methodology.md`](methodology.md) — lifecycle methodology and review/replanning rules.
- [`dashboard/evidence/`](../dashboard/evidence) — executed acceptance, performance, accessibility,
  remediation and Phase 3 evidence artifacts.
