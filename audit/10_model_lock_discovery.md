# 10 — Global Model Lock: Phase A Discovery

Date: 2026-12-30
Status: VERIFIED for the discovery experiments below
Scope: mandatory single-model-per-project invariant for the existing orchestration framework

## 1. Objective

Determine every existing path that can select or influence a model and establish, against the
installed OpenCode version, which configuration, delegation, and runtime mechanisms are reliable for
enforcing one immutable project model lock across all agents, subagents, reviewers, planners,
implementers, recovery/remediation agents, and nested delegations.

## 2. Installed environment

| Item | Observed |
| --- | --- |
| OpenCode | `opencode v2.7.0` (verified again this session) |
| Current runtime session id | available to shell/tools via `OPENCODE_SESSION_ID` |
| Session API | `opencode api GET /api/session/<id>` returns `data.model = {id, providerID, variant}` |
| Assistant message API | `opencode api GET /api/session/<id>/message` returns assistant messages with `model` and `credentialID` |
| Local project plugin | `.opencode/plugins/*.ts` loads automatically when a location/session starts; verified plugin `setup` and session hooks ran |
| Plugin hook API | `ctx.session.hook("experimental.model.resolve", async (event) => ...)` receives `sessionID`, `agent`, `kind`, `model`; async hooks work and can call `ctx.session.get` |

Evidence commands (all read-only except isolated `/tmp/opencode` experiments):

```bash
opencode --version
opencode api GET "/api/session/$OPENCODE_SESSION_ID"
opencode api GET "/api/session/$OPENCODE_SESSION_ID/message"
```

Observed current session model: `providerID=opencode-go`, `id=deepseek-v4.1-flash`,
`variant=default`; assistant messages carry the same model object.

## 3. Existing model-selection paths (inventory)

| Path | Current behavior | Action required by the new invariant |
| --- | --- | --- |
| `orchestration/config.json` → `models` / `allowed_models` | Maps roles (`orchestrator`, `planning`, `review`, `implementation`, `high_complexity`, `fast`) to model IDs | Remove role model map and allowlist; no fallback model |
| `orchestration/agent-catalog.json` → `model_role` | Assigns every agent a role model class | Remove `model_role`; catalog keeps capabilities, permissions, dimension, delegates |
| `.opencode/agents/*.md` → `model:` | All 29 agents declare explicit model pins (mixed pro/flash) | Remove all `model:` declarations so every agent inherits the session model; validate no explicit override remains |
| `orchctl.py` `default_model_for_task`, `validate_model_ref`, `agent_pinned_model`, `task-assign --model` | Role/complexity/risk selection, allowlist, pinned-frontmatter check, task model override | Replace with immutable project lock lookup; reject model overrides; task model = lock |
| `task-assign` model recording | Records role model chosen at assignment | Record lock model only; verify runtime parent session and static agent definitions before assignment |
| `/autonomous` / `opencode run` entry | Root/global default model or `--model` selects session model | Lock is resolved from the actual initial runtime session model (not inferred from role/file/alias) |
| Subagent launches (`subagent` tool) | Agent without `model` inherits parent session model (verified below); agents with `model:` override parent | Remove pins; add plugin runtime enforcement and delegation verification |
| Plugin directory `.opencode/plugins/` | Unused in current system | Add `model-lock.ts` runtime hook enforcement and runtime observation recording |
| Recovery/resume/new sessions | No model verification | Plugin + `orchctl` must verify lock on resumed/new sessions; mismatch blocks |
| `metrics` | Groups by task model | Keep, now all models equal lock |

## 4. Verified OpenCode behavior experiments (isolated `/tmp/opencode`)

### 4.1 Subagent inheritance without frontmatter model

Created a temporary project with `parent` (primary) and `child` (subagent), **no `model:` field** in
either agent. Ran `opencode run --agent parent --model opencode-go/deepseek-v4.1-flash`.
`GET /api/session/<child-session>` returned `agent=child`,
`model={id:"deepseek-v4.1-flash", providerID:"opencode-go", variant:"default"}`; child messages had the
same model. Conclusion: in OpenCode V2.7.0 an agent without `model:` inherits the parent session's
effective model (provider, model, variant).

### 4.2 Plugin runtime hook and fail-closed behavior

Temporary local plugin registered `experimental.model.resolve`:
- With a matching model, requests completed (`exit 0`).
- With a deliberately different model, throwing `Error("MODEL_LOCK_VIOLATION ...")` caused
  `opencode run` to fail (`exit 1`) with the error and no model response.
- Async hook called `ctx.session.get` successfully.
- Title requests resolve to a different default model (`opencode-go/gpt-6-luna#none`); overriding
  `event.model` to the locked model for `kind === "title"` kept the session working when the main
  model matched, and throwing on title was swallowed without failing the primary request.

### 4.3 Nested delegation enforcement

With a temporary plugin allowing only `opencode-go/deepseek-v4.1-flash` and a child agent deliberately
pinned to `opencode-go/deepseek-v4-pro`, the parent launched the child; the child session was blocked
before any reply/tool work with `MODEL_LOCK_VIOLATION expected=... got=...`. This proves the same
local plugin applies at nested subagent depth and can fail closed before child execution.

## 5. Runtime evidence classification decision

- **Configured model:** agent frontmatter/config/catalog declaration. Under the new invariant, agents
  have no explicit model; configured behavior is inheritance.
- **Resolved/selected model:** `GET /api/session/<id>` → `data.model` (provider/model/variant).
- **Actual runtime model evidence:** OpenCode assistant message metadata returned by
  `GET /api/session/<id>/message` (`model` on each assistant message), plus plugin hook observation
  `experimental.model.resolve` containing the provider/model actually dispatched. These are the
  strongest reliable metadata exposed by OpenCode V2.7.0; an independent provider-side model echo is
  not guaranteed. We will classify assistant-message/plugin-dispatched model match as `VERIFIED` and
  clearly state the evidence source; if no runtime observation exists, classification remains
  `CONFIGURATION_VERIFIED`, never `VERIFIED`.

## 6. Limitations identified in discovery

1. Plugin hook cannot switch provider in `experimental.model.resolve` (docs: model from another
   provider fails as unavailable). Enforcement therefore blocks provider mismatches; it does not
   silently switch providers.
2. Title/compaction requests may use auxiliary defaults; the plugin must either force them to the
   lock (same provider) or fail closed. Runtime violation recording should cover primary/compaction/
   generate requests; title forced to lock avoids unrelated title failures.
3. OpenCode `debug agents` does not execute plugin setup; plugin loading is observed when a
   location/session starts. Static validation checks the plugin file; a real runtime test validates
   enforcement.
4. Plugin reads the active project lock from `.autonomous/ACTIVE_PROJECT` + project `state.json`; one
   active orchestration project per repository is the operational assumption (documented; multi-project
   lock resolution is limited to the active project pointer).
5. Provider availability/rate limits must not trigger fallback; the plugin blocks any alternate-model
   dispatch and the orchestrator uses bounded retry/wait/blocked semantics only.

## 7. Conclusions

- Removing all 29 agent `model:` pins and role-model configs is necessary and sufficient for
  configuration-level single-model inheritance, verified empirically for OpenCode V2.7.0.
- A local OpenCode plugin using `experimental.model.resolve` provides strong fail-closed enforcement
  at primary sessions and nested subagent depth, and can record runtime observations/violations through
  the existing `orchctl` state engine (no parallel configuration system).
- The lock must be persisted in canonical project state at `init` from the actual initial session
  model via the OpenCode session API; missing resolution must block initialization.
- Three verification levels must stay distinct: static config consistency, delegation verification
  (pre/post and plugin runtime enforcement), and actual runtime model observation
  (`VERIFIED` vs `CONFIGURATION_VERIFIED` vs `UNVERIFIED` vs `MISMATCH`).

## 8. Addendum — plugin spawn, root and parent-hook experiments (2026-12-30)

Follow-up isolated `/tmp/opencode/plugin-spawn-test` experiment verified the architecture/feasibility
questions raised in Phase C:

- `ctx.location.directory` is the repository root even when the OpenCode server process cwd differs
  (`process.cwd()` was `/home/dominik`, root was `/tmp/opencode/plugin-spawn-test`); the event object
  itself has no `location` field.
- A plugin `setup` can `spawnSync("python3", [args...])` with an argument array (no shell); the child
  returned exit 0 and stdout in ~14 ms for a stub Python process. Observed hook calls on a matching
  primary request: one `primary` resolve and title resolves; hook has `kind`/`agent`/`model`.
- Async `ctx.session.get({sessionID})` returned parent chain fields (`parentID`) in nested tests from
  the earlier experiment; parent walking works in the async hook.
- Remaining discovery gap: `compaction`/`generate` request kinds are registered by the same
  `experimental.model.resolve` hook but were not independently triggered in V2.7 here; design records
  this as an explicit residual limitation and relies on fail-closed task-result runtime observation
  requirements when a task session id exists.

## 9. Addendum — pin-less `opencode debug agents` shape

Isolated `/tmp/opencode/nodefault-test` with parent/child agents having no `model:` frontmatter and
running `opencode debug agents` emitted `"model": null` (Python `None`) for both. The delivered tests
therefore assert `agent.get("model") is None` for all 29 custom agents, matching observed V2.7.0
output.
