"""Deterministic temp-root fixture factory for dashboard backend/frontend tests.

Every fixture is built inside a caller-supplied temporary repository root.  The
real repository is only ever read (copied) and never modified.  Healthy and
large fixtures include complete, minimal engine prerequisites copied into the
temp root so the real copied ``orchestration/orchctl.py validate`` can run:

* ``orchestration/orchctl.py``, ``config.json``, ``agent-catalog.json``
* ``.opencode/agents/*.md`` (all 29 catalog definitions)
* ``.opencode/plugins/model-lock.ts`` + synthetic 0600 ``.runtime-token``
* ``opencode.json``
* a pre-existing regular ``.autonomous/.lock`` for healthy cases (so orchctl's
  shared read lock is opened without creating a new file)
* project ``state.json``, ``config.json``, discovery/plan sources, derived
  Markdown, RESULTS/review/decision evidence and deliverable files.

The public helpers are intentionally simple for later tasks:

``copy_engine_prerequisites(root)``
    Copy engine prerequisites into ``root`` and return :class:`EngineInfo`.
``add_project(root, project_id, ...)``
    Add one valid project to an already prepared root.
``build_healthy_root(root)`` / ``build_large_root(root)``
    Build the standard healthy fixture (20 tasks / 4 waves) or the realistic
    scale fixture (300 tasks / 20 waves / 2000 events).
``build_twenty_projects_root(root)``
    Build 20 valid projects including the 300-task scale project.
``build_variant_root(root, variant)``
    Build any named degraded/edge/canary/migration/lock variant.
``build_scale_fixture_document()`` / ``generate_scale_fixture_json()``
    Deterministic canonical JSON document matching the large fixture counts
    and topology (byte-identical to the checked-in
    ``dashboard/tests/fixtures/scale-300.json``; normal tests compare read-only).
``write_scale_fixture(path)``
    Explicit temp/caller-path export helper; requires a path outside the
    repository and never writes the checked-in repository fixture by default.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import stat
import types
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

# --------------------------------------------------------------------------- constants

REPO_ROOT = Path(__file__).resolve().parents[2]

PLUGIN_REL = ".opencode/plugins/model-lock.ts"
TOKEN_REL = ".opencode/plugins/.runtime-token"
AGENTS_REL = ".opencode/agents"
ORCHCTL_REL = "orchestration/orchctl.py"
ROOT_CONFIG_REL = "orchestration/config.json"
CATALOG_REL = "orchestration/agent-catalog.json"
OPENCODE_JSON_REL = "opencode.json"
SCALE_FIXTURE_REL = "dashboard/tests/fixtures/scale-300.json"

MODEL_ID = "opencode-go/deepseek-v4.1-flash#default"
PROVIDER_ID = "opencode-go"
MODEL_NAME = "deepseek-v4.1-flash"
MODEL_VARIANT = "default"
MIGRATED_MODEL_ID = "opencode-go/deepseek-v4.1-flash-v2#default"
MIGRATED_PROVIDER_ID = "opencode-go"
MIGRATED_MODEL_NAME = "deepseek-v4.1-flash-v2"
MIGRATED_MODEL_VARIANT = "default"
OTHER_MODEL_ID = "opencode-go/other-fixture-model#default"

DEFAULT_PROJECT_ID = "fixture-project"
LARGE_PROJECT_ID = "scale-300-project"
CANARY_PROJECT_ID = "canary-project"

DEFAULT_TOKEN = "0123456789abcdef" * 4
CANARY_TOKEN = "c0ffee00" * 8  # 64 lowercase hex

ROOT_SESSION_ID = "ses_fixture_orchestrator_root"
CHILD_COMPLETED_SESSION = "ses_fixture_child_completed"
CHILD_CURRENT_COMPLETED_SESSION = "ses_fixture_child_current_completed"
CHILD_IN_PROGRESS_SESSION = "ses_fixture_child_in_progress"
HISTORICAL_SESSION = "ses_fixture_historical_child"
REVIEW_SESSION_PREFIX = "ses_fixture_reviewer_"

CANARY_SES_SESSION = "ses_CANARY_AbC123xyz987"
CANARY_NON_SES_SESSION = "plain-canary-session-XYZ789"
CANARY_NON_SES_SOURCE = "plain-canary-source-XYZ790"

BASE_DT = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
FIXTURE_CLOCK_OFFSET_SECONDS = 300
FIXTURE_CLOCK = (BASE_DT + timedelta(seconds=FIXTURE_CLOCK_OFFSET_SECONDS)).isoformat(timespec="seconds")

REQUIREMENT_IDS = ("FR-001", "NFR-001", "US-001")
AGENT_PROFILES = (
    "backend-engineer",
    "frontend-engineer",
    "test-engineer",
    "documentation-engineer",
    "integration-engineer",
    "performance-engineer",
    "ux-ui-engineer",
    "security-engineer",
    "database-engineer",
    "infrastructure-engineer",
    "devops-engineer",
)
COMPLEXITIES = ("low", "medium", "high")
RISKS = ("low", "medium", "high", "critical")

PLAN_REVIEW_DIMENSIONS = (
    ("architecture", "plan-architecture-reviewer"),
    ("feasibility", "plan-feasibility-reviewer"),
    ("security", "plan-security-reviewer"),
    ("performance", "plan-performance-reviewer"),
    ("maintainability", "plan-maintainability-reviewer"),
    ("testing", "plan-testing-reviewer"),
    ("execution-parallelism", "plan-execution-reviewer"),
    ("ux-ui", "plan-ux-reviewer"),
)
EXECUTION_REVIEW_DIMENSIONS = (
    ("code", "code-reviewer"),
    ("testing", "testing-reviewer"),
    ("security", "security-reviewer"),
)
WAVE_REVIEW_GATES = ["code", "testing", "security"]

DISCOVERY_AREAS = (
    "functional_requirements",
    "non_functional_requirements",
    "intended_users",
    "user_journeys",
    "business_objectives",
    "expected_behavior",
    "edge_cases",
    "error_handling",
    "security_requirements",
    "performance_expectations",
    "scalability",
    "integration_requirements",
    "data_requirements",
    "infrastructure_requirements",
    "operational_requirements",
    "ux_ui_expectations",
    "accessibility",
    "maintainability",
    "testing_requirements",
    "deployment_lifecycle",
)

VARIANT_NAMES = (
    "healthy",
    "large",
    "twenty-projects",
    "lock-absent",
    "lock-readonly",
    "lock-unreadable",
    "lock-symlink",
    "lock-nonregular",
    "corrupt-state",
    "corrupt-config",
    "corrupt-catalog",
    "missing-state-fields",
    "config-missing-policy",
    "missing-config",
    "missing-state",
    "missing-catalog",
    "unreadable-state",
    "unreadable-config",
    "unreadable-document",
    "symlink-project",
    "symlink-state",
    "symlink-document",
    "symlink-static",
    "symlink-agent",
    "symlink-plugin",
    "symlink-opencode-json",
    "canary",
    "blockers-approvals-findings",
    "review-scopes",
    "migrations",
    "open-model-violation",
    "no-plan",
    "empty-history",
    "empty-delegations",
    "empty-projects",
)


# --------------------------------------------------------------------------- data types


@dataclass
class EngineInfo:
    root: Path
    token: str
    token_sha256: str
    plugin_sha256: str
    agent_count: int


@dataclass
class FixtureInfo:
    root: Path
    variant: str
    project_id: str
    project_dir: Path
    state_path: Path | None
    config_path: Path | None
    token: str
    token_sha256: str
    plugin_sha256: str
    state: dict[str, Any]
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def orchctl_path(self) -> Path:
        return self.root / ORCHCTL_REL

    @property
    def lock_path(self) -> Path:
        return self.root / ".autonomous" / ".lock"

    @property
    def data_root(self) -> Path:
        return self.root


# --------------------------------------------------------------------------- basic helpers


def _ts(offset: int) -> str:
    return (BASE_DT + timedelta(seconds=offset)).isoformat(timespec="seconds")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def json_text(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json_text(value), encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def load_engine_module(root: Path) -> types.ModuleType:
    """Load the copied ``orchestration/orchctl.py`` without writing bytecode."""
    path = Path(root) / ORCHCTL_REL
    source = path.read_text(encoding="utf-8")
    module = types.ModuleType("fixture_orchctl")
    module.__file__ = str(path)
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


def copy_engine_prerequisites(root: Path, *, token: str = DEFAULT_TOKEN) -> EngineInfo:
    """Copy a complete, isolated set of engine prerequisites into ``root``."""
    root = Path(root)
    if len(token) != 64 or any(ch not in "0123456789abcdef" for ch in token):
        raise ValueError("synthetic token must be 64 lowercase hex characters")
    (root / "orchestration").mkdir(parents=True, exist_ok=True)
    for name in ("orchctl.py", "config.json", "agent-catalog.json"):
        shutil.copyfile(REPO_ROOT / "orchestration" / name, root / "orchestration" / name)
    agents_dst = root / AGENTS_REL
    agents_dst.mkdir(parents=True, exist_ok=True)
    copied = 0
    for src in sorted((REPO_ROOT / AGENTS_REL).glob("*.md")):
        shutil.copyfile(src, agents_dst / src.name)
        copied += 1
    plugin_dst = root / PLUGIN_REL
    plugin_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(REPO_ROOT / PLUGIN_REL, plugin_dst)
    shutil.copyfile(REPO_ROOT / OPENCODE_JSON_REL, root / OPENCODE_JSON_REL)
    token_path = root / TOKEN_REL
    token_path.write_text(token + "\n", encoding="utf-8")
    os.chmod(token_path, 0o600)
    (root / ".autonomous" / "projects").mkdir(parents=True, exist_ok=True)
    return EngineInfo(
        root=root,
        token=token,
        token_sha256=_sha256_file(token_path),
        plugin_sha256=_sha256_file(plugin_dst),
        agent_count=copied,
    )


def _existing_engine(root: Path, *, token: str | None = None) -> EngineInfo:
    root = Path(root)
    token_path = root / TOKEN_REL
    plugin_path = root / PLUGIN_REL
    orchctl_path = root / ORCHCTL_REL
    if token is not None or not token_path.is_file() or not plugin_path.is_file() or not orchctl_path.is_file():
        return copy_engine_prerequisites(root, token=token or DEFAULT_TOKEN)
    agents_dir = root / AGENTS_REL
    return EngineInfo(
        root=root,
        token=token_path.read_text(encoding="utf-8").strip(),
        token_sha256=_sha256_file(token_path),
        plugin_sha256=_sha256_file(plugin_path),
        agent_count=len(list(agents_dir.glob("*.md"))) if agents_dir.is_dir() else 0,
    )


def _ensure_regular_lock(root: Path, *, mode: int = 0o644) -> Path:
    lock = Path(root) / ".autonomous" / ".lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    if lock.exists() or lock.is_symlink():
        if lock.is_dir() and not lock.is_symlink():
            shutil.rmtree(lock)
        else:
            lock.unlink()
    lock.write_text("", encoding="utf-8")
    os.chmod(lock, mode)
    return lock


def _ids_for(canary: bool) -> dict[str, str]:
    if not canary:
        return {
            "root": ROOT_SESSION_ID,
            "completed": CHILD_COMPLETED_SESSION,
            "current_completed": CHILD_CURRENT_COMPLETED_SESSION,
            "in_progress": CHILD_IN_PROGRESS_SESSION,
            "historical": HISTORICAL_SESSION,
            "review_prefix": REVIEW_SESSION_PREFIX,
        }
    return {
        "root": CANARY_SES_SESSION,
        "completed": CANARY_SES_SESSION,
        "current_completed": CANARY_NON_SES_SOURCE,
        "in_progress": CANARY_NON_SES_SESSION,
        "historical": CANARY_NON_SES_SESSION,
        "review_prefix": CANARY_SES_SESSION,
    }


def _review_session_id(ids: dict[str, str], seq: int, canary: bool) -> str:
    if not canary:
        return f"{ids['review_prefix']}{seq:03d}"
    choices = (CANARY_SES_SESSION, CANARY_NON_SES_SESSION, CANARY_NON_SES_SOURCE)
    return choices[(seq - 1) % len(choices)]


# --------------------------------------------------------------------------- deterministic model


def synthetic_discovery(project_id: str) -> dict[str, Any]:
    return {
        "original_idea": f"Build a deterministic fixture project ({project_id}) for dashboard tests",
        "interpreted_objective": (
            f"Provide a realistic canonical orchestration project ({project_id}) used only inside "
            "temporary test roots to exercise read-only dashboard APIs and engine validation."
        ),
        "functional_requirements": [
            {
                "id": "FR-001",
                "description": "Provide deterministic fixture task output and result evidence.",
                "priority": "must",
                "acceptance_criteria": ["Each completed fixture task has a result file and deliverable."],
            }
        ],
        "non_functional_requirements": [
            {
                "id": "NFR-001",
                "category": "security",
                "description": "Keep fixture engine prerequisites isolated inside the temp root.",
                "acceptance_criteria": ["No fixture write occurs outside the temp root."],
            }
        ],
        "user_stories": [
            {
                "id": "US-001",
                "role": "dashboard tester",
                "goal": "exercise read models against a realistic canonical project",
                "benefit": "verify behavior without touching the real repository state",
                "acceptance_criteria": ["Fixture state validates with the real copied orchctl."],
            }
        ],
        "assumptions": ["Python standard library and POSIX filesystem semantics are available."],
        "open_questions": [],
        "resolved_questions": ["Fixture state is generated directly and validated by copied orchctl."],
        "constraints": ["Fixture data stays inside the caller-provided temp root."],
        "risks": ["Fixture drift could hide engine schema changes; tests validate with copied orchctl."],
        "success_criteria": ["Copied orchctl validate returns ok=true with no errors."],
        "out_of_scope": ["Real project state mutation, network access and package installation."],
        "discovery_areas": {area: "Covered by deterministic fixture generation and read-only tests." for area in DISCOVERY_AREAS},
    }


def _task_plan_specs(project_id: str, task_count: int, wave_count: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[list[int]], dict[str, int]]:
    if task_count < wave_count or wave_count < 1 or task_count < 3:
        raise ValueError("task_count must be >= max(3, wave_count) and wave_count >= 1")
    base, rem = divmod(task_count, wave_count)
    wave_indices: list[list[int]] = []
    cursor = 0
    for wave_index in range(wave_count):
        size = base + (1 if wave_index < rem else 0)
        wave_indices.append(list(range(cursor, cursor + size)))
        cursor += size
    width = max(3, len(str(task_count)))
    task_ids = [f"T-{i + 1:0{width}d}" for i in range(task_count)]
    wave_ids = [f"W{i + 1}" for i in range(wave_count)]
    wave_by_task_index: dict[int, int] = {}
    local_by_task_index: dict[int, int] = {}
    for w, indices in enumerate(wave_indices):
        for local, index in enumerate(indices):
            wave_by_task_index[index] = w
            local_by_task_index[index] = local

    tasks: list[dict[str, Any]] = []
    for i, tid in enumerate(task_ids):
        wave_index = wave_by_task_index[i]
        local = local_by_task_index[i]
        depends_on: list[str] = []
        if local == 0 and wave_index > 0:
            depends_on = [task_ids[wave_indices[wave_index - 1][0]]]
        elif local > 0:
            depends_on = [task_ids[wave_indices[wave_index][local - 1]]]
        profile = AGENT_PROFILES[i % len(AGENT_PROFILES)]
        tasks.append(
            {
                "id": tid,
                "wave": wave_ids[wave_index],
                "title": f"Fixture task {tid}",
                "objective": f"Produce deterministic fixture output for {tid}.",
                "description": f"Deterministic fixture task {tid} in {wave_ids[wave_index]} for {project_id}.",
                "expected_output": f"Deliverable and passing test evidence for {tid}.",
                "inputs": ["REQUIREMENTS.md", "PLANNING/discovery.json"],
                "depends_on": depends_on,
                "owned_paths": [f"generated/{project_id}/{tid}/**"],
                "agent_profile": profile,
                "complexity": COMPLEXITIES[i % len(COMPLEXITIES)],
                "risk": RISKS[i % len(RISKS)],
                "acceptance_criteria": [f"Fixture task {tid} has deterministic result and deliverable."],
                "covers": [REQUIREMENT_IDS[i % len(REQUIREMENT_IDS)]],
                "testing_required": True,
                "review_required": True,
            }
        )

    waves: list[dict[str, Any]] = []
    for w, wid in enumerate(wave_ids):
        waves.append(
            {
                "id": wid,
                "objective": f"Fixture wave {wid} objective for {project_id}.",
                "tasks": [task_ids[i] for i in wave_indices[w]],
                "depends_on": [wave_ids[w - 1]] if w > 0 else [],
                "expected_outputs": [f"Fixture wave {wid} outputs."],
                "integration_requirements": [f"Fixture wave {wid} integration checks."],
                "review_gates": list(WAVE_REVIEW_GATES),
                "completion_criteria": [f"Fixture wave {wid} accepted with passing reviews."],
            }
        )
    wave_by_index = {i: wave_by_task_index[i] for i in range(task_count)}
    return tasks, waves, wave_indices, {"task_to_wave_index": wave_by_index, "wave_ids": wave_ids}


def _assignment_for(task: dict[str, Any], index: int) -> tuple[str, dict[str, str] | None]:
    profile = task["agent_profile"]
    if index % 13 == 1:
        target = "test-engineer" if profile != "test-engineer" else "backend-engineer"
        return target, {"from": profile, "to": target, "reason": "Deterministic fixture profile substitution"}
    return profile, None


def _status_metas(
    tasks: list[dict[str, Any]],
    wave_indices: list[list[int]],
    *,
    ids: dict[str, str],
    model_id: str = MODEL_ID,
    lock_version: int = 1,
) -> list[dict[str, Any]]:
    """Pure deterministic live-status metadata for every task in plan order."""
    wave_count = len(wave_indices)
    current_wave_index = wave_count - 1
    wave_of_index: dict[int, int] = {}
    local_of_index: dict[int, int] = {}
    for w, indices in enumerate(wave_indices):
        for local, index in enumerate(indices):
            wave_of_index[index] = w
            local_of_index[index] = local
    current_status_map = {0: "COMPLETED", 1: "IN_PROGRESS", 2: "PENDING", 3: "FAILED", 4: "BLOCKED"}

    metas: list[dict[str, Any]] = []
    for index, task in enumerate(tasks):
        w = wave_of_index[index]
        local = local_of_index[index]
        tid = task["id"]
        if w < current_wave_index:
            status = "COMPLETED"
            base = 60 + w * 9
            start_offset = base + 1 + (local % 4)
            complete_offset = base + 2 + (local % 4)
        else:
            status = current_status_map.get(local, "PENDING")
            if status == "COMPLETED":
                start_offset, complete_offset = 260, 265
            elif status == "IN_PROGRESS":
                start_offset, complete_offset = 270, None
            elif status == "FAILED":
                start_offset, complete_offset = 252, None
            elif status == "BLOCKED":
                start_offset, complete_offset = 254, None
            else:
                start_offset, complete_offset = None, None

        agent: str | None = None
        override: dict[str, str] | None = None
        session_id: str | None = None
        model: str | None = None
        verification: str | None = None
        attempts = 0
        if status != "PENDING":
            agent, override = _assignment_for(task, index)
            attempts = 1
            model = model_id
            if status == "COMPLETED":
                if w == current_wave_index and local == 0:
                    session_id = ids["current_completed"]
                elif w < current_wave_index and index == 0:
                    session_id = ids["completed"]
            elif status == "IN_PROGRESS":
                session_id = ids["in_progress"]
            verification = "VERIFIED" if session_id else "CONFIGURATION_VERIFIED"
        metas.append(
            {
                "index": index,
                "id": tid,
                "wave_index": w,
                "local_index": local,
                "status": status,
                "agent": agent,
                "assignment_override": override,
                "session_id": session_id,
                "model": model,
                "model_lock_version": lock_version if status != "PENDING" else None,
                "model_verification": verification,
                "attempts": attempts,
                "started_at": _ts(start_offset) if start_offset is not None else None,
                "completed_at": _ts(complete_offset) if complete_offset is not None else None,
                "started_offset": start_offset,
                "completed_offset": complete_offset,
            }
        )
    return metas


# --------------------------------------------------------------------------- model lock / review / state builders


def _model_lock_block(
    *,
    final_model_id: str,
    final_provider_id: str,
    final_model_name: str,
    final_variant: str,
    version: int,
    plugin_sha256: str,
    token_sha256: str,
    root_session: str,
    orchestrator_sessions: list[str],
    migrations: list[dict[str, Any]],
    created_at: str = "",
) -> dict[str, Any]:
    context = {
        "entry_point": "orchctl init",
        "opencode_version": None,
        "working_directory": "<fixture-repository>",
        "source": "opencode-session-api",
    }
    return {
        "model_id": final_model_id,
        "provider_id": final_provider_id,
        "model": final_model_name,
        "variant": final_variant,
        "version": version,
        "created_at": created_at or _ts(1),
        "source": "opencode-session-api",
        "source_session_id": root_session,
        "orchestrator_sessions": orchestrator_sessions,
        "plugin_sha256": plugin_sha256,
        "plugin_token_sha256": token_sha256,
        "context": context,
        "migrations": migrations,
        "delegation_checks": [],
        "runtime_observations": [],
        "violations": [],
    }


def _model_lock_created_details(
    *,
    initial_model_id: str,
    initial_provider_id: str,
    initial_model_name: str,
    initial_variant: str,
    created_at: str,
    source_session_id: str,
    plugin_sha256: str,
    token_sha256: str,
    context: dict[str, Any],
) -> dict[str, Any]:
    return {
        "model_id": initial_model_id,
        "provider_id": initial_provider_id,
        "model": initial_model_name,
        "variant": initial_variant,
        "version": 1,
        "source": "opencode-session-api",
        "source_session_id": source_session_id,
        "plugin_sha256": plugin_sha256,
        "plugin_token_sha256": token_sha256,
        "created_at": created_at,
        "context": copy.deepcopy(context),
    }


# --------------------------------------------------------------------------- project population


def add_project(
    root: Path,
    project_id: str = DEFAULT_PROJECT_ID,
    *,
    task_count: int = 20,
    wave_count: int = 4,
    event_count: int | None = 120,
    canary: bool = False,
    migrated: bool = False,
    empty_delegations: bool = False,
    engine: EngineInfo | None = None,
) -> FixtureInfo:
    """Add one fully valid project (engine evidence + canonical state) to ``root``."""
    root = Path(root)
    engine = engine or _existing_engine(root, token=CANARY_TOKEN if canary else None)
    if canary and engine.token != CANARY_TOKEN:
        engine = copy_engine_prerequisites(root, token=CANARY_TOKEN)
    ids = _ids_for(canary)
    project_dir = root / ".autonomous" / "projects" / project_id
    for sub in ("TASKS", "REVIEWS/planning", "REVIEWS/execution", "REVIEWS/final", "QUALITY", "DECISIONS", "FAILURES", "RESULTS", "PLANNING/versions"):
        (project_dir / sub).mkdir(parents=True, exist_ok=True)
    (root / "generated" / project_id).mkdir(parents=True, exist_ok=True)

    discovery = synthetic_discovery(project_id)
    discovery_path = project_dir / "PLANNING" / "discovery.json"
    write_json(discovery_path, discovery)
    discovery_sha = _sha256_file(discovery_path)

    tasks, waves, wave_indices, topology = _task_plan_specs(project_id, task_count, wave_count)
    plan_data = {
        "planner": "implementation-planner",
        "summary": f"Deterministic fixture plan for {project_id} with {task_count} tasks and {wave_count} waves.",
        "architecture": {
            "overview": "Fixture architecture generated deterministically for temp-root tests.",
            "components": [{"name": "fixture-generator", "responsibility": "Produce valid canonical fixture state."}],
            "interfaces": ["state.json schema version 1"],
            "data_flows": ["fixture generator -> temp root -> copied orchctl validate"],
            "integration_points": ["read-only dashboard snapshot/store"],
            "dependency_changes": ["none"],
            "decisions": [{"title": "Use temp-root fixtures", "decision": "Copy engine prerequisites into temp root."}],
            "alternatives_considered": ["Mutating the real repository state (rejected)"],
        },
        "tasks": tasks,
        "waves": waves,
        "quality_strategy": {
            "unit_tests": "Fixture tests validate healthy, large and degraded variants deterministically.",
            "integration_tests": "Real copied orchctl validate/recover run against temp roots.",
        },
        "risks": [{"id": "R-001", "category": "testing", "description": "Fixture drift is detected by real orchctl validation."}],
        "plan_version": 1,
    }
    plan_path = project_dir / "PLANNING" / "plan-v1.json"
    write_json(plan_path, plan_data)
    plan_sha = _sha256_file(plan_path)
    plan_state = copy.deepcopy(plan_data)
    plan_state["sha256"] = plan_sha

    final_model_id = MIGRATED_MODEL_ID if migrated else MODEL_ID
    final_provider = MIGRATED_PROVIDER_ID if migrated else PROVIDER_ID
    final_model_name = MIGRATED_MODEL_NAME if migrated else MODEL_NAME
    final_variant = MIGRATED_MODEL_VARIANT if migrated else MODEL_VARIANT
    lock_version = 2 if migrated else 1
    lock_created_at = _ts(1)

    adr1_rel = f".autonomous/projects/{project_id}/DECISIONS/ADR-001-fixture-architecture.md"
    _write_text(
        root / adr1_rel,
        "# ADR-001: Fixture architecture baseline\n\nStatus: ACCEPTED\n\n## Decision\n\n"
        "All fixture engine prerequisites and canonical state live in an isolated temp root.\n",
    )
    decisions = [
        {"id": "ADR-001", "title": "Fixture architecture baseline", "status": "ACCEPTED", "file": adr1_rel}
    ]
    approvals: list[dict[str, Any]] = []
    migrations: list[dict[str, Any]] = []
    migration_at = _ts(100)
    migrated_event_details: dict[str, Any] | None = None
    if migrated:
        adr2_rel = f".autonomous/projects/{project_id}/DECISIONS/ADR-002-model-lock-migration-v2.md"
        _write_text(
            root / adr2_rel,
            "# ADR-002: Model lock migration to " + final_model_id + "\n\nStatus: ACCEPTED\n\n"
            "## Decision\n\nHuman-authorized fixture model migration from " + MODEL_ID + " to "
            + final_model_id + ".\n",
        )
        decisions.append(
            {
                "id": "ADR-002",
                "title": f"Model lock migration to {final_model_id}",
                "status": "ACCEPTED",
                "file": adr2_rel,
            }
        )
        approvals.append(
            {
                "id": "AP-001",
                "action": "model_migration",
                "details": f"Approved fixture migration from {MODEL_ID} to {final_model_id}",
                "status": "GRANTED",
                "requested_at": _ts(98),
                "granted_by": "human-owner",
                "new_model": final_model_id,
                "decided_at": _ts(99),
                "consumed_by_migration": 2,
                "consumed_at": migration_at,
            }
        )
        migrations.append(
            {
                "version": 2,
                "from_model_id": MODEL_ID,
                "to_model_id": final_model_id,
                "approval_id": "AP-001",
                "authorized_by": "human-owner",
                "reason": "Approved fixture model migration",
                "at": migration_at,
                "adr_id": "ADR-002",
                "adr_file": adr2_rel,
            }
        )
        migrated_event_details = {
            "version": 2,
            "previous_model_id": MODEL_ID,
            "model_id": final_model_id,
            "approval_id": "AP-001",
            "authorized_by": "human-owner",
            "reason": "Approved fixture model migration",
            "at": migration_at,
            "adr_id": "ADR-002",
        }

    lock_block = _model_lock_block(
        final_model_id=final_model_id,
        final_provider_id=final_provider,
        final_model_name=final_model_name,
        final_variant=final_variant,
        version=lock_version,
        plugin_sha256=engine.plugin_sha256,
        token_sha256=engine.token_sha256,
        root_session=ids["root"],
        orchestrator_sessions=[ids["root"], ids["historical"]] if canary else [ids["root"]],
        migrations=migrations,
        created_at=lock_created_at,
    )

    metas = _status_metas(tasks, wave_indices, ids=ids, model_id=final_model_id, lock_version=lock_version)
    meta_by_tid = {m["id"]: m for m in metas}

    # ---- task live state, deliverable/result files, failures
    state_tasks: dict[str, dict[str, Any]] = {}
    failures: list[dict[str, Any]] = []
    failure_seq = 0
    session_tasks: list[dict[str, Any]] = []
    for plan_task, meta in zip(tasks, metas):
        tid = plan_task["id"]
        live: dict[str, Any] = {
            **plan_task,
            "status": meta["status"],
            "agent": meta["agent"],
            "assignment_override": meta["assignment_override"],
            "model": meta["model"],
            "model_lock_version": meta["model_lock_version"],
            "model_verification": meta["model_verification"],
            "session_id": meta["session_id"],
            "worktree": None,
            "attempts": meta["attempts"],
            "started_at": meta["started_at"],
            "completed_at": meta["completed_at"],
            "files_changed": [],
            "tests": [],
            "result_file": None,
            "failure": None,
            "summary": None,
            "notes": {},
            "deliverables": [],
            "plan_version": 1,
        }
        if meta["status"] == "COMPLETED":
            deliverable_rel = f"generated/{project_id}/{tid}/deliverable.txt"
            deliverable_path = root / deliverable_rel
            _write_text(deliverable_path, f"Fixture deliverable for {tid} in {project_id}.\n")
            agent = meta["agent"]
            summary = f"Completed fixture task {tid} for project {project_id}."
            tests = [
                {
                    "command": "python3 -m unittest discover -s dashboard/tests -t . -v",
                    "exit_code": 0,
                    "summary": "Fixture result evidence command recorded as passing.",
                    "output": "OK",
                }
            ]
            result_rel = f".autonomous/projects/{project_id}/RESULTS/{tid}-attempt-1-{agent}.json"
            result_payload = {
                "agent": agent,
                "status": "completed",
                "summary": summary,
                "deliverables": [deliverable_rel],
                "files_changed": [deliverable_rel],
                "tests": tests,
                "findings": [],
                "risks": [],
                "assumptions": [],
                "dependencies": [],
                "recommended_next_actions": [],
                "blockers": [],
            }
            write_json(root / result_rel, result_payload)
            live.update(
                {
                    "files_changed": [deliverable_rel],
                    "deliverables": [deliverable_rel],
                    "tests": [{**t, "self_reported": True} for t in tests],
                    "result_file": result_rel,
                    "result_sha256": _sha256_file(root / result_rel),
                    "summary": summary,
                    "notes": {
                        "findings": [],
                        "risks": [],
                        "assumptions": [],
                        "dependencies": [],
                        "recommended_next_actions": [],
                    },
                }
            )
        elif meta["status"] in ("FAILED", "BLOCKED"):
            failure_seq += 1
            failure_id = f"FAIL-{failure_seq:03d}"
            reason = (
                "Deterministic fixture task failure for dashboard coverage."
                if meta["status"] == "FAILED"
                else "Deterministic fixture task blocked awaiting external input."
            )
            failure_at = _ts((meta["started_offset"] or 0) + 1)
            failure = {
                "id": failure_id,
                "task_id": tid,
                "type": "task_failed" if meta["status"] == "FAILED" else "task_blocked",
                "reason": reason,
                "attempt": meta["attempts"],
                "at": failure_at,
            }
            live["failure"] = failure
            live["summary"] = f"Fixture task {tid} {meta['status'].lower()}."
            failures.append(failure)
        if meta["session_id"]:
            session_tasks.append({"tid": tid, "meta": meta, "agent": meta["agent"]})
        state_tasks[tid] = live

    # ---- observations and delegation checks for session-bearing tasks
    observations: list[dict[str, Any]] = []
    delegation_checks: list[dict[str, Any]] = []
    task_event_points: dict[str, tuple[int, int, str, str]] = {}
    obs_seq = 0
    check_seq = 0
    for entry in session_tasks:
        tid = entry["tid"]
        meta = entry["meta"]
        agent = entry["agent"]
        session_id = meta["session_id"]
        obs_seq += 1
        check_seq += 1
        obs_id = f"MO-{obs_seq:03d}"
        check_id = f"MD-{check_seq:03d}"
        if tid == meta_by_tid.get(tid, {}).get("id") and meta["wave_index"] == len(wave_indices) - 1 and meta["local_index"] == 1:
            obs_offset, check_offset = 291, 292
        elif meta["wave_index"] == len(wave_indices) - 1 and meta["local_index"] == 0:
            obs_offset, check_offset = 266, 267
        else:
            base_complete = meta["completed_offset"] if meta["completed_offset"] is not None else 70
            obs_offset = base_complete
            check_offset = base_complete + 1
        observations.append(
            {
                "id": obs_id,
                "lock_version": lock_version,
                "session_id": session_id,
                "agent": agent,
                "kind": "primary",
                "model_id": final_model_id,
                "observed_at": _ts(obs_offset),
                "task_id": tid,
                "parent_session_id": ids["root"],
                "delegation_depth": 1,
                "matched": True,
                "source": "plugin-model-resolve",
            }
        )
        delegation_checks.append(
            {
                "id": check_id,
                "at": _ts(check_offset),
                "lock_version": lock_version,
                "stage": "pre-delegation" if obs_seq == 1 else "post-delegation",
                "task_id": tid,
                "agent": agent,
                "delegation_depth": 1,
                "parent_session_id": ids["root"],
                "child_session_id": session_id,
                "parent_model_id": final_model_id,
                "configured_model_id": final_model_id,
                "resolved_model_id": final_model_id,
                "runtime_model_id": final_model_id,
                "verification_level": "VERIFIED",
                "result": "MATCH",
                "source": "plugin-model-resolve",
            }
        )
        task_event_points[tid] = (obs_offset, check_offset, obs_id, check_id)

    if empty_delegations:
        observations = []
        delegation_checks = []
        for live in state_tasks.values():
            if live.get("session_id"):
                live["session_id"] = None
                live["model_verification"] = "CONFIGURATION_VERIFIED"
        session_tasks = []
        task_event_points = {}
    else:
        if migrated:
            observations.append(
                {
                    "id": "MO-HIST-001",
                    "lock_version": 1,
                    "session_id": ids["historical"],
                    "agent": "backend-engineer",
                    "kind": "primary",
                    "model_id": MODEL_ID,
                    "observed_at": _ts(50),
                    "task_id": None,
                    "parent_session_id": None,
                    "delegation_depth": 0,
                    "matched": True,
                    "source": "plugin-model-resolve",
                }
            )
            delegation_checks.append(
                {
                    "id": "MD-HIST-001",
                    "at": _ts(50),
                    "lock_version": 1,
                    "stage": "post-delegation",
                    "task_id": None,
                    "agent": "backend-engineer",
                    "delegation_depth": 1,
                    "parent_session_id": None,
                    "child_session_id": ids["historical"],
                    "parent_model_id": MODEL_ID,
                    "configured_model_id": MODEL_ID,
                    "resolved_model_id": MODEL_ID,
                    "runtime_model_id": MODEL_ID,
                    "verification_level": "CONFIGURATION_VERIFIED",
                    "result": "MATCH",
                    "source": "opencode-session-api",
                }
            )
        lock_block["runtime_observations"] = observations
        lock_block["delegation_checks"] = delegation_checks

    violations: list[dict[str, Any]] = []
    if not empty_delegations:
        violations.append(
            {
                "id": "MV-001",
                "at": _ts(90),
                "lock_version": 1 if migrated else lock_version,
                "expected_model_id": MODEL_ID,
                "actual_model_id": OTHER_MODEL_ID,
                "agent": "backend-engineer",
                "session_id": ids["historical"],
                "task_id": tasks[0]["id"],
                "stage": "EXECUTING",
                "delegation_depth": 1,
                "kind": "delegation",
                "reason": "Historical fixture mismatch resolved under human oversight.",
                "status": "RESOLVED",
                "remediation": "Stop; do not switch models; human resolves violation with evidence.",
                "resolution": "Human verified the session used the locked model; fixture false alarm.",
                "evidence": "EVIDENCE/MV-001-resolution.md",
                "resolved_at": _ts(95),
            }
        )
    lock_block["violations"] = violations

    # ---- reviews (planning reviews + execution reviews for accepted waves)
    reviews: list[dict[str, Any]] = []
    review_events: list[tuple[int, dict[str, Any]]] = []
    review_seq = 0
    finding_seq = 0

    def add_review(
        *,
        phase: str,
        reviewer: str,
        dimension: str,
        verdict: str,
        summary: str,
        created_at_offset: int,
        findings_specs: list[dict[str, Any]] | None = None,
        plan_version: int | None = None,
        wave: str | None = None,
        wave_generation: int | None = None,
        round_number: int | None = None,
        filename: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        nonlocal review_seq, finding_seq
        review_seq += 1
        rid = f"RV-{review_seq:03d}"
        raw_findings: list[dict[str, Any]] = []
        state_findings: list[dict[str, Any]] = []
        for spec in findings_specs or []:
            finding_seq += 1
            fid = f"F-{finding_seq:03d}"
            raw = {
                "severity": spec["severity"],
                "category": spec["category"],
                "description": spec["description"],
                "evidence": spec["evidence"],
                "component": spec["component"],
                "fix": spec["fix"],
                "acceptance": spec["acceptance"],
            }
            raw_findings.append(raw)
            state_findings.append(
                {
                    **raw,
                    "id": fid,
                    "review_id": rid,
                    "status": spec.get("status", "OPEN"),
                    "resolution": spec.get("resolution"),
                    "resolved_at": spec.get("resolved_at"),
                }
            )
        created_at = _ts(created_at_offset)
        if filename is None:
            prefix = dimension.replace("_", "-") + "-review"
            if phase == "planning":
                filename = f"{prefix}-v{plan_version}.json"
            elif phase == "execution":
                filename = f"{prefix}-{wave}-gen{wave_generation}.json"
            else:
                filename = f"{prefix}-round{round_number}.json"
        rel = f".autonomous/projects/{project_id}/REVIEWS/{phase}/{filename}"
        path = root / rel
        if path.exists():
            review_seq_local = review_seq
            stem = Path(filename).stem
            suffix = Path(filename).suffix
            rel = f".autonomous/projects/{project_id}/REVIEWS/{phase}/{stem}-{review_seq_local}{suffix}"
            path = root / rel
        raw_payload = {
            "reviewer": reviewer,
            "dimension": dimension,
            "verdict": verdict,
            "summary": summary,
            "findings": raw_findings,
        }
        write_json(path, raw_payload)
        review: dict[str, Any] = {
            "id": rid,
            "phase": phase,
            "reviewer": reviewer,
            "dimension": dimension,
            "verdict": verdict,
            "summary": summary,
            "file": rel,
            "sha256": _sha256_file(path),
            "created_at": created_at,
            "findings": state_findings,
            "model_lock_version": lock_version,
            "session_id": session_id or _review_session_id(ids, review_seq, canary),
        }
        if phase == "planning":
            review["plan_version"] = plan_version
        elif phase == "execution":
            review["wave"] = wave
            review["wave_generation"] = wave_generation
        else:
            review["round"] = round_number
        reviews.append(review)
        review_events.append((created_at_offset, review))
        return review

    low_finding = {
        "severity": "Low",
        "category": "maintainability",
        "description": "Fixture documentation could mention this detail explicitly.",
        "evidence": "PLANNING/plan-v1.json",
        "component": f"task {tasks[0]['id']}",
        "fix": "Add a short clarifying note.",
        "acceptance": "Reviewer confirms the clarification.",
        "status": "OPEN",
    }
    for i, (dimension, reviewer) in enumerate(PLAN_REVIEW_DIMENSIONS):
        add_review(
            phase="planning",
            reviewer=reviewer,
            dimension=dimension,
            verdict="PASS",
            summary=f"Planning {dimension} review passed for fixture plan v1.",
            created_at_offset=20 + i,
            findings_specs=[copy.deepcopy(low_finding)] if i == 0 else [],
            plan_version=1,
        )

    for w_index, wave_spec in enumerate(waves):
        wid = wave_spec["id"]
        if w_index >= wave_count - 1:
            continue
        base_offset = 60 + w_index * 9
        for i, (dimension, reviewer) in enumerate(EXECUTION_REVIEW_DIMENSIONS):
            findings: list[dict[str, Any]] = []
            if i == 0 and w_index % 4 == 0:
                findings.append(
                    {
                        "severity": "Low",
                        "category": "testing",
                        "description": f"Wave {wid} code review noted an optional test improvement.",
                        "evidence": f"WAVES.md#{wid}",
                        "component": f"wave {wid}",
                        "fix": "Add one more edge assertion when convenient.",
                        "acceptance": "Reviewer confirms the assertion exists.",
                        "status": "OPEN",
                    }
                )
            if i == 1 and w_index == 0:
                findings.append(
                    {
                        "severity": "Low",
                        "category": "testing",
                        "description": "Initial wave testing note resolved by adding coverage.",
                        "evidence": f"WAVES.md#{wid}",
                        "component": f"wave {wid}",
                        "fix": "Add the missing test case.",
                        "acceptance": "Test case exists and passes.",
                        "status": "RESOLVED",
                        "resolution": "Added deterministic fixture test coverage.",
                        "resolved_at": _ts(base_offset + 5),
                    }
                )
            add_review(
                phase="execution",
                reviewer=reviewer,
                dimension=dimension,
                verdict="PASS",
                summary=f"Execution {dimension} review passed for {wid} generation 1.",
                created_at_offset=base_offset + 6,
                findings_specs=findings,
                wave=wid,
                wave_generation=1,
            )

    # ---- wave live state
    wave_states: dict[str, dict[str, Any]] = {}
    for w_index, wave_spec in enumerate(waves):
        wid = wave_spec["id"]
        base_offset = 60 + w_index * 9
        is_current = w_index == wave_count - 1
        status = "IN_PROGRESS" if is_current else "ACCEPTED"
        wave_states[wid] = {
            "id": wid,
            "objective": wave_spec["objective"],
            "depends_on": list(wave_spec["depends_on"]),
            "tasks": list(wave_spec["tasks"]),
            "expected_outputs": list(wave_spec["expected_outputs"]),
            "integration_requirements": list(wave_spec["integration_requirements"]),
            "review_gates": list(wave_spec["review_gates"]),
            "completion_criteria": list(wave_spec["completion_criteria"]),
            "status": status,
            "generation": 1,
            "failed_review_rounds": 0,
            "started_at": _ts(250) if is_current else _ts(base_offset),
            "accepted_at": None if is_current else _ts(base_offset + 7),
        }

    # ---- history
    events: list[tuple[int, int, dict[str, Any]]] = []
    event_seq = 0

    def add_event(offset: int, name: str, **details: Any) -> None:
        nonlocal event_seq
        event_seq += 1
        events.append((offset, event_seq, {"at": _ts(offset), "event": name, "details": details}))

    lock_context = lock_block["context"]
    add_event(
        0,
        "project_initialized",
        idea_chars=len(f"Fixture project {project_id} for dashboard read-only tests"),
        model_id=MODEL_ID,
        model_lock_version=1,
    )
    add_event(
        1,
        "model_lock_created",
        **_model_lock_created_details(
            initial_model_id=MODEL_ID,
            initial_provider_id=PROVIDER_ID,
            initial_model_name=MODEL_NAME,
            initial_variant=MODEL_VARIANT,
            created_at=lock_created_at,
            source_session_id=ids["root"],
            plugin_sha256=engine.plugin_sha256,
            token_sha256=engine.token_sha256,
            context=lock_context,
        ),
    )
    add_event(
        5,
        "discovery_completed",
        functional=1,
        non_functional=1,
        source=f".autonomous/projects/{project_id}/PLANNING/discovery.json",
    )
    add_event(8, "plan_imported", version=1, replan=False, tasks=task_count, waves=wave_count)
    for offset, review in review_events:
        add_event(
            offset,
            "review_added",
            review=review["id"],
            phase=review["phase"],
            dimension=review["dimension"],
            reviewer=review["reviewer"],
            verdict=review["verdict"],
            findings=len(review["findings"]),
            wave=review.get("wave"),
        )
    add_event(40, "plan_approved", version=1)
    if migrated_event_details is not None:
        add_event(100, "model_migrated", **migrated_event_details)
    if violations:
        add_event(
            95,
            "model_violation_resolved",
            violation=violations[0]["id"],
            resolution=violations[0]["resolution"],
            evidence=violations[0]["evidence"],
        )

    for w_index, wave_spec in enumerate(waves):
        wid = wave_spec["id"]
        base_offset = 60 + w_index * 9
        is_current = w_index == wave_count - 1
        add_event(250 if is_current else base_offset, "wave_started", wave=wid, generation=1)
        for tid in wave_spec["tasks"]:
            live = state_tasks[tid]
            meta = meta_by_tid[tid]
            status = live["status"]
            if status == "PENDING":
                continue
            start_offset = meta["started_offset"] if meta["started_offset"] is not None else base_offset
            add_event(
                start_offset,
                "task_assigned",
                task=tid,
                agent=live["agent"],
                model=live["model"],
                model_lock_version=live["model_lock_version"],
                model_verification=live["model_verification"],
                attempt=live["attempts"],
                session_id=live["session_id"],
                override=bool(live.get("assignment_override")),
            )
            if status == "COMPLETED":
                complete_offset = meta["completed_offset"] or start_offset + 1
                add_event(
                    complete_offset,
                    "task_completed",
                    task=tid,
                    files=len(live["files_changed"]),
                    tests=len(live["tests"]),
                    model_verification=live["model_verification"],
                    test_evidence="self_reported_requires_independent_testing_review",
                )
            elif status == "IN_PROGRESS":
                add_event(start_offset + 1, "task_session_recorded", task=tid, session_id=live["session_id"])
            elif status in ("FAILED", "BLOCKED"):
                failure = live["failure"]
                add_event(
                    start_offset + 1,
                    "task_failed" if status == "FAILED" else "task_blocked",
                    task=tid,
                    failure=failure["id"],
                    reason=failure["reason"],
                )
            if tid in task_event_points and status != "PENDING":
                obs_offset, check_offset, obs_id, check_id = task_event_points[tid]
                add_event(
                    obs_offset,
                    "model_runtime_recorded",
                    observation=obs_id,
                    model_id=final_model_id,
                    agent=live["agent"],
                    session=live["session_id"],
                    kind="primary",
                    task=tid,
                    result="MATCH",
                    verification_level="VERIFIED",
                )
                add_event(
                    check_offset,
                    "model_delegation_checked",
                    check=check_id,
                    task=tid,
                    agent=live["agent"],
                    stage="pre-delegation" if tid == session_tasks[0]["tid"] else "post-delegation",
                    level="VERIFIED",
                    result="MATCH",
                )
        if not is_current:
            add_event(base_offset + 7, "wave_accepted", wave=wid, generation=1)

    if canary:
        add_event(
            285,
            "task_progress",
            task=tasks[0]["id"],
            wave=tasks[0]["wave"],
            session=CANARY_SES_SESSION,
            session_id=CANARY_NON_SES_SESSION,
            note=f"Canary event {CANARY_SES_SESSION} / {CANARY_NON_SES_SESSION}",
        )

    if event_count is not None and event_count > len(events):
        n_fill = event_count - len(events)
        for n in range(n_fill):
            tid = tasks[n % len(tasks)]["id"]
            wave = meta_by_tid[tid]["wave_index"]
            offset = 2 + (n * 240) // max(1, n_fill)
            add_event(
                offset,
                "task_progress",
                task=tid,
                wave=waves[wave]["id"],
                step=(n % 5) + 1,
                note=f"synthetic progress event {n + 1}",
            )

    events_sorted = sorted(events, key=lambda item: (item[0], item[1]))
    history = [item[2] for item in events_sorted]
    latest_offset = max((item[0] for item in events_sorted), default=0)

    # ---- state document
    metrics = {
        "tasks_completed": sum(1 for t in state_tasks.values() if t["status"] == "COMPLETED"),
        "tasks_failed": sum(1 for t in state_tasks.values() if t["status"] in ("FAILED", "BLOCKED")),
        "retries": 0,
        "reviews": len(reviews),
        "findings_total": sum(len(r["findings"]) for r in reviews),
        "blocking_findings_resolved": sum(
            1
            for r in reviews
            for f in r["findings"]
            if f["status"] == "RESOLVED" and f["severity"] in ("Blocker", "High", "Mid")
        ),
    }
    state: dict[str, Any] = {
        "schema_version": 1,
        "project_id": project_id,
        "idea": f"Fixture project {project_id} for dashboard read-only tests",
        "created_at": _ts(0),
        "updated_at": _ts(latest_offset),
        "profile": "standard",
        "stage": "EXECUTING",
        "plan_version": 1,
        "approved_plan_version": 1,
        "current_wave": waves[-1]["id"],
        "wave_order": [w["id"] for w in waves],
        "waves": wave_states,
        "tasks": state_tasks,
        "reviews": reviews,
        "requirements": {
            "sha256": discovery_sha,
            "functional": 1,
            "non_functional": 1,
            "user_stories": 1,
            "assumptions": len(discovery["assumptions"]),
            "open_questions": len(discovery["open_questions"]),
            "source": f".autonomous/projects/{project_id}/PLANNING/discovery.json",
        },
        "plan": plan_state,
        "discovery": discovery,
        "recovery": {
            "attempts": 0,
            "max_attempts": 3,
            "problem": None,
            "alternatives": [],
            "chosen": None,
            "rationale": None,
        },
        "replan_count": 0,
        "plan_round": 0,
        "final_round": 0,
        "blockers": [],
        "approvals": approvals,
        "decisions": decisions,
        "failures": failures,
        "history": history,
        "counters": {
            "review": review_seq,
            "finding": finding_seq,
            "failure": failure_seq,
            "runtime_observation": obs_seq + (1 if migrated and not empty_delegations else 0),
            "delegation_check": check_seq + (1 if migrated and not empty_delegations else 0),
            "model_violation": len(violations),
            "approval": len(approvals),
            "decision": len(decisions),
            "blocker": 0,
        },
        "project": {"model_lock": lock_block},
        "metrics": metrics,
    }

    config_bytes = (root / ROOT_CONFIG_REL).read_bytes()
    (project_dir / "config.json").write_bytes(config_bytes)
    write_json(project_dir / "state.json", state)
    module = load_engine_module(root)
    module.render_all(root, state)

    info = FixtureInfo(
        root=root,
        variant="large" if (task_count == 300 and wave_count == 20) else "healthy",
        project_id=project_id,
        project_dir=project_dir,
        state_path=project_dir / "state.json",
        config_path=project_dir / "config.json",
        token=engine.token,
        token_sha256=engine.token_sha256,
        plugin_sha256=engine.plugin_sha256,
        state=state,
        extra={"task_count": task_count, "wave_count": wave_count, "event_count": len(history)},
    )
    return info


# --------------------------------------------------------------------------- root builders


def build_healthy_root(
    root: Path,
    project_id: str = DEFAULT_PROJECT_ID,
    *,
    token: str = DEFAULT_TOKEN,
    task_count: int = 20,
    wave_count: int = 4,
    event_count: int | None = 120,
    lock: str = "preexisting",
) -> FixtureInfo:
    root = Path(root)
    engine = copy_engine_prerequisites(root, token=token)
    info = add_project(
        root,
        project_id,
        task_count=task_count,
        wave_count=wave_count,
        event_count=event_count,
        engine=engine,
    )
    if lock == "preexisting":
        _ensure_regular_lock(root)
    elif lock == "absent":
        lock_path = root / ".autonomous" / ".lock"
        if lock_path.exists() or lock_path.is_symlink():
            lock_path.unlink()
    else:
        raise ValueError(f"unknown lock mode: {lock}")
    return replace(info, variant="healthy", extra={**info.extra, "lock_mode": lock})


def build_large_root(root: Path, project_id: str = LARGE_PROJECT_ID) -> FixtureInfo:
    root = Path(root)
    engine = copy_engine_prerequisites(root)
    info = add_project(
        root,
        project_id,
        task_count=300,
        wave_count=20,
        event_count=2000,
        engine=engine,
    )
    _ensure_regular_lock(root)
    return replace(
        info,
        variant="large",
        extra={
            "task_count": 300,
            "wave_count": 20,
            "event_count": len(info.state["history"]),
            "lock_mode": "preexisting",
        },
    )


def build_twenty_projects_root(root: Path, *, count: int = 20) -> FixtureInfo:
    if count < 2:
        raise ValueError("twenty-projects fixture requires at least two projects")
    root = Path(root)
    engine = copy_engine_prerequisites(root)
    large = add_project(
        root,
        LARGE_PROJECT_ID,
        task_count=300,
        wave_count=20,
        event_count=2000,
        engine=engine,
    )
    project_ids = [LARGE_PROJECT_ID]
    for i in range(1, count):
        pid = f"project-{i:02d}"
        add_project(
            root,
            pid,
            task_count=5,
            wave_count=1,
            event_count=25,
            engine=engine,
        )
        project_ids.append(pid)
    _ensure_regular_lock(root)
    return replace(
        large,
        variant="twenty-projects",
        extra={
            "count": count,
            "project_ids": sorted(project_ids),
            "large_project_id": LARGE_PROJECT_ID,
        },
    )


def _build_no_plan_root(root: Path, project_id: str = "no-plan-project") -> FixtureInfo:
    root = Path(root)
    engine = copy_engine_prerequisites(root)
    ids = _ids_for(False)
    lock = _model_lock_block(
        final_model_id=MODEL_ID,
        final_provider_id=PROVIDER_ID,
        final_model_name=MODEL_NAME,
        final_variant=MODEL_VARIANT,
        version=1,
        plugin_sha256=engine.plugin_sha256,
        token_sha256=engine.token_sha256,
        root_session=ids["root"],
        orchestrator_sessions=[ids["root"]],
        migrations=[],
        created_at=_ts(1),
    )
    history = [
        {
            "at": _ts(0),
            "event": "project_initialized",
            "details": {"idea_chars": len(f"Fixture no-plan project {project_id}"), "model_id": MODEL_ID, "model_lock_version": 1},
        },
        {
            "at": _ts(1),
            "event": "model_lock_created",
            "details": _model_lock_created_details(
                initial_model_id=MODEL_ID,
                initial_provider_id=PROVIDER_ID,
                initial_model_name=MODEL_NAME,
                initial_variant=MODEL_VARIANT,
                created_at=lock["created_at"],
                source_session_id=ids["root"],
                plugin_sha256=engine.plugin_sha256,
                token_sha256=engine.token_sha256,
                context=lock["context"],
            ),
        },
    ]
    state: dict[str, Any] = {
        "schema_version": 1,
        "project_id": project_id,
        "idea": f"Fixture no-plan project {project_id} for dashboard empty-workflow tests",
        "created_at": _ts(0),
        "updated_at": _ts(1),
        "profile": "standard",
        "stage": "DISCOVERY",
        "plan_version": 0,
        "approved_plan_version": None,
        "current_wave": None,
        "wave_order": [],
        "waves": {},
        "tasks": {},
        "reviews": [],
        "requirements": None,
        "plan": None,
        "discovery": None,
        "recovery": {
            "attempts": 0,
            "max_attempts": 3,
            "problem": None,
            "alternatives": [],
            "chosen": None,
            "rationale": None,
        },
        "replan_count": 0,
        "plan_round": 0,
        "final_round": 0,
        "blockers": [],
        "approvals": [],
        "decisions": [],
        "failures": [],
        "history": history,
        "counters": {},
        "project": {"model_lock": lock},
        "metrics": {
            "tasks_completed": 0,
            "tasks_failed": 0,
            "retries": 0,
            "reviews": 0,
            "findings_total": 0,
            "blocking_findings_resolved": 0,
        },
    }
    project_dir = root / ".autonomous" / "projects" / project_id
    project_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("TASKS", "REVIEWS/planning", "REVIEWS/execution", "REVIEWS/final", "QUALITY", "DECISIONS", "FAILURES", "RESULTS", "PLANNING/versions"):
        (project_dir / sub).mkdir(parents=True, exist_ok=True)
    (project_dir / "config.json").write_bytes((root / ROOT_CONFIG_REL).read_bytes())
    write_json(project_dir / "state.json", state)
    _ensure_regular_lock(root)
    module = load_engine_module(root)
    module.render_all(root, state)
    return FixtureInfo(
        root=root,
        variant="no-plan",
        project_id=project_id,
        project_dir=project_dir,
        state_path=project_dir / "state.json",
        config_path=project_dir / "config.json",
        token=engine.token,
        token_sha256=engine.token_sha256,
        plugin_sha256=engine.plugin_sha256,
        state=state,
        extra={"has_plan": False},
    )


def _build_empty_projects_root(root: Path) -> FixtureInfo:
    root = Path(root)
    engine = copy_engine_prerequisites(root)
    return FixtureInfo(
        root=root,
        variant="empty-projects",
        project_id="",
        project_dir=root / ".autonomous" / "projects",
        state_path=None,
        config_path=None,
        token=engine.token,
        token_sha256=engine.token_sha256,
        plugin_sha256=engine.plugin_sha256,
        state={},
        extra={"project_count": 0},
    )


# --------------------------------------------------------------------------- variant helpers


def _read_project_state(info: FixtureInfo) -> dict[str, Any]:
    assert info.state_path is not None
    return read_json(info.state_path)


def _rewrite_state(info: FixtureInfo, state: dict[str, Any], *, rerender: bool = True) -> None:
    assert info.state_path is not None
    write_json(info.state_path, state)
    if rerender:
        module = load_engine_module(info.root)
        module.render_all(info.root, state)
    info.state = state


def _next_id(state: dict[str, Any], counter: str, prefix: str) -> str:
    state.setdefault("counters", {})
    state["counters"][counter] = int(state["counters"].get(counter, 0)) + 1
    return f"{prefix}-{state['counters'][counter]:03d}"


def _add_extra_review(
    info: FixtureInfo,
    state: dict[str, Any],
    *,
    phase: str,
    reviewer: str,
    dimension: str,
    verdict: str,
    summary: str,
    created_at_offset: int,
    findings_specs: list[dict[str, Any]],
    filename: str,
    plan_version: int | None = None,
    wave: str | None = None,
    wave_generation: int | None = None,
    round_number: int | None = None,
) -> dict[str, Any]:
    rid = _next_id(state, "review", "RV")
    raw_findings: list[dict[str, Any]] = []
    state_findings: list[dict[str, Any]] = []
    for spec in findings_specs:
        fid = _next_id(state, "finding", "F")
        raw = {
            "severity": spec["severity"],
            "category": spec["category"],
            "description": spec["description"],
            "evidence": spec["evidence"],
            "component": spec["component"],
            "fix": spec["fix"],
            "acceptance": spec["acceptance"],
        }
        raw_findings.append(raw)
        state_findings.append(
            {
                **raw,
                "id": fid,
                "review_id": rid,
                "status": spec.get("status", "OPEN"),
                "resolution": spec.get("resolution"),
                "resolved_at": spec.get("resolved_at"),
            }
        )
    rel = f".autonomous/projects/{info.project_id}/REVIEWS/{phase}/{filename}"
    write_json(
        info.root / rel,
        {
            "reviewer": reviewer,
            "dimension": dimension,
            "verdict": verdict,
            "summary": summary,
            "findings": raw_findings,
        },
    )
    lock_version = state["project"]["model_lock"].get("version", 1)
    review: dict[str, Any] = {
        "id": rid,
        "phase": phase,
        "reviewer": reviewer,
        "dimension": dimension,
        "verdict": verdict,
        "summary": summary,
        "file": rel,
        "sha256": _sha256_file(info.root / rel),
        "created_at": _ts(created_at_offset),
        "findings": state_findings,
        "model_lock_version": lock_version,
        "session_id": f"ses_fixture_reviewer_extra_{rid.lower()}",
    }
    if phase == "planning":
        review["plan_version"] = plan_version
    elif phase == "execution":
        review["wave"] = wave
        review["wave_generation"] = wave_generation
    else:
        review["round"] = round_number
    state["reviews"].append(review)
    state["metrics"]["reviews"] = len(state["reviews"])
    state["metrics"]["findings_total"] = sum(len(r.get("findings", [])) for r in state["reviews"])
    state["history"].append(
        {
            "at": _ts(created_at_offset),
            "event": "review_added",
            "details": {
                "review": rid,
                "phase": phase,
                "dimension": dimension,
                "reviewer": reviewer,
                "verdict": verdict,
                "findings": len(state_findings),
                "wave": wave,
            },
        }
    )
    return review


def _finding_spec(severity: str, description: str, *, component: str = "wave W1", status: str = "OPEN") -> dict[str, Any]:
    spec = {
        "severity": severity,
        "category": "testing",
        "description": description,
        "evidence": "REVIEWS/index.md",
        "component": component,
        "fix": "Address the finding with deterministic fixture evidence.",
        "acceptance": "Reviewer confirms the fix.",
        "status": status,
    }
    if status == "RESOLVED":
        spec["resolution"] = "Resolved during fixture review."
        spec["resolved_at"] = _ts(120)
    return spec


def build_variant_root(root: Path, variant: str, project_id: str | None = None) -> FixtureInfo:
    """Build one named fixture variant inside a fresh temp ``root``."""
    root = Path(root)
    if variant not in VARIANT_NAMES:
        raise ValueError(f"unknown fixture variant: {variant}")
    if variant == "healthy":
        return build_healthy_root(root, project_id or DEFAULT_PROJECT_ID)
    if variant == "large":
        return build_large_root(root, project_id or LARGE_PROJECT_ID)
    if variant == "twenty-projects":
        return build_twenty_projects_root(root)
    if variant == "empty-projects":
        return _build_empty_projects_root(root)
    if variant == "no-plan":
        return _build_no_plan_root(root, project_id or "no-plan-project")
    if variant == "canary":
        root_engine = copy_engine_prerequisites(root, token=CANARY_TOKEN)
        info = add_project(
            root,
            project_id or CANARY_PROJECT_ID,
            task_count=20,
            wave_count=4,
            event_count=120,
            canary=True,
            engine=root_engine,
        )
        _ensure_regular_lock(root)
        # Add canary values to a finding description and include a readable token.
        state = _read_project_state(info)
        if state["reviews"] and state["reviews"][0]["findings"]:
            state["reviews"][0]["findings"][0]["description"] = (
                f"Canary review text {CANARY_SES_SESSION} for redaction tests."
            )
        _rewrite_state(info, state)
        info = replace(
            info,
            variant="canary",
            extra={
                **info.extra,
                "canary_token": CANARY_TOKEN,
                "canary_ses_session": CANARY_SES_SESSION,
                "canary_non_ses_session": CANARY_NON_SES_SESSION,
                "canary_non_ses_source": CANARY_NON_SES_SOURCE,
                "token_path": root / TOKEN_REL,
                "token_mode": stat.S_IMODE(os.stat(root / TOKEN_REL).st_mode),
            },
        )
        return info
    if variant == "migrations":
        engine = copy_engine_prerequisites(root)
        info = add_project(
            root,
            project_id or "migration-project",
            task_count=20,
            wave_count=4,
            event_count=120,
            migrated=True,
            engine=engine,
        )
        _ensure_regular_lock(root)
        return replace(info, variant="migrations", extra={**info.extra, "lock_version": 2})

    # Base healthy fixture variants mutate an isolated healthy root.
    pid = project_id or DEFAULT_PROJECT_ID
    info = build_healthy_root(root, pid)

    if variant in ("lock-absent", "lock-readonly", "lock-unreadable", "lock-symlink", "lock-nonregular"):
        lock = root / ".autonomous" / ".lock"
        if variant == "lock-absent":
            lock.unlink()
            extra = {"lock_absent": True}
        elif variant == "lock-readonly":
            os.chmod(lock, 0o444)
            extra = {"lock_mode": 0o444}
        elif variant == "lock-unreadable":
            os.chmod(lock, 0o000)
            extra = {"lock_mode": 0o000}
        elif variant == "lock-symlink":
            target = root / "outside-lock-target"
            target.write_text("outside lock target\n", encoding="utf-8")
            lock.unlink()
            lock.symlink_to(target)
            extra = {"lock_symlink": True, "target": target}
        else:
            lock.unlink()
            lock.mkdir()
            extra = {"lock_is_directory": True}
        return replace(info, variant=variant, extra={**info.extra, **extra})

    if variant == "corrupt-state":
        assert info.state_path is not None
        info.state_path.write_text("{not valid json\n", encoding="utf-8")
        return replace(info, variant=variant, state={}, extra={"error": "corrupt_state"})

    if variant == "corrupt-config":
        assert info.config_path is not None
        info.config_path.write_text("{not valid json\n", encoding="utf-8")
        return replace(info, variant=variant, extra={"error": "corrupt_config"})

    if variant == "corrupt-catalog":
        (root / CATALOG_REL).write_text("{not valid json\n", encoding="utf-8")
        return replace(info, variant=variant, extra={"engine_file": CATALOG_REL, "error": "corrupt_catalog"})

    if variant == "missing-state-fields":
        state = _read_project_state(info)
        state.pop("stage", None)
        state.pop("tasks", None)
        assert info.state_path is not None
        write_json(info.state_path, state)
        return replace(info, variant=variant, state=state, extra={"removed_fields": ["stage", "tasks"], "error": "corrupt_state"})

    if variant == "config-missing-policy":
        assert info.config_path is not None
        cfg = read_json(info.config_path)
        cfg.pop("model_policy", None)
        write_json(info.config_path, cfg)
        return replace(info, variant=variant, extra={"config_removed_key": "model_policy"})

    if variant == "missing-config":
        assert info.config_path is not None
        info.config_path.unlink()
        return replace(info, variant=variant, extra={"config_missing": True})

    if variant == "missing-state":
        assert info.state_path is not None
        info.state_path.unlink()
        return replace(info, variant=variant, state={}, extra={"state_missing": True, "error": "project_not_found"})

    if variant == "missing-catalog":
        (root / CATALOG_REL).unlink()
        return replace(info, variant=variant, extra={"engine_file_missing": CATALOG_REL})

    if variant in ("unreadable-state", "unreadable-config", "unreadable-document"):
        target = {
            "unreadable-state": info.state_path,
            "unreadable-config": info.config_path,
            "unreadable-document": info.project_dir / "IDEA.md",
        }[variant]
        assert target is not None
        os.chmod(target, 0o000)
        return replace(info, variant=variant, extra={"unreadable_path": target, "mode": 0o000})

    if variant == "symlink-project":
        outside = root / "outside-linked-project"
        outside.mkdir(parents=True, exist_ok=True)
        write_json(outside / "state.json", info.state)
        linked = root / ".autonomous" / "projects" / "linked-project"
        linked.symlink_to(outside, target_is_directory=True)
        return replace(info, variant=variant, extra={"symlink": linked, "target": outside, "linked_project_id": "linked-project"})

    if variant == "symlink-state":
        assert info.state_path is not None
        outside = root / "outside-state.json"
        outside.write_bytes(info.state_path.read_bytes())
        info.state_path.unlink()
        info.state_path.symlink_to(outside)
        return replace(info, variant=variant, extra={"symlink": info.state_path, "target": outside})

    if variant == "symlink-document":
        doc = info.project_dir / "IDEA.md"
        outside = root / "outside-IDEA.md"
        outside.write_text("# Outside document canary\n\nCANARY-OUTSIDE-DOCUMENT\n", encoding="utf-8")
        doc.unlink()
        doc.symlink_to(outside)
        return replace(info, variant=variant, extra={"symlink": doc, "target": outside, "doc_id": "IDEA.md"})

    if variant == "symlink-static":
        static_root = root / "dashboard" / "static"
        static_root.mkdir(parents=True, exist_ok=True)
        (static_root / "index.html").write_text(
            "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Fixture</title></head>"
            "<body><main><h1>Fixture static</h1></main></body></html>\n",
            encoding="utf-8",
        )
        (static_root / "app.css").write_text("body { margin: 0; }\n", encoding="utf-8")
        outside = root / "outside-static.css"
        outside.write_text("/* CANARY-OUTSIDE-STATIC */\n", encoding="utf-8")
        link = static_root / "evil.css"
        link.symlink_to(outside)
        return replace(
            info,
            variant=variant,
            extra={"static_root": static_root, "symlink": link, "target": outside, "symlink_rel": "evil.css"},
        )

    if variant == "symlink-agent":
        target_rel = ".opencode/agents/backend-engineer.md"
        original = root / target_rel
        outside = root / "outside-agent.md"
        shutil.copyfile(original, outside)
        original.unlink()
        original.symlink_to(outside)
        return replace(info, variant=variant, extra={"symlink": original, "target": outside, "rel": target_rel})

    if variant == "symlink-plugin":
        original = root / PLUGIN_REL
        outside = root / "outside-plugin.ts"
        shutil.copyfile(original, outside)
        original.unlink()
        original.symlink_to(outside)
        return replace(info, variant=variant, extra={"symlink": original, "target": outside, "rel": PLUGIN_REL})

    if variant == "symlink-opencode-json":
        original = root / OPENCODE_JSON_REL
        outside = root / "outside-opencode.json"
        shutil.copyfile(original, outside)
        original.unlink()
        original.symlink_to(outside)
        return replace(info, variant=variant, extra={"symlink": original, "target": outside, "rel": OPENCODE_JSON_REL})

    if variant == "blockers-approvals-findings":
        state = _read_project_state(info)
        state["stage"] = "BLOCKED"
        state["blocked_from"] = "EXECUTING"
        state["blockers"] = [
            {
                "id": "B-001",
                "type": "human_approval",
                "description": "Awaiting explicit human approval before continuing fixture wave.",
                "status": "OPEN",
                "created_at": _ts(293),
                "resolution": None,
                "resolved_at": None,
            }
        ]
        state["approvals"] = [
            {
                "id": "AP-001",
                "action": "production_deploy",
                "details": "Fixture approval request for dashboard approval visibility.",
                "status": "REQUESTED",
                "requested_at": _ts(294),
                "granted_by": None,
                "new_model": None,
                "decided_at": None,
            }
        ]
        state["counters"]["blocker"] = 1
        state["counters"]["approval"] = 1
        _add_extra_review(
            info,
            state,
            phase="planning",
            reviewer="plan-testing-reviewer",
            dimension="testing",
            verdict="FAIL",
            summary="Historical planning testing review with open blocking findings.",
            created_at_offset=15,
            findings_specs=[
                _finding_spec("High", "Open blocking finding for dashboard gate visibility."),
                _finding_spec("Mid", "Second open blocking finding for dashboard counts."),
            ],
            filename="testing-review-fail-v0.json",
            plan_version=0,
        )
        state["updated_at"] = _ts(294)
        state["history"].append(
            {
                "at": _ts(293),
                "event": "blocked",
                "details": {
                    "blocker": "B-001",
                    "type": "human_approval",
                    "reason": "Awaiting explicit human approval before continuing fixture wave.",
                },
            }
        )
        state["history"].append(
            {
                "at": _ts(294),
                "event": "approval_requested",
                "details": {"approval": "AP-001", "action": "production_deploy", "new_model": None},
            }
        )
        _rewrite_state(info, state)
        return replace(info, variant=variant, extra={"open_blocker": "B-001", "pending_approval": "AP-001"})

    if variant == "review-scopes":
        state = _read_project_state(info)
        _add_extra_review(
            info,
            state,
            phase="planning",
            reviewer="plan-testing-reviewer",
            dimension="testing",
            verdict="FAIL",
            summary="Old plan version failed testing review.",
            created_at_offset=12,
            findings_specs=[_finding_spec("High", "Old plan-version blocking finding must not gate current scope.")],
            filename="testing-review-fail-v0.json",
            plan_version=0,
        )
        _add_extra_review(
            info,
            state,
            phase="execution",
            reviewer="security-reviewer",
            dimension="security",
            verdict="FAIL",
            summary="Old wave generation failed security review.",
            created_at_offset=65,
            findings_specs=[_finding_spec("High", "Old wave-generation blocking finding.", status="RESOLVED")],
            filename="security-review-w1-gen0-fail.json",
            wave="W1",
            wave_generation=0,
        )
        _add_extra_review(
            info,
            state,
            phase="final",
            reviewer="acceptance-reviewer",
            dimension="user_acceptance",
            verdict="PASS",
            summary="Old final round acceptance review passed.",
            created_at_offset=45,
            findings_specs=[],
            filename="user-acceptance-review-round0.json",
            round_number=0,
        )
        state["final_round"] = 1
        _add_extra_review(
            info,
            state,
            phase="final",
            reviewer="acceptance-reviewer",
            dimension="user_acceptance",
            verdict="FAIL",
            summary="Current final round acceptance review failed with blocking finding.",
            created_at_offset=46,
            findings_specs=[_finding_spec("Mid", "Current final round blocking finding.")],
            filename="user-acceptance-review-round1-fail.json",
            round_number=1,
        )
        _rewrite_state(info, state)
        return replace(
            info,
            variant=variant,
            extra={"plan_versions": [0, 1], "wave_generations": [0, 1], "final_rounds": [0, 1]},
        )

    if variant == "open-model-violation":
        state = _read_project_state(info)
        lock = state["project"]["model_lock"]
        lock["violations"].append(
            {
                "id": "MV-002",
                "at": _ts(293),
                "lock_version": lock.get("version", 1),
                "expected_model_id": lock.get("model_id"),
                "actual_model_id": OTHER_MODEL_ID,
                "agent": "backend-engineer",
                "session_id": HISTORICAL_SESSION,
                "task_id": sorted(state["tasks"])[0],
                "stage": state.get("stage"),
                "delegation_depth": 1,
                "kind": "delegation",
                "reason": "Open fixture model-lock violation for dashboard mismatch tests.",
                "status": "OPEN",
                "remediation": "Stop; human resolves violation with evidence or approved migration.",
                "resolution": None,
                "evidence": None,
                "resolved_at": None,
            }
        )
        state["counters"]["model_violation"] = int(state["counters"].get("model_violation", 0)) + 1
        state["history"].append(
            {
                "at": _ts(293),
                "event": "model_runtime_violation",
                "details": {
                    "violation": "MV-002",
                    "expected": lock.get("model_id"),
                    "actual": OTHER_MODEL_ID,
                    "agent": "backend-engineer",
                    "session": HISTORICAL_SESSION,
                    "task": sorted(state["tasks"])[0],
                    "kind": "delegation",
                },
            }
        )
        state["updated_at"] = _ts(293)
        _rewrite_state(info, state)
        return replace(info, variant=variant, extra={"violation_id": "MV-002"})

    if variant == "empty-history":
        state = _read_project_state(info)
        state["history"] = []
        _rewrite_state(info, state)
        return replace(info, variant=variant, extra={"history_length": 0})

    if variant == "empty-delegations":
        state = _read_project_state(info)
        lock = state["project"]["model_lock"]
        lock["runtime_observations"] = []
        lock["delegation_checks"] = []
        lock["violations"] = []
        for task in state["tasks"].values():
            if task.get("session_id"):
                task["session_id"] = None
                if task.get("status") == "COMPLETED":
                    task["model_verification"] = "CONFIGURATION_VERIFIED"
                elif task.get("status") == "IN_PROGRESS":
                    task["model_verification"] = "CONFIGURATION_VERIFIED"
        _rewrite_state(info, state)
        return replace(info, variant=variant, extra={"delegation_checks": 0, "runtime_observations": 0})

    raise ValueError(f"unhandled variant: {variant}")


# --------------------------------------------------------------------------- canonical scale JSON


def build_scale_fixture_document(
    project_id: str = LARGE_PROJECT_ID,
    task_count: int = 300,
    wave_count: int = 20,
    event_count: int = 2000,
) -> dict[str, Any]:
    """Return the deterministic canonical workflow fixture matching the large root."""
    if (task_count, wave_count) != (300, 20):
        raise ValueError("canonical scale fixture is defined for 300 tasks and 20 waves")
    tasks, waves, wave_indices, topology = _task_plan_specs(project_id, task_count, wave_count)
    ids = _ids_for(False)
    metas = _status_metas(tasks, wave_indices, ids=ids, model_id=MODEL_ID, lock_version=1)
    meta_by_tid = {m["id"]: m for m in metas}
    wave_by_tid = {task["id"]: task["wave"] for task in tasks}
    dependents: dict[str, list[str]] = {task["id"]: [] for task in tasks}
    for task in tasks:
        for dep in task["depends_on"]:
            if dep in dependents:
                dependents[dep].append(task["id"])
    for tid in dependents:
        dependents[tid].sort()

    current_wave = waves[-1]["id"]
    wave_review_ids: dict[str, dict[str, list[str]]] = {}
    review_seq = len(PLAN_REVIEW_DIMENSIONS)
    for wave in waves:
        if wave["id"] == current_wave:
            continue
        dims: dict[str, list[str]] = {}
        for dimension, _reviewer in EXECUTION_REVIEW_DIMENSIONS:
            review_seq += 1
            dims[dimension] = [f"RV-{review_seq:03d}"]
        wave_review_ids[wave["id"]] = dims

    thresholds = {"active_ttl_seconds": 120, "stale_ttl_seconds": 600}
    requirement_dims = list(WAVE_REVIEW_GATES)
    current_wave_missing = list(requirement_dims)

    def gate_summary_for_wave(wid: str) -> dict[str, Any]:
        is_current = wid == current_wave
        dimensions: dict[str, Any] = {}
        for dim in requirement_dims:
            if is_current:
                dimensions[dim] = {"verdict": "MISSING", "review_ids": []}
            else:
                dimensions[dim] = {"verdict": "PASS", "review_ids": wave_review_ids[wid][dim]}
        present = [] if is_current else list(requirement_dims)
        missing = list(requirement_dims) if is_current else []
        return {
            "scope": "execution",
            "plan_version": 1,
            "wave": wid,
            "wave_generation": 1,
            "round": None,
            "required_dimensions": list(requirement_dims),
            "dimensions": dimensions,
            "present_dimensions": present,
            "missing_dimensions": missing,
            "failed_dimensions": [],
            "gate_status": "PENDING" if is_current else "PASS",
            "scoped_review_ids": [] if is_current else [rid for dim in requirement_dims for rid in wave_review_ids[wid][dim]],
            "scoped_open_findings": [],
            "scoped_open_findings_count": 0,
            "effective_open_blocking_findings": [],
            "effective_open_blocking_findings_count": 0,
            "effective_scope": "wave_id_wide_across_generations",
            "derived": True,
        }

    nodes: list[dict[str, Any]] = []
    agent_assignments: list[dict[str, Any]] = []
    status_counts = {"PENDING": 0, "IN_PROGRESS": 0, "COMPLETED": 0, "FAILED": 0, "BLOCKED": 0}
    freshness_counts = {
        "ACTIVE": 0,
        "WAITING": 0,
        "IDLE": 0,
        "COMPLETED": 0,
        "FAILED": 0,
        "BLOCKED": 0,
        "REVIEWING": 0,
        "STALE": 0,
        "UNKNOWN": 0,
    }
    wave_agent_summary: dict[str, dict[str, Any]] = {
        wave["id"]: {"by_agent": {}, "by_profile": {}, "overrides": 0} for wave in waves
    }
    for spec in tasks:
        meta = meta_by_tid[spec["id"]]
        tid = spec["id"]
        status = meta["status"]
        status_counts[status] += 1
        is_current_wave = wave_by_tid[tid] == current_wave
        if status == "PENDING":
            freshness = {"state": "WAITING", "reason": "pending_task", "evidence_at": None, "thresholds": thresholds}
        elif status == "FAILED":
            freshness = {
                "state": "FAILED",
                "reason": "task_failed",
                "evidence_at": _ts((meta["started_offset"] or 0) + 1),
                "thresholds": thresholds,
            }
        elif status == "BLOCKED":
            freshness = {
                "state": "BLOCKED",
                "reason": "task_blocked",
                "evidence_at": _ts((meta["started_offset"] or 0) + 1),
                "thresholds": thresholds,
            }
        elif status == "IN_PROGRESS":
            freshness = {
                "state": "ACTIVE",
                "reason": "fresh_evidence_within_active_ttl",
                "evidence_at": _ts(292),
                "thresholds": thresholds,
            }
        elif status == "COMPLETED" and is_current_wave:
            freshness = {
                "state": "REVIEWING",
                "reason": "completed_task_pending_required_review_gates",
                "evidence_at": meta["completed_at"],
                "thresholds": thresholds,
            }
        else:
            freshness = {
                "state": "COMPLETED",
                "reason": "task_completed_no_pending_gate",
                "evidence_at": meta["completed_at"],
                "thresholds": thresholds,
            }
        freshness_counts[freshness["state"]] += 1
        node = {
            "id": tid,
            "title": spec["title"],
            "wave": spec["wave"],
            "status": status,
            "freshness": freshness,
            "agent_profile": spec["agent_profile"],
            "agent": meta["agent"],
            "assignment_override": meta["assignment_override"],
            "model": meta["model"],
            "model_lock_version": meta["model_lock_version"],
            "model_verification": meta["model_verification"],
            "complexity": spec["complexity"],
            "risk": spec["risk"],
            "owned_paths": list(spec["owned_paths"]),
            "depends_on": sorted(spec["depends_on"]),
            "dependents": dependents[tid],
            "testing_required": spec["testing_required"],
            "review_required": spec["review_required"],
            "attempts": meta["attempts"],
            "started_at": meta["started_at"],
            "completed_at": meta["completed_at"],
            "review_gate_summary": {
                "wave_id": spec["wave"],
                "gate_status": "PENDING" if is_current_wave else "PASS",
                "required_dimensions": list(requirement_dims),
                "missing_dimensions": list(current_wave_missing) if is_current_wave else [],
                "failed_dimensions": [],
                "effective_open_blocking_findings_count": 0,
            },
        }
        nodes.append(node)
        agent_assignments.append(
            {
                "task_id": tid,
                "wave": spec["wave"],
                "agent_profile": spec["agent_profile"],
                "agent": meta["agent"],
                "assignment_override": meta["assignment_override"],
                "model": meta["model"],
                "model_lock_version": meta["model_lock_version"],
                "model_verification": meta["model_verification"],
                "status": status,
            }
        )
        summary = wave_agent_summary[spec["wave"]]
        summary["by_profile"][spec["agent_profile"]] = summary["by_profile"].get(spec["agent_profile"], 0) + 1
        if meta["agent"] is not None:
            summary["by_agent"][meta["agent"]] = summary["by_agent"].get(meta["agent"], 0) + 1
        if meta["assignment_override"] is not None:
            summary["overrides"] += 1

    nodes.sort(key=lambda item: item["id"])
    agent_assignments.sort(key=lambda item: item["task_id"])
    edges = sorted(
        (
            {
                "id": f"task_dependency:{dep}->{task['id']}",
                "source": dep,
                "target": task["id"],
                "kind": "task_dependency",
            }
            for task in tasks
            for dep in task["depends_on"]
        ),
        key=lambda item: (item["source"], item["target"]),
    )
    wave_edges = sorted(
        (
            {"source": dep, "target": wave["id"], "kind": "wave_dependency"}
            for wave in waves
            for dep in wave["depends_on"]
        ),
        key=lambda item: (item["source"], item["target"]),
    )
    wave_objects: list[dict[str, Any]] = []
    for wave in waves:
        wid = wave["id"]
        summary = wave_agent_summary[wid]
        wave_objects.append(
            {
                "id": wid,
                "objective": wave["objective"],
                "status": "IN_PROGRESS" if wid == current_wave else "ACCEPTED",
                "depends_on": list(wave["depends_on"]),
                "task_ids": list(wave["tasks"]),
                "generation": 1,
                "plan_review_gates": list(wave["review_gates"]),
                "required_dimensions": list(requirement_dims),
                "gate_summary": gate_summary_for_wave(wid),
                "is_current": wid == current_wave,
                "started_at": _ts(250) if wid == current_wave else _ts(60 + (int(wid[1:]) - 1) * 9),
                "accepted_at": None if wid == current_wave else _ts(60 + (int(wid[1:]) - 1) * 9 + 7),
                "agent_assignment_summary": {
                    "by_agent": dict(sorted(summary["by_agent"].items())),
                    "by_profile": dict(sorted(summary["by_profile"].items())),
                    "overrides": summary["overrides"],
                },
            }
        )
    doc = {
        "schema_version": 1,
        "fixture": "scale-300",
        "canonical": True,
        "project_id": project_id,
        "stage": "EXECUTING",
        "plan_version": 1,
        "approved_plan_version": 1,
        "current_wave": current_wave,
        "has_plan": True,
        "plan_status": "LOADED",
        "empty_message": None,
        "wave_order": [w["id"] for w in waves],
        "fixture_clock": FIXTURE_CLOCK,
        "thresholds": thresholds,
        "counts": {
            "tasks": task_count,
            "waves": wave_count,
            "events": event_count,
            "task_edges": len(edges),
            "wave_edges": len(wave_edges),
            "accepted_waves": wave_count - 1,
            "status": status_counts,
            "freshness": freshness_counts,
            "overrides": sum(1 for m in metas if m["assignment_override"] is not None),
            "completed_tasks": status_counts["COMPLETED"],
            "pending_tasks": status_counts["PENDING"],
            "failed_tasks": status_counts["FAILED"],
            "blocked_tasks": status_counts["BLOCKED"],
            "in_progress_tasks": status_counts["IN_PROGRESS"],
        },
        "nodes": nodes,
        "edges": edges,
        "wave_edges": wave_edges,
        "waves": wave_objects,
        "agent_assignments": agent_assignments,
        "freshness_summary": {
            "evaluated_at": FIXTURE_CLOCK,
            "thresholds": thresholds,
            "total_tasks": task_count,
            "counts": freshness_counts,
        },
        "derived": True,
        "authority_note": (
            "Derived workflow view from state.json and project config; authoritative lifecycle "
            "and gate enforcement remain in orchestration/orchctl.py."
        ),
    }
    return doc


def generate_scale_fixture_json(document: dict[str, Any] | None = None) -> str:
    doc = document if document is not None else build_scale_fixture_document()
    return json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_scale_fixture(path: Path | str) -> Path:
    """Export the canonical scale fixture JSON to an explicit temp/caller path.

    ``path`` is required.  The repository's checked-in
    ``dashboard/tests/fixtures/scale-300.json`` is a read-only test asset:
    normal tests compare against :func:`generate_scale_fixture_json` and never
    write repository files through this helper.  Targets that resolve inside
    the repository raise ``ValueError`` before anything is created or written.
    """
    if path is None:
        raise ValueError(
            "write_scale_fixture requires an explicit temporary/caller export path"
        )
    target = Path(path)
    resolved = target.resolve()
    repo_root = REPO_ROOT.resolve()
    if resolved == repo_root or resolved.is_relative_to(repo_root):
        raise ValueError(
            "write_scale_fixture refuses to write inside the repository; "
            "pass an explicit temporary/caller export path"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(generate_scale_fixture_json(), encoding="utf-8")
    return target


def load_scale_fixture() -> dict[str, Any]:
    return json.loads((REPO_ROOT / SCALE_FIXTURE_REL).read_text(encoding="utf-8"))


__all__ = [
    "AGENT_PROFILES",
    "CANARY_NON_SES_SESSION",
    "CANARY_NON_SES_SOURCE",
    "CANARY_SES_SESSION",
    "CANARY_TOKEN",
    "DEFAULT_PROJECT_ID",
    "DEFAULT_TOKEN",
    "EngineInfo",
    "FIXTURE_CLOCK",
    "FixtureInfo",
    "LARGE_PROJECT_ID",
    "MIGRATED_MODEL_ID",
    "MODEL_ID",
    "PLUGIN_REL",
    "REPO_ROOT",
    "SCALE_FIXTURE_REL",
    "VARIANT_NAMES",
    "add_project",
    "build_healthy_root",
    "build_large_root",
    "build_scale_fixture_document",
    "build_twenty_projects_root",
    "build_variant_root",
    "copy_engine_prerequisites",
    "generate_scale_fixture_json",
    "load_engine_module",
    "load_scale_fixture",
    "write_scale_fixture",
]
