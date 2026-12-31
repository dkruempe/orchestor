# 00 — Environment and Capability Discovery

Date: 2026-12-29
Project: `/home/dominik/orchestor`
Status: VERIFIED for the observations below (commands executed in this session)

## 1. Scope and objectives

Determine which OpenCode capabilities are actually available for building an autonomous multi-agent
engineering system, which configuration formats are native to the installed version, and where the
project baseline stands before implementation.

## 2. Baseline

- `/home/dominik/orchestor` was empty at the start of the session and was **not** a Git repository.
- Global OpenCode configuration exists at `~/.config/opencode/opencode.json`; global agents, commands,
  and skills exist there. No project-level `.opencode` existed.
- No existing application code, build manifest, CI workflow, or tests exist in this project.

## 3. Methodology and commands executed

| Check | Command | Observed result |
| --- | --- | --- |
| OpenCode version | `opencode --version` | `opencode v2.7.0` |
| CLI capabilities | `opencode --help`, `opencode run --help`, `opencode debug --help` | `opencode run` supports `--agent`, `--model`, `--worktree`, `--format json`, `--auto`, `--session`, `--title`, `--archived`; `opencode debug` exposes `agents`, `config`, `paths` |
| Paths | `opencode debug paths` | config `~/.config/opencode`, data `~/.local/share/opencode`, tmp `/tmp/opencode` |
| Service | `opencode service status` | reachable at `http://127.0.0.1:49374` |
| Runtime | `node --version`, `python3 --version`, `git --version` | Node v24.24.0, Python 3.13.5, Git 2.47.3; `bun` was not available on `PATH` |
| Global config | inspected `~/.config/opencode/opencode.json` (secrets redacted) | root model `opencode-go/deepseek-v4.1-flash`, default agent `build`, ordered permissions, MCP servers |
| Models | `opencode models` | DeepSeek-compatible models available, including `opencode-go/deepseek-v4-pro`, `opencode-go/deepseek-v4.1-flash`, `opencode-go/deepseek-v4.1-flash-fast` |
| Global agents | `opencode debug agents`, inspected `~/.config/opencode/agents/*.md` | global `autopilot`, `planner`, `orchestrator`, `plan-critic`, `implementer`, `tester`, `reviewer`, `security`, `docs`, plus COBOL/Home Assistant agents |

## 4. Authoritative V2 capabilities (from opencode.ai/docs, fetched 2026-12-29)

Evidence sources fetched as Markdown: `/docs/agents.md`, `/docs/commands.md`, `/docs/plugins.md`,
`/docs/build/plugins.md`, `/docs/build/plugins/server.md`, `/docs/permissions.md`, `/docs/tools.md`,
`/docs/compaction.md`, `/docs/snapshots.md`, `/docs/config.md`.

Verified capabilities relevant to this system:

1. **Agents** are Markdown files under `.opencode/agents/<id>.md` (project) or `~/.config/opencode/agents/`
   (global). V2 frontmatter fields include `description`, `mode` (`primary`, `subagent`, `all`), `model`,
   `permissions`, `steps`, `hidden`, `color`, `disabled`; Markdown body is the system prompt. Deprecated V1
   fields (`permission`, `tools`, `prompt`, `maxSteps`, `temperature`, `top_p`, `disable`) must not be used.
2. **Permissions** are ordered rules `{action, resource, effect}` with `allow`, `ask`, `deny`; the last
   matching rule wins. Actions include `read`, `edit`, `glob`, `grep`, `shell`, `subagent`, `skill`,
   `question`, `webfetch`, `websearch`, `external_directory`, `execute`.
3. **Subagents** are launched with the `subagent` tool in fresh child sessions, run in the background, and
   return results to the parent. Parent's `subagent` permissions decide which child IDs are allowed.
   `experimental.subagent_depth` defaults to `2` (subagents may start subagents, which cannot start more).
4. **Commands** are Markdown files under `.opencode/commands/<id>.md`; frontmatter supports `agent`, `model`,
   `subagent`, `description`; body is the prompt template with `$ARGUMENTS`.
5. **Skills** live under `.opencode/skills/<id>/SKILL.md`; loaded on demand with the `skill` tool.
6. **Plugins** can add tools/hooks/agents/commands, but no plugin is required for this design. A local
   plugin adds a dependency on `@opencode/plugin` and server-side runtime code; the native agent + command +
   skill + deterministic CLI approach is smaller and testable.
7. **Worktrees**: `opencode run --worktree [name]` starts a session in a new Git worktree; `tools.opencode`
   exposes worktree management in Code Mode. Worktree creation requires a Git repository and uses the
   project's committed baseline, so uncommitted state is not automatically present.
8. **Persistence**: conversation state survives via files; compaction is lossy and automatic by default
   (`keep.tokens` default 15000). Filesystem snapshots are best-effort and require Git. Therefore
   authoritative orchestration state must be persisted explicitly in project files.
9. **Native parallelism**: multiple independent `subagent` calls can be launched in parallel in one parent
   turn; each child has fresh context and its own tool permissions. The parent must still coordinate file
   ownership, because child sessions share the parent's active location unless a worktree is used.

## 5. Constraints and gaps

- No built-in durable workflow engine or task database exists in OpenCode. Orchestration state, DAG
  validation, ownership conflict checks, review gates, and recovery reconciliation must be implemented as a
  project-local deterministic CLI (`orchestration/orchctl.py`) and invoked by the orchestrator.
- Subagent directories are child sessions of the parent location by default; worktree isolation needs an
  explicit integration strategy and a Git baseline. The default safe strategy is therefore explicit file
  ownership with state-engine conflict checks, with optional worktree execution documented for Git-clean
  baselines.
- The global `~/.config/opencode` directory is a user-owned Git repository. This project does not modify it;
  all definitions are project-local under `/home/dominik/orchestor`.
- No Python third-party packages are assumed; the state engine uses the Python standard library only.
- `bun` is not installed; no Node-based plugin build is required.

## 6. Findings

- **F-00-01 (verified):** Native OpenCode V2 supports the hierarchical agent, subagent, command, skill,
  permissions, and parallel background subagent mechanisms required by the target architecture.
- **F-00-02 (verified):** A deterministic external state engine is required because OpenCode has no
  durable task DAG or global orchestration state store.
- **F-00-03 (verified):** Worktree execution is supported but depends on a Git baseline; shared-tree
  parallel writing must be prevented by ownership rules and conflict detection.
- **F-00-04 (verified):** Model IDs must be checked against `opencode models`; the DeepSeek IDs listed
  above exist in this environment.

## 7. Limitations

- The environment audit does not execute model inference for every model; model availability is proven by
  the model catalog listing, not by a completed generation for each ID.
- HTTP/session APIs were not exercised beyond `opencode service status`; the design avoids depending on
  private API details.

## 8. Next steps

Proceed to requirements and architecture (`audit/01` through `audit/05`), independent review
(`audit/06`), then implementation.
