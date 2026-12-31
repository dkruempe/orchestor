#!/usr/bin/env python3
"""orchctl — deterministic state engine for the autonomous orchestration system.

The CLI owns `.autonomous/projects/<project-id>/state.json` and every derived Markdown view.
Only this tool mutates global orchestration state; agents write scoped input JSON files and
the orchestrator registers them through guarded commands. Standard library only.
"""
from __future__ import annotations

import argparse
import copy
import fcntl
import fnmatch
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 1
STAGES = [
    "DISCOVERY", "PLANNING", "PLAN_REVIEW", "PLAN_APPROVED", "EXECUTING",
    "FINAL_REVIEW", "REMEDIATION", "ACCEPTED", "BLOCKED",
]
TASK_STATUSES = ["PENDING", "IN_PROGRESS", "COMPLETED", "FAILED", "BLOCKED"]
WAVE_STATUSES = ["PENDING", "IN_PROGRESS", "ACCEPTED"]
SEVERITIES = ["Blocker", "High", "Mid", "Low"]
COMPLEXITIES = ["low", "medium", "high"]
RISKS = ["low", "medium", "high", "critical"]
VERDICTS = ["PASS", "FAIL"]
REVIEW_PHASES = ["planning", "execution", "final"]
REQUIRED_DISCOVERY_FIELDS = [
    "original_idea", "interpreted_objective", "functional_requirements",
    "non_functional_requirements", "user_stories", "assumptions", "open_questions",
    "resolved_questions", "constraints", "risks", "success_criteria", "out_of_scope",
]
REQUIRED_PLAN_FIELDS = ["planner", "summary", "architecture", "tasks", "waves", "quality_strategy", "risks"]
REQUIRED_REVIEW_FIELDS = ["reviewer", "dimension", "verdict", "summary", "findings"]
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
PROTECTED_OWNED_PATTERNS = [
    ".autonomous/**", ".opencode/**", ".git/**", "orchestration/**", "scripts/**",
    "opencode.json",
]
DISCOVERY_AREAS = [
    "functional_requirements", "non_functional_requirements", "intended_users",
    "user_journeys", "business_objectives", "expected_behavior", "edge_cases",
    "error_handling", "security_requirements", "performance_expectations", "scalability",
    "integration_requirements", "data_requirements", "infrastructure_requirements",
    "operational_requirements", "ux_ui_expectations", "accessibility", "maintainability",
    "testing_requirements", "deployment_lifecycle",
]
MODEL_ID_RE = re.compile(
    r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*(?:#[A-Za-z0-9._-]+)?$"
)
MODEL_COMPONENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
MODEL_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
PLUGIN_REL = ".opencode/plugins/model-lock.ts"
PLUGIN_TOKEN_REL = ".opencode/plugins/.runtime-token"
PLUGIN_MARKER = "MODEL_LOCK_PLUGIN_V1"
PLUGIN_VERSION = 1
EXPECTED_AGENT_COUNT = 29
FORBIDDEN_MODEL_CONFIG_KEYS = {
    "models", "allowed_models", "fallback_models", "model_fallbacks",
    "model_overrides", "default_model", "model",
}
FORBIDDEN_MODEL_AGENT_KEYS = {
    "model_role", "model", "models", "model_overrides", "fallback_model",
    "fallback_models", "allowed_models",
}
SNAPSHOT_IGNORE_DIRS = {
    ".git", ".autonomous", "node_modules", ".venv", "venv", "__pycache__", "target",
    "build", "dist", "out", "coverage", ".next", ".gradle", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".tox", ".nox",
}



class OrchError(Exception):
    """A guarded transition or validation failure. Exit code 2."""


# --------------------------------------------------------------------------- basics

def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_root() -> Path:
    # Repository-local by design: the CLI cannot be redirected to another root by a flag or env var.
    return Path(__file__).resolve().parents[1]


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise OrchError(f"file not found: {path}")
    except json.JSONDecodeError as exc:
        raise OrchError(f"invalid JSON in {path}: {exc}")


def write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


@contextmanager
def state_lock(root: Path, exclusive: bool = True):
    base = root / ".autonomous"
    base.mkdir(parents=True, exist_ok=True)
    lock_path = base / ".lock"
    with open(lock_path, "a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def slugify(text: str, limit: int = 32) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (slug or "project")[:limit].strip("-")


def project_path(root: Path, project_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", project_id or ""):
        raise OrchError("invalid project id")
    return root / ".autonomous" / "projects" / project_id


def list_project_ids(root: Path) -> list[str]:
    base = root / ".autonomous" / "projects"
    if not base.exists():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and (p / "state.json").exists())


def resolve_project(root: Path, explicit: str | None) -> str:
    pid = explicit or os.environ.get("ORCHESTRATION_PROJECT")
    if not pid:
        active = root / ".autonomous" / "ACTIVE_PROJECT"
        if active.exists():
            pid = active.read_text(encoding="utf-8").strip() or None
    ids = list_project_ids(root)
    if pid and pid in ids:
        return pid
    if explicit and explicit not in ids:
        raise OrchError(f"project not found: {explicit}")
    if len(ids) == 1:
        return ids[0]
    if not ids:
        raise OrchError("no orchestration project exists; run `orchctl init` first")
    raise OrchError(f"multiple projects exist ({', '.join(ids)}); pass --project")


def load_state(root: Path, pid: str) -> dict[str, Any]:
    path = project_path(root, pid) / "state.json"
    state = read_json(path)
    if state.get("schema_version") != SCHEMA_VERSION:
        raise OrchError(f"unsupported state schema version: {state.get('schema_version')}")
    return state


def load_config(root: Path) -> dict[str, Any]:
    return read_json(root / "orchestration" / "config.json")


def load_catalog(root: Path) -> dict[str, Any]:
    return read_json(root / "orchestration" / "agent-catalog.json")


def project_config(root: Path, state: dict[str, Any]) -> dict[str, Any]:
    snapshot = project_path(root, state["project_id"]) / "config.json"
    if snapshot.exists():
        try:
            return read_json(snapshot)
        except OrchError:
            pass
    return load_config(root)


def bind_orchestrator_session(state: dict[str, Any]) -> None:
    """Record the current OpenCode session as bound to this project for plugin lock lookup."""
    lock = (state.get("project") or {}).get("model_lock")
    if not isinstance(lock, dict):
        return
    sid = os.environ.get("OPENCODE_SESSION_ID", "")
    if not SESSION_ID_RE.fullmatch(sid):
        return
    sessions = lock.setdefault("orchestrator_sessions", [])
    if not isinstance(sessions, list):
        sessions = []
        lock["orchestrator_sessions"] = sessions
    if sid not in sessions:
        sessions.append(sid)
        if len(sessions) > 64:
            del sessions[: len(sessions) - 64]


def save_state(root: Path, state: dict[str, Any]) -> None:
    bind_orchestrator_session(state)
    pdir = project_path(root, state["project_id"])
    write_json_atomic(pdir / "state.json", state)
    render_all(root, state)


def record(state: dict[str, Any], event: str, **details: Any) -> None:
    state["updated_at"] = now()
    state["history"].append({"at": state["updated_at"], "event": event, "details": details})


def next_id(state: dict[str, Any], counter: str, prefix: str) -> str:
    state.setdefault("counters", {})
    state["counters"][counter] = int(state["counters"].get(counter, 0)) + 1
    return f"{prefix}-{state['counters'][counter]:03d}"


def blocking_severities(config: dict[str, Any]) -> set[str]:
    return set(config["quality"].get("blocking_severities", ["Blocker", "High", "Mid"]))


def is_secret_file_path(path: str) -> bool:
    rel = normalize_rel(path)
    name = rel.rsplit("/", 1)[-1]
    if name.endswith(".env.example"):
        return False
    lowered = rel.lower()
    return (name.startswith(".env") or ".env." in name or name.endswith(".env")
            or name.startswith(("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"))
            or name in (".netrc", ".npmrc", "secrets.yaml", "secrets.yml", "credentials.json")
            or "credentials.json" in lowered
            or "/.aws/credentials" in "/" + lowered
            or name.endswith((".pem", ".key", ".p12", ".pfx", ".p8", ".jks")))


def is_protected_file_path(path: str) -> bool:
    """True for control-plane paths and secret/env files (except .env.example)."""
    rel = normalize_rel(path)
    for protected in PROTECTED_OWNED_PATTERNS:
        if path_matches(rel, normalize_pattern(protected)):
            return True
    return is_secret_file_path(rel)


def validate_identifier(value: str, what: str) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise OrchError(f"{what} must match [A-Za-z0-9][A-Za-z0-9_-]{{0,63}}: {value!r}")
    return value


def normalize_rel(value: str, what: str = "path") -> str:
    if not isinstance(value, str) or not value.strip():
        raise OrchError(f"{what} must be a non-empty string")
    path = value.replace("\\", "/").strip()
    while path.startswith("./"):
        path = path[2:]
    if path.startswith("/") or re.match(r"^[A-Za-z]:/", path):
        raise OrchError(f"{what} must be repository-relative: {value}")
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise OrchError(f"{what} escapes the repository: {value}")
    return "/".join(parts)


def normalize_pattern(value: str, what: str = "owned path") -> str:
    raw = value.replace("\\", "/").strip()
    dir_hint = raw.endswith("/")
    pat = normalize_rel(value, what)
    if dir_hint and not pat.endswith("/**"):
        pat += "/**"
    return pat


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    out = "^"
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        elif pattern[i] == "[":
            end = pattern.find("]", i + 1)
            if end == -1:
                out += re.escape("[")
                i += 1
            else:
                body = pattern[i + 1:end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out += "[" + body + "]"
                i = end + 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(out + "$")


def path_matches(path: str, pattern: str) -> bool:
    return bool(glob_to_regex(pattern).match(normalize_rel(path)))


def static_prefix(pattern: str) -> str:
    match = re.search(r"[*?\[]", pattern)
    return pattern[:match.start()] if match else pattern


def is_concrete(pattern: str) -> bool:
    return not re.search(r"[*?\[]", pattern)


def patterns_overlap(a: str, b: str) -> bool:
    """Conservative overlap test for repository-relative glob patterns."""
    if is_concrete(a) and is_concrete(b):
        return a == b
    if is_concrete(a):
        return path_matches(a, b)
    if is_concrete(b):
        return path_matches(b, a)
    pa, pb = static_prefix(a), static_prefix(b)
    if pa == "" or pb == "":
        return True
    # Both patterns contain wildcards. Any shared character-level static prefix can overlap
    # (e.g. `src/a*.py` and `src/ab*.py` both match `src/ab.py`). Over-approximating overlap is
    # intentional: rejecting two tasks sequentially is safer than assigning concurrent writers.
    return pa.startswith(pb) or pb.startswith(pa)


def check_acyclic(nodes: list[str], deps: dict[str, list[str]], label: str) -> None:
    graph = {n: [d for d in deps.get(n, []) if d in nodes] for n in nodes}
    for node, values in graph.items():
        for dep in deps.get(node, []):
            if dep == node:
                raise OrchError(f"{label} {node} depends on itself")
            if dep not in nodes:
                raise OrchError(f"{label} {node} depends on unknown {label} {dep}")
    visiting: set[str] = set()
    visited: set[str] = set()
    order: list[str] = []

    def visit(node: str, trail: list[str]) -> None:
        if node in visited:
            return
        if node in visiting:
            cycle = " -> ".join(trail[trail.index(node):] + [node])
            raise OrchError(f"cycle in {label} dependencies: {cycle}")
        visiting.add(node)
        for dep in graph[node]:
            visit(dep, trail + [node])
        visiting.remove(node)
        visited.add(node)
        order.append(node)

    for node in nodes:
        visit(node, [])
    return None


def hash_file(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot_workspace(root: Path) -> dict[str, str]:
    """Hash workspace files and record symlinks (as SYMLINK:<target>), excluding state/heavy dirs."""
    files: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        kept_dirs = []
        for d in sorted(dirnames):
            if d in SNAPSHOT_IGNORE_DIRS:
                continue
            path = current / d
            if path.is_symlink():
                rel = path.relative_to(root).as_posix()
                try:
                    files[rel] = "SYMLINK:" + os.readlink(path)
                except OSError:
                    pass
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for name in sorted(filenames):
            if name.endswith((".pyc", ".pyo")):
                continue
            path = current / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                try:
                    files[rel] = "SYMLINK:" + os.readlink(path)
                except OSError:
                    continue
                continue
            if not path.is_file():
                continue
            try:
                files[rel] = hash_file(path)
            except OSError:
                continue
    return files


def is_regular_repo_file(root: Path, rel: str) -> bool:
    """True only for an existing regular file with no symlink component, resolving inside root."""
    rel = normalize_rel(rel)
    candidate = root / rel
    cur = root
    for part in rel.split("/"):
        cur = cur / part
        if cur.is_symlink():
            return False
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return candidate.is_file() and not candidate.is_symlink()


def baseline_file(pdir: Path, task_id: str, attempt: int) -> Path:
    return pdir / "BASELINES" / f"{task_id}-attempt-{attempt}.json"


def snapshot_meta_files(pdir: Path) -> dict[str, str]:
    """Hash orchestration evidence that must not change while a task executes."""
    files: dict[str, str] = {}
    candidates: list[Path] = []
    for pattern in ("REVIEWS/**/*.json", "PLANNING/**/*.json"):
        candidates.extend(pdir.glob(pattern))
    config = pdir / "config.json"
    if config.exists():
        candidates.append(config)
    for path in sorted(set(candidates)):
        if path.is_file() and not path.is_symlink():
            try:
                files[path.relative_to(pdir).as_posix()] = hash_file(path)
            except OSError:
                continue
    return files


def state_integrity_problem(baseline_state: dict[str, Any], current: dict[str, Any]) -> str | None:
    """Detect direct state/approval tampering during task execution.

    Only orchestrator events that are legitimate while a task is IN_PROGRESS are accepted, and
    approval changes may only append new REQUESTED items (never GRANTED/DENIED).
    """
    b_hist = baseline_state.get("history", [])
    c_hist = current.get("history", [])
    if c_hist[:len(b_hist)] != b_hist:
        return "state.json history was rewritten or truncated during the task"
    new_events = c_hist[len(b_hist):]
    safe_events: dict[str, set[str]] = {
        "task_session_recorded": {"tasks", "project", "history", "updated_at", "counters"},
        "model_delegation_checked": {"tasks", "project", "history", "updated_at", "counters"},
        "model_runtime_recorded": {"tasks", "project", "history", "updated_at", "counters"},
        "model_runtime_violation": {"tasks", "project", "history", "updated_at", "counters"},
        "model_violation_resolved": {"project", "history", "updated_at", "counters"},
        "session_bound": {"project", "history", "updated_at", "counters"},
        "decision_recorded": {"decisions", "history", "updated_at", "counters"},
        "failure_recorded": {"failures", "history", "updated_at", "counters"},
        "blocked": {"blockers", "stage", "blocked_from", "history", "updated_at", "counters"},
        "unblocked": {"blockers", "stage", "history", "updated_at"},
        "approval_requested": {"approvals", "history", "updated_at", "counters"},
    }
    if not new_events:
        if current != baseline_state:
            return "state.json changed without a corresponding orchctl history event"
        return None
    allowed_keys: set[str] = {"history", "updated_at"}
    approval_requests = 0
    # Only orchestrator_sessions binding may change inside project.model_lock during a task.
    b_proj = copy.deepcopy(baseline_state.get("project"))
    c_proj = copy.deepcopy(current.get("project"))
    if b_proj != c_proj:
        def _strip_runtime(proj: Any) -> Any:
            if isinstance(proj, dict) and isinstance(proj.get("model_lock"), dict):
                proj["model_lock"].pop("orchestrator_sessions", None)
                proj["model_lock"].pop("runtime_observations", None)
                proj["model_lock"].pop("delegation_checks", None)
                proj["model_lock"].pop("violations", None)
            return proj
        if _strip_runtime(b_proj) != _strip_runtime(c_proj):
            return "project model lock/config changed during task execution without authorization"
        allowed_keys.add("project")
    for event in new_events:
        name = event.get("event", "")
        if name not in safe_events:
            return f"unexpected state transition during task execution: {name or 'unknown'}"
        allowed_keys |= safe_events[name]
        if name == "approval_requested":
            approval_requests += 1

    # Model-lock events must correspond exactly to newly appended structured records.
    b_lock = baseline_state.get("project", {}).get("model_lock", {}) if isinstance(baseline_state.get("project"), dict) else {}
    c_lock = current.get("project", {}).get("model_lock", {}) if isinstance(current.get("project"), dict) else {}
    resolved_events: dict[str, dict[str, Any]] = {}
    for event in new_events:
        if event.get("event") == "model_violation_resolved":
            d = event.get("details", {}) if isinstance(event.get("details"), dict) else {}
            vid = d.get("violation")
            if not isinstance(vid, str) or vid in resolved_events:
                return "model_violation_resolved event missing or duplicate violation id"
            resolved_events[vid] = d
    for list_key in ("runtime_observations", "violations", "delegation_checks"):
        b_list = b_lock.get(list_key, []) if isinstance(b_lock, dict) else []
        c_list = c_lock.get(list_key, []) if isinstance(c_lock, dict) else []
        if not isinstance(b_list, list) or not isinstance(c_list, list):
            return f"model lock {list_key} malformed during task execution"
        if len(c_list) < len(b_list):
            return f"existing model lock {list_key} entries were removed during task execution"
        if list_key == "delegation_checks":
            for old_item, new_item in zip(b_list, c_list):
                if not isinstance(old_item, dict) or not isinstance(new_item, dict):
                    if old_item != new_item:
                        return "existing model lock delegation_checks were modified during task execution"
                    continue
                mutable = {"verification_level", "runtime_model_id", "verified_at"}
                old_fixed = {k: v for k, v in old_item.items() if k not in mutable}
                new_fixed = {k: v for k, v in new_item.items() if k not in mutable}
                if old_fixed != new_fixed:
                    return "existing model lock delegation_checks were modified during task execution"
                if old_item != new_item:
                    if (new_item.get("verification_level") != "VERIFIED"
                            or new_item.get("runtime_model_id") != c_lock.get("model_id")
                            or old_item.get("verification_level") not in ("CONFIGURATION_VERIFIED", "VERIFIED")):
                        return "delegation check may only be upgraded to VERIFIED by runtime observation"
        elif list_key == "violations":
            for old_item, new_item in zip(b_list, c_list):
                if not isinstance(old_item, dict) or not isinstance(new_item, dict):
                    if old_item != new_item:
                        return "existing model lock violations were modified during task execution"
                    continue
                mutable = {"status", "resolution", "evidence", "resolved_at"}
                old_fixed = {k: v for k, v in old_item.items() if k not in mutable}
                new_fixed = {k: v for k, v in new_item.items() if k not in mutable}
                if old_fixed != new_fixed:
                    return "existing model lock violations were modified during task execution"
                if old_item != new_item:
                    vid = old_item.get("id")
                    details = resolved_events.get(str(vid))
                    if (old_item.get("status") != "OPEN" or new_item.get("status") != "RESOLVED"
                            or details is None
                            or new_item.get("resolution") != details.get("resolution")
                            or new_item.get("evidence") != details.get("evidence")):
                        return "model violation may only transition OPEN->RESOLVED with a matching model_violation_resolved event"
        elif c_list[:len(b_list)] != b_list:
            return f"existing model lock {list_key} entries were modified during task execution"
    def _new_items(key: str) -> list[dict[str, Any]]:
        b_list = b_lock.get(key, []) if isinstance(b_lock, dict) else []
        c_list = c_lock.get(key, []) if isinstance(c_lock, dict) else []
        return [x for x in c_list[len(b_list):] if isinstance(x, dict)]
    new_obs = _new_items("runtime_observations")
    new_viol = _new_items("violations")
    new_checks = _new_items("delegation_checks")
    obs_by_id = {o.get("id"): o for o in new_obs}
    viol_by_id = {v.get("id"): v for v in new_viol}
    chk_by_id = {c.get("id"): c for c in new_checks}
    covered_obs: set[str] = set()
    covered_checks: set[str] = set()
    covered_viol: set[str] = set()
    for event in new_events:
        name = event.get("event", "")
        d = event.get("details", {}) if isinstance(event.get("details"), dict) else {}
        if name == "model_runtime_recorded":
            obs = obs_by_id.get(d.get("observation"))
            if not obs or obs.get("matched") is not True:
                return "model_runtime_recorded event has no matching matched observation"
            if (obs.get("model_id") != d.get("model_id") or obs.get("agent") != d.get("agent")
                    or obs.get("session_id") != d.get("session") or obs.get("kind") != d.get("kind")
                    or obs.get("lock_version") != c_lock.get("version")
                    or obs.get("model_id") != c_lock.get("model_id")):
                return "model_runtime_recorded event disagrees with observation entry"
            covered_obs.add(str(obs.get("id")))
        elif name == "model_runtime_violation":
            viol = viol_by_id.get(d.get("violation"))
            resolved_later = viol is not None and str(viol.get("id")) in resolved_events
            if not viol or (viol.get("status") != "OPEN" and not (viol.get("status") == "RESOLVED" and resolved_later)):
                return "model_runtime_violation event has no matching open/resolved-this-task violation"
            if (viol.get("expected_model_id") != d.get("expected") or viol.get("actual_model_id") != d.get("actual")
                    or viol.get("agent") != d.get("agent") or viol.get("session_id") != d.get("session")
                    or viol.get("task_id") != d.get("task") or viol.get("kind") != d.get("kind")):
                return "model_runtime_violation event disagrees with violation entry"
            covered_viol.add(str(viol.get("id")))
            for obs in new_obs:
                if obs.get("violation_id") == viol.get("id"):
                    covered_obs.add(str(obs.get("id")))
        elif name == "model_delegation_checked":
            chk = chk_by_id.get(d.get("check"))
            if not chk:
                return "model_delegation_checked event has no matching delegation check"
            level_ok = chk.get("verification_level") == d.get("level") or (
                d.get("level") == "CONFIGURATION_VERIFIED" and chk.get("verification_level") == "VERIFIED"
            )
            if (chk.get("agent") != d.get("agent") or chk.get("task_id") != d.get("task")
                    or chk.get("stage") != d.get("stage") or not level_ok
                    or chk.get("result") != d.get("result") or chk.get("lock_version") != c_lock.get("version")):
                return "model_delegation_checked event disagrees with delegation check entry"
            covered_checks.add(str(chk.get("id")))
        elif name == "model_violation_resolved":
            vid = d.get("violation")
            all_viol = next(
                (v for v in c_lock.get("violations", []) if isinstance(v, dict) and v.get("id") == vid), None
            ) if isinstance(c_lock, dict) else None
            if not all_viol or all_viol.get("status") != "RESOLVED":
                return "model_violation_resolved event has no matching RESOLVED violation"
            if (all_viol.get("resolution") != d.get("resolution")
                    or all_viol.get("evidence") != d.get("evidence")):
                return "model_violation_resolved event disagrees with violation resolution/evidence"
    if covered_obs != set(obs_by_id):
        return "runtime observations were added during task execution without matching model_runtime_recorded/violation events"
    if covered_viol != set(viol_by_id):
        return "model violations were added during task execution without matching model_runtime_violation events"
    if covered_checks != set(chk_by_id):
        return "delegation checks were added during task execution without matching model_delegation_checked events"
    # Approvals may only grow by new REQUESTED entries; existing entries must stay identical.
    b_appr = baseline_state.get("approvals", [])
    c_appr = current.get("approvals", [])
    if c_appr != b_appr:
        if c_appr[:len(b_appr)] != b_appr:
            return "existing approval records were modified during task execution"
        added = c_appr[len(b_appr):]
        if approval_requests < len(added):
            return "approval records changed without matching approval_requested events"
        for item in added:
            if not isinstance(item, dict) or item.get("status") != "REQUESTED":
                return "approval status may not be granted/denied during task execution"
    changed = {key for key in set(baseline_state) | set(current) if baseline_state.get(key) != current.get(key)}
    unexpected = sorted(changed - allowed_keys)
    if unexpected:
        return "state.json fields changed without a matching orchctl event: " + ", ".join(unexpected)
    return None


def create_baseline(root: Path, pdir: Path, task: dict[str, Any], state: dict[str, Any]) -> Path:
    path = baseline_file(pdir, task["id"], task["attempts"])
    state_copy = pdir / "BASELINES" / f"{task['id']}-attempt-{task['attempts']}-state.json"
    write_json_atomic(state_copy, state)
    write_json_atomic(path, {
        "task_id": task["id"], "attempt": task["attempts"], "created_at": now(),
        "files": snapshot_workspace(root),
        "meta_files": snapshot_meta_files(pdir),
        "state_file": state_copy.name,
        "state_file_sha256": hash_file(state_copy),
        "state_history_len": len(state.get("history", [])),
    })
    return path


def compute_actual_changes(root: Path, baseline: dict[str, Any]) -> list[str]:
    before = baseline.get("files", {})
    after = snapshot_workspace(root)
    changed: list[str] = []
    for path in sorted(set(before) | set(after)):
        if before.get(path) != after.get(path):
            changed.append(path)
    return changed


def windows_overlap(start_a: str | None, end_a: str | None, start_b: str | None, end_b: str | None) -> bool:
    if not start_a or not start_b:
        return False
    end_a = end_a or "9999-12-31T23:59:59+00:00"
    end_b = end_b or "9999-12-31T23:59:59+00:00"
    return start_a <= end_b and start_b <= end_a


def locate_input(root: Path, pdir: Path, arg: str) -> Path:
    candidate = Path(arg)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (root / candidate).resolve()
        if not resolved.exists():
            alt = (pdir / candidate).resolve()
            if alt.exists():
                resolved = alt
    try:
        resolved.relative_to(root)
    except ValueError:
        raise OrchError(f"input path must stay inside the repository: {arg}")
    if not resolved.exists():
        raise OrchError(f"input file not found: {arg}")
    return resolved


def rel_to_root(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def require_under(path: Path, base: Path, what: str) -> None:
    try:
        path.resolve().relative_to(base.resolve())
    except ValueError:
        raise OrchError(f"{what} must be inside {base}")


# --------------------------------------------------------------------------- model lock

def canonical_model_id(provider_id: str, model: str, variant: str | None = None) -> str:
    if not isinstance(provider_id, str) or not MODEL_COMPONENT_RE.fullmatch(provider_id):
        raise OrchError(f"invalid model provider: {provider_id!r}")
    if not isinstance(model, str) or not MODEL_SEGMENT_RE.fullmatch(model):
        raise OrchError(f"invalid model identifier: {model!r}")
    var = (variant or "default").strip() or "default"
    if not MODEL_COMPONENT_RE.fullmatch(var):
        raise OrchError(f"invalid model variant: {variant!r}")
    return f"{provider_id}/{model}#{var}"


def parse_model_id(value: Any, what: str = "model") -> dict[str, str]:
    if not isinstance(value, str) or not MODEL_ID_RE.fullmatch(value.strip()):
        raise OrchError(f"invalid model reference for {what}: {value!r}")
    raw = value.strip()
    base, _, variant = raw.partition("#")
    provider, model = base.split("/", 1)
    canonical = canonical_model_id(provider, model, variant or "default")
    if canonical != raw and not (variant == "" and canonical == raw + "#default"):
        raise OrchError(f"invalid model reference for {what}: {value!r}")
    return {"model_id": canonical, "provider_id": provider, "model": model,
            "variant": variant or "default"}


def detect_opencode_version(root: Path) -> str | None:
    if not shutil.which("opencode"):
        return None
    try:
        proc = subprocess.run(["opencode", "--version"], cwd=root, text=True,
                              capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return lines[0] if lines else None


def available_model_ids(root: Path) -> set[str] | None:
    if not shutil.which("opencode"):
        return None
    try:
        proc = subprocess.run(["opencode", "models"], cwd=root, text=True,
                              capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return {line.strip() for line in proc.stdout.splitlines() if line.strip()}


def session_model_via_api(root: Path, session_id: str) -> dict[str, Any]:
    if not isinstance(session_id, str) or not SESSION_ID_RE.fullmatch(session_id):
        raise OrchError(f"invalid OpenCode session id: {session_id!r}")
    if not shutil.which("opencode"):
        raise OrchError("cannot resolve effective model: opencode CLI is not available on PATH")
    try:
        proc = subprocess.run(
            ["opencode", "api", "GET", f"/api/session/{session_id}"],
            cwd=root, text=True, capture_output=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OrchError(f"cannot resolve effective model from OpenCode session API: {exc}")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise OrchError("cannot resolve effective model from OpenCode session API (session "
                        f"{session_id}): {detail[-1][:200] if detail else 'unknown error'}")
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise OrchError(f"OpenCode session API returned invalid JSON: {exc}")
    data = payload.get("data") if isinstance(payload, dict) else None
    model = data.get("model") if isinstance(data, dict) else None
    if not isinstance(model, dict):
        raise OrchError(f"OpenCode session API response has no model for session {session_id}")
    parsed = parse_model_id(
        canonical_model_id(model.get("providerID"), model.get("id"), model.get("variant")),
        "OpenCode session model",
    )
    return {**parsed, "source": "opencode-session-api", "source_session_id": session_id}


def resolve_runtime_model(root: Path, session_id: str | None = None,
                          require: bool = True) -> tuple[dict[str, Any] | None, str | None]:
    sid = session_id or os.environ.get("OPENCODE_SESSION_ID", "")
    if not sid:
        message = ("cannot resolve effective model: OPENCODE_SESSION_ID is not set; start the "
                   "project inside an active OpenCode session (no config/role/env fallback exists)")
        if require:
            raise OrchError(message)
        return None, message
    try:
        return session_model_via_api(root, sid), None
    except OrchError as exc:
        if require:
            raise
        return None, str(exc)


def redact_sessions(value: Any) -> str:
    text = str(value)
    return re.sub(r"ses_[A-Za-z0-9_-]+", "ses_<redacted>", text)


def read_plugin_token(root: Path) -> str | None:
    path = root / PLUGIN_TOKEN_REL
    if path.is_symlink() or not path.is_file():
        return None
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value if re.fullmatch(r"[0-9a-f]{64}", value) else None


def ensure_plugin_token(root: Path) -> tuple[str, str]:
    path = root / PLUGIN_TOKEN_REL
    existing = read_plugin_token(root)
    if existing is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = secrets.token_hex(32)
        write_text_atomic(path, existing + "\n")
        os.chmod(path, 0o600)
    else:
        if (path.stat().st_mode & 0o077) != 0:
            raise OrchError(f"{PLUGIN_TOKEN_REL} permissions must be 0600 (no group/other access)")
    if (path.stat().st_mode & 0o077) != 0:
        raise OrchError(f"{PLUGIN_TOKEN_REL} permissions must be 0600 (no group/other access)")
    return existing, hash_file(path)


def inspect_model_configuration(root: Path, lock_model_id: str | None,
                               project_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    errors: list[str] = []
    agent_issues: dict[str, list[str]] = {}
    configured_agents = 0
    plugin_sha256: str | None = None
    plugin_ok = False

    def check_config(cfg: Any, label: str) -> None:
        if not isinstance(cfg, dict):
            errors.append(f"{label} is not a JSON object")
            return
        for key in sorted(FORBIDDEN_MODEL_CONFIG_KEYS):
            if key in cfg:
                errors.append(f"{label} contains forbidden role/fallback model key: {key}")
        policy = cfg.get("model_policy")
        if not isinstance(policy, dict):
            errors.append(f"{label} missing model_policy object")
            return
        if policy.get("mode") != "project_lock":
            errors.append(f"{label} model_policy.mode must be 'project_lock'")
        if policy.get("runtime_enforcement") != "local_plugin":
            errors.append(f"{label} model_policy.runtime_enforcement must be 'local_plugin'")
        if policy.get("any_fallback") is not False:
            errors.append(f"{label} model_policy.any_fallback must be false")
        if policy.get("plugin_path") not in (None, PLUGIN_REL):
            errors.append(f"{label} model_policy.plugin_path must be {PLUGIN_REL}")
        if policy.get("plugin_version") not in (None, PLUGIN_VERSION):
            errors.append(f"{label} model_policy.plugin_version must be {PLUGIN_VERSION}")

    try:
        root_cfg = load_config(root)
    except OrchError as exc:
        root_cfg = None
        errors.append(f"orchestration/config.json unreadable: {exc}")
    if root_cfg is not None:
        check_config(root_cfg, "orchestration/config.json")
    if project_cfg is not None and project_cfg != root_cfg:
        check_config(project_cfg, "project config snapshot")

    try:
        catalog = load_catalog(root)
    except OrchError as exc:
        catalog = None
        errors.append(f"orchestration/agent-catalog.json unreadable: {exc}")
    agents: dict[str, Any] = {}
    if isinstance(catalog, dict):
        if any(k in catalog for k in FORBIDDEN_MODEL_AGENT_KEYS):
            errors.append("orchestration/agent-catalog.json contains forbidden model selection keys")
        agents = catalog.get("agents") if isinstance(catalog.get("agents"), dict) else {}
        if not agents:
            errors.append("orchestration/agent-catalog.json has no agents")
        elif len(agents) != EXPECTED_AGENT_COUNT:
            errors.append(
                f"orchestration/agent-catalog.json must contain exactly {EXPECTED_AGENT_COUNT} agents; found {len(agents)}"
            )
    configured_agents = len(agents)
    agents_dir = root / ".opencode" / "agents"
    for aid, meta in agents.items():
        issues: list[str] = []
        if not isinstance(meta, dict):
            issues.append("catalog entry is not an object")
        else:
            for key in sorted(FORBIDDEN_MODEL_AGENT_KEYS):
                if key in meta:
                    issues.append(f"catalog contains forbidden key {key}")
        path = agents_dir / f"{aid}.md"
        if path.is_symlink() or not path.is_file():
            issues.append("agent definition missing or not a regular file")
        else:
            text = path.read_text(encoding="utf-8")
            parts = text.split("---", 2)
            if len(parts) < 3:
                issues.append("agent definition lacks YAML frontmatter")
            else:
                fm = parts[1]
                if re.search(r"(?m)^\s*[\"']?(?:model|model_role|models|model_overrides|fallback_model|"
                             r"fallback_models|allowed_models)[\"']?\s*:", fm):
                    issues.append("agent frontmatter declares a model override")
        if issues:
            agent_issues[aid] = issues
            errors.append(f"agent {aid}: " + "; ".join(issues))
    if agents_dir.is_symlink():
        errors.append("agent definitions directory may not be a symlink")
    elif agents_dir.is_dir():
        for path in sorted(agents_dir.rglob("*.md")):
            if path.stem in agents and path.parent == agents_dir:
                continue
            if path.is_symlink():
                errors.append(f"unlisted agent definition is a symlink: {path.relative_to(root)}")
                continue
            errors.append(f"unlisted agent definition outside catalog inventory: {path.relative_to(root)}")

    plugin_path = root / PLUGIN_REL
    if plugin_path.is_symlink() or not plugin_path.is_file():
        errors.append(f"model runtime plugin missing or not a regular file: {PLUGIN_REL}")
    else:
        try:
            content = plugin_path.read_text(encoding="utf-8")
            plugin_sha256 = hash_file(plugin_path)
            if PLUGIN_MARKER not in content:
                errors.append(f"model runtime plugin missing required marker {PLUGIN_MARKER}")
            elif PLUGIN_VERSION < 1:
                errors.append("invalid model plugin version")
            else:
                plugin_ok = True
        except OSError as exc:
            errors.append(f"model runtime plugin unreadable: {exc}")

    opencode_cfg_path = root / "opencode.json"
    if opencode_cfg_path.is_symlink() or not opencode_cfg_path.is_file():
        errors.append("opencode.json missing, not a regular file, or a symlink")
    else:
        try:
            ocfg = read_json(opencode_cfg_path)
        except OrchError as exc:
            ocfg = None
            errors.append(f"opencode.json unreadable: {exc}")
        if isinstance(ocfg, dict):
            candidates: list[tuple[str, Any]] = [("model", ocfg.get("model")),
                                                 ("small_model", ocfg.get("small_model"))]
            agent_cfg = ocfg.get("agent")
            if isinstance(agent_cfg, dict):
                for name, entry in agent_cfg.items():
                    if isinstance(entry, dict) and "model" in entry:
                        candidates.append((f"agent.{name}.model", entry.get("model")))
            for label, value in candidates:
                if value in (None, ""):
                    continue
                try:
                    parsed = parse_model_id(value, f"opencode.json {label}")
                except OrchError as exc:
                    errors.append(str(exc))
                    continue
                if lock_model_id and parsed["model_id"] != lock_model_id:
                    errors.append(
                        f"opencode.json {label} {parsed['model_id']} differs from project model lock {lock_model_id}"
                    )

    return {
        "errors": errors,
        "configured_agents": configured_agents,
        "consistent_agents": configured_agents - len(agent_issues),
        "agent_issues": agent_issues,
        "plugin_sha256": plugin_sha256,
        "plugin_ok": plugin_ok,
    }


def model_lock_integrity_errors(state: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    project = state.get("project")
    lock = project.get("model_lock") if isinstance(project, dict) else None
    if not isinstance(lock, dict):
        return ["project.model_lock missing in canonical state"]
    required = ("model_id", "provider_id", "model", "variant", "version", "created_at",
                "source", "plugin_sha256", "plugin_token_sha256", "migrations", "delegation_checks",
                "runtime_observations", "violations")
    missing = [k for k in required if k not in lock]
    if missing:
        errors.append("project.model_lock missing fields: " + ", ".join(missing))
    try:
        parsed = parse_model_id(lock.get("model_id"), "model_lock.model_id")
        if (parsed["provider_id"] != lock.get("provider_id")
                or parsed["model"] != lock.get("model")
                or parsed["variant"] != lock.get("variant")):
            errors.append("model_lock components disagree with canonical model_id")
    except OrchError as exc:
        errors.append(str(exc))
    version = lock.get("version")
    migrations = lock.get("migrations") if isinstance(lock.get("migrations"), list) else []
    if not isinstance(version, int) or version < 1:
        errors.append("model_lock.version must be a positive integer")
    elif version != 1 + len(migrations):
        errors.append("model_lock.version must equal 1 + number of migrations")
    for key in ("delegation_checks", "runtime_observations", "violations"):
        if not isinstance(lock.get(key), list):
            errors.append(f"model_lock.{key} must be a list")
    plugin_sha = lock.get("plugin_sha256")
    if not isinstance(plugin_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", plugin_sha):
        errors.append("model_lock.plugin_sha256 missing or invalid")
    token_sha = lock.get("plugin_token_sha256")
    if not isinstance(token_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", token_sha):
        errors.append("model_lock.plugin_token_sha256 missing or invalid")
    history = state.get("history", [])
    created_events = [e for e in history if isinstance(e, dict) and e.get("event") == "model_lock_created"]
    if len(created_events) != 1:
        errors.append("history must contain exactly one model_lock_created event")
        initial_model = None
    else:
        details = created_events[0].get("details", {})
        initial_model = details.get("model_id")
        if details.get("version") != 1:
            errors.append("model_lock_created event version must be 1")
        if details.get("created_at") != lock.get("created_at"):
            errors.append("model_lock_created event created_at mismatch")
        if details.get("source") != lock.get("source"):
            errors.append("model_lock_created event source mismatch")
        if details.get("plugin_sha256") != plugin_sha:
            errors.append("model_lock_created event plugin_sha256 mismatch")
        if details.get("plugin_token_sha256") != token_sha:
            errors.append("model_lock_created event plugin_token_sha256 mismatch")
        if details.get("source_session_id") != lock.get("source_session_id"):
            errors.append("model_lock_created source_session_id mismatch")
    current_model = initial_model
    if migrations and initial_model is None:
        errors.append("model_lock_created event lacks initial model_id")
    approvals = {a.get("id"): a for a in state.get("approvals", []) if isinstance(a, dict)}
    decisions = {d.get("id") for d in state.get("decisions", []) if isinstance(d, dict)}
    # Validate observation/check/violation records and their consistency with the current lock.
    seen_obs_ids: set[str] = set()
    for obs in lock.get("runtime_observations", []) if isinstance(lock.get("runtime_observations"), list) else []:
        if not isinstance(obs, dict):
            errors.append("model_lock.runtime_observations contains non-object entry")
            continue
        oid = obs.get("id")
        if not isinstance(oid, str) or oid in seen_obs_ids:
            errors.append("runtime observation id missing or duplicate")
        seen_obs_ids.add(str(oid))
        for key in ("lock_version", "session_id", "agent", "kind", "model_id", "matched", "source"):
            if key not in obs:
                errors.append(f"runtime observation {oid} missing {key}")
        if obs.get("kind") not in ("primary", "compaction", "generate"):
            errors.append(f"runtime observation {oid} has invalid kind")
        try:
            parse_model_id(obs.get("model_id"), f"runtime observation {oid} model_id")
        except OrchError as exc:
            errors.append(str(exc))
        if not isinstance(obs.get("matched"), bool):
            errors.append(f"runtime observation {oid} matched must be boolean")
        elif obs.get("lock_version") == version:
            if obs.get("matched") is True and obs.get("model_id") != lock.get("model_id"):
                errors.append(f"runtime observation {oid} marked matched=true but model_id differs from lock")
            elif obs.get("matched") is False and obs.get("model_id") == lock.get("model_id"):
                errors.append(f"runtime observation {oid} marked matched=false but model_id equals lock")
    seen_violation_ids: set[str] = set()
    for v in lock.get("violations", []) if isinstance(lock.get("violations"), list) else []:
        if not isinstance(v, dict):
            errors.append("model_lock.violations contains non-object entry")
            continue
        vid = v.get("id")
        if not isinstance(vid, str) or vid in seen_violation_ids:
            errors.append("model violation id missing or duplicate")
        seen_violation_ids.add(str(vid))
        for key in ("expected_model_id", "actual_model_id", "agent", "status", "remediation"):
            if key not in v:
                errors.append(f"model violation {vid} missing {key}")
        if v.get("status") not in ("OPEN", "RESOLVED", "SUPERSEDED"):
            errors.append(f"model violation {vid} has invalid status")
        if v.get("expected_model_id") != lock.get("model_id") and v.get("status") == "OPEN":
            errors.append(f"open model violation {vid} expected_model_id differs from current lock")
    seen_check_ids: set[str] = set()
    for chk in lock.get("delegation_checks", []) if isinstance(lock.get("delegation_checks"), list) else []:
        if not isinstance(chk, dict):
            errors.append("model_lock.delegation_checks contains non-object entry")
            continue
        cid = chk.get("id")
        if not isinstance(cid, str) or cid in seen_check_ids:
            errors.append("delegation check id missing or duplicate")
        seen_check_ids.add(str(cid))
        if chk.get("verification_level") not in ("VERIFIED", "CONFIGURATION_VERIFIED", "UNVERIFIED", "MISMATCH"):
            errors.append(f"delegation check {cid} has invalid verification_level")
        if chk.get("result") not in ("MATCH", "MISMATCH"):
            errors.append(f"delegation check {cid} has invalid result")
    consumed_approvals: set[str] = set()
    for index, mig in enumerate(migrations, start=1):
        if not isinstance(mig, dict):
            errors.append(f"model_lock.migrations[{index - 1}] is not an object")
            break
        try:
            to_parsed = parse_model_id(mig.get("to_model_id"), "migration to_model_id")
        except OrchError as exc:
            errors.append(str(exc))
            break
        if mig.get("version") != index + 1:
            errors.append(f"migration {index} version mismatch")
        if current_model is not None and mig.get("from_model_id") != current_model:
            errors.append(f"migration {index} from_model_id breaks model history chain")
        if mig.get("to_model_id") != to_parsed["model_id"]:
            errors.append(f"migration {index} to_model_id is not canonical")
        approval_id = mig.get("approval_id")
        if approval_id in consumed_approvals:
            errors.append(f"migration {index} reuses approval {approval_id}")
        consumed_approvals.add(str(approval_id))
        appr = approvals.get(approval_id)
        if not isinstance(appr, dict) or appr.get("status") != "GRANTED":
            errors.append(f"migration {index} references missing/non-GRANTED approval")
        else:
            if appr.get("action") != "model_migration":
                errors.append(f"migration {index} approval action is not model_migration")
            if appr.get("new_model") != mig.get("to_model_id"):
                errors.append(f"migration {index} approval new_model mismatch")
            if appr.get("granted_by") != mig.get("authorized_by"):
                errors.append(f"migration {index} authorized_by mismatch")
            if appr.get("consumed_by_migration") != mig.get("version"):
                errors.append(f"migration {index} approval is not marked consumed for this version")
        if mig.get("adr_id") not in decisions:
            errors.append(f"migration {index} ADR is not registered in state decisions")
        hist = [e for e in history if isinstance(e, dict) and e.get("event") == "model_migrated"
                and e.get("details", {}).get("version") == index + 1]
        if len(hist) != 1:
            errors.append(f"migration {index} lacks exactly one model_migrated history event")
        else:
            hd = hist[0].get("details", {})
            if hd.get("model_id") != mig.get("to_model_id") or hd.get("previous_model_id") != mig.get("from_model_id"):
                errors.append(f"migration {index} history event model mismatch")
            if hd.get("approval_id") != mig.get("approval_id") or hd.get("at") != mig.get("at"):
                errors.append(f"migration {index} history event authorization/time mismatch")
        current_model = mig.get("to_model_id")
    if initial_model is not None and current_model != lock.get("model_id"):
        errors.append("model lock history chain does not end at current model_id")
    return errors


def model_consistency_summary(root: Path, state: dict[str, Any],
                              config: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = config or project_config(root, state)
    project = state.get("project")
    lock = project.get("model_lock") if isinstance(project, dict) else None
    lock_errors = model_lock_integrity_errors(state)
    lock_model_id = lock.get("model_id") if isinstance(lock, dict) else None
    insp = inspect_model_configuration(root, lock_model_id, cfg)
    errors = list(lock_errors) + list(insp.get("errors", []))
    plugin_sha = insp.get("plugin_sha256")
    if isinstance(lock, dict) and plugin_sha and lock.get("plugin_sha256") != plugin_sha:
        errors.append(
            "plugin content hash mismatch: .opencode/plugins/model-lock.ts changed after project init"
        )
    token_sha = None
    token_file = root / PLUGIN_TOKEN_REL
    if token_file.is_file() and not token_file.is_symlink():
        try:
            if (token_file.stat().st_mode & 0o077) != 0:
                errors.append(f"plugin channel token {PLUGIN_TOKEN_REL} permissions must be 0600")
            token_sha = hash_file(token_file)
        except OSError:
            token_sha = None
    if isinstance(lock, dict) and lock.get("plugin_token_sha256") != token_sha:
        errors.append("plugin channel token missing or hash drifted from project lock")
    version = lock.get("version", 1) if isinstance(lock, dict) else 1
    checks = lock.get("delegation_checks", []) if isinstance(lock, dict) and isinstance(lock.get("delegation_checks"), list) else []
    observations = lock.get("runtime_observations", []) if isinstance(lock, dict) and isinstance(lock.get("runtime_observations"), list) else []
    violations = lock.get("violations", []) if isinstance(lock, dict) and isinstance(lock.get("violations"), list) else []
    current_checks = [c for c in checks if isinstance(c, dict) and (c.get("lock_version") in (None, version))]
    current_obs = [o for o in observations if isinstance(o, dict) and (o.get("lock_version") in (None, version))]
    open_violations = [v for v in violations if isinstance(v, dict) and v.get("status") == "OPEN"]
    mismatch_obs = [o for o in current_obs if o.get("matched") is False]
    matched_obs = [o for o in current_obs if o.get("matched") is True]
    tasks_current = [
        t for t in state.get("tasks", {}).values()
        if isinstance(t, dict) and t.get("status") != "PENDING" and t.get("model_lock_version") == version
    ]
    tasks_without_sessions = [t for t in tasks_current if not t.get("session_id")]
    tasks_with_sessions = [t for t in tasks_current if t.get("session_id")]
    verified_tasks = 0
    for task in tasks_with_sessions:
        if any(o.get("session_id") == task.get("session_id") and o.get("agent") == task.get("agent")
               and o.get("kind") == "primary" and o.get("matched") is True
               and o.get("model_id") == lock_model_id
               and o.get("lock_version") in (None, version) for o in observations if isinstance(o, dict)):
            verified_tasks += 1
    reviews_with_sessions = [
        r for r in state.get("reviews", [])
        if isinstance(r, dict) and r.get("session_id") and r.get("model_lock_version") == version
    ]
    verified_reviews = 0
    for review in reviews_with_sessions:
        if any(o.get("session_id") == review.get("session_id") and o.get("agent") == review.get("reviewer")
               and o.get("kind") == "primary" and o.get("matched") is True
               and o.get("model_id") == lock_model_id
               and o.get("lock_version") in (None, version) for o in observations if isinstance(o, dict)):
            verified_reviews += 1
    if (not tasks_current and not reviews_with_sessions) or not matched_obs:
        coverage = "UNAVAILABLE"
    elif (not tasks_without_sessions and verified_tasks == len(tasks_with_sessions)
          and verified_reviews == len(reviews_with_sessions)):
        coverage = "COMPLETE"
    else:
        coverage = "PARTIAL"
    verified_delegations = sum(
        1 for c in current_checks
        if c.get("verification_level") == "VERIFIED" and c.get("result") == "MATCH"
    )
    mismatches = len(open_violations)
    if open_violations:
        overall = "MISMATCH"
        ok = False
    elif errors:
        overall = "CONFIGURATION_INCONSISTENT"
        ok = False
    elif coverage == "COMPLETE":
        overall = "VERIFIED"
        ok = True
    else:
        overall = "CONFIGURATION_VERIFIED"
        ok = True
    if overall == "MISMATCH":
        runtime_status = "MISMATCH"
    elif coverage == "COMPLETE":
        runtime_status = "VERIFIED"
    elif not matched_obs:
        runtime_status = "UNAVAILABLE"
    else:
        runtime_status = "CONFIGURATION_VERIFIED"
    summary_consistency = {
        "overall": overall,
        "pass": ok,
        "configured_agents": insp.get("configured_agents", 0),
        "consistent_agents": insp.get("consistent_agents", 0),
        "delegation_checks": len(current_checks),
        "verified_delegations": verified_delegations,
        "configuration_verified_delegations": sum(
            1 for c in current_checks
            if c.get("verification_level") == "CONFIGURATION_VERIFIED" and c.get("result") == "MATCH"
        ),
        "runtime_observations": len(current_obs),
        "runtime_verified_tasks": verified_tasks,
        "tasks_with_sessions": len(tasks_with_sessions),
        "runtime_verified_reviews": verified_reviews,
        "reviews_with_sessions": len(reviews_with_sessions),
        "tasks_without_sessions": len(tasks_without_sessions),
        "runtime_coverage": coverage,
        "mismatches": mismatches,
        "historical_violations": len(violations),
        "historical_mismatch_observations": len(mismatch_obs),
        "runtime_status": runtime_status,
        "runtime_evidence_source": "opencode experimental.model.resolve plugin hook (dispatch-level)",
        "latest_mismatch": open_violations[-1] if open_violations else None,
        "verification_levels": {
            "configuration": "fails on role/fallback model config, agent model pins, plugin hash drift, opencode.json mismatch",
            "delegation": "parent/child session-API resolved model checks (CONFIGURATION_VERIFIED); mismatch blocks",
            "runtime": "matching plugin model-resolve observation required for tasks with session_id (VERIFIED)",
        },
        "limitations": [
            "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.",
            "compaction/generate request kinds are registered under the same hook but were not independently triggered in V2.7 discovery.",
            "tasks without session_id (scripted harness) are CONFIGURATION_VERIFIED only.",
        ],
    }
    lock_view = {
        "model_id": lock.get("model_id") if isinstance(lock, dict) else None,
        "provider_id": lock.get("provider_id") if isinstance(lock, dict) else None,
        "model": lock.get("model") if isinstance(lock, dict) else None,
        "variant": lock.get("variant") if isinstance(lock, dict) else None,
        "version": lock.get("version") if isinstance(lock, dict) else None,
        "source": lock.get("source") if isinstance(lock, dict) else None,
        "created_at": lock.get("created_at") if isinstance(lock, dict) else None,
        "plugin_sha256": lock.get("plugin_sha256") if isinstance(lock, dict) else None,
        "runtime_enforcement": "local_plugin",
        "migrations": len(lock.get("migrations", [])) if isinstance(lock, dict) else 0,
    }
    return {"model_lock": lock_view, "model_consistency": summary_consistency,
            "errors": errors, "open_violations": open_violations}


def require_model_consistency(root: Path, state: dict[str, Any], config: dict[str, Any],
                              context: str) -> dict[str, Any]:
    summary = model_consistency_summary(root, state, config)
    consistency = summary["model_consistency"]
    if not consistency.get("pass") or consistency.get("overall") not in ("VERIFIED", "CONFIGURATION_VERIFIED"):
        details = list(summary["errors"])
        for violation in summary["open_violations"]:
            details.append(
                f"{violation.get('id')} expected={violation.get('expected_model_id')} "
                f"actual={violation.get('actual_model_id')} agent={violation.get('agent')} "
                f"remediation={violation.get('remediation')}"
            )
        raise OrchError(f"model consistency blocks {context}: " + "; ".join(details[:6]))
    return summary


def enforce_current_session_model(root: Path, state: dict[str, Any], config: dict[str, Any],
                                  context: str) -> None:
    sid = os.environ.get("OPENCODE_SESSION_ID")
    if not sid:
        return
    lock = state.get("project", {}).get("model_lock")
    if not isinstance(lock, dict) or not lock.get("model_id"):
        raise OrchError(f"model consistency blocks {context}: project model lock missing")
    resolved, error = resolve_runtime_model(root, sid, require=False)
    if error or not resolved:
        raise OrchError(
            f"cannot verify current OpenCode session model for {context}: {error or 'no session context'}; "
            "refusing fail-closed (never continue with an unverified model)"
        )
    if resolved["model_id"] != lock["model_id"]:
        violation = record_model_violation(
            state, expected=lock["model_id"], actual=resolved["model_id"],
            agent="current-session", session_id=sid, task_id=None, kind="delegation",
            reason=f"current OpenCode session model differs from project lock during {context}",
            remediation="Stop; restart/continue with the locked model or obtain human-approved model-migrate; do not switch models.",
        )
        save_state(root, state)
        raise OrchError(
            f"model consistency blocks {context}: current session model {resolved['model_id']} differs "
            f"from project model lock {lock['model_id']}; violation {violation['id']} recorded"
        )


def add_delegation_check(state: dict[str, Any], *, stage: str, task_id: str | None, agent: str,
                         depth: int, parent_session_id: str | None, child_session_id: str | None,
                         parent_model_id: str | None, resolved_model_id: str | None,
                         verification_level: str, result: str, source: str) -> dict[str, Any]:
    lock = state["project"]["model_lock"]
    cid = next_id(state, "delegation_check", "MD")
    entry = {
        "id": cid, "at": now(), "lock_version": lock["version"], "stage": stage,
        "task_id": task_id, "agent": agent, "delegation_depth": depth,
        "parent_session_id": parent_session_id, "child_session_id": child_session_id,
        "parent_model_id": parent_model_id, "configured_model_id": lock["model_id"],
        "resolved_model_id": resolved_model_id, "runtime_model_id": None,
        "verification_level": verification_level, "result": result, "source": source,
    }
    lock.setdefault("delegation_checks", []).append(entry)
    record(state, "model_delegation_checked", check=cid, task=task_id, agent=agent,
           stage=stage, level=verification_level, result=result)
    return entry


def record_model_violation(state: dict[str, Any], *, expected: str, actual: str, agent: str,
                           session_id: str | None, task_id: str | None, kind: str,
                           reason: str, remediation: str, delegation_depth: int = 0,
                           lock_version: int | None = None) -> dict[str, Any]:
    lock = state["project"]["model_lock"]
    vid = next_id(state, "model_violation", "MV")
    entry = {
        "id": vid, "at": now(), "lock_version": lock_version or lock["version"],
        "expected_model_id": expected, "actual_model_id": actual, "agent": agent,
        "session_id": session_id, "task_id": task_id, "stage": state.get("stage"),
        "delegation_depth": delegation_depth, "kind": kind, "reason": reason,
        "status": "OPEN", "resolution": None, "evidence": None,
        "remediation": remediation,
    }
    lock.setdefault("violations", []).append(entry)
    record(state, "model_runtime_violation", violation=vid, expected=expected, actual=actual,
           agent=agent, session=session_id, task=task_id, kind=kind)
    return entry


def apply_runtime_match_to_state(state: dict[str, Any], session_id: str, agent: str,
                                 model_id: str) -> None:
    lock = state["project"]["model_lock"]
    version = lock["version"]
    matched_tasks: set[str] = set()
    for tid, task in state.get("tasks", {}).items():
        if (task.get("session_id") == session_id and task.get("agent") == agent
                and task.get("model_lock_version") == version):
            task["model_verification"] = "VERIFIED"
            matched_tasks.add(tid)
    for check in lock.get("delegation_checks", []):
        if not isinstance(check, dict) or check.get("lock_version") != version:
            continue
        if check.get("result") != "MATCH":
            continue
        if check.get("child_session_id") == session_id and check.get("agent") == agent:
            check["verification_level"] = "VERIFIED"
            check["runtime_model_id"] = model_id
            check["verified_at"] = now()
        elif check.get("task_id") in matched_tasks and check.get("agent") == agent:
            check["verification_level"] = "VERIFIED"
            check["runtime_model_id"] = model_id
            check["verified_at"] = now()


def apply_runtime_mismatch_to_state(state: dict[str, Any], session_id: str, agent: str) -> None:
    for task in state.get("tasks", {}).values():
        if task.get("session_id") == session_id and task.get("agent") == agent:
            task["model_verification"] = "MISMATCH"


# --------------------------------------------------------------------------- validation helpers

def require_keys(obj: Any, keys: Iterable[str], where: str) -> None:
    if not isinstance(obj, dict):
        raise OrchError(f"{where} must be a JSON object")
    missing = [k for k in keys if k not in obj]
    if missing:
        raise OrchError(f"{where} missing keys: {', '.join(missing)}")


def require_str(obj: dict[str, Any], key: str, where: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise OrchError(f"{where}.{key} must be a non-empty string")
    return value.strip()


def require_list(obj: dict[str, Any], key: str, where: str, nonempty: bool = False) -> list[Any]:
    value = obj.get(key, [])
    if not isinstance(value, list):
        raise OrchError(f"{where}.{key} must be a list")
    if nonempty and not value:
        raise OrchError(f"{where}.{key} must not be empty")
    return value


def validate_discovery(data: Any) -> dict[str, Any]:
    require_keys(data, REQUIRED_DISCOVERY_FIELDS, "discovery")
    for key in ("original_idea", "interpreted_objective"):
        require_str(data, key, "discovery")

    def check_items(key: str, id_prefix: str, acceptance: bool = False, description: bool = True) -> None:
        items = require_list(data, key, "discovery", nonempty=True)
        seen: set[str] = set()
        for index, item in enumerate(items):
            where = f"discovery.{key}[{index}]"
            require_keys(item, ["id"] + (["description"] if description else []), where)
            ident = require_str(item, "id", where)
            if not re.fullmatch(rf"{re.escape(id_prefix)}-\d+", ident):
                raise OrchError(f"{where}.id must match {id_prefix}-NNN")
            if ident in seen:
                raise OrchError(f"duplicate id in discovery.{key}: {ident}")
            seen.add(ident)
            if description:
                require_str(item, "description", where)
            if acceptance:
                crit = require_list(item, "acceptance_criteria", where, nonempty=True)
                if not all(isinstance(c, str) and c.strip() for c in crit):
                    raise OrchError(f"{where}.acceptance_criteria must contain non-empty strings")
            if key == "non_functional_requirements":
                require_str(item, "category", where)
            if key == "user_stories":
                for field in ("role", "goal", "benefit"):
                    require_str(item, field, where)
                crit = require_list(item, "acceptance_criteria", where, nonempty=True)
                if not all(isinstance(c, str) and c.strip() for c in crit):
                    raise OrchError(f"{where}.acceptance_criteria must contain non-empty strings")

    check_items("functional_requirements", "FR", acceptance=True)
    check_items("non_functional_requirements", "NFR", acceptance=True)
    check_items("user_stories", "US", acceptance=True, description=False)
    for key in ("assumptions", "constraints", "risks", "success_criteria", "out_of_scope"):
        require_list(data, key, "discovery", nonempty=True)
    for key in ("open_questions", "resolved_questions"):
        require_list(data, key, "discovery", nonempty=False)
    areas = data.get("discovery_areas")
    if not isinstance(areas, dict):
        raise OrchError("discovery.discovery_areas must be an object covering all twenty discovery areas")
    missing = [area for area in DISCOVERY_AREAS if area not in areas]
    if missing:
        raise OrchError("discovery.discovery_areas missing areas: " + ", ".join(missing))
    for area in DISCOVERY_AREAS:
        if not isinstance(areas[area], str) or not areas[area].strip():
            raise OrchError(f"discovery.discovery_areas.{area} must be a non-empty string (use 'N/A: reason' when irrelevant)")
    return data


def validate_plan(data: Any, root: Path, config: dict[str, Any], discovery: dict[str, Any] | None = None) -> None:
    require_keys(data, REQUIRED_PLAN_FIELDS, "plan")
    require_str(data, "planner", "plan")
    require_str(data, "summary", "plan")
    arch = data["architecture"]
    require_keys(arch, ["overview", "components", "interfaces", "data_flows", "integration_points",
                        "dependency_changes", "decisions", "alternatives_considered"], "plan.architecture")
    require_str(arch, "overview", "plan.architecture")
    for key in ("components", "interfaces", "data_flows", "integration_points", "dependency_changes",
                "decisions", "alternatives_considered"):
        require_list(arch, key, "plan.architecture")
    if not isinstance(data["quality_strategy"], dict):
        raise OrchError("plan.quality_strategy must be an object")
    if not data["quality_strategy"]:
        raise OrchError("plan.quality_strategy must not be empty")
    require_list(data, "risks", "plan")
    tasks = require_list(data, "tasks", "plan", nonempty=True)
    waves = require_list(data, "waves", "plan", nonempty=True)
    catalog = load_catalog(root)
    agents = catalog["agents"]
    if discovery is None:
        raise OrchError("plan cannot be validated without persisted discovery requirements")
    requirement_ids = {item["id"] for key in ("functional_requirements", "non_functional_requirements", "user_stories")
                       for item in discovery.get(key, [])}
    if not requirement_ids:
        raise OrchError("discovery has no requirement ids")

    task_ids: list[str] = []
    task_wave: dict[str, str] = {}
    task_deps: dict[str, list[str]] = {}
    covered_ids: set[str] = set()
    for index, task in enumerate(tasks):
        where = f"plan.tasks[{index}]"
        require_keys(task, ["id", "wave", "title", "objective", "description", "expected_output",
                            "inputs", "depends_on", "owned_paths", "agent_profile", "complexity",
                            "risk", "acceptance_criteria", "covers"], where)
        tid = validate_identifier(require_str(task, "id", where), f"{where}.id")
        if tid in task_ids:
            raise OrchError(f"duplicate task id: {tid}")
        task_ids.append(tid)
        require_str(task, "title", where)
        require_str(task, "objective", where)
        require_str(task, "description", where)
        require_str(task, "expected_output", where)
        wave_id = validate_identifier(require_str(task, "wave", where), f"{where}.wave")
        task_wave[tid] = wave_id
        deps = require_list(task, "depends_on", where)
        if not all(isinstance(d, str) and d.strip() for d in deps):
            raise OrchError(f"{where}.depends_on must contain task ids")
        for dep in deps:
            validate_identifier(dep, f"{where}.depends_on item")
        task_deps[tid] = deps
        paths = require_list(task, "owned_paths", where, nonempty=True)
        if not all(isinstance(p, str) for p in paths):
            raise OrchError(f"{where}.owned_paths must contain path patterns")
        for path in paths:
            normalized = normalize_pattern(path, f"{where}.owned_paths")
            for protected in PROTECTED_OWNED_PATTERNS:
                if patterns_overlap(normalized, normalize_pattern(protected)):
                    raise OrchError(f"{where}.owned_paths overlaps protected path {protected}: {path}")
        profile = require_str(task, "agent_profile", where)
        if profile not in agents or agents[profile].get("kind") != "subagent":
            raise OrchError(f"{where}.agent_profile is not a known subagent profile: {profile}")
        if task["complexity"] not in COMPLEXITIES:
            raise OrchError(f"{where}.complexity must be one of {COMPLEXITIES}")
        if task["risk"] not in RISKS:
            raise OrchError(f"{where}.risk must be one of {RISKS}")
        criteria = require_list(task, "acceptance_criteria", where, nonempty=True)
        if not all(isinstance(c, str) and c.strip() for c in criteria):
            raise OrchError(f"{where}.acceptance_criteria must contain non-empty strings")
        cover = require_list(task, "covers", where, nonempty=True)
        if not all(isinstance(c, str) and c.strip() for c in cover):
            raise OrchError(f"{where}.covers must contain requirement ids")
        unknown_cover = [c for c in cover if c not in requirement_ids]
        if unknown_cover:
            raise OrchError(f"{where}.covers references unknown requirements: {', '.join(unknown_cover)}")
        covered_ids.update(cover)
        require_list(task, "inputs", where)
        if not isinstance(task.get("testing_required", True), bool):
            raise OrchError(f"{where}.testing_required must be boolean")
        if not isinstance(task.get("review_required", True), bool):
            raise OrchError(f"{where}.review_required must be boolean")
        if config["quality"].get("require_tests_for_implementation", False):
            if not task.get("testing_required", True) and profile != "documentation-engineer":
                raise OrchError(f"{where}: testing_required=false is only allowed for documentation-engineer tasks")

    uncovered = sorted(requirement_ids - covered_ids)
    if uncovered:
        raise OrchError("plan does not cover all requirements: " + ", ".join(uncovered))

    wave_ids: list[str] = []
    wave_deps: dict[str, list[str]] = {}
    wave_tasks: dict[str, list[str]] = {}
    for index, wave in enumerate(waves):
        where = f"plan.waves[{index}]"
        require_keys(wave, ["id", "objective", "tasks", "depends_on", "expected_outputs",
                            "integration_requirements", "review_gates", "completion_criteria"], where)
        wid = validate_identifier(require_str(wave, "id", where), f"{where}.id")
        if wid in wave_ids:
            raise OrchError(f"duplicate wave id: {wid}")
        wave_ids.append(wid)
        require_str(wave, "objective", where)
        wtasks = require_list(wave, "tasks", where, nonempty=True)
        if not all(isinstance(t, str) and t.strip() for t in wtasks):
            raise OrchError(f"{where}.tasks must contain task ids")
        if len(set(wtasks)) != len(wtasks):
            raise OrchError(f"{where}.tasks contains duplicates")
        wave_tasks[wid] = wtasks
        wdeps = require_list(wave, "depends_on", where)
        if not all(isinstance(w, str) and w.strip() for w in wdeps):
            raise OrchError(f"{where}.depends_on must contain wave ids")
        for dep in wdeps:
            validate_identifier(dep, f"{where}.depends_on item")
        wave_deps[wid] = wdeps
        for key in ("expected_outputs", "integration_requirements", "review_gates", "completion_criteria"):
            require_list(wave, key, where, nonempty=True)

    for tid in task_ids:
        if task_wave[tid] not in wave_ids:
            raise OrchError(f"task {tid} references unknown wave {task_wave[tid]}")
    for wid in wave_ids:
        for tid in wave_tasks[wid]:
            if tid not in task_ids:
                raise OrchError(f"wave {wid} references unknown task {tid}")
            if task_wave[tid] != wid:
                raise OrchError(f"task {tid} belongs to wave {task_wave[tid]} but is listed in wave {wid}")
    for tid in task_ids:
        if tid not in wave_tasks[task_wave[tid]]:
            raise OrchError(f"task {tid} is not listed in its wave {task_wave[tid]}")
    check_acyclic(task_ids, task_deps, "task")
    check_acyclic(wave_ids, wave_deps, "wave")

    # A task may only depend on tasks in the same or a predecessor wave.
    def wave_reaches(start: str, target: str) -> bool:
        stack = list(wave_deps.get(start, []))
        seen: set[str] = set()
        while stack:
            cur = stack.pop()
            if cur == target:
                return True
            if cur not in seen:
                seen.add(cur)
                stack.extend(wave_deps.get(cur, []))
        return False

    for tid in task_ids:
        for dep in task_deps[tid]:
            if dep not in task_ids:
                raise OrchError(f"task {tid} depends on unknown task {dep}")
            w_from, w_to = task_wave[tid], task_wave[dep]
            if w_from != w_to and not wave_reaches(w_from, w_to):
                raise OrchError(f"task {tid} in {w_from} depends on {dep} in {w_to} without a wave dependency")
    required_wave_gates = set(config["quality"].get("wave_required_review_dimensions", []))
    for wid in wave_ids:
        gates = set(waves[wave_ids.index(wid)]["review_gates"])
        missing = required_wave_gates - gates
        if missing:
            raise OrchError(f"wave {wid} review_gates missing mandatory dimensions: {sorted(missing)}")


def normalize_findings(raw: Any, where: str) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise OrchError(f"{where} must be a list")
    findings = []
    for index, item in enumerate(raw):
        w = f"{where}[{index}]"
        require_keys(item, ["severity", "category", "description", "evidence", "component", "fix", "acceptance"], w)
        if item["severity"] not in SEVERITIES:
            raise OrchError(f"{w}.severity must be one of {SEVERITIES}")
        for key in ("category", "description", "evidence", "component", "fix", "acceptance"):
            require_str(item, key, w)
        findings.append({
            "severity": item["severity"], "category": item["category"], "description": item["description"],
            "evidence": item["evidence"], "component": item["component"], "fix": item["fix"],
            "acceptance": item["acceptance"], "status": "OPEN",
        })
    return findings


# --------------------------------------------------------------------------- rendering

def bullet_list(items: Iterable[Any], empty: str = "- (none)") -> str:
    lines = []
    for item in items:
        if isinstance(item, dict):
            text = "; ".join(f"{k}: {v}" for k, v in item.items() if v not in (None, "", []))
            lines.append(f"- {text}")
        elif isinstance(item, list):
            lines.append("- " + "; ".join(str(x) for x in item))
        else:
            lines.append(f"- {item}")
    return "\n".join(lines) if lines else empty


def render_requirements(discovery: dict[str, Any], idea: str) -> str:
    out = ["# Requirements Specification", "", "## Original idea", "", idea.strip(), "",
           "## Interpreted objective", "", discovery["interpreted_objective"], "",
           "## Functional requirements", ""]
    for item in discovery["functional_requirements"]:
        out += [f"### {item['id']} — {item['description']}", ""]
        out += [f"- Priority: {item.get('priority', 'must')}", "- Acceptance criteria:"]
        out += [f"  - {c}" for c in item["acceptance_criteria"]]
        out.append("")
    out += ["## Non-functional requirements", ""]
    for item in discovery["non_functional_requirements"]:
        out += [f"### {item['id']} — {item['description']}", "", f"- Category: {item['category']}", "- Acceptance criteria:"]
        out += [f"  - {c}" for c in item["acceptance_criteria"]]
        out.append("")
    out += ["## User stories", ""]
    for item in discovery["user_stories"]:
        out += [f"### {item['id']}", "", f"As a {item['role']}, I want {item['goal']}, so that {item['benefit']}.", "",
                "- Acceptance criteria:"]
        out += [f"  - {c}" for c in item["acceptance_criteria"]]
        out.append("")
    out += ["## Discovery area coverage (twenty areas)", ""]
    for area in DISCOVERY_AREAS:
        out.append(f"- **{area}**: {discovery['discovery_areas'][area]}")
    out += ["", "## Constraints", "", bullet_list(discovery["constraints"]), "",
            "## Success criteria", "", bullet_list(discovery["success_criteria"]), "",
            "## Out of scope", "", bullet_list(discovery["out_of_scope"]), "",
            "## Risks", "", bullet_list(discovery["risks"]), "",
            "## Assumptions", "", bullet_list(discovery["assumptions"]), "",
            "## Resolved questions", "", bullet_list(discovery["resolved_questions"]), "",
            "## Open technical questions", "", bullet_list(discovery["open_questions"]), ""]
    return "\n".join(out)


def render_assumptions(discovery: dict[str, Any]) -> str:
    out = ["# Assumptions and Open Questions", "", "## Assumptions", "", bullet_list(discovery["assumptions"]), "",
           "## Resolved questions", "", bullet_list(discovery["resolved_questions"]), "",
           "## Open technical questions (owned by planner/orchestrator, not asked of the user unless a safety boundary)", "",
           bullet_list(discovery["open_questions"]), ""]
    return "\n".join(out)


def render_task(task: dict[str, Any]) -> str:
    lines = [
        f"# {task['id']} — {task['title']}", "",
        f"- Wave: {task['wave']}",
        f"- Agent profile: {task['agent_profile']}",
        "- Model: immutable project model lock (inherited; no per-agent override)",
        f"- Complexity: {task['complexity']}",
        f"- Risk: {task['risk']}",
        f"- Testing required: {str(task.get('testing_required', True)).lower()}",
        f"- Review required: {str(task.get('review_required', True)).lower()}",
        f"- Depends on: {', '.join(task.get('depends_on', [])) or 'none'}",
        f"- Owned paths: {', '.join(f'`{p}`' for p in task['owned_paths'])}",
        f"- Covers requirements: {', '.join(task.get('covers', [])) or 'none'}",
        f"- Acceptance criteria: {'; '.join(task['acceptance_criteria'])}",
        "", "## Objective", "", task["objective"], "",
        "## Description", "", task["description"], "",
        "## Required inputs", "", bullet_list(task.get("inputs", [])), "",
        "## Expected output", "", task["expected_output"], "",
        "## Testing requirements", "",
        "Execute and record verification commands in the task result. A completed result requires exit code 0 evidence for every required test."
        if task.get("testing_required", True) else "No automated test is required; record why in the task result.", "",
    ]
    return "\n".join(lines)


def render_architecture(plan: dict[str, Any]) -> str:
    arch = plan["architecture"]
    out = ["# Architecture", "", f"_Plan version {plan['plan_version']} — planner: {plan['planner']}_", "",
           "## Overview", "", arch["overview"], "", "## Components", ""]
    for comp in arch["components"]:
        out.append(f"- **{comp.get('name', 'Component')}** — {comp.get('responsibility', comp)}")
    out += ["", "## Interfaces", "", bullet_list(arch["interfaces"]), "",
            "## Data flows", "", bullet_list(arch["data_flows"]), "",
            "## Integration points", "", bullet_list(arch["integration_points"]), "",
            "## Dependency changes", "", bullet_list(arch["dependency_changes"]), "",
            "## Architectural decisions", ""]
    for dec in arch["decisions"]:
        if isinstance(dec, dict):
            out += [f"### {dec.get('title', 'Decision')}", "", f"- Decision: {dec.get('decision', '')}",
                    f"- Rationale: {dec.get('rationale', '')}",
                    f"- Alternatives: {', '.join(dec.get('alternatives', [])) if isinstance(dec.get('alternatives'), list) else dec.get('alternatives', '')}", ""]
        else:
            out.append(f"- {dec}")
    out += ["## Alternatives considered", "", bullet_list(arch["alternatives_considered"]), ""]
    return "\n".join(out)


def render_plan(plan: dict[str, Any], state: dict[str, Any]) -> str:
    out = ["# Implementation Plan", "", f"- Version: {plan['plan_version']}",
           f"- Planner: {plan['planner']}", f"- Summary: {plan['summary']}", "",
           "## Task table", "", "| Task | Wave | Profile | Complexity | Risk | Depends on |", "| --- | --- | --- | --- | --- | --- |"]
    for task in plan["tasks"]:
        out.append(f"| {task['id']} | {task['wave']} | {task['agent_profile']} | {task['complexity']} | {task['risk']} | {', '.join(task.get('depends_on', [])) or '-'} |")
    out += ["", "## Waves", ""]
    for wave in plan["waves"]:
        out += [f"### {wave['id']} — {wave['objective']}", "", f"- Tasks: {', '.join(wave['tasks'])}",
                f"- Depends on waves: {', '.join(wave['depends_on']) or 'none'}",
                f"- Expected outputs: {'; '.join(wave['expected_outputs'])}",
                f"- Integration requirements: {'; '.join(wave['integration_requirements'])}",
                f"- Review gates: {', '.join(wave['review_gates'])}",
                f"- Completion criteria: {'; '.join(wave['completion_criteria'])}", ""]
    out += ["## Requirements traceability", "", "| Task | Covers |", "| --- | --- |"]
    for task in plan["tasks"]:
        out.append(f"| {task['id']} | {', '.join(task.get('covers', []))} |")
    out += ["", "## Quality strategy", ""]
    for key, value in plan["quality_strategy"].items():
        out.append(f"- **{key}**: {value}")
    out += ["", "## Risks", ""]
    for risk in plan["risks"]:
        out.append(f"- {risk if isinstance(risk, str) else '; '.join(f'{k}: {v}' for k, v in risk.items())}")
    out.append("")
    return "\n".join(out)


def render_waves(plan: dict[str, Any], state: dict[str, Any]) -> str:
    out = ["# Execution Waves", ""]
    for wave in plan["waves"]:
        wstate = state["waves"][wave["id"]]
        out += [f"## {wave['id']} — {wave['objective']}", "", f"- Status: {wstate['status']}",
                f"- Depends on: {', '.join(wave['depends_on']) or 'none'}",
                f"- Tasks: {', '.join(wave['tasks'])}",
                f"- Review gates: {', '.join(wave['review_gates'])}", ""]
        for tid in wave["tasks"]:
            task = state["tasks"][tid]
            out.append(f"- `{tid}` ({task['status']}) — {task['title']} [{task['agent_profile']}]")
        out.append("")
    return "\n".join(out)


def render_dag(plan: dict[str, Any], state: dict[str, Any]) -> str:
    out = ["# Execution DAG", "", "```mermaid", "flowchart TD"]
    for wave in plan["waves"]:
        wid = wave["id"].replace("-", "_")
        out.append(f'  subgraph {wid}["{wave["id"]}: {wave["objective"][:60]}"]')
        for tid in wave["tasks"]:
            node = tid.replace("-", "_")
            out.append(f'    {node}["{tid}: {state["tasks"][tid]["title"][:50]}"]')
        out.append("  end")
    for wave in plan["waves"]:
        wid = wave["id"].replace("-", "_")
        for dep in wave["depends_on"]:
            out.append(f"  {dep.replace('-', '_')} --> {wid}")
    for task in plan["tasks"]:
        node = task["id"].replace("-", "_")
        for dep in task.get("depends_on", []):
            out.append(f"  {dep.replace('-', '_')} --> {node}")
    out += ["```", "", "## Wave order (topological)", ""]
    try:
        order: list[str] = []
        remaining = [w["id"] for w in plan["waves"]]
        deps = {w["id"]: list(w["depends_on"]) for w in plan["waves"]}
        while remaining:
            ready = [w for w in remaining if all(d in order for d in deps[w])]
            if not ready:
                raise OrchError("wave DAG cycle")
            for w in ready:
                order.append(w)
                remaining.remove(w)
        out += [f"{i + 1}. {w}" for i, w in enumerate(order)]
    except OrchError:
        out.append("Order unavailable")
    out.append("")
    return "\n".join(out)


def render_state(state: dict[str, Any], config: dict[str, Any],
                 model_summary: dict[str, Any] | None = None) -> str:
    blocking = blocking_severities(config)
    open_findings = [f for r in state["reviews"] for f in r["findings"]
                     if f["status"] == "OPEN" and f["severity"] in blocking]
    running = [t for t in state["tasks"].values() if t["status"] == "IN_PROGRESS"]
    pending = [t for t in state["tasks"].values() if t["status"] == "PENDING"]
    failed = [t for t in state["tasks"].values() if t["status"] in ("FAILED", "BLOCKED")]
    blocked_waves = [w["id"] for w in state["waves"].values() if w["status"] == "PENDING" or w["status"] == "IN_PROGRESS"]
    active = [f"{t['id']}={t.get('agent') or '?'} ({'session recorded (redacted)' if t.get('session_id') else 'no-session'})" for t in running]
    lock = ((state.get("project") or {}).get("model_lock") or {}) if isinstance(state.get("project"), dict) else {}
    model_lines = [
        "## Model lock", "",
        f"- Locked model: `{lock.get('model_id', 'MISSING')}`",
        f"- Lock version: `{lock.get('version', '?')}` (source: `{lock.get('source', '?')}`)",
        f"- Runtime enforcement: local plugin (SHA-256 pinned: `{(lock.get('plugin_sha256') or 'MISSING')[:16]}...`)",
    ]
    if model_summary:
        mc = model_summary.get("model_consistency", {})
        model_lines += [
            f"- Model consistency: **{mc.get('overall', 'UNKNOWN')}** (pass: {mc.get('pass')}); "
            f"agents consistent: {mc.get('consistent_agents')}/{mc.get('configured_agents')}; "
            f"runtime coverage: {mc.get('runtime_coverage')}; open mismatches: {mc.get('mismatches')}",
            "- Note: VERIFIED is dispatch/runtime-metadata level, not provider-side attestation.",
        ]
    model_lines.append("")
    out = [
        "# Project State", "",
        f"- Project ID: `{state['project_id']}`",
        f"- Stage: `{state['stage']}`",
        f"- Plan version: `{state['plan_version']}`",
        f"- Approved plan version: `{state.get('approved_plan_version')}`",
        f"- Current wave: `{state.get('current_wave')}`",
        f"- Last updated: `{state['updated_at']}`",
        f"- Profile: `{state['profile']}`", "",
        *model_lines,
        "## Completed waves", "",
        bullet_list([w for w, v in state["waves"].items() if v["status"] == "ACCEPTED"]),
        "", "## Open wave work", "", bullet_list(blocked_waves), "",
        "## Running tasks", "", bullet_list([f"{t['id']} — {t['title']} — {t['agent']} — session {'recorded (redacted)' if t.get('session_id') else 'MISSING'}" for t in running]), "",
        "## Pending tasks", "", bullet_list([f"{t['id']} — {t['title']}" for t in pending]), "",
        "## Failed or blocked tasks", "", bullet_list([f"{t['id']} — {t['status']} — {redact_sessions((t.get('failure') or {}).get('reason', ''))}" for t in failed]), "",
        "## Active agents", "", bullet_list(active), "",
        "## Blockers", "", bullet_list([f"{b['id']} [{b['status']}] {b['type']}: {redact_sessions(b['description'])}" for b in state["blockers"] if b["status"] == "OPEN"]), "",
        "## Open blocking review findings", "", bullet_list([f"{f['id']} [{f['severity']}] {redact_sessions(f['description'])} ({f['component']})" for f in open_findings]), "",
        "## Approval requests", "", bullet_list([f"{a['id']} [{a['status']}] {a['action']} — {redact_sessions(a.get('details', ''))}" for a in state["approvals"]]), "",
        "## Latest validated checkpoint", "",
        f"- History events: {len(state['history'])}",
        f"- Last event: {state['history'][-1]['event'] if state['history'] else 'none'}", "",
        "## Next concrete actions", "",
        bullet_list(next_actions(state, config)), "",
    ]
    return "\n".join(out)


def next_actions(state: dict[str, Any], config: dict[str, Any]) -> list[str]:
    stage = state["stage"]
    actions: list[str] = []
    blocking = blocking_severities(config)
    open_blocking = [f["id"] for r in state["reviews"] for f in r["findings"]
                     if f["status"] == "OPEN" and f["severity"] in blocking]
    lock = ((state.get("project") or {}).get("model_lock") or {}) if isinstance(state.get("project"), dict) else {}
    open_model_violations = [v.get("id") for v in lock.get("violations", [])
                             if isinstance(v, dict) and v.get("status") == "OPEN"]
    if open_model_violations:
        actions.append(
            "Do not switch models. Resolve model-lock violation(s) " + ", ".join(open_model_violations)
            + " via human `model-violation-resolve` with evidence, or an approved `model-migrate`; "
            "task-result/wave/final gates remain blocked until then."
        )
    if stage == "DISCOVERY":
        actions.append("Delegate `idea-discovery` to write PLANNING/discovery.json, then run `orchctl discovery-import`.")
    elif stage == "PLANNING":
        if state.get("recovery", {}).get("problem") and not state["recovery"].get("chosen"):
            actions.append("Run alternative planning, `alternative-add`, independent feasibility review, then `recovery-conclude`.")
        else:
            actions.append("Delegate `implementation-planner` to write PLANNING/plan-vN.json, then run `orchctl plan-import`.")
    elif stage == "PLAN_REVIEW":
        required = config["quality"]["plan_required_review_dimensions"]
        passed = {r["dimension"] for r in state["reviews"]
                  if r["phase"] == "planning" and r.get("plan_version") == state["plan_version"] and r["verdict"] == "PASS"}
        missing = [d for d in required if d not in passed]
        if missing:
            actions.append("Run planning reviews for: " + ", ".join(missing) + ".")
        if open_blocking:
            actions.append("Resolve or remediate open blocking findings: " + ", ".join(open_blocking) + ".")
        actions.append("If all required reviews pass with no open blocking findings: `orchctl plan-approve --version N`; else `orchctl plan-reject` and replan.")
    elif stage == "PLAN_APPROVED":
        pending = [w for w in state["wave_order"] if state["waves"][w]["status"] == "PENDING"]
        if pending:
            actions.append(f"Start a dependency-ready wave: `orchctl wave-start {pending[0]}` (verify wave dependencies first).")
        else:
            actions.append("All waves accepted: `orchctl final-review-start`.")
    elif stage == "EXECUTING":
        wave = state.get("current_wave")
        if not wave:
            pending = [w for w in state["wave_order"] if state["waves"][w]["status"] == "PENDING"]
            if pending:
                actions.append(f"Start next dependency-ready wave (candidate {pending[0]}) with `orchctl wave-start`.")
            else:
                actions.append("All waves accepted: `orchctl final-review-start`.")
        else:
            w = state["waves"][wave]
            w_tasks = [state["tasks"][t] for t in w["tasks"]]
            running = [t["id"] for t in w_tasks if t["status"] == "IN_PROGRESS"]
            ready = [t["id"] for t in w_tasks if t["status"] == "PENDING" and all(
                state["tasks"][d]["status"] == "COMPLETED" for d in t["depends_on"])]
            retry = [t["id"] for t in w_tasks if t["status"] == "FAILED"]
            if running:
                actions.append("Monitor in-progress tasks and verify deliverables: " + ", ".join(running) + ".")
                actions.append("Call `orchctl task-session` for any in-progress task missing a session id; verify the session is still running during recovery.")
            if ready:
                actions.append("Assign dependency-ready tasks with disjoint owned paths: " + ", ".join(ready) + ".")
            if retry:
                actions.append("Retry or replan failed tasks after preserving failure evidence: " + ", ".join(retry) + ".")
            if all(t["status"] == "COMPLETED" for t in w_tasks):
                actions.append(f"Run execution reviews for {wave} (required: {', '.join(config['quality']['wave_required_review_dimensions'])}), then `orchctl wave-accept {wave}`.")
    elif stage == "FINAL_REVIEW":
        actions.append("Delegate `acceptance-reviewer`; register its review with `orchctl review-add --phase final --file ...`.")
        actions.append("If all criteria pass: `orchctl project-accept`; otherwise `orchctl final-reject --reason ...` and remediate.")
    elif stage == "REMEDIATION":
        actions.append("Call `orchctl replan --reason ...`, add remediation tasks/waves in a new plan version, and re-enter planning review.")
    elif stage == "ACCEPTED":
        actions.append("No further lifecycle action. Project accepted; report evidence and limitations.")
    elif stage == "BLOCKED":
        actions.append("Resolve the blocker (or record human approval) and run `orchctl unblock --blocker-id ...`; continue independent work only as permitted.")
    return actions or ["No action derived; inspect state manually."]


def render_recovery(state: dict[str, Any], config: dict[str, Any]) -> str:
    out = ["# Recovery Protocol", "",
           "Read this file after STATE.md, then verify deliverables against the repository before assuming any task succeeded.", "",
           "## Resume sequence", "",
           "1. Read STATE.md and this RECOVERY.md.",
           "2. Run `python3 orchestration/orchctl.py validate` and reconcile every failure.",
           "3. For each IN_PROGRESS task, verify its session is still running and its files exist. Never trust status alone.",
           "4. Resume from the latest verified checkpoint; do not repeat COMPLETED tasks or ACCEPTED waves.",
           "5. Update state through orchctl only; never hand-edit state.json.", "",
           "## Current snapshot", "",
           f"- Stage: `{state['stage']}`",
           f"- Plan version: `{state['plan_version']}`",
           f"- Current wave: `{state.get('current_wave')}`", "",
           "## In-progress tasks to verify", ""]
    lock = ((state.get("project") or {}).get("model_lock") or {}) if isinstance(state.get("project"), dict) else {}
    out += ["", "## Model lock", "",
            f"- Locked model: `{lock.get('model_id', 'MISSING')}` (version {lock.get('version', '?')})",
            f"- Runtime enforcement: local plugin SHA-256 pinned; open violations: "
            f"{sum(1 for v in lock.get('violations', []) if isinstance(v, dict) and v.get('status') == 'OPEN')}",
            "- Missing runtime observation remediation: verify plugin file hash/loading, then task-abort + "
            "task-retry/rerun within attempts; never forge an observation. Violation remediation requires "
            "human model-violation-resolve or approved model-migrate.", ""]
    entries = []
    for task in state["tasks"].values():
        if task["status"] == "IN_PROGRESS":
            entries.append(f"{task['id']} — agent {task.get('agent')} model {task.get('model')} session {'recorded (redacted)' if task.get('session_id') else 'MISSING'} worktree {task.get('worktree') or 'shared'} owned {', '.join(task['owned_paths'])}")
    out += [bullet_list(entries), "", "## Next concrete actions", "", bullet_list(next_actions(state, config)), ""]
    return "\n".join(out)


def render_assignments(state: dict[str, Any]) -> str:
    out = ["# Agent Assignments", "", "| Task | Wave | Status | Agent profile | Agent | Model | Session | Worktree | Owned paths | Attempts |",
           "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for task in state["tasks"].values():
        out.append("| {id} | {wave} | {status} | {profile} | {agent} | {model} | {session} | {wt} | {paths} | {attempts} |".format(
            id=task["id"], wave=task["wave"], status=task["status"], profile=task["agent_profile"],
            agent=task.get("agent") or "-", model=task.get("model") or "-",
            session=("recorded (redacted)" if task.get("session_id") else "-"),
            wt=task.get("worktree") or "shared", paths=", ".join(f"`{p}`" for p in task["owned_paths"]), attempts=task["attempts"]))
    out.append("")
    return "\n".join(out)


def render_quality(state: dict[str, Any], config: dict[str, Any]) -> dict[str, str]:
    groups = {
        "security.md": ("Security", lambda d: "security" in d),
        "performance.md": ("Performance", lambda d: "performance" in d),
        "ux-ui.md": ("UX/UI", lambda d: "ux" in d),
        "testing.md": ("Testing", lambda d: "test" in d),
        "architecture.md": ("Architecture and Maintainability", lambda d: d in ("architecture", "maintainability", "code")),
        "acceptance.md": ("Final Acceptance", lambda d: d in ("user_acceptance", "requirements")),
    }
    blocking = blocking_severities(config)
    files: dict[str, str] = {}
    for filename, (title, matcher) in groups.items():
        out = [f"# Quality — {title}", "", "## Reviews", ""]
        rows = [r for r in state["reviews"] if matcher(r["dimension"])]
        if not rows:
            out.append("- No review recorded for this dimension yet.")
        for r in rows:
            out.append(f"- {r['id']} [{r['phase']}] {r['reviewer']} / {r['dimension']}: **{r['verdict']}** — {r['summary']}")
            for f in r["findings"]:
                flag = "OPEN BLOCKING" if f["status"] == "OPEN" and f["severity"] in blocking else f["status"]
                out.append(f"  - {f['id']} [{f['severity']}] ({flag}) {f['description']} — fix: {f['fix']}")
        out += ["", "## Required dimensions", ""]
        if filename == "security.md":
            out.append("- security")
        elif filename == "performance.md":
            out.append("- performance")
        elif filename == "ux-ui.md":
            out.append("- ux-ui")
        elif filename == "testing.md":
            out.append("- testing")
        elif filename == "architecture.md":
            out.append("- architecture, maintainability, code")
        else:
            out.append("- user_acceptance")
        out.append("")
        files[filename] = "\n".join(out)
    return files


def render_review_index(state: dict[str, Any]) -> str:
    out = ["# Review Register", "", "| Review | Phase | Plan/Wave | Dimension | Reviewer | Verdict | Findings |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in state["reviews"]:
        scope = f"plan v{r.get('plan_version')}" if r["phase"] == "planning" else (f"{r.get('wave')} gen {r.get('wave_generation')}" if r["phase"] == "execution" else f"round {r.get('round')}")
        out.append(f"| {r['id']} | {r['phase']} | {scope} | {r['dimension']} | {r['reviewer']} | {r['verdict']} | {', '.join(f['id'] + ':' + f['severity'] + ':' + f['status'] for f in r['findings']) or '-'} |")
    out.append("")
    return "\n".join(out)


def render_changelog(state: dict[str, Any]) -> str:
    out = ["# Changelog", ""]
    for event in state["history"]:
        details = ", ".join(
            f"{k}={redact_sessions(v)}" for k, v in event["details"].items() if v not in (None, "", [])
        )
        out.append(f"- `{event['at']}` **{event['event']}**" + (f" — {details}" if details else ""))
    out.append("")
    return "\n".join(out)


def render_decisions(state: dict[str, Any]) -> str:
    out = ["# Decisions", ""]
    if not state["decisions"]:
        out.append("- No ADR recorded yet.")
    for d in state["decisions"]:
        out.append(f"- {d['id']} [{d['status']}] {d['title']} — `{d['file']}`")
    out.append("")
    return "\n".join(out)


def render_alternatives(state: dict[str, Any]) -> str:
    rec = state.get("recovery", {})
    out = ["# Feasibility Recovery and Alternatives", "", f"- Problem: {rec.get('problem') or 'none'}", f"- Attempts: {rec.get('attempts', 0)} / {rec.get('max_attempts', 0)}", f"- Chosen: {rec.get('chosen') or 'none'}", ""]
    for alt in rec.get("alternatives", []):
        out += [f"## {alt['id']} — {alt['planner']} — {alt['strategy']}", "", f"- File: `{alt['file']}`", f"- Summary: {alt['summary']}", ""]
    out += ["## Conclusion", "", rec.get("rationale") or "Not concluded yet.", ""]
    return "\n".join(out)


def render_final_acceptance(state: dict[str, Any], model_summary: dict[str, Any] | None = None) -> str:
    lock = ((state.get("project") or {}).get("model_lock") or {}) if isinstance(state.get("project"), dict) else {}
    lines = ["# Final Acceptance Report", "", f"- Project: `{state['project_id']}`",
             f"- Accepted at: `{state.get('accepted_at')}`", f"- Plan version: {state['plan_version']}",
             f"- Summary: {state.get('acceptance_summary', '')}", "",
             "## Model lock", "",
             f"- Locked model: `{lock.get('model_id', 'MISSING')}`",
             f"- Lock version: {lock.get('version', '?')} (source: `{lock.get('source', '?')}`)",
             f"- Runtime enforcement: local plugin SHA-256 `{(lock.get('plugin_sha256') or 'MISSING')[:16]}...`",
             f"- Migrations: {len(lock.get('migrations', []))}"]
    if model_summary:
        mc = model_summary.get("model_consistency", {})
        lines += [f"- Model consistency: **{mc.get('overall')}**; runtime coverage: {mc.get('runtime_coverage')}; "
                  f"verified tasks: {mc.get('runtime_verified_tasks')}/{mc.get('tasks_with_sessions')}; "
                  f"open mismatches: {mc.get('mismatches')}",
                  "- Limitation: VERIFIED is dispatch/runtime-metadata level, not provider-side attestation."]
    for mig in lock.get("migrations", []):
        if isinstance(mig, dict):
            lines.append(f"- Migration v{mig.get('version')}: `{mig.get('from_model_id')}` -> "
                         f"`{mig.get('to_model_id')}` (approval {mig.get('approval_id')}, ADR {mig.get('adr_id')})")
    lines += ["", "## Final reviews", ""]
    for r in state["reviews"]:
        if r["phase"] == "final" and r.get("round") == state.get("final_round"):
            lines.append(f"- {r['id']} ({r['reviewer']} / {r['dimension']}): {r['verdict']} — {r['summary']}")
    lines += ["", "## Waves", ""]
    for wid in state.get("wave_order", []):
        w = state["waves"][wid]
        lines.append(f"- {wid}: ACCEPTED at {w.get('accepted_at')} (generation {w.get('generation')})")
    plan = state.get("plan")
    if plan:
        lines += ["", "## Requirements traceability", "", "| Task | Status | Covers |", "| --- | --- | --- |"]
        for task in plan["tasks"]:
            live = state["tasks"].get(task["id"], task)
            lines.append(f"| {task['id']} | {live.get('status', '?')} | {', '.join(task.get('covers', []))} |")
    lines += ["", "## Open limitations", "", state.get("acceptance_summary", ""), ""]
    return "\n".join(lines)


def render_all(root: Path, state: dict[str, Any]) -> None:
    pdir = project_path(root, state["project_id"])
    config = project_config(root, state)
    # Project identity and discovery-derived artifacts
    write_text_atomic(pdir / "IDEA.md", "# Original Idea\n\n" + state["idea"] + "\n")
    write_text_atomic(pdir / "README.md",
                      f"# Orchestration Project `{state['project_id']}`\n\n"
                      "Stage is authoritative in STATE.md and state.json. Mutate only through orchestration/orchctl.py.\n")
    discovery = state.get("discovery")
    if discovery:
        write_text_atomic(pdir / "REQUIREMENTS.md", render_requirements(discovery, state["idea"]))
        write_text_atomic(pdir / "ASSUMPTIONS.md", render_assumptions(discovery))
    # Plan-derived artifacts
    plan = state.get("plan")
    if plan:
        write_text_atomic(pdir / "ARCHITECTURE.md", render_architecture(plan))
        write_text_atomic(pdir / "PLAN.md", render_plan(plan, state))
        write_text_atomic(pdir / "EXECUTION_DAG.md", render_dag(plan, state))
        write_text_atomic(pdir / "WAVES.md", render_waves(plan, state))
        for tid, task in state["tasks"].items():
            write_text_atomic(pdir / "TASKS" / f"{tid}.md",
                              render_task({**task, "plan_version": task.get("plan_version", state["plan_version"])}))
        for path in (pdir / "TASKS").glob("*.md"):
            if path.stem not in state["tasks"]:
                path.unlink()
    model_summary = model_consistency_summary(root, state, config)
    write_text_atomic(pdir / "STATE.md", render_state(state, config, model_summary))
    write_text_atomic(pdir / "RECOVERY.md", render_recovery(state, config))
    write_text_atomic(pdir / "CHANGELOG.md", render_changelog(state))
    write_text_atomic(pdir / "AGENT_ASSIGNMENTS.md", render_assignments(state))
    write_text_atomic(pdir / "REVIEWS" / "index.md", render_review_index(state))
    write_text_atomic(pdir / "DECISIONS.md", render_decisions(state))
    write_text_atomic(pdir / "PLANNING" / "ALTERNATIVES.md", render_alternatives(state))
    for filename, content in render_quality(state, config).items():
        write_text_atomic(pdir / "QUALITY" / filename, content)
    if state["stage"] == "ACCEPTED":
        write_text_atomic(pdir / "FINAL_ACCEPTANCE.md", render_final_acceptance(state, model_summary))
    elif (pdir / "FINAL_ACCEPTANCE.md").exists():
        # A reopened/replanned project is no longer accepted; stale acceptance evidence must not linger.
        (pdir / "FINAL_ACCEPTANCE.md").unlink()


def init_project_dirs(pdir: Path) -> None:
    for sub in ("TASKS", "REVIEWS/planning", "REVIEWS/execution", "REVIEWS/final", "QUALITY",
                "DECISIONS", "FAILURES", "RESULTS", "BASELINES", "PLANNING", "PLANNING/versions"):
        (pdir / sub).mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- commands: init & reads

def repo_input_file(root: Path, arg: str, what: str) -> Path:
    candidate = Path(arg)
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    try:
        rel = resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        raise OrchError(f"{what} must be inside the repository: {arg}")
    if is_secret_file_path(rel):
        raise OrchError(f"{what} may not reference a secret/env path: {arg}")
    if not resolved.is_file():
        raise OrchError(f"{what} not found: {arg}")
    return resolved


def cmd_init(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    if args.idea_file:
        idea = repo_input_file(root, args.idea_file, "idea file").read_text(encoding="utf-8").strip()
    else:
        idea = (args.idea or "").strip()
    if not idea:
        raise OrchError("provide --idea or --idea-file with a non-empty idea")
    config = load_config(root)
    if args.config:
        config = read_json(repo_input_file(root, args.config, "config file"))
    with state_lock(root, exclusive=True):
        ids = list_project_ids(root)
        # Fail-closed model resolution: actual runtime session model only, no env/config fallback.
        resolved_model, _resolve_error = resolve_runtime_model(root, require=True)
        assert resolved_model is not None
        inspection = inspect_model_configuration(root, resolved_model["model_id"], config)
        if inspection["errors"]:
            raise OrchError("model policy blocks initialization: " + "; ".join(inspection["errors"][:8]))
        for existing_pid in ids:
            try:
                existing = load_state(root, existing_pid)
            except OrchError:
                continue
            if any(t.get("status") == "IN_PROGRESS" for t in existing.get("tasks", {}).values()):
                raise OrchError(
                    "cannot initialize/switch ACTIVE_PROJECT while project "
                    f"{existing_pid} has IN_PROGRESS tasks; finish/abort them first"
                )
        if args.project_id:
            pid = args.project_id
            if pid in ids:
                raise OrchError(f"project already exists: {pid}")
        else:
            pid = f"{datetime.now(timezone.utc).strftime('%Y%m%d')}-{slugify(idea)}"
            suffix = 2
            base = pid
            while pid in ids:
                pid = f"{base}-{suffix}"
                suffix += 1
        pdir = project_path(root, pid)
        init_project_dirs(pdir)
        write_json_atomic(pdir / "config.json", config)
        lock_at = now()
        opencode_version = detect_opencode_version(root)
        _plugin_token, plugin_token_sha256 = ensure_plugin_token(root)
        model_lock = {
            "model_id": resolved_model["model_id"],
            "provider_id": resolved_model["provider_id"],
            "model": resolved_model["model"],
            "variant": resolved_model["variant"],
            "version": 1,
            "created_at": lock_at,
            "source": resolved_model["source"],
            "source_session_id": resolved_model.get("source_session_id"),
            "orchestrator_sessions": [resolved_model.get("source_session_id")]
            if resolved_model.get("source_session_id") else [],
            "plugin_sha256": inspection["plugin_sha256"],
            "plugin_token_sha256": plugin_token_sha256,
            "context": {
                "entry_point": "orchctl init",
                "opencode_version": opencode_version,
                "working_directory": str(root),
                "source": resolved_model["source"],
            },
            "migrations": [],
            "delegation_checks": [],
            "runtime_observations": [],
            "violations": [],
        }
        state: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION, "project_id": pid, "idea": idea,
            "created_at": now(), "updated_at": now(), "profile": args.profile or config.get("profile", "standard"),
            "stage": "DISCOVERY", "plan_version": 0, "approved_plan_version": None,
            "current_wave": None, "wave_order": [], "waves": {}, "tasks": {}, "reviews": [],
            "requirements": None, "plan": None, "discovery": None,
            "recovery": {"attempts": 0, "max_attempts": config["limits"]["max_recovery_attempts"],
                         "problem": None, "alternatives": [], "chosen": None, "rationale": None},
            "replan_count": 0, "plan_round": 0, "final_round": 0,
            "blockers": [], "approvals": [], "decisions": [], "failures": [],
            "history": [], "counters": {},
            "project": {"model_lock": model_lock},
            "metrics": {"tasks_completed": 0, "tasks_failed": 0, "retries": 0, "reviews": 0,
                        "findings_total": 0, "blocking_findings_resolved": 0},
        }
        record(state, "project_initialized", idea_chars=len(idea),
               model_id=resolved_model["model_id"], model_lock_version=1)
        record(state, "model_lock_created", model_id=resolved_model["model_id"],
               provider_id=resolved_model["provider_id"], model=resolved_model["model"],
               variant=resolved_model["variant"], version=1, source=resolved_model["source"],
               source_session_id=resolved_model.get("source_session_id"),
               plugin_sha256=inspection["plugin_sha256"],
               plugin_token_sha256=plugin_token_sha256, created_at=lock_at,
               context=model_lock["context"])
        write_text_atomic(pdir / "IDEA.md", "# Original Idea\n\n" + idea + "\n")
        write_text_atomic(pdir / "README.md", f"# Orchestration Project `{pid}`\n\nStage is authoritative in STATE.md and state.json. Mutate only through orchestration/orchctl.py.\n")
        save_state(root, state)
        write_text_atomic(root / ".autonomous" / "ACTIVE_PROJECT", pid + "\n")
    return {"ok": True, "project_id": pid, "project_dir": str(pdir), "stage": state["stage"],
            "model_lock": model_lock["model_id"]}


def cmd_status(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=False):
        state = load_state(root, pid)
    config = project_config(root, state)
    summary = model_consistency_summary(root, state, config)
    return {
        "project_id": pid, "stage": state["stage"], "plan_version": state["plan_version"],
        "approved_plan_version": state.get("approved_plan_version"), "current_wave": state.get("current_wave"),
        "updated_at": state["updated_at"],
        "tasks": {k: v["status"] for k, v in state["tasks"].items()},
        "waves": {k: v["status"] for k, v in state["waves"].items()},
        "model_lock": summary["model_lock"],
        "model_consistency": summary["model_consistency"],
        "next_actions": next_actions(state, config),
    }


def cmd_show(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=False):
        state = load_state(root, pid)
    return state


def collect_validation(root: Path, state: dict[str, Any]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    pdir = project_path(root, state["project_id"])
    config = project_config(root, state)
    blocking = blocking_severities(config)
    stage = state["stage"]
    model_summary = model_consistency_summary(root, state, config)
    for model_error in model_summary["errors"]:
        errors.append(f"model consistency: {model_error}")
    for violation in model_summary["open_violations"]:
        errors.append(
            f"model consistency violation {violation.get('id')}: expected "
            f"{violation.get('expected_model_id')} actual {violation.get('actual_model_id')} "
            f"agent {violation.get('agent')} stage {violation.get('stage')} "
            f"remediation: {violation.get('remediation')}"
        )

    if stage not in STAGES:
        errors.append(f"invalid stage {stage}")
    if state.get("profile") not in ("basic", "standard", "strict"):
        warnings.append(f"unusual profile {state.get('profile')}")
    if not (pdir / "IDEA.md").exists() or not (pdir / "IDEA.md").read_text(encoding="utf-8").strip():
        errors.append("IDEA.md missing or empty")
    if (pdir / "STATE.md").exists():
        if (pdir / "STATE.md").read_text(encoding="utf-8") != render_state(state, config, model_summary):
            errors.append("STATE.md is out of sync with state.json (run a mutating orchctl command or `orchctl render`)")
    else:
        errors.append("STATE.md missing")

    accepted_mc = state.get("accepted_model_consistency")
    lock_state = ((state.get("project") or {}).get("model_lock") or {}) if isinstance(state.get("project"), dict) else {}
    if stage == "ACCEPTED" or accepted_mc is not None:
        if not isinstance(accepted_mc, dict):
            errors.append("accepted project/model summary accepted_model_consistency missing")
        else:
            if accepted_mc.get("locked_model_id") != lock_state.get("model_id"):
                errors.append("accepted_model_consistency locked_model_id differs from current model lock")
            if accepted_mc.get("lock_version") != lock_state.get("version"):
                errors.append("accepted_model_consistency lock_version differs from current model lock version")
            if accepted_mc.get("overall") not in ("VERIFIED", "CONFIGURATION_VERIFIED") or not accepted_mc.get("pass"):
                errors.append("accepted_model_consistency is not a passing consistency summary")
    if stage == "BLOCKED":
        effective = state.get("blocked_from")
        if effective not in STAGES or effective in ("BLOCKED", "ACCEPTED"):
            errors.append(f"BLOCKED stage has invalid blocked_from: {effective!r}")
            effective = "PLANNING"
    else:
        effective = stage
    advanced = effective not in ("DISCOVERY",)
    if advanced:
        for name in ("REQUIREMENTS.md", "ASSUMPTIONS.md"):
            if not (pdir / name).exists():
                errors.append(f"{name} missing for stage {stage}")
        if not state.get("requirements"):
            errors.append("requirements summary missing in state")
    plan_stages = ("PLAN_REVIEW", "PLAN_APPROVED", "EXECUTING", "FINAL_REVIEW", "REMEDIATION", "ACCEPTED")
    if effective in plan_stages:
        for name in ("ARCHITECTURE.md", "PLAN.md", "WAVES.md", "EXECUTION_DAG.md"):
            if not (pdir / name).exists():
                errors.append(f"{name} missing for stage {stage}")
    # Source evidence hashes are verified whenever the imported state exists, including PLANNING.
    if state.get("discovery") is not None:
        disc_path = pdir / "PLANNING" / "discovery.json"
        req_sha = (state.get("requirements") or {}).get("sha256")
        if not disc_path.exists():
            errors.append("discovery source missing: PLANNING/discovery.json")
        elif not req_sha:
            errors.append("discovery source sha256 missing in state")
        elif hash_file(disc_path) != req_sha:
            errors.append("discovery source hash mismatch (modified after import): PLANNING/discovery.json")
    if state.get("plan") is not None:
        source = pdir / "PLANNING" / f"plan-v{state['plan_version']}.json"
        plan_sha = state["plan"].get("sha256")
        if not source.exists():
            errors.append(f"plan source missing: {source.relative_to(root)}")
        elif not plan_sha:
            errors.append("plan source sha256 missing in state")
        elif hash_file(source) != plan_sha:
            errors.append(f"plan source hash mismatch (modified after import): {source.relative_to(root)}")
    if effective in plan_stages:
        if not state.get("discovery"):
            errors.append("discovery object missing in state")
        if not state.get("plan"):
            errors.append("plan object missing in state")
        if state.get("plan") and state.get("discovery"):
            requirement_ids = {item["id"] for key in ("functional_requirements", "non_functional_requirements", "user_stories")
                               for item in state["discovery"].get(key, [])}
            covered = {c for task in state["plan"].get("tasks", []) for c in task.get("covers", [])}
            missing_cov = sorted(requirement_ids - covered)
            if missing_cov:
                errors.append("plan does not cover requirements: " + ", ".join(missing_cov))

    tasks = state["tasks"]
    waves = state["waves"]
    for tid, task in tasks.items():
        if task.get("status") not in TASK_STATUSES:
            errors.append(f"task {tid} has invalid status {task.get('status')}")
        if tid != task.get("id"):
            errors.append(f"task key/id mismatch for {tid}")
        if task.get("wave") not in waves:
            errors.append(f"task {tid} references missing wave {task.get('wave')}")
        if not (pdir / "TASKS" / f"{tid}.md").exists():
            errors.append(f"task file missing: TASKS/{tid}.md")
        for dep in task.get("depends_on", []):
            if dep not in tasks:
                errors.append(f"task {tid} depends on missing task {dep}")
        lock_for_task = ((state.get("project") or {}).get("model_lock") or {}) if isinstance(state.get("project"), dict) else {}
        current_lock_version = lock_for_task.get("version")
        if task.get("status") != "PENDING" and task.get("model_lock_version") == current_lock_version:
            if task.get("model") != lock_for_task.get("model_id"):
                errors.append(f"task {tid} model {task.get('model')} differs from current lock {lock_for_task.get('model_id')}")
            if task.get("status") == "IN_PROGRESS" and task.get("session_id") and task.get("model_verification") == "MISMATCH":
                errors.append(f"in-progress task {tid} has a model-lock MISMATCH; block/resolve before continuing")
            if task.get("status") == "COMPLETED" and task.get("session_id") and task.get("model_verification") != "VERIFIED":
                errors.append(f"completed task {tid} has a session_id but no matching runtime model observation (model_verification={task.get('model_verification')})")
            if task.get("status") == "COMPLETED" and task.get("model_verification") == "MISMATCH":
                errors.append(f"completed task {tid} has model_verification MISMATCH")
        if task.get("status") == "IN_PROGRESS" and task.get("model_lock_version") != current_lock_version:
            errors.append(f"in-progress task {tid} was not assigned under the current model lock version")
        if task.get("status") == "COMPLETED":
            if not task.get("completed_at"):
                errors.append(f"completed task {tid} has no completed_at")
            rp = task.get("result_file")
            if not rp or not (root / rp).exists():
                errors.append(f"completed task {tid} result file missing")
            else:
                if task.get("result_sha256") and hash_file(root / rp) != task["result_sha256"]:
                    errors.append(f"completed task {tid} result file changed after registration")
                try:
                    result = read_json(root / rp)
                    if result.get("status") != "completed":
                        errors.append(f"task {tid} result file status is not completed")
                    changed = result.get("files_changed", [])
                    if not isinstance(changed, list):
                        errors.append(f"task {tid} result files_changed invalid")
                        changed = []
                    if result.get("agent") != task.get("agent"):
                        errors.append(f"task {tid} result agent does not match assignment")
                    if result.get("summary") != task.get("summary"):
                        errors.append(f"task {tid} result summary differs from state")
                    for file in changed:
                        try:
                            rel = normalize_rel(file, "files_changed item")
                        except OrchError as exc:
                            errors.append(f"task {tid}: {exc}")
                            continue
                        if not any(path_matches(rel, normalize_pattern(pat)) for pat in task["owned_paths"]):
                            errors.append(f"completed task {tid} changed unowned path {rel}")
                    if set(result.get("files_changed", [])) != set(task.get("files_changed", [])):
                        errors.append(f"task {tid} files_changed differs between state and result file")
                    tests = result.get("tests", [])
                    if task.get("testing_required", True):
                        if not tests or any(t.get("exit_code") != 0 for t in tests if isinstance(t, dict)):
                            errors.append(f"completed task {tid} lacks passing test evidence")
                    elif any(t.get("exit_code") != 0 for t in tests if isinstance(t, dict)):
                        errors.append(f"completed task {tid} has failing test evidence")
                    deliverables = task.get("deliverables") or result.get("deliverables") or []
                    if not deliverables:
                        errors.append(f"completed task {tid} has no recorded deliverables")
                    for item in deliverables:
                        try:
                            rel = normalize_rel(item, "deliverable")
                        except OrchError as exc:
                            errors.append(f"task {tid}: {exc}")
                            continue
                        if is_protected_file_path(rel):
                            errors.append(f"completed task {tid} deliverable is protected: {item}")
                        elif not any(path_matches(rel, normalize_pattern(pat)) for pat in task["owned_paths"]):
                            errors.append(f"completed task {tid} deliverable is outside owned paths: {item}")
                        elif rel not in task.get("files_changed", []):
                            errors.append(f"completed task {tid} deliverable was not changed by the task: {item}")
                        if not is_regular_repo_file(root, rel):
                            errors.append(f"completed task {tid} deliverable missing or not a regular repo file: {item}")
                except OrchError as exc:
                    errors.append(f"task {tid} result invalid: {exc}")
        if task.get("status") in ("FAILED", "BLOCKED") and task.get("result_file"):
            rp2 = task.get("result_file")
            if not (root / rp2).exists():
                errors.append(f"failed/blocked task {tid} result file missing")
            elif task.get("result_sha256") and hash_file(root / rp2) != task["result_sha256"]:
                errors.append(f"failed/blocked task {tid} result file changed after registration")
        if task.get("status") == "IN_PROGRESS":
            if not task.get("agent") or not task.get("model"):
                errors.append(f"in-progress task {tid} missing agent/model")
            if not task.get("session_id"):
                warnings.append(f"in-progress task {tid} has no recorded OpenCode session id; recovery cannot verify it is running")
        if task.get("status") == "FAILED" and not task.get("failure"):
            errors.append(f"failed task {tid} has no failure record")

    for wid, wave in waves.items():
        if wave.get("status") not in WAVE_STATUSES:
            errors.append(f"wave {wid} has invalid status {wave.get('status')}")
        if wid != wave.get("id"):
            errors.append(f"wave key/id mismatch for {wid}")
        for tid in wave.get("tasks", []):
            if tid not in tasks:
                errors.append(f"wave {wid} references missing task {tid}")
            elif tasks[tid].get("wave") != wid:
                errors.append(f"task {tid} wave mismatch with wave {wid}")
        if wave.get("status") == "ACCEPTED":
            for tid in wave.get("tasks", []):
                if tid in tasks and tasks[tid]["status"] != "COMPLETED":
                    errors.append(f"accepted wave {wid} contains non-completed task {tid}")
            for dim in config["quality"]["wave_required_review_dimensions"]:
                ok = [r for r in state["reviews"] if r["phase"] == "execution" and r.get("wave") == wid
                      and r.get("wave_generation") == wave.get("generation") and r["dimension"] == dim and r["verdict"] == "PASS"]
                if not ok:
                    errors.append(f"accepted wave {wid} lacks PASS review for {dim} in current generation")
    if state.get("current_wave"):
        cw = state["current_wave"]
        if cw not in waves:
            errors.append(f"current_wave {cw} not found")
        elif waves[cw]["status"] != "IN_PROGRESS":
            errors.append(f"current_wave {cw} is not IN_PROGRESS")

    # workflow-stage invariants
    if stage in ("PLAN_REVIEW", "PLAN_APPROVED", "EXECUTING", "FINAL_REVIEW", "REMEDIATION", "ACCEPTED"):
        if state["plan_version"] < 1:
            errors.append("plan_version must be >= 1")
    if stage == "PLAN_APPROVED":
        if state.get("approved_plan_version") != state["plan_version"]:
            errors.append("PLAN_APPROVED requires approved_plan_version == plan_version")
    if stage in ("EXECUTING", "FINAL_REVIEW", "ACCEPTED"):
        if state.get("approved_plan_version") != state["plan_version"] and stage != "EXECUTING":
            errors.append(f"{stage} requires an approved current plan")
        if any(w["status"] == "PENDING" and w["id"] == state.get("current_wave") for w in waves.values()):
            errors.append("current wave is pending")
    if stage == "FINAL_REVIEW":
        if any(w["status"] != "ACCEPTED" for w in waves.values()):
            errors.append("FINAL_REVIEW requires every wave ACCEPTED")
        if state.get("current_wave") is not None:
            errors.append("FINAL_REVIEW requires no current wave")
    if stage == "ACCEPTED":
        if any(w["status"] != "ACCEPTED" for w in waves.values()):
            errors.append("ACCEPTED requires every wave ACCEPTED")
        for dim in config["quality"]["final_required_review_dimensions"]:
            ok = [r for r in state["reviews"] if r["phase"] == "final" and r.get("round") == state["final_round"]
                  and r["dimension"] == dim and r["verdict"] == "PASS"]
            if not ok:
                errors.append(f"ACCEPTED requires PASS final review for {dim} in round {state['final_round']}")

    # open blocking findings / blockers / approvals
    open_blocking = [f for r in state["reviews"] for f in r["findings"]
                     if f["status"] == "OPEN" and f["severity"] in blocking]
    if stage == "PLAN_APPROVED":
        # current plan reviews are checked at approval; old open findings should have been resolved.
        if open_blocking:
            errors.append("PLAN_APPROVED has open blocking findings: " + ", ".join(f["id"] for f in open_blocking))
        for dim in config["quality"]["plan_required_review_dimensions"]:
            ok = [r for r in state["reviews"] if r["phase"] == "planning" and r.get("plan_version") == state["plan_version"]
                  and r["dimension"] == dim and r["verdict"] == "PASS"]
            if not ok:
                errors.append(f"PLAN_APPROVED lacks planning PASS review for {dim}")
    if stage == "ACCEPTED":
        if open_blocking:
            errors.append("ACCEPTED has open blocking findings: " + ", ".join(f["id"] for f in open_blocking))
        if [b for b in state["blockers"] if b["status"] == "OPEN"]:
            errors.append("ACCEPTED has open blockers")
    if stage == "BLOCKED" and not [b for b in state["blockers"] if b["status"] == "OPEN"]:
        errors.append("BLOCKED stage has no open blocker")

    # ownership conflicts among concurrent writers
    running = [t for t in tasks.values() if t["status"] == "IN_PROGRESS"]
    if len(running) > config["limits"]["max_concurrent_writers"]:
        errors.append("too many IN_PROGRESS tasks")
    for i, a in enumerate(running):
        for b in running[i + 1:]:
            # Separate trees (one shared, one explicit worktree, or two different
            # worktrees) do not share a filesystem tree and therefore cannot collide.
            if (a.get("worktree") or None) != (b.get("worktree") or None):
                continue
            for pa in a["owned_paths"]:
                for pb in b["owned_paths"]:
                    if patterns_overlap(normalize_pattern(pa), normalize_pattern(pb)):
                        errors.append(f"ownership conflict: {a['id']} ({pa}) overlaps {b['id']} ({pb})")

    # duplicates and references
    review_ids = [r["id"] for r in state["reviews"]]
    if len(review_ids) != len(set(review_ids)):
        errors.append("duplicate review ids")
    finding_ids = [f["id"] for r in state["reviews"] for f in r["findings"]]
    if len(finding_ids) != len(set(finding_ids)):
        errors.append("duplicate finding ids")
    for r in state["reviews"]:
        rpath = root / r["file"]
        if not rpath.exists():
            errors.append(f"review {r['id']} evidence file missing: {r['file']}")
        elif not r.get("sha256"):
            errors.append(f"review {r['id']} evidence hash missing")
        elif hash_file(rpath) != r["sha256"]:
            errors.append(f"review {r['id']} evidence file changed after registration: {r['file']}")
    for d in state["decisions"]:
        if not (root / d["file"]).exists():
            errors.append(f"decision {d['id']} file missing: {d['file']}")
    for alt in state.get("recovery", {}).get("alternatives", []):
        alt_path = root / alt["file"]
        if not alt_path.exists():
            errors.append(f"alternative {alt['id']} file missing: {alt['file']}")
        elif alt.get("sha256") and hash_file(alt_path) != alt["sha256"]:
            errors.append(f"alternative {alt['id']} file changed after registration")
    for ptask in (state.get("plan") or {}).get("tasks", []):
        live = tasks.get(ptask["id"])
        if live and live.get("status") == "COMPLETED":
            for field in ("wave", "covers", "owned_paths", "agent_profile"):
                a, b = live.get(field), ptask.get(field)
                if isinstance(a, list) and isinstance(b, list):
                    if sorted(a) != sorted(b):
                        errors.append(f"completed task {ptask['id']} {field} differs between state plan and task state")
                elif a != b:
                    errors.append(f"completed task {ptask['id']} {field} differs between state plan and task state")
    for tid, live in tasks.items():
        if live.get("status") == "COMPLETED" and not any(t["id"] == tid for t in (state.get("plan") or {}).get("tasks", [])):
            errors.append(f"completed task {tid} is missing from the current plan")

    # DAG checks derived from state
    try:
        check_acyclic(list(tasks), {t: tasks[t].get("depends_on", []) for t in tasks}, "task")
        check_acyclic(list(waves), {w: waves[w].get("depends_on", []) for w in waves}, "wave")
    except OrchError as exc:
        errors.append(str(exc))
    for wid, wave in waves.items():
        for dep in wave.get("depends_on", []):
            if dep not in waves:
                errors.append(f"wave {wid} depends on missing wave {dep}")
        if wave["status"] == "IN_PROGRESS":
            for dep in wave.get("depends_on", []):
                if dep in waves and waves[dep]["status"] != "ACCEPTED":
                    errors.append(f"in-progress wave {wid} has unaccepted dependency {dep}")

    return errors, warnings


def cmd_validate(root: Path, args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=False):
        state = load_state(root, pid)
        errors, warnings = collect_validation(root, state)
    config = project_config(root, state)
    summary = model_consistency_summary(root, state, config)
    result = {"ok": not errors, "project_id": pid, "stage": state["stage"], "errors": errors, "warnings": warnings,
              "model_lock": summary["model_lock"], "model_consistency": summary["model_consistency"],
              "counts": {"errors": len(errors), "warnings": len(warnings)}}
    return result, (0 if not errors else 1)


def cmd_recover(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=False):
        state = load_state(root, pid)
        errors, warnings = collect_validation(root, state)
    config = project_config(root, state)
    summary = model_consistency_summary(root, state, config)
    in_progress = [
        {"task_id": t["id"], "agent": t.get("agent"), "model": t.get("model"), "session_id": t.get("session_id"),
         "model_verification": t.get("model_verification"),
         "worktree": t.get("worktree"), "owned_paths": t["owned_paths"], "attempts": t["attempts"]}
        for t in state["tasks"].values() if t["status"] == "IN_PROGRESS"
    ]
    remediation = {
        "missing_observation": "Verify the model-lock plugin is loaded and SHA-256 valid; then task-abort + task-retry/rerun within attempts; never forge an observation.",
        "violation": "Do not switch models. Human runs model-violation-resolve with evidence, or approves model-migrate; then retry the locked model.",
        "provider_unavailable": "Wait/retry the exact locked model within bounded retry policy or block with evidence; never select/fallback to another model/provider.",
    }
    return {"project_id": pid, "stage": state["stage"], "plan_version": state["plan_version"],
            "current_wave": state.get("current_wave"), "validation_errors": errors, "warnings": warnings,
            "model_lock": summary["model_lock"], "model_consistency": summary["model_consistency"],
            "model_remediation": remediation,
            "in_progress": in_progress, "next_actions": next_actions(state, config),
            "resume_from": "latest verified checkpoint; do not assume in_progress work completed without checking session and deliverables"}


def cmd_list(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    rows = []
    for pid in list_project_ids(root):
        state = load_state(root, pid)
        rows.append({"project_id": pid, "stage": state["stage"], "plan_version": state["plan_version"],
                     "current_wave": state.get("current_wave"), "updated_at": state["updated_at"]})
    return {"projects": rows}


def cmd_config_show(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    return load_config(root)


def cmd_render(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_render")
        save_state(root, state)
    return {"ok": True, "project_id": pid}


# --------------------------------------------------------------------------- commands: discovery/planning

def archive_current_plan(root: Path, state: dict[str, Any]) -> None:
    version = state["plan_version"]
    if version < 1:
        return
    pdir = project_path(root, state["project_id"])
    target = pdir / "PLANNING" / "versions" / f"v{version}"
    if target.exists():
        return
    target.mkdir(parents=True, exist_ok=True)
    for name in ("PLAN.md", "WAVES.md", "EXECUTION_DAG.md", "ARCHITECTURE.md"):
        src = pdir / name
        if src.exists():
            shutil.copy2(src, target / name)
    tasks_dir = pdir / "TASKS"
    if tasks_dir.exists():
        shutil.copytree(tasks_dir, target / "TASKS", dirs_exist_ok=True)
    source = pdir / "PLANNING" / f"plan-v{version}.json"
    if source.exists():
        shutil.copy2(source, target / "plan.json")


def cmd_discovery_import(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_discovery_import")
        if state["stage"] != "DISCOVERY":
            raise OrchError(f"discovery-import requires stage DISCOVERY, current stage is {state['stage']}")
        pdir = project_path(root, pid)
        source = locate_input(root, pdir, args.file)
        require_under(source, pdir, "discovery input")
        data = validate_discovery(read_json(source))
        canon = pdir / "PLANNING" / "discovery.json"
        if source.resolve() != canon.resolve():
            write_json_atomic(canon, data)
        state["discovery"] = data
        state["requirements"] = {
            "sha256": hash_file(canon),
            "functional": len(data["functional_requirements"]),
            "non_functional": len(data["non_functional_requirements"]),
            "user_stories": len(data["user_stories"]),
            "assumptions": len(data["assumptions"]),
            "open_questions": len(data["open_questions"]),
            "source": rel_to_root(root, canon),
        }
        write_text_atomic(pdir / "REQUIREMENTS.md", render_requirements(data, state["idea"]))
        write_text_atomic(pdir / "ASSUMPTIONS.md", render_assumptions(data))
        state["stage"] = "PLANNING"
        record(state, "discovery_completed", functional=state["requirements"]["functional"],
               non_functional=state["requirements"]["non_functional"], source=rel_to_root(root, canon))
        save_state(root, state)
    return {"ok": True, "project_id": pid, "stage": state["stage"], "requirements": state["requirements"]}


def persist_plan(root: Path, state: dict[str, Any], data: dict[str, Any], source: Path) -> None:
    pdir = project_path(root, state["project_id"])
    config_path = pdir / "config.json"
    config = read_json(config_path) if config_path.exists() else load_config(root)
    previous_version = state["plan_version"]
    if previous_version >= 1:
        if state.get("current_wave"):
            raise OrchError("cannot import a new plan while a wave is active; finish or replan first")
        if any(t["status"] == "IN_PROGRESS" for t in state["tasks"].values()):
            raise OrchError("cannot import a new plan while tasks are IN_PROGRESS")
        archive_current_plan(root, state)
    version = previous_version + 1
    data = copy.deepcopy(data)
    data["plan_version"] = version
    validate_plan(data, root, config, state.get("discovery"))
    expected = state.get("plan", {}).get("plan_version") if state.get("plan") else 0
    if expected and expected != previous_version:
        raise OrchError("internal plan version mismatch")

    old_tasks = state["tasks"]
    old_waves = state["waves"]
    new_tasks: dict[str, Any] = {}
    for t in data["tasks"]:
        tid = t["id"]
        if tid in old_tasks and old_tasks[tid]["status"] == "COMPLETED":
            old = old_tasks[tid]
            immutable = ("wave", "title", "objective", "description", "expected_output", "inputs",
                         "depends_on", "owned_paths", "agent_profile", "covers", "complexity", "risk",
                         "acceptance_criteria", "testing_required", "review_required")
            changed_fields = []
            for field in immutable:
                if field in ("testing_required", "review_required"):
                    a, b = old.get(field, True), t.get(field, True)
                else:
                    a, b = old.get(field), t.get(field)
                if isinstance(a, list) and isinstance(b, list):
                    if sorted(a) != sorted(b):
                        changed_fields.append(field)
                elif a != b:
                    changed_fields.append(field)
            if changed_fields:
                raise OrchError(f"replan cannot change metadata of completed task {tid}: {', '.join(changed_fields)}")
            new_tasks[tid] = old
        else:
            new_tasks[tid] = {
                "id": tid, "wave": t["wave"], "title": t["title"], "objective": t["objective"],
                "description": t["description"], "expected_output": t["expected_output"],
                "inputs": t.get("inputs", []), "depends_on": t.get("depends_on", []),
                "owned_paths": t["owned_paths"], "agent_profile": t["agent_profile"],
                "covers": t["covers"], "complexity": t["complexity"],
                "risk": t["risk"], "acceptance_criteria": t["acceptance_criteria"],
                "testing_required": t.get("testing_required", True),
                "review_required": t.get("review_required", True),
                "status": "PENDING", "agent": None, "model": None, "model_lock_version": None,
                "model_verification": None, "session_id": None,
                "worktree": None, "attempts": 0, "started_at": None, "completed_at": None,
                "files_changed": [], "tests": [], "result_file": None, "failure": None,
                "summary": None, "plan_version": version,
            }
    # completed tasks must remain in the new plan
    for tid, old in old_tasks.items():
        if old["status"] == "COMPLETED" and tid not in new_tasks:
            raise OrchError(f"replan removes completed task {tid}; preserve completed work")
    new_waves: dict[str, Any] = {}
    for w in data["waves"]:
        wid = w["id"]
        old = old_waves.get(wid)
        if old and old["status"] == "ACCEPTED":
            if sorted(old["tasks"]) != sorted(w["tasks"]):
                raise OrchError(f"accepted wave {wid} cannot change task membership during replanning")
            new_waves[wid] = old
        else:
            new_waves[wid] = {
                "id": wid, "objective": w["objective"], "depends_on": w.get("depends_on", []),
                "tasks": w["tasks"], "expected_outputs": w["expected_outputs"],
                "integration_requirements": w["integration_requirements"],
                "review_gates": w["review_gates"], "completion_criteria": w["completion_criteria"],
                "status": "PENDING",
                "generation": int(old.get("generation", 0)) if old else 0,
                "failed_review_rounds": 0,
                "started_at": None, "accepted_at": None,
            }
    for wid, old in old_waves.items():
        if old["status"] == "ACCEPTED" and wid not in new_waves:
            raise OrchError(f"replan removes accepted wave {wid}; preserve accepted waves")

    state["plan_version"] = version
    state["approved_plan_version"] = None
    state["current_wave"] = None
    state["plan"] = data
    state["plan"]["plan_version"] = version
    state["tasks"] = new_tasks
    state["waves"] = new_waves
    state["wave_order"] = [w["id"] for w in data["waves"]]
    canonical_plan = pdir / "PLANNING" / f"plan-v{version}.json"
    write_json_atomic(canonical_plan, data)
    state["plan"]["sha256"] = hash_file(canonical_plan)
    write_text_atomic(pdir / "ARCHITECTURE.md", render_architecture(data))
    write_text_atomic(pdir / "PLAN.md", render_plan(data, state))
    write_text_atomic(pdir / "EXECUTION_DAG.md", render_dag(data, state))
    for tid, task in new_tasks.items():
        if task["status"] != "COMPLETED":
            write_text_atomic(pdir / "TASKS" / f"{tid}.md", render_task({**task, "plan_version": version}))
    # remove task files that are no longer in the active plan (archived above)
    active = set(new_tasks)
    for path in (pdir / "TASKS").glob("*.md"):
        if path.stem not in active:
            path.unlink()
    state["stage"] = "PLAN_REVIEW"
    record(state, "plan_imported", version=version, replan=previous_version >= 1,
           tasks=len(new_tasks), waves=len(new_waves))


def cmd_plan_import(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_plan_import")
        if state["stage"] not in ("PLANNING", "REMEDIATION"):
            raise OrchError(f"plan-import requires stage PLANNING, current stage is {state['stage']}")
        if state["stage"] == "REMEDIATION":
            config = project_config(root, state)
            max_replans = config["limits"].get("max_replans", 5)
            if state.get("replan_count", 0) >= max_replans:
                raise OrchError(f"replan limit reached ({max_replans}); remediation plan-import rejected")
            state["replan_count"] = state.get("replan_count", 0) + 1
        pdir = project_path(root, pid)
        source = locate_input(root, pdir, args.file)
        require_under(source, pdir, "plan input")
        data = read_json(source)
        if not isinstance(data, dict):
            raise OrchError("plan input must be a JSON object")
        persist_plan(root, state, data, source)
        save_state(root, state)
    return {"ok": True, "project_id": pid, "stage": state["stage"], "plan_version": state["plan_version"],
            "task_count": len(state["tasks"]), "wave_count": len(state["waves"])}


def cmd_plan_reject(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_plan_reject")
        if state["stage"] != "PLAN_REVIEW":
            raise OrchError(f"plan-reject requires stage PLAN_REVIEW, current stage is {state['stage']}")
        config = project_config(root, state)
        max_rounds = config["limits"]["max_plan_rounds"]
        if state.get("plan_round", 0) >= max_rounds:
            raise OrchError(f"plan review round limit reached ({max_rounds}); use recovery-start or block with evidence")
        state["plan_round"] = state.get("plan_round", 0) + 1
        state["stage"] = "PLANNING"
        record(state, "plan_rejected", reason=args.reason, version=state["plan_version"], round=state["plan_round"])
        save_state(root, state)
    return {"ok": True, "project_id": pid, "stage": state["stage"], "plan_round": state["plan_round"]}


def cmd_plan_approve(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        config = read_json(project_path(root, pid) / "config.json")
        require_model_consistency(root, state, config, "plan approval")
        enforce_current_session_model(root, state, config, "plan approval")
        if state["stage"] != "PLAN_REVIEW":
            raise OrchError(f"plan-approve requires stage PLAN_REVIEW, current stage is {state['stage']}")
        version = args.version if args.version is not None else state["plan_version"]
        if version != state["plan_version"]:
            raise OrchError(f"plan version mismatch: requested {version}, current {state['plan_version']}")
        blocking = blocking_severities(config)
        missing = []
        for dim in config["quality"]["plan_required_review_dimensions"]:
            ok = [r for r in state["reviews"] if r["phase"] == "planning" and r.get("plan_version") == version
                  and r["dimension"] == dim and r["verdict"] == "PASS"]
            if not ok:
                missing.append(dim)
        if missing:
            raise OrchError("plan cannot be approved; missing PASS reviews for: " + ", ".join(missing))
        open_blocking = [f for r in state["reviews"] for f in r["findings"]
                         if f["status"] == "OPEN" and f["severity"] in blocking]
        if open_blocking:
            raise OrchError("plan cannot be approved; open blocking findings: " + ", ".join(f["id"] for f in open_blocking))
        state["approved_plan_version"] = version
        state["stage"] = "PLAN_APPROVED"
        record(state, "plan_approved", version=version)
        save_state(root, state)
    return {"ok": True, "project_id": pid, "stage": state["stage"], "approved_plan_version": version}


def cmd_replan(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_replan")
        if state["stage"] not in ("PLAN_APPROVED", "EXECUTING", "FINAL_REVIEW", "REMEDIATION"):
            raise OrchError(f"replan not allowed from stage {state['stage']}")
        config = project_config(root, state)
        max_replans = config["limits"].get("max_replans", 5)
        if state.get("replan_count", 0) >= max_replans:
            raise OrchError(f"replan limit reached ({max_replans}); block with evidence or accept limitations explicitly")
        if any(t["status"] == "IN_PROGRESS" for t in state["tasks"].values()):
            raise OrchError("cannot replan while tasks are IN_PROGRESS; wait for or fail them first")
        previous_wave = state.get("current_wave")
        if previous_wave:
            # A wave with completed tasks but unresolved review findings can be replanned safely:
            # completed tasks are preserved, new remediation tasks are added to the next plan, and
            # the wave returns to PENDING. Re-starting it increments generation, invalidating old
            # wave-generation-scoped reviews.
            wave = state["waves"][previous_wave]
            if wave["status"] != "IN_PROGRESS":
                raise OrchError(f"current wave {previous_wave} is not IN_PROGRESS")
            wave["status"] = "PENDING"
            wave["started_at"] = None
            state["current_wave"] = None
        state["replan_count"] = state.get("replan_count", 0) + 1
        state["approved_plan_version"] = None
        state["stage"] = "PLANNING"
        record(state, "replan_requested", reason=args.reason, replan_count=state["replan_count"],
               previous_wave=previous_wave)
        save_state(root, state)
    return {"ok": True, "project_id": pid, "stage": state["stage"], "replan_count": state["replan_count"]}


def cmd_recovery_start(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_recovery_start")
        if state["stage"] not in ("PLANNING", "PLAN_REVIEW"):
            raise OrchError(f"recovery-start requires PLANNING or PLAN_REVIEW, current stage is {state['stage']}")
        rec = state["recovery"]
        if rec["attempts"] >= rec["max_attempts"]:
            raise OrchError("recovery attempt limit reached; document blocker with `block`")
        rec["attempts"] += 1
        rec["problem"] = args.problem
        rec["chosen"] = None
        rec["rationale"] = None
        rec["alternatives"] = []
        state["stage"] = "PLANNING"
        state["approved_plan_version"] = None
        record(state, "recovery_started", problem=args.problem, attempt=rec["attempts"])
        save_state(root, state)
    return {"ok": True, "project_id": pid, "attempts": rec["attempts"], "max_attempts": rec["max_attempts"]}


def cmd_alternative_add(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_alternative_add")
        pdir = project_path(root, pid)
        rec = state["recovery"]
        if state["stage"] != "PLANNING" or not rec.get("problem"):
            raise OrchError("alternative-add requires an active recovery problem in PLANNING stage")
        source = locate_input(root, pdir, args.file)
        require_under(source, pdir, "alternative input")
        data = read_json(source)
        require_keys(data, ["approach", "summary", "tradeoffs", "risks", "feasibility"], "alternative")
        for key in ("approach", "summary", "feasibility"):
            require_str(data, key, "alternative")
        for key in ("tradeoffs", "risks"):
            require_list(data, key, "alternative", nonempty=True)
        alt_id = f"ALT-{len(rec['alternatives']) + 1:02d}"
        target = pdir / "PLANNING" / f"alternative-{alt_id}.json"
        write_json_atomic(target, data)
        rec["alternatives"].append({"id": alt_id, "planner": args.planner, "strategy": args.strategy,
                                    "summary": data["summary"], "file": rel_to_root(root, target),
                                    "sha256": hash_file(target)})
        record(state, "alternative_added", alternative=alt_id, planner=args.planner, strategy=args.strategy)
        save_state(root, state)
    return {"ok": True, "alternative_id": alt_id, "file": rel_to_root(root, target)}


def cmd_recovery_conclude(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_recovery_conclude")
        rec = state["recovery"]
        if state["stage"] != "PLANNING" or not rec.get("problem"):
            raise OrchError("recovery-conclude requires an active recovery problem in PLANNING stage")
        ids = [a["id"] for a in rec["alternatives"]]
        if args.choice not in ids:
            raise OrchError(f"unknown alternative {args.choice}; available: {', '.join(ids) or 'none'}")
        rec["chosen"] = args.choice
        rec["rationale"] = args.rationale
        record(state, "recovery_concluded", choice=args.choice)
        save_state(root, state)
    return {"ok": True, "chosen": args.choice}


# --------------------------------------------------------------------------- commands: blockers/approvals/decisions

def cmd_block(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_block")
        if state["stage"] == "ACCEPTED":
            raise OrchError("cannot block an accepted project")
        if state["stage"] != "BLOCKED":
            state["blocked_from"] = state["stage"]
            state["stage"] = "BLOCKED"
        bid = next_id(state, "blocker", "B")
        state["blockers"].append({"id": bid, "type": args.type, "description": args.reason,
                                  "status": "OPEN", "created_at": now(), "resolution": None})
        record(state, "blocked", blocker=bid, type=args.type, reason=args.reason)
        save_state(root, state)
    return {"ok": True, "blocker_id": bid, "stage": state["stage"]}


def cmd_unblock(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_unblock")
        if state["stage"] != "BLOCKED":
            raise OrchError("unblock requires stage BLOCKED")
        match = [b for b in state["blockers"] if b["id"] == args.blocker_id and b["status"] == "OPEN"]
        if not match:
            raise OrchError(f"open blocker not found: {args.blocker_id}")
        if not args.resolution.strip():
            raise OrchError("unblock requires a resolution")
        match[0]["status"] = "RESOLVED"
        match[0]["resolution"] = args.resolution
        match[0]["resolved_at"] = now()
        still_open = [b for b in state["blockers"] if b["status"] == "OPEN"]
        if still_open:
            stage = "BLOCKED"
        else:
            stage = state.get("blocked_from") or "PLANNING"
            if stage == "BLOCKED":
                stage = "PLANNING"
        state["stage"] = stage
        record(state, "unblocked", blocker=args.blocker_id, resolution=args.resolution, stage=stage)
        save_state(root, state)
    return {"ok": True, "stage": state["stage"]}


def cmd_approval_request(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_approval_request")
        config = read_json(project_path(root, pid) / "config.json")
        if args.action not in config["autonomy"]["human_approval_required"]:
            raise OrchError(f"action is not in the human-approval list: {args.action}")
        structured_new_model = None
        new_model_arg = getattr(args, "new_model", None)
        if args.action == "model_migration":
            if not new_model_arg:
                raise OrchError("model_migration approval-request requires structured --new-model <provider/model[#variant]>")
            parsed_new = parse_model_id(new_model_arg, "model_migration new_model")
            structured_new_model = parsed_new["model_id"]
            available = available_model_ids(root)
            if available is None or f"{parsed_new['provider_id']}/{parsed_new['model']}" not in available:
                raise OrchError(f"model_migration new_model is not available in `opencode models`: {structured_new_model}")
            tokens = re.findall(r"new_model=([^\s;]+)", args.details or "")
            if len(tokens) > 1 or any(token != structured_new_model for token in tokens):
                raise OrchError("model_migration details contain ambiguous/mismatched new_model= text; use structured --new-model only")
        elif new_model_arg:
            raise OrchError("--new-model is only valid with --action model_migration")
        approval = {"id": None, "action": args.action, "details": args.details,
                    "status": "REQUESTED", "requested_at": now(), "granted_by": None}
        if structured_new_model:
            approval["new_model"] = structured_new_model
        aid = next_id(state, "approval", "AP")
        approval["id"] = aid
        state["approvals"].append(approval)
        record(state, "approval_requested", approval=aid, action=args.action,
               new_model=structured_new_model)
        save_state(root, state)
    return {"ok": True, "approval_id": aid, "status": "REQUESTED",
            "new_model": structured_new_model}


def cmd_approval_grant(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        match = [a for a in state["approvals"] if a["id"] == args.approval_id]
        if not match:
            raise OrchError(f"approval not found: {args.approval_id}")
        if match[0]["status"] != "REQUESTED":
            raise OrchError(f"approval {args.approval_id} is not REQUESTED")
        match[0]["status"] = "GRANTED"
        match[0]["granted_by"] = args.granted_by
        match[0]["decided_at"] = now()
        record(state, "approval_granted", approval=args.approval_id, granted_by=args.granted_by)
        save_state(root, state)
    return {"ok": True, "approval_id": args.approval_id, "status": "GRANTED"}


def cmd_approval_deny(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        match = [a for a in state["approvals"] if a["id"] == args.approval_id]
        if not match:
            raise OrchError(f"approval not found: {args.approval_id}")
        if match[0]["status"] != "REQUESTED":
            raise OrchError(f"approval {args.approval_id} is not REQUESTED")
        match[0]["status"] = "DENIED"
        match[0]["decided_at"] = now()
        record(state, "approval_denied", approval=args.approval_id, reason=args.reason)
        save_state(root, state)
    return {"ok": True, "approval_id": args.approval_id, "status": "DENIED"}


def cmd_decision_add(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_decision_add")
        pdir = project_path(root, pid)
        did = next_id(state, "decision", "ADR")
        target = pdir / "DECISIONS" / f"{did}-{slugify(args.title, 40)}.md"
        text = "\n".join([
            f"# {did}: {args.title}", "", f"Status: {args.status}", f"Date: {now()}", "",
            "## Context", "", args.context, "", "## Decision", "", args.decision, "",
            "## Rationale", "", args.rationale, "", "## Consequences", "", args.consequences, "",
        ])
        write_text_atomic(target, text)
        state["decisions"].append({"id": did, "title": args.title, "status": args.status,
                                   "file": rel_to_root(root, target)})
        record(state, "decision_recorded", decision=did, title=args.title, status=args.status)
        save_state(root, state)
    return {"ok": True, "decision_id": did, "file": rel_to_root(root, target)}


def cmd_failure_add(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_failure_add")
        pdir = project_path(root, pid)
        fid = next_id(state, "failure", "FAIL")
        entry = {"id": fid, "task_id": args.task_id, "type": args.type, "reason": args.reason,
                 "attempt": None, "at": now()}
        state["failures"].append(entry)
        write_text_atomic(pdir / "FAILURES" / f"{fid}.md", f"# {fid} — {args.type}\n\n- Task: {args.task_id or 'n/a'}\n- Reason: {redact_sessions(args.reason)}\n- At: {entry['at']}\n")
        record(state, "failure_recorded", failure=fid, type=args.type, reason=args.reason)
        save_state(root, state)
    return {"ok": True, "failure_id": fid}


def cmd_session_bind(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """Human-only explicit session-to-project binding for multi-project model lock resolution."""
    if not SESSION_ID_RE.fullmatch(args.session_id or ""):
        raise OrchError(f"invalid session id: {args.session_id!r}")
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        lock = (state.get("project") or {}).get("model_lock")
        if not isinstance(lock, dict):
            raise OrchError("project has no model lock")
        sessions = lock.setdefault("orchestrator_sessions", [])
        if args.session_id not in sessions:
            sessions.append(args.session_id)
            if len(sessions) > 64:
                del sessions[: len(sessions) - 64]
        record(state, "session_bound", session_id=args.session_id, project=pid)
        save_state(root, state)
    return {"ok": True, "project_id": pid, "session_id": args.session_id}


def cmd_model_runtime_record(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """Internal plugin-facing runtime observation/violation recorder (canonical audit only)."""
    if args.kind not in ("primary", "compaction", "generate"):
        raise OrchError("model-runtime-record kind must be primary, compaction, or generate")
    if not SESSION_ID_RE.fullmatch(args.session_id or ""):
        raise OrchError(f"invalid session id: {args.session_id!r}")
    if not isinstance(args.agent, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", args.agent):
        raise OrchError(f"invalid agent id: {args.agent!r}")
    parsed_actual = parse_model_id(args.model, "runtime model")
    depth = int(args.delegation_depth or 0)
    if depth < 0 or depth > 16:
        raise OrchError("delegation-depth must be between 0 and 16")
    if args.parent_session_id and not SESSION_ID_RE.fullmatch(args.parent_session_id):
        raise OrchError(f"invalid parent session id: {args.parent_session_id!r}")
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        project = state.get("project")
        lock = project.get("model_lock") if isinstance(project, dict) else None
        if not isinstance(lock, dict) or not lock.get("model_id"):
            raise OrchError("model-runtime-record requires an initialized project model lock")
        version = lock.get("version")
        matched_task_id = next(
            (tid for tid, t in state.get("tasks", {}).items()
             if t.get("session_id") == args.session_id and t.get("agent") == args.agent),
            None,
        )
        if parsed_actual["model_id"] == lock["model_id"]:
            existing = next(
                (o for o in lock.get("runtime_observations", [])
                 if isinstance(o, dict) and o.get("lock_version") == version
                 and o.get("session_id") == args.session_id and o.get("agent") == args.agent
                 and o.get("kind") == args.kind and o.get("model_id") == parsed_actual["model_id"]
                 and o.get("matched") is True),
                None,
            )
            created = existing is None
            if existing is None:
                oid = next_id(state, "runtime_observation", "MO")
                existing = {
                    "id": oid, "lock_version": version, "session_id": args.session_id,
                    "agent": args.agent, "kind": args.kind, "model_id": parsed_actual["model_id"],
                    "observed_at": now(), "task_id": matched_task_id,
                    "parent_session_id": args.parent_session_id or None,
                    "delegation_depth": depth, "matched": True,
                    "source": "plugin-model-resolve",
                }
                lock.setdefault("runtime_observations", []).append(existing)
                record(state, "model_runtime_recorded", observation=oid, model_id=parsed_actual["model_id"],
                       agent=args.agent, session=args.session_id, kind=args.kind, task=matched_task_id,
                       result="MATCH", verification_level="VERIFIED")
            apply_runtime_match_to_state(state, args.session_id, args.agent, parsed_actual["model_id"])
            save_state(root, state)
            return {"ok": True, "result": "MATCH", "observation_id": existing["id"],
                    "created": created, "model_id": parsed_actual["model_id"],
                    "task_id": matched_task_id, "verification_level": "VERIFIED"}
        # Mismatch: record violation and a negative observation, block gates.
        existing_v = next(
            (v for v in lock.get("violations", [])
             if isinstance(v, dict) and v.get("status") == "OPEN" and v.get("lock_version") == version
             and v.get("session_id") == args.session_id and v.get("agent") == args.agent
             and v.get("kind") == args.kind and v.get("actual_model_id") == parsed_actual["model_id"]),
            None,
        )
        if existing_v is None:
            violation = record_model_violation(
                state, expected=lock["model_id"], actual=parsed_actual["model_id"], agent=args.agent,
                session_id=args.session_id, task_id=matched_task_id, kind=args.kind,
                reason="runtime model resolve mismatch detected by model-lock plugin",
                remediation="Do not change models or retry with another provider. Fix the session/config to the locked model; a human resolves the violation (model-violation-resolve) or approves model-migrate; then retry.",
                delegation_depth=depth, lock_version=version,
            )
            oid = next_id(state, "runtime_observation", "MO")
            lock.setdefault("runtime_observations", []).append({
                "id": oid, "lock_version": version, "session_id": args.session_id,
                "agent": args.agent, "kind": args.kind, "model_id": parsed_actual["model_id"],
                "observed_at": now(), "task_id": matched_task_id,
                "parent_session_id": args.parent_session_id or None,
                "delegation_depth": depth, "matched": False,
                "violation_id": violation["id"],
                "source": "plugin-model-resolve",
            })
        else:
            violation = existing_v
        apply_runtime_mismatch_to_state(state, args.session_id, args.agent)
        save_state(root, state)
        return {"ok": True, "result": "MISMATCH", "violation_id": violation["id"],
                "model_id": parsed_actual["model_id"], "expected_model_id": lock["model_id"],
                "task_id": matched_task_id, "verification_level": "MISMATCH"}


def cmd_model_violation_resolve(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        project = state.get("project")
        lock = project.get("model_lock") if isinstance(project, dict) else None
        if not isinstance(lock, dict):
            raise OrchError("project has no model lock")
        violation = next(
            (v for v in lock.get("violations", [])
             if isinstance(v, dict) and v.get("id") == args.violation_id),
            None,
        )
        if not violation:
            raise OrchError(f"model violation not found: {args.violation_id}")
        if violation.get("status") != "OPEN":
            raise OrchError(f"model violation {args.violation_id} is {violation.get('status')}, not OPEN")
        if not args.resolution.strip() or not args.evidence.strip():
            raise OrchError("model-violation-resolve requires --resolution and --evidence")
        violation["status"] = "RESOLVED"
        violation["resolution"] = args.resolution
        violation["evidence"] = args.evidence
        violation["resolved_at"] = now()
        record(state, "model_violation_resolved", violation=args.violation_id,
               resolution=args.resolution, evidence=args.evidence)
        save_state(root, state)
    return {"ok": True, "violation_id": args.violation_id, "status": "RESOLVED"}


def cmd_model_migrate(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    new_parsed = parse_model_id(args.model, "model-migrate --model")
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        pdir = project_path(root, pid)
        config = project_config(root, state)
        project = state.get("project")
        lock = project.get("model_lock") if isinstance(project, dict) else None
        if not isinstance(lock, dict):
            raise OrchError("project has no model lock")
        lock_errors = model_lock_integrity_errors(state)
        if lock_errors:
            raise OrchError("model lock is inconsistent; cannot migrate: " + "; ".join(lock_errors[:5]))
        if state.get("stage") == "ACCEPTED":
            raise OrchError("model-migrate is not permitted on an ACCEPTED project; reopen/replan explicitly first")
        if any(t.get("status") == "IN_PROGRESS" for t in state.get("tasks", {}).values()):
            raise OrchError("model-migrate is blocked while tasks are IN_PROGRESS")
        approval = next((a for a in state.get("approvals", []) if a.get("id") == args.approval_id), None)
        if not approval:
            raise OrchError(f"approval not found: {args.approval_id}")
        if approval.get("status") != "GRANTED":
            raise OrchError(f"model-migrate requires a GRANTED approval (got {approval.get('status')})")
        if approval.get("action") != "model_migration":
            raise OrchError(f"approval {args.approval_id} is not for model_migration")
        if approval.get("consumed_by_migration") or any(
            isinstance(m, dict) and m.get("approval_id") == args.approval_id for m in lock.get("migrations", [])
        ):
            raise OrchError(f"approval {args.approval_id} was already consumed by a migration")
        if approval.get("new_model") != new_parsed["model_id"]:
            raise OrchError(
                f"approval {args.approval_id} structured new_model {approval.get('new_model')!r} does not match "
                f"requested {new_parsed['model_id']!r}"
            )
        if not approval.get("granted_by"):
            raise OrchError(f"approval {args.approval_id} lacks granted_by identity")
        if new_parsed["model_id"] == lock.get("model_id"):
            raise OrchError("requested model already equals the current project model lock")
        available = available_model_ids(root)
        if available is None or f"{new_parsed['provider_id']}/{new_parsed['model']}" not in available:
            raise OrchError(f"new model is not available in `opencode models`: {new_parsed['model_id']}")
        inspection = inspect_model_configuration(root, new_parsed["model_id"], config)
        if inspection["errors"]:
            raise OrchError("static model consistency blocks migration: " + "; ".join(inspection["errors"][:6]))
        if inspection["plugin_sha256"] != lock.get("plugin_sha256"):
            raise OrchError("model runtime plugin hash drifted; restore the pinned plugin before migration")
        token_file = root / PLUGIN_TOKEN_REL
        current_token_sha = None
        if token_file.is_file() and not token_file.is_symlink():
            if (token_file.stat().st_mode & 0o077) != 0:
                raise OrchError(f"{PLUGIN_TOKEN_REL} permissions must be 0600 before migration")
            current_token_sha = hash_file(token_file)
        if current_token_sha != lock.get("plugin_token_sha256"):
            raise OrchError("model runtime plugin channel token drifted from the pinned hash before migration")
        if not args.reason.strip():
            raise OrchError("model-migrate requires --reason")
        ts = now()
        new_version = int(lock.get("version", 1)) + 1
        previous_model = lock["model_id"]
        did = next_id(state, "decision", "ADR")
        target = pdir / "DECISIONS" / f"{did}-model-lock-migration-v{new_version}.md"
        adr_text = "\n".join([
            f"# {did}: Model lock migration to {new_parsed['model_id']}", "",
            "Status: ACCEPTED", f"Date: {ts}", "",
            "## Context", "",
            f"Human-authorized project model migration from `{previous_model}` to `{new_parsed['model_id']}`.",
            "", "## Authorization", "",
            f"- Approval: {args.approval_id} (granted by {approval.get('granted_by')})",
            f"- Reason: {args.reason}", "",
            "## Decision", "",
            "The immutable project model lock advances to version "
            f"{new_version} with the authorized model; prior violations are superseded and runtime coverage resets.",
            "", "## Verification", "",
            "Migration command validates approval, model availability, static configuration, plugin hash, and "
            "absence of IN_PROGRESS tasks; history and previous model are preserved.", "",
        ])
        write_text_atomic(target, adr_text)
        adr_rel = rel_to_root(root, target)
        state.setdefault("decisions", []).append({
            "id": did, "title": f"Model lock migration to {new_parsed['model_id']}",
            "status": "ACCEPTED", "file": adr_rel,
        })
        record(state, "decision_recorded", decision=did,
               title=f"Model lock migration to {new_parsed['model_id']}", status="ACCEPTED")
        migration = {
            "version": new_version, "from_model_id": previous_model,
            "to_model_id": new_parsed["model_id"], "approval_id": args.approval_id,
            "authorized_by": approval.get("granted_by"), "reason": args.reason,
            "at": ts, "adr_id": did, "adr_file": adr_rel,
        }
        approval["consumed_by_migration"] = new_version
        approval["consumed_at"] = ts
        lock.update({
            "model_id": new_parsed["model_id"], "provider_id": new_parsed["provider_id"],
            "model": new_parsed["model"], "variant": new_parsed["variant"],
            "version": new_version,
        })
        lock.setdefault("migrations", []).append(migration)
        for violation in lock.get("violations", []):
            if isinstance(violation, dict) and violation.get("status") == "OPEN":
                violation["status"] = "SUPERSEDED"
                violation["superseded_by_migration"] = new_version
                violation["superseded_at"] = ts
        record(state, "model_migrated", version=new_version, previous_model_id=previous_model,
               model_id=new_parsed["model_id"], approval_id=args.approval_id,
               authorized_by=approval.get("granted_by"), reason=args.reason,
               at=ts, adr_id=did)
        save_state(root, state)
    return {"ok": True, "model_lock": new_parsed["model_id"], "lock_version": new_version,
            "previous_model_id": previous_model, "approval_id": args.approval_id,
            "adr_id": did, "adr_file": adr_rel}


# --------------------------------------------------------------------------- commands: execution

def cmd_wave_start(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        config = project_config(root, state)
        require_model_consistency(root, state, config, "wave start")
        enforce_current_session_model(root, state, config, "wave start")
        if state["stage"] not in ("PLAN_APPROVED", "EXECUTING"):
            raise OrchError(f"wave-start requires PLAN_APPROVED or EXECUTING, current stage is {state['stage']}")
        if state.get("current_wave"):
            raise OrchError(f"wave {state['current_wave']} is still active")
        wid = args.wave
        if wid not in state["waves"]:
            raise OrchError(f"unknown wave: {wid}")
        wave = state["waves"][wid]
        if wave["status"] != "PENDING":
            raise OrchError(f"wave {wid} is {wave['status']}, not PENDING")
        for dep in wave.get("depends_on", []):
            if state["waves"][dep]["status"] != "ACCEPTED":
                raise OrchError(f"wave {wid} dependency {dep} is not ACCEPTED")
        for tid in wave["tasks"]:
            task = state["tasks"][tid]
            for dep in task.get("depends_on", []):
                dep_task = state["tasks"][dep]
                if dep_task["wave"] != wid and state["waves"][dep_task["wave"]]["status"] != "ACCEPTED":
                    raise OrchError(f"task {tid} depends on unfinished task {dep}")
        wave["status"] = "IN_PROGRESS"
        wave["generation"] = int(wave.get("generation", 0)) + 1
        wave["started_at"] = now()
        state["current_wave"] = wid
        state["stage"] = "EXECUTING"
        record(state, "wave_started", wave=wid, generation=wave["generation"])
        save_state(root, state)
    return {"ok": True, "project_id": pid, "wave": wid, "generation": wave["generation"], "tasks": wave["tasks"]}


def ownership_conflict(state: dict[str, Any], task: dict[str, Any], worktree: str | None) -> str | None:
    for other in state["tasks"].values():
        if other["status"] != "IN_PROGRESS" or other["id"] == task["id"]:
            continue
        other_wt = other.get("worktree")
        if (worktree or None) != (other_wt or None):
            # separate trees: shared-tree task and worktree task do not share files
            continue
        for pa in task["owned_paths"]:
            for pb in other["owned_paths"]:
                if patterns_overlap(normalize_pattern(pa), normalize_pattern(pb)):
                    return f"{other['id']} owns overlapping path ({pb} vs {pa})"
    return None


def cmd_task_assign(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        pdir = project_path(root, pid)
        config = project_config(root, state)
        if state["stage"] != "EXECUTING" or not state.get("current_wave"):
            raise OrchError("task-assign requires an active EXECUTING wave")
        tid = args.task_id
        if tid not in state["tasks"]:
            raise OrchError(f"unknown task: {tid}")
        task = state["tasks"][tid]
        if task["wave"] != state["current_wave"]:
            raise OrchError(f"task {tid} is not in current wave {state['current_wave']}")
        if task["status"] != "PENDING":
            raise OrchError(f"task {tid} is {task['status']}; only PENDING tasks can be assigned")
        max_attempts = config["limits"]["max_task_attempts"]
        if task["attempts"] >= max_attempts:
            raise OrchError(f"task {tid} reached max attempts ({max_attempts}); replan or record a blocker")
        for dep in task.get("depends_on", []):
            if state["tasks"][dep]["status"] != "COMPLETED":
                raise OrchError(f"task {tid} dependency {dep} is {state['tasks'][dep]['status']}")
        running = [t for t in state["tasks"].values() if t["status"] == "IN_PROGRESS"]
        if len(running) >= config["limits"]["max_concurrent_writers"]:
            raise OrchError(f"max_concurrent_writers ({config['limits']['max_concurrent_writers']}) reached")
        catalog = load_catalog(root)
        if args.agent not in catalog["agents"] or catalog["agents"][args.agent].get("kind") != "subagent":
            raise OrchError(f"unknown subagent: {args.agent}")
        if args.agent != task["agent_profile"]:
            if not (args.override_reason and args.override_reason.strip()):
                raise OrchError(
                    f"agent {args.agent} differs from task profile {task['agent_profile']}; "
                    "pass --override-reason to record the deliberate substitution")
        summary = require_model_consistency(root, state, config, f"task assignment {tid}")
        lock = state["project"]["model_lock"]
        parent_session = os.environ.get("OPENCODE_SESSION_ID") or None
        parent_model_id: str | None = None
        if parent_session:
            resolved_parent, parent_error = resolve_runtime_model(root, parent_session, require=False)
            if parent_error or not resolved_parent:
                raise OrchError(
                    f"delegation blocked for {tid}: cannot verify parent session model "
                    f"({parent_error or 'no session API result'}); refusing fail-closed"
                )
            if resolved_parent["model_id"] != lock["model_id"]:
                violation = record_model_violation(
                    state, expected=lock["model_id"], actual=resolved_parent["model_id"],
                    agent=args.agent, session_id=parent_session, task_id=tid, kind="delegation",
                    reason="parent session model differs from project model lock before delegation",
                    remediation="Stop; run with the locked model in the parent session or obtain human-approved model-migrate; do not switch models.",
                )
                save_state(root, state)
                raise OrchError(
                    f"delegation blocked for {tid}: parent session model {resolved_parent['model_id']} "
                    f"differs from project model lock {lock['model_id']}; violation {violation['id']} recorded"
                )
            parent_model_id = resolved_parent["model_id"]
        add_delegation_check(
            state, stage="pre-delegation", task_id=tid, agent=args.agent, depth=1,
            parent_session_id=parent_session, child_session_id=args.session_id,
            parent_model_id=parent_model_id, resolved_model_id=None,
            verification_level="CONFIGURATION_VERIFIED", result="MATCH",
            source="configuration-inheritance+plugin-enforced",
        )
        model = lock["model_id"]
        worktree = args.worktree or None
        if worktree and config.get("isolation", {}).get("mode") != "worktree":
            raise OrchError("worktree assignment is disabled in the project config (isolation.mode is not 'worktree')")
        conflict = ownership_conflict(state, task, worktree)
        if conflict:
            raise OrchError(f"ownership conflict for {tid}: {conflict}")
        if not worktree:
            shared = [t["id"] for t in running if not t.get("worktree")]
            if shared:
                raise OrchError(
                    "shared-tree writers are serialized in ownership mode; active task(s): "
                    + ", ".join(shared) + ". Wait for completion or enable worktree isolation via a reviewed config change")
        task.update({
            "status": "IN_PROGRESS", "agent": args.agent,
            "model": model, "model_lock_version": lock["version"],
            "model_verification": "CONFIGURATION_VERIFIED",
            "session_id": args.session_id, "worktree": worktree,
            "attempts": task["attempts"] + 1, "started_at": now(), "failure": None,
            "assignment_override": ({"from": task["agent_profile"], "to": args.agent,
                                     "reason": args.override_reason.strip()}
                                    if args.agent != task["agent_profile"] else None),
        })
        bpath = baseline_file(pdir, task["id"], task["attempts"])
        task["baseline_file"] = rel_to_root(root, bpath)
        record(state, "task_assigned", task=tid, agent=args.agent, model=task["model"],
               model_lock_version=lock["version"], model_verification="CONFIGURATION_VERIFIED",
               attempt=task["attempts"], session_id=args.session_id,
               override=(args.agent != task["agent_profile"]))
        bind_orchestrator_session(state)
        create_baseline(root, pdir, task, state)
        save_state(root, state)
    return {"ok": True, "task_id": tid, "agent": args.agent, "model": task["model"],
            "model_lock_version": task["model_lock_version"],
            "model_verification": task["model_verification"],
            "attempt": task["attempts"], "baseline_file": task["baseline_file"]}


def cmd_task_session(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        config = project_config(root, state)
        task = state["tasks"].get(args.task_id)
        if not task:
            raise OrchError(f"unknown task: {args.task_id}")
        if task["status"] != "IN_PROGRESS":
            raise OrchError(f"task {args.task_id} is not IN_PROGRESS")
        if not SESSION_ID_RE.fullmatch(args.session_id or ""):
            raise OrchError(f"invalid OpenCode session id: {args.session_id!r}")
        require_model_consistency(root, state, config, f"task session {args.task_id}")
        enforce_current_session_model(root, state, config, f"task session {args.task_id}")
        lock = state["project"]["model_lock"]
        child_model, child_error = resolve_runtime_model(root, args.session_id, require=False)
        existing_obs = [o for o in lock.get("runtime_observations", [])
                        if isinstance(o, dict) and o.get("session_id") == args.session_id
                        and o.get("agent") == task.get("agent") and o.get("kind") == "primary"
                        and o.get("matched") is True and o.get("model_id") == lock["model_id"]
                        and o.get("lock_version") == lock["version"]]
        if not child_model:
            if not existing_obs:
                raise OrchError(
                    f"task-session blocked for {args.task_id}: cannot verify child session model via OpenCode API "
                    f"({child_error or 'unavailable'}) and no matching plugin runtime observation exists; refusing fail-closed"
                )
            child_model = {"model_id": existing_obs[-1]["model_id"]}
        if child_model and child_model["model_id"] != lock["model_id"]:
            task["session_id"] = args.session_id
            task["model_verification"] = "MISMATCH"
            record(state, "task_session_recorded", task=args.task_id, session_id=args.session_id)
            violation = record_model_violation(
                state, expected=lock["model_id"], actual=child_model["model_id"],
                agent=task.get("agent") or "unknown", session_id=args.session_id, task_id=args.task_id,
                kind="delegation", reason="child session resolved model differs from project model lock",
                remediation="Stop the task; human resolves the violation or approves model-migrate; retry only with the locked model.",
                delegation_depth=1,
            )
            save_state(root, state)
            raise OrchError(
                f"task-session blocked for {args.task_id}: child session model {child_model['model_id']} "
                f"differs from project model lock {lock['model_id']}; violation {violation['id']} recorded"
            )
        task["session_id"] = args.session_id
        if child_model:
            add_delegation_check(
                state, stage="post-delegation", task_id=args.task_id, agent=task.get("agent") or "unknown",
                depth=1, parent_session_id=os.environ.get("OPENCODE_SESSION_ID") or None,
                child_session_id=args.session_id, parent_model_id=None,
                resolved_model_id=child_model["model_id"], verification_level="CONFIGURATION_VERIFIED",
                result="MATCH", source="opencode-session-api",
            )
        # Reconcile an existing runtime observation recorded before task-session.
        if existing_obs or any(isinstance(o, dict) and o.get("session_id") == args.session_id
               and o.get("agent") == task.get("agent") and o.get("kind") == "primary"
               and o.get("matched") is True and o.get("model_id") == lock["model_id"]
               and o.get("lock_version") == lock["version"]
               for o in lock.get("runtime_observations", [])):
            apply_runtime_match_to_state(state, args.session_id, task.get("agent") or "unknown", lock["model_id"])
        record(state, "task_session_recorded", task=args.task_id, session_id=args.session_id)
        save_state(root, state)
    return {"ok": True, "task_id": args.task_id, "session_id": args.session_id,
            "model_verification": task.get("model_verification")}


def validate_test_entries(tests: Any) -> list[dict[str, Any]]:
    if not isinstance(tests, list):
        raise OrchError("tests must be a list")
    clean = []
    for index, item in enumerate(tests):
        where = f"tests[{index}]"
        require_keys(item, ["command", "exit_code", "summary", "output"], where)
        if not isinstance(item["command"], str) or not item["command"].strip():
            raise OrchError(f"{where}.command must be a non-empty string")
        if not isinstance(item["exit_code"], int):
            raise OrchError(f"{where}.exit_code must be an integer")
        if not isinstance(item["summary"], str) or not item["summary"].strip():
            raise OrchError(f"{where}.summary must be a non-empty string")
        if not isinstance(item["output"], str) or not item["output"].strip():
            raise OrchError(f"{where}.output must contain captured command output (not independently verified by orchctl)")
        clean.append({"command": item["command"], "exit_code": item["exit_code"],
                      "summary": item["summary"], "output": item["output"], "self_reported": True})
    return clean


def verify_workspace_changes(root: Path, state: dict[str, Any], pdir: Path, task: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Compare actual workspace changes with the task baseline; return (actual, owned_actual)."""
    baseline_rel = task.get("baseline_file")
    if not baseline_rel:
        raise OrchError(f"task {task['id']} has no baseline snapshot; cannot verify workspace changes")
    bpath = root / baseline_rel
    if not bpath.exists():
        raise OrchError(f"baseline snapshot missing for task {task['id']}: {baseline_rel}")
    baseline = read_json(bpath)
    actual = compute_actual_changes(root, baseline)
    # Orchestration evidence/plan/review/config files must not change while a task executes.
    meta_before = baseline.get("meta_files", {})
    meta_now = snapshot_meta_files(pdir)
    meta_changed = sorted(k for k in set(meta_before) | set(meta_now) if meta_before.get(k) != meta_now.get(k))
    if meta_changed:
        raise OrchError("protected orchestration evidence changed during the task: " + ", ".join(meta_changed))
    # Detect direct state.json tampering using the state snapshot captured at assignment.
    state_copy_name = baseline.get("state_file")
    if not state_copy_name:
        raise OrchError("baseline state snapshot metadata missing; cannot verify state integrity")
    snap_path = pdir / "BASELINES" / state_copy_name
    if not snap_path.exists():
        raise OrchError(f"baseline state snapshot missing: {state_copy_name}")
    expected_snap_hash = baseline.get("state_file_sha256")
    if not expected_snap_hash or hash_file(snap_path) != expected_snap_hash:
        raise OrchError("baseline state snapshot was modified or hash missing")
    problem = state_integrity_problem(read_json(snap_path), state)
    if problem:
        raise OrchError(problem)
    before_files = baseline.get("files", {})
    symlink_changes = [p for p in actual if (root / p).is_symlink() or str(before_files.get(p, "")).startswith("SYMLINK:")]
    if symlink_changes:
        raise OrchError("symlink creation or modification is not allowed during task execution: "
                        + ", ".join(symlink_changes))
    owned_patterns = [normalize_pattern(pat) for pat in task["owned_paths"]]
    protected_actual = [p for p in actual if is_protected_file_path(p)]
    if protected_actual:
        raise OrchError("protected control-plane or secret paths were modified during the task: "
                        + ", ".join(protected_actual))
    owned_actual = [p for p in actual if any(path_matches(p, pat) for pat in owned_patterns)]
    unowned = [p for p in actual if p not in owned_actual]
    if unowned:
        protected = [p for p in unowned if is_protected_file_path(p)]
        suffix = f" (protected control-plane paths: {', '.join(sorted(protected))})" if protected else ""
        raise OrchError(f"unowned or undeclared workspace changes for {task['id']}: {', '.join(unowned)}{suffix}")
    return actual, owned_actual


def cmd_task_result(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        pdir = project_path(root, pid)
        task = state["tasks"].get(args.task_id)
        if not task:
            raise OrchError(f"unknown task: {args.task_id}")
        if task["status"] != "IN_PROGRESS":
            raise OrchError(f"task {args.task_id} is not IN_PROGRESS")
        config = project_config(root, state)
        require_model_consistency(root, state, config, f"task result {args.task_id}")
        enforce_current_session_model(root, state, config, f"task result {args.task_id}")
        lock = state["project"]["model_lock"]
        if task.get("model") != lock["model_id"]:
            raise OrchError(
                f"task {args.task_id} model {task.get('model')} differs from project model lock {lock['model_id']}"
            )
        if task.get("model_lock_version") != lock["version"]:
            raise OrchError(
                f"task {args.task_id} was assigned under model lock version {task.get('model_lock_version')}, "
                f"current lock version is {lock['version']}"
            )
        if task.get("model_verification") == "MISMATCH":
            raise OrchError(f"task {args.task_id} has a recorded model-lock MISMATCH; resolve before continuing")
        if task.get("session_id"):
            matching_obs = [
                o for o in lock.get("runtime_observations", [])
                if isinstance(o, dict) and o.get("lock_version") == lock["version"]
                and o.get("session_id") == task.get("session_id")
                and o.get("agent") == task.get("agent") and o.get("kind") == "primary"
                and o.get("matched") is True and o.get("model_id") == lock["model_id"]
            ]
            if not matching_obs:
                raise OrchError(
                    f"runtime model observation missing for task {args.task_id} session {task.get('session_id')}; "
                    "plugin enforcement was not observed. Verify .opencode/plugins/model-lock.ts is loaded and "
                    "its SHA-256 matches the lock, then task-abort + task-retry/rerun within attempts; never forge "
                    "an observation."
                )
            runtime_class = "VERIFIED"
        else:
            runtime_class = "CONFIGURATION_VERIFIED"
        source = locate_input(root, pdir, args.file)
        require_under(source, pdir, "task result")
        data = read_json(source)
        require_keys(data, ["agent", "status", "summary", "deliverables", "files_changed", "tests"], "result")
        if data["status"] not in ("completed", "failed", "blocked"):
            raise OrchError("result.status must be completed, failed, or blocked")
        require_str(data, "agent", "result")
        if data["agent"] != task.get("agent"):
            raise OrchError(f"result agent {data['agent']} does not match assigned agent {task.get('agent')}")
        require_str(data, "summary", "result")
        deliverables = require_list(data, "deliverables", "result")
        if not all(isinstance(d, str) and d.strip() for d in deliverables):
            raise OrchError("result.deliverables must contain repository-relative paths")
        changed_raw = require_list(data, "files_changed", "result")
        declared: list[str] = []
        for item in changed_raw:
            rel = normalize_rel(item, "result.files_changed item")
            if not any(path_matches(rel, normalize_pattern(pat)) for pat in task["owned_paths"]):
                raise OrchError(f"files_changed entry outside owned paths for {args.task_id}: {rel}")
            if is_protected_file_path(rel):
                raise OrchError(f"files_changed entry is a protected control-plane or secret path: {rel}")
            declared.append(rel)
        if len(set(declared)) != len(declared):
            raise OrchError("result.files_changed contains duplicates")
        _actual, owned_actual = verify_workspace_changes(root, state, pdir, task)
        missing = sorted(set(owned_actual) - set(declared))
        extra = sorted(set(declared) - set(owned_actual))
        if missing:
            raise OrchError("result omits actual workspace changes: " + ", ".join(missing))
        if extra:
            raise OrchError("result lists unchanged files: " + ", ".join(extra))
        tests = validate_test_entries(require_list(data, "tests", "result"))
        for key in ("findings", "risks", "assumptions", "dependencies", "recommended_next_actions", "blockers"):
            val = data.get(key, [])
            if not isinstance(val, list):
                raise OrchError(f"result.{key} must be a list")
        if data["status"] == "completed":
            if not deliverables:
                raise OrchError("completed result requires at least one deliverable")
            for item in deliverables:
                rel = normalize_rel(item, "result deliverable")
                if is_protected_file_path(rel):
                    raise OrchError(f"deliverable is a protected control-plane or secret path: {item}")
                if not any(path_matches(rel, normalize_pattern(pat)) for pat in task["owned_paths"]):
                    raise OrchError(f"deliverable is outside owned paths for {args.task_id}: {item}")
                if rel not in owned_actual:
                    raise OrchError(f"deliverable was not changed/created by this attempt: {item}")
                if not is_regular_repo_file(root, rel):
                    raise OrchError(f"deliverable must be an existing regular file inside the repository (no symlinks): {item}")
            if task.get("testing_required", True):
                if not tests:
                    raise OrchError("completed result requires test evidence for a testing_required task")
                failing = [t["command"] for t in tests if t["exit_code"] != 0]
                if failing:
                    raise OrchError("completed result has failing test evidence: " + "; ".join(failing))
            if any(t["exit_code"] != 0 for t in tests) and not task.get("testing_required", True):
                raise OrchError("completed result contains failing tests")
            task["status"] = "COMPLETED"
            task["completed_at"] = now()
            task["files_changed"] = declared
            task["tests"] = tests
            task["summary"] = data["summary"]
            task["deliverables"] = deliverables
            task["result_file"] = rel_to_root(root, source)
            task["result_sha256"] = hash_file(source)
            task["model_verification"] = runtime_class
            task["notes"] = {k: data.get(k, []) for k in ("findings", "risks", "assumptions", "dependencies", "recommended_next_actions")}
            state["metrics"]["tasks_completed"] += 1
            record(state, "task_completed", task=args.task_id, files=len(declared), tests=len(tests),
                   model_verification=runtime_class,
                   test_evidence="self_reported_requires_independent_testing_review")
        else:
            task["model_verification"] = runtime_class
            task["status"] = "FAILED" if data["status"] == "failed" else "BLOCKED"
            task["result_file"] = rel_to_root(root, source)
            task["result_sha256"] = hash_file(source)
            task["summary"] = data["summary"]
            task["files_changed"] = declared
            task["tests"] = tests
            failure = {"id": next_id(state, "failure", "FAIL"), "task_id": args.task_id,
                       "reason": data["summary"], "attempt": task["attempts"], "at": now(),
                       "blockers": data.get("blockers", [])}
            task["failure"] = failure
            state["failures"].append({**failure, "type": "task_" + data["status"]})
            state["metrics"]["tasks_failed"] += 1
            write_text_atomic(pdir / "FAILURES" / f"{failure['id']}.md",
                              f"# {failure['id']} — task {args.task_id} {data['status']}\n\n- Attempt: {task['attempts']}\n- Reason: {redact_sessions(data['summary'])}\n- At: {failure['at']}\n")
            record(state, "task_" + data["status"], task=args.task_id, failure=failure["id"], reason=data["summary"])
        save_state(root, state)
    return {"ok": True, "task_id": args.task_id, "status": task["status"]}


def cmd_task_abort(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """Record an orchestrator-observed failure for an IN_PROGRESS task (crash/timeout/lost session)."""
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_task_abort")
        pdir = project_path(root, pid)
        task = state["tasks"].get(args.task_id)
        if not task:
            raise OrchError(f"unknown task: {args.task_id}")
        if task["status"] != "IN_PROGRESS":
            raise OrchError(f"task {args.task_id} is {task['status']}; only IN_PROGRESS tasks can be aborted")
        if not args.reason.strip():
            raise OrchError("task-abort requires a non-empty --reason")
        baseline_rel = task.get("baseline_file")
        if not baseline_rel or not (root / baseline_rel).exists():
            raise OrchError(f"task {args.task_id} has no baseline snapshot; cannot inspect workspace changes")
        baseline = read_json(root / baseline_rel)
        actual = compute_actual_changes(root, baseline)
        owned_patterns = [normalize_pattern(pat) for pat in task["owned_paths"]]
        owned_actual = [p for p in actual if any(path_matches(p, pat) for pat in owned_patterns)]
        unowned = [p for p in actual if p not in owned_actual]
        failure = {"id": next_id(state, "failure", "FAIL"), "task_id": args.task_id,
                   "reason": args.reason, "attempt": task["attempts"], "at": now(),
                   "aborted_by": "autonomous-orchestrator", "out_of_scope_changes": unowned}
        task["status"] = "FAILED"
        task["failure"] = failure
        task["files_changed"] = owned_actual
        task["summary"] = "Aborted by orchestrator: " + args.reason
        task["result_file"] = None
        state["failures"].append({**failure, "type": "task_aborted"})
        state["metrics"]["tasks_failed"] += 1
        write_text_atomic(pdir / "FAILURES" / f"{failure['id']}.md",
                          f"# {failure['id']} — task {args.task_id} aborted\n\n- Attempt: {task['attempts']}\n"
                          f"- Reason: {redact_sessions(args.reason)}\n- Session: {'recorded (redacted)' if task.get('session_id') else 'MISSING'}\n"
                          f"- Recorded owned changes: {', '.join(owned_actual) or 'none'}\n"
                          f"- Out-of-scope changes: {', '.join(unowned) or 'none'}\n- At: {failure['at']}\n")
        record(state, "task_aborted", task=args.task_id, failure=failure["id"], reason=args.reason,
               out_of_scope=len(unowned))
        save_state(root, state)
    return {"ok": True, "task_id": args.task_id, "status": task["status"], "failure_id": failure["id"],
            "out_of_scope_changes": unowned}


def cmd_task_retry(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_task_retry")
        config = read_json(project_path(root, pid) / "config.json")
        task = state["tasks"].get(args.task_id)
        if not task:
            raise OrchError(f"unknown task: {args.task_id}")
        if task["status"] not in ("FAILED", "BLOCKED"):
            raise OrchError(f"task {args.task_id} is {task['status']}; only FAILED/BLOCKED tasks can be retried")
        if task["attempts"] >= config["limits"]["max_task_attempts"]:
            raise OrchError(f"task {args.task_id} reached max attempts; replan or block")
        task["status"] = "PENDING"
        task["failure"] = None
        task["agent"] = None
        task["model"] = None
        task["model_lock_version"] = None
        task["model_verification"] = None
        task["session_id"] = None
        task["worktree"] = None
        task["baseline_file"] = None
        task["assignment_override"] = None
        state["metrics"]["retries"] += 1
        record(state, "task_retry_scheduled", task=args.task_id, reason=args.reason, attempts=task["attempts"])
        save_state(root, state)
    return {"ok": True, "task_id": args.task_id, "status": "PENDING"}


def independence_problem(state: dict[str, Any], phase: str, wave: str | None, reviewer: str) -> str | None:
    if reviewer == "autonomous-orchestrator":
        return "the orchestrator cannot be the independent reviewer"
    if phase == "planning":
        planner = (state.get("plan") or {}).get("planner")
        if reviewer == planner:
            return "planning reviewer is the same agent as the planner"
    elif phase == "execution" and wave:
        agents = {state["tasks"][tid].get("agent") or state["tasks"][tid].get("agent_profile")
                  for tid in state["waves"][wave]["tasks"]}
        if reviewer in agents:
            return "execution reviewer implemented a task in this wave"
    elif phase == "final":
        implementers = {t.get("agent") for t in state["tasks"].values() if t.get("agent")}
        if reviewer in implementers:
            return "final reviewer implemented tasks in this project"
    return None


def validate_reviewer_identity(root: Path, phase: str, reviewer: str, dimension: str) -> None:
    catalog = load_catalog(root)
    meta = catalog.get("agents", {}).get(reviewer)
    if not meta or meta.get("kind") != "subagent":
        raise OrchError(f"unknown reviewer agent: {reviewer}")
    expected_dimension = meta.get("dimension")
    if not expected_dimension:
        raise OrchError(f"agent {reviewer} is not a designated reviewer")
    if expected_dimension != dimension:
        raise OrchError(f"reviewer {reviewer} must review dimension {expected_dimension}, not {dimension}")
    if phase == "planning" and not reviewer.startswith("plan-"):
        raise OrchError(f"reviewer {reviewer} is not a planning reviewer")
    if phase == "execution" and reviewer not in {
        "code-reviewer", "testing-reviewer", "security-reviewer", "performance-reviewer", "ux-reviewer"
    }:
        raise OrchError(f"reviewer {reviewer} is not an execution reviewer")
    if phase == "final" and reviewer != "acceptance-reviewer":
        raise OrchError(f"reviewer {reviewer} is not the final acceptance reviewer")


def cmd_review_add(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        config = project_config(root, state)
        pdir = project_path(root, pid)
        require_model_consistency(root, state, config, f"review registration ({args.phase})")
        enforce_current_session_model(root, state, config, f"review registration ({args.phase})")
        phase = args.phase
        if phase not in REVIEW_PHASES:
            raise OrchError(f"invalid review phase: {phase}")
        if phase == "planning" and state["stage"] != "PLAN_REVIEW":
            raise OrchError("planning reviews can only be added in PLAN_REVIEW")
        if phase == "execution":
            if state["stage"] != "EXECUTING" or not state.get("current_wave"):
                raise OrchError("execution reviews require an active wave in EXECUTING")
            if args.wave != state["current_wave"]:
                raise OrchError(f"execution review wave must be current wave {state['current_wave']}")
            wave = state["waves"][args.wave]
            pending = [tid for tid in wave["tasks"] if state["tasks"][tid]["status"] != "COMPLETED"]
            if pending:
                raise OrchError("execution reviews are allowed only after all wave tasks are COMPLETED: "
                                + ", ".join(pending))
            failed_rounds = int(wave.get("failed_review_rounds", 0))
            limit = config["limits"]["max_wave_review_rounds"]
            if failed_rounds >= limit:
                raise OrchError(f"wave review round limit reached ({limit}) for {args.wave}; replan or block with evidence")
        if phase == "final" and state["stage"] != "FINAL_REVIEW":
            raise OrchError("final reviews can only be added in FINAL_REVIEW")
        source = locate_input(root, pdir, args.file)
        try:
            source.resolve().relative_to((pdir / "REVIEWS" / phase).resolve())
        except ValueError:
            raise OrchError(f"review file must be inside REVIEWS/{phase}/")
        data = read_json(source)
        require_keys(data, REQUIRED_REVIEW_FIELDS, "review")
        reviewer = require_str(data, "reviewer", "review")
        dimension = require_str(data, "dimension", "review")
        validate_reviewer_identity(root, phase, reviewer, dimension)
        expected_prefix = f"{dimension.replace('_', '-')}-review"
        if not source.name.endswith(".json") or not source.name.startswith(expected_prefix):
            raise OrchError(f"review file for {reviewer}/{dimension} must match {expected_prefix}*.json")
        verdict = data["verdict"]
        if verdict not in VERDICTS:
            raise OrchError("review.verdict must be PASS or FAIL")
        require_str(data, "summary", "review")
        if config["quality"].get("require_independent_review", True):
            problem = independence_problem(state, phase, args.wave, reviewer)
            if problem:
                raise OrchError("review is not independent: " + problem)
        findings = normalize_findings(data["findings"], "review.findings")
        blocking = blocking_severities(config)
        has_blocking = any(f["severity"] in blocking for f in findings)
        if verdict == "PASS" and has_blocking:
            raise OrchError("PASS verdict cannot contain blocking findings")
        if verdict == "FAIL" and not has_blocking:
            raise OrchError("FAIL verdict requires at least one blocking finding")

        def same_scope(r: dict[str, Any]) -> bool:
            if r["phase"] != phase or r["reviewer"] != reviewer or r["dimension"] != dimension:
                return False
            if phase == "planning":
                return r.get("plan_version") == state["plan_version"]
            if phase == "execution":
                return r.get("wave") == args.wave and r.get("wave_generation") == wave["generation"]
            return r.get("round") == state["final_round"]

        if verdict == "PASS" and any(same_scope(r) and r["verdict"] == "PASS" for r in state["reviews"]):
            raise OrchError("duplicate PASS review for the same reviewer, dimension and scope")

        review_rel = rel_to_root(root, source)
        if any(r.get("file") == review_rel for r in state["reviews"]):
            raise OrchError(f"review file path already registered; use a unique filename per review: {review_rel}")
        if not args.session_id or not SESSION_ID_RE.fullmatch(args.session_id):
            raise OrchError(f"review-add requires a valid reviewer --session-id: {args.session_id!r}")
        lock = state["project"]["model_lock"]
        session_model, session_error = resolve_runtime_model(root, args.session_id, require=False)
        matching_review_obs = [
            o for o in lock.get("runtime_observations", [])
            if isinstance(o, dict) and o.get("session_id") == args.session_id
            and o.get("agent") == reviewer and o.get("kind") == "primary"
            and o.get("matched") is True and o.get("model_id") == lock["model_id"]
            and o.get("lock_version") == lock["version"]
        ]
        if session_model:
            if session_model["model_id"] != lock["model_id"]:
                violation = record_model_violation(
                    state, expected=lock["model_id"], actual=session_model["model_id"],
                    agent=reviewer, session_id=args.session_id, task_id=None, kind="delegation",
                    reason="reviewer session resolved model differs from project model lock",
                    remediation="Stop reviewer session; human resolves violation or approves model-migrate; rerun with locked model.",
                    delegation_depth=1,
                )
                save_state(root, state)
                raise OrchError(
                    f"reviewer session {args.session_id} model {session_model['model_id']} differs from "
                    f"project model lock {lock['model_id']}; violation {violation['id']} recorded"
                )
            add_delegation_check(
                state, stage="reviewer-session", task_id=None, agent=reviewer, depth=1,
                parent_session_id=os.environ.get("OPENCODE_SESSION_ID") or None,
                child_session_id=args.session_id, parent_model_id=None,
                resolved_model_id=session_model["model_id"],
                verification_level=("VERIFIED" if matching_review_obs else "CONFIGURATION_VERIFIED"),
                result="MATCH",
                source=("plugin-model-resolve" if matching_review_obs else "opencode-session-api"),
            )
            if matching_review_obs:
                apply_runtime_match_to_state(state, args.session_id, reviewer, lock["model_id"])
        elif matching_review_obs:
            add_delegation_check(
                state, stage="reviewer-session", task_id=None, agent=reviewer, depth=1,
                parent_session_id=os.environ.get("OPENCODE_SESSION_ID") or None,
                child_session_id=args.session_id, parent_model_id=None,
                resolved_model_id=lock["model_id"], verification_level="VERIFIED",
                result="MATCH", source="plugin-model-resolve",
            )
            apply_runtime_match_to_state(state, args.session_id, reviewer, lock["model_id"])
        else:
            raise OrchError(
                f"review-add blocked: cannot verify reviewer session {args.session_id} via OpenCode API "
                f"({session_error or 'no result'}) and no matching plugin runtime observation exists; "
                "refusing review registration fail-closed"
            )
        rid = next_id(state, "review", "RV")
        review: dict[str, Any] = {
            "id": rid, "phase": phase, "reviewer": reviewer, "dimension": dimension,
            "verdict": verdict, "summary": data["summary"], "file": review_rel,
            "sha256": hash_file(source), "created_at": now(), "findings": findings,
            "model_lock_version": state["project"]["model_lock"]["version"],
        }
        review["session_id"] = args.session_id
        if phase == "planning":
            review["plan_version"] = state["plan_version"]
        elif phase == "execution":
            review["wave"] = args.wave
            review["wave_generation"] = wave["generation"]
            if verdict == "FAIL":
                wave["failed_review_rounds"] = int(wave.get("failed_review_rounds", 0)) + 1
        else:
            review["round"] = state["final_round"]
        for f in findings:
            f["id"] = next_id(state, "finding", "F")
            f["review_id"] = rid
        state["reviews"].append(review)
        state["metrics"]["reviews"] += 1
        state["metrics"]["findings_total"] += len(findings)
        record(state, "review_added", review=rid, phase=phase, dimension=dimension, reviewer=reviewer,
               verdict=verdict, findings=len(findings), wave=args.wave)
        save_state(root, state)
    return {"ok": True, "review_id": rid, "verdict": verdict, "findings": [f["id"] for f in findings]}


def cmd_finding_resolve(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_finding_resolve")
        config = read_json(project_path(root, pid) / "config.json")
        blocking = blocking_severities(config)
        found = None
        for review in state["reviews"]:
            for finding in review["findings"]:
                if finding["id"] == args.finding_id:
                    found = finding
                    break
        if not found:
            raise OrchError(f"finding not found: {args.finding_id}")
        if found["status"] != "OPEN":
            raise OrchError(f"finding {args.finding_id} is already {found['status']}")
        if not args.resolution.strip() or not args.evidence.strip():
            raise OrchError("finding-resolve requires --resolution and --evidence")
        found["status"] = "RESOLVED"
        found["resolution"] = args.resolution
        found["evidence"] = args.evidence
        found["resolved_at"] = now()
        if found["severity"] in blocking:
            state["metrics"]["blocking_findings_resolved"] += 1
        record(state, "finding_resolved", finding=args.finding_id, evidence=args.evidence)
        save_state(root, state)
    return {"ok": True, "finding_id": args.finding_id, "status": "RESOLVED"}


def cmd_wave_accept(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        config = read_json(project_path(root, pid) / "config.json")
        require_model_consistency(root, state, config, f"wave acceptance {args.wave}")
        enforce_current_session_model(root, state, config, f"wave acceptance {args.wave}")
        wid = args.wave
        if state["stage"] != "EXECUTING" or state.get("current_wave") != wid:
            raise OrchError(f"wave-accept requires current active wave {state.get('current_wave')}")
        wave = state["waves"][wid]
        if wave["status"] != "IN_PROGRESS":
            raise OrchError(f"wave {wid} is not IN_PROGRESS")
        pending = [tid for tid in wave["tasks"] if state["tasks"][tid]["status"] != "COMPLETED"]
        if pending:
            raise OrchError(f"wave {wid} has incomplete tasks: {', '.join(pending)}")
        missing = []
        for dim in config["quality"]["wave_required_review_dimensions"]:
            ok = [r for r in state["reviews"] if r["phase"] == "execution" and r.get("wave") == wid
                  and r.get("wave_generation") == wave["generation"] and r["dimension"] == dim and r["verdict"] == "PASS"]
            if not ok:
                missing.append(dim)
        if missing:
            raise OrchError(f"wave {wid} missing PASS reviews for: {', '.join(missing)}")
        blocking = blocking_severities(config)
        open_wave = [f["id"] for r in state["reviews"] if r.get("wave") == wid for f in r["findings"]
                     if f["status"] == "OPEN" and f["severity"] in blocking]
        if open_wave:
            raise OrchError(f"wave {wid} has open blocking findings: {', '.join(open_wave)}")
        wave["status"] = "ACCEPTED"
        wave["accepted_at"] = now()
        state["current_wave"] = None
        record(state, "wave_accepted", wave=wid, generation=wave["generation"])
        save_state(root, state)
    return {"ok": True, "wave": wid, "stage": state["stage"]}


def cmd_final_review_start(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        if state["stage"] not in ("PLAN_APPROVED", "EXECUTING"):
            raise OrchError(f"final-review-start requires PLAN_APPROVED or EXECUTING, current stage is {state['stage']}")
        if state.get("current_wave"):
            raise OrchError("final-review-start requires no active wave")
        pending = [wid for wid, w in state["waves"].items() if w["status"] != "ACCEPTED"]
        if pending:
            raise OrchError("final-review-start requires all waves ACCEPTED: " + ", ".join(pending))
        if [b for b in state["blockers"] if b["status"] == "OPEN"]:
            raise OrchError("final-review-start requires no open blockers")
        config = project_config(root, state)
        require_model_consistency(root, state, config, "final review start")
        enforce_current_session_model(root, state, config, "final review start")
        max_rounds = config["limits"]["max_final_review_rounds"]
        if state.get("final_round", 0) >= max_rounds:
            raise OrchError(f"final review round limit reached ({max_rounds}); block with evidence or record accepted limitations")
        state["final_round"] = state.get("final_round", 0) + 1
        state["stage"] = "FINAL_REVIEW"
        record(state, "final_review_started", round=state["final_round"])
        save_state(root, state)
    return {"ok": True, "round": state["final_round"], "stage": state["stage"]}


def cmd_final_reject(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        enforce_current_session_model(root, state, project_config(root, state), "cmd_final_reject")
        if state["stage"] != "FINAL_REVIEW":
            raise OrchError("final-reject requires FINAL_REVIEW")
        state["stage"] = "REMEDIATION"
        record(state, "final_rejected", reason=args.reason, round=state["final_round"])
        save_state(root, state)
    return {"ok": True, "stage": state["stage"]}


def cmd_project_accept(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    pid = resolve_project(root, args.project)
    with state_lock(root, exclusive=True):
        state = load_state(root, pid)
        config = read_json(project_path(root, pid) / "config.json")
        model_summary = require_model_consistency(root, state, config, "project acceptance")
        enforce_current_session_model(root, state, config, "project acceptance")
        if state["stage"] != "FINAL_REVIEW":
            raise OrchError(f"project-accept requires FINAL_REVIEW, current stage is {state['stage']}")
        blocking = blocking_severities(config)
        missing = []
        for dim in config["quality"]["final_required_review_dimensions"]:
            ok = [r for r in state["reviews"] if r["phase"] == "final" and r.get("round") == state["final_round"]
                  and r["dimension"] == dim and r["verdict"] == "PASS"]
            if not ok:
                missing.append(dim)
        if missing:
            raise OrchError("project cannot be accepted; missing final PASS reviews: " + ", ".join(missing))
        open_blocking = [f["id"] for r in state["reviews"] for f in r["findings"]
                         if f["status"] == "OPEN" and f["severity"] in blocking]
        if open_blocking:
            raise OrchError("project cannot be accepted; open blocking findings: " + ", ".join(open_blocking))
        if [b for b in state["blockers"] if b["status"] == "OPEN"]:
            raise OrchError("project cannot be accepted; open blockers remain")
        pending = [w for w, v in state["waves"].items() if v["status"] != "ACCEPTED"]
        if pending:
            raise OrchError("project cannot be accepted; unaccepted waves: " + ", ".join(pending))
        errors, warnings = collect_validation(root, state)
        # STATE.md currently matches this state (it has not been mutated yet).
        if errors:
            raise OrchError("project cannot be accepted; validation errors: " + "; ".join(errors[:5]))
        state["stage"] = "ACCEPTED"
        state["accepted_at"] = now()
        state["acceptance_summary"] = args.summary
        state["accepted_model_consistency"] = {
            **model_summary["model_consistency"],
            "locked_model_id": model_summary["model_lock"].get("model_id"),
            "lock_version": model_summary["model_lock"].get("version"),
        }
        record(state, "project_accepted", summary=args.summary,
               model_id=model_summary["model_lock"].get("model_id"),
               model_consistency=model_summary["model_consistency"].get("overall"))
        save_state(root, state)
    return {"ok": True, "project_id": pid, "stage": state["stage"], "accepted_at": state["accepted_at"]}


# --------------------------------------------------------------------------- insights

def aggregate_metrics(root: Path) -> dict[str, Any]:
    agents: dict[str, dict[str, Any]] = {}
    models: dict[str, dict[str, Any]] = {}
    reviewers: dict[str, dict[str, Any]] = {}
    totals = {"projects": 0, "tasks": 0, "completed": 0, "failed": 0, "retries": 0, "reviews": 0,
              "blocking_findings": 0, "blocking_findings_resolved": 0}
    for pid in list_project_ids(root):
        try:
            state = load_state(root, pid)
        except OrchError:
            continue
        totals["projects"] += 1
        for task in state["tasks"].values():
            totals["tasks"] += 1
            profile = task.get("agent_profile", "unknown")
            agent_stats = agents.setdefault(profile, {"assigned": 0, "completed": 0, "failed": 0, "attempts": 0,
                                                      "tests_failed_tasks": 0})
            model_stats = models.setdefault(task.get("model") or "unassigned", {"assigned": 0, "completed": 0, "failed": 0})
            if task["status"] == "COMPLETED":
                totals["completed"] += 1
                agent_stats["completed"] += 1
                model_stats["completed"] += 1
            elif task["status"] in ("FAILED", "BLOCKED"):
                totals["failed"] += 1
                agent_stats["failed"] += 1
                model_stats["failed"] += 1
            if task.get("agent"):
                agent_stats["assigned"] += 1
                model_stats["assigned"] += 1
                agent_stats["attempts"] += int(task.get("attempts", 0))
        totals["retries"] += int(state["metrics"].get("retries", 0))
        totals["reviews"] += len(state["reviews"])
        for review in state["reviews"]:
            rstats = reviewers.setdefault(review["reviewer"], {
                "reviews": 0, "pass": 0, "fail": 0, "findings": 0, "blocking_findings": 0,
                "blocking_resolved": 0})
            rstats["reviews"] += 1
            rstats["pass" if review["verdict"] == "PASS" else "fail"] += 1
            rstats["findings"] += len(review["findings"])
            for finding in review["findings"]:
                if finding["severity"] in ("Blocker", "High", "Mid"):
                    rstats["blocking_findings"] += 1
                    totals["blocking_findings"] += 1
                    if finding["status"] == "RESOLVED":
                        rstats["blocking_resolved"] += 1
                        totals["blocking_findings_resolved"] += 1
    return {"generated_at": now(), "totals": totals, "agents": agents, "models": models,
            "reviewers": reviewers}


def cmd_metrics(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    with state_lock(root, exclusive=False):
        return aggregate_metrics(root)


def cmd_insights(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    with state_lock(root, exclusive=False):
        data = aggregate_metrics(root)
    lines = ["# Self-Improvement Insights", "", f"Generated: {data['generated_at']}", "",
             "These observations are advisory; they never change permissions, governance, or safety rules automatically.", "",
             "## Totals", ""]
    for key, value in data["totals"].items():
        lines.append(f"- {key}: {value}")
    lines += ["", "## Agent profiles", "", "| Profile | Assigned | Completed | Failed | Attempts |", "| --- | --- | --- | --- | --- |"]
    for name, stats in sorted(data["agents"].items()):
        lines.append(f"| {name} | {stats['assigned']} | {stats['completed']} | {stats['failed']} | {stats['attempts']} |")
    lines += ["", "## Models", "", "| Model | Assigned | Completed | Failed |", "| --- | --- | --- | --- |"]
    for name, stats in sorted(data["models"].items()):
        lines.append(f"| {name} | {stats['assigned']} | {stats['completed']} | {stats['failed']} |")
    lines += ["", "## Reviewer effectiveness", "",
              "| Reviewer | Reviews | PASS | FAIL | Findings | Blocking | Blocking resolved |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for name, stats in sorted(data["reviewers"].items()):
        lines.append(f"| {name} | {stats['reviews']} | {stats['pass']} | {stats['fail']} | {stats['findings']} | {stats['blocking_findings']} | {stats['blocking_resolved']} |")
    lines += ["", "## Selection heuristics", "",
              "- Prefer profiles with completed > 0 and low failure/attempt ratios for matching task specialties.",
              "- Every agent uses the immutable project model lock; metrics never justify model switching or fallback. Choose a different specialist profile or split/re-scope the task when failures cluster.",
              "- Inspect repeated review findings for missing planning detail before increasing retries.",
              "- Prefer reviewers that detect blocking defects early over reviewers that repeatedly pass defective work.",
              "- Compare task failure/attempt ratios and review outcomes per profile/model before changing assignments.",
              "- Never let metrics override safety boundaries or human-approval requirements.", ""]
    write_text_atomic(root / ".autonomous" / "INSIGHTS.md", "\n".join(lines))
    return {"ok": True, "file": ".autonomous/INSIGHTS.md", "totals": data["totals"]}


# --------------------------------------------------------------------------- CLI

class NoAbbrevParser(argparse.ArgumentParser):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)


def build_parser() -> argparse.ArgumentParser:
    parser = NoAbbrevParser(prog="orchctl", description="Deterministic state engine for autonomous orchestration")
    parser.add_argument("--project", "-p", help="project id")
    parser.add_argument("--json", action="store_true", help="emit JSON (default for machine-facing commands)")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=NoAbbrevParser)

    p = sub.add_parser("init", help="persist an idea and create a project")
    p.add_argument("--idea")
    p.add_argument("--idea-file")
    p.add_argument("--project-id")
    p.add_argument("--profile", choices=["basic", "standard", "strict"])
    p.add_argument("--config")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("status", help="show concise project status")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("show", help="print full state.json")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("validate", help="validate state, artifacts, DAG, gates and ownership")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("discovery-import", help="validate and persist discovery JSON")
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_discovery_import)

    p = sub.add_parser("plan-import", help="validate and persist plan JSON as next plan version")
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_plan_import)

    p = sub.add_parser("plan-approve", help="approve the reviewed plan")
    p.add_argument("--version", type=int)
    p.set_defaults(func=cmd_plan_approve)

    p = sub.add_parser("plan-reject", help="reject the plan and return to PLANNING")
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_plan_reject)

    p = sub.add_parser("replan", help="start a versioned replan while preserving accepted work")
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_replan)

    p = sub.add_parser("recovery-start", help="start feasibility recovery")
    p.add_argument("--problem", required=True)
    p.set_defaults(func=cmd_recovery_start)

    p = sub.add_parser("alternative-add", help="register an alternative planning proposal")
    p.add_argument("--file", required=True)
    p.add_argument("--planner", required=True)
    p.add_argument("--strategy", required=True)
    p.set_defaults(func=cmd_alternative_add)

    p = sub.add_parser("recovery-conclude", help="select an alternative after feasibility review")
    p.add_argument("--choice", required=True)
    p.add_argument("--rationale", required=True)
    p.set_defaults(func=cmd_recovery_conclude)

    p = sub.add_parser("block", help="block the lifecycle and persist the blocker")
    p.add_argument("--reason", required=True)
    p.add_argument("--type", default="technical")
    p.set_defaults(func=cmd_block)

    p = sub.add_parser("unblock", help="resolve a blocker and restore the previous stage")
    p.add_argument("--blocker-id", required=True)
    p.add_argument("--resolution", required=True)
    p.set_defaults(func=cmd_unblock)

    p = sub.add_parser("approval-request", help="record a human-approval request for a guarded action")
    p.add_argument("--action", required=True)
    p.add_argument("--details", default="")
    p.add_argument("--new-model", help="structured target model for model_migration approvals")
    p.set_defaults(func=cmd_approval_request)

    p = sub.add_parser("approval-grant", help="record an explicit human grant")
    p.add_argument("--approval-id", required=True)
    p.add_argument("--granted-by", required=True)
    p.set_defaults(func=cmd_approval_grant)

    p = sub.add_parser("approval-deny", help="record an explicit human denial")
    p.add_argument("--approval-id", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_approval_deny)

    p = sub.add_parser("decision-add", help="record an architecture/process decision as an ADR")
    p.add_argument("--title", required=True)
    p.add_argument("--status", choices=["PROPOSED", "ACCEPTED", "REJECTED", "SUPERSEDED"], default="ACCEPTED")
    p.add_argument("--context", required=True)
    p.add_argument("--decision", required=True)
    p.add_argument("--rationale", required=True)
    p.add_argument("--consequences", required=True)
    p.set_defaults(func=cmd_decision_add)

    p = sub.add_parser("failure-add", help="record a non-task failure or deviation")
    p.add_argument("--reason", required=True)
    p.add_argument("--type", default="deviation")
    p.add_argument("--task-id")
    p.set_defaults(func=cmd_failure_add)

    p = sub.add_parser("wave-start", help="start a dependency-ready wave")
    p.add_argument("wave")
    p.set_defaults(func=cmd_wave_start)

    p = sub.add_parser("wave-accept", help="accept a wave after all gates pass")
    p.add_argument("wave")
    p.set_defaults(func=cmd_wave_accept)

    p = sub.add_parser("task-assign", help="assign a pending task to an agent with ownership checks")
    p.add_argument("--task-id", required=True)
    p.add_argument("--agent", required=True)
    p.add_argument("--session-id")
    p.add_argument("--worktree")
    p.add_argument("--override-reason", help="recorded reason when substituting a different agent than the task profile")
    p.set_defaults(func=cmd_task_assign)

    p = sub.add_parser("session-bind", help="human-only bind an OpenCode session id to a project for model-lock resolution")
    p.add_argument("--session-id", required=True)
    p.set_defaults(func=cmd_session_bind)

    p = sub.add_parser("model-runtime-record", help="record a plugin runtime model observation/violation (internal)")
    p.add_argument("--session-id", required=True)
    p.add_argument("--agent", required=True)
    p.add_argument("--kind", required=True, choices=["primary", "compaction", "generate"])
    p.add_argument("--model", required=True)
    p.add_argument("--delegation-depth", type=int, default=0)
    p.add_argument("--parent-session-id")
    p.set_defaults(func=cmd_model_runtime_record)

    p = sub.add_parser("model-violation-resolve", help="human-only resolution of a recorded model-lock violation")
    p.add_argument("--violation-id", required=True)
    p.add_argument("--resolution", required=True)
    p.add_argument("--evidence", required=True)
    p.set_defaults(func=cmd_model_violation_resolve)

    p = sub.add_parser("model-migrate", help="human-authorized immutable project model migration")
    p.add_argument("--model", required=True)
    p.add_argument("--approval-id", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_model_migrate)

    p = sub.add_parser("task-abort", help="record an orchestrator-observed failure for a crashed/timeout IN_PROGRESS task")
    p.add_argument("--task-id", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_task_abort)

    p = sub.add_parser("task-session", help="record the OpenCode child session id for an in-progress task")
    p.add_argument("--task-id", required=True)
    p.add_argument("--session-id", required=True)
    p.set_defaults(func=cmd_task_session)

    p = sub.add_parser("task-result", help="register and validate a task result JSON")
    p.add_argument("--task-id", required=True)
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_task_result)

    p = sub.add_parser("task-retry", help="return a failed/blocked task to PENDING within retry limits")
    p.add_argument("--task-id", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_task_retry)

    p = sub.add_parser("review-add", help="validate and register a review JSON")
    p.add_argument("--phase", required=True, choices=REVIEW_PHASES)
    p.add_argument("--wave")
    p.add_argument("--file", required=True)
    p.add_argument("--session-id", required=True, help="OpenCode child session id of the reviewer (required for model verification)")
    p.set_defaults(func=cmd_review_add)

    p = sub.add_parser("finding-resolve", help="mark a review finding resolved with evidence")
    p.add_argument("--finding-id", required=True)
    p.add_argument("--resolution", required=True)
    p.add_argument("--evidence", required=True)
    p.set_defaults(func=cmd_finding_resolve)

    p = sub.add_parser("final-review-start", help="enter FINAL_REVIEW after all waves are accepted")
    p.set_defaults(func=cmd_final_review_start)

    p = sub.add_parser("final-reject", help="send a failed final review to REMEDIATION")
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_final_reject)

    p = sub.add_parser("project-accept", help="final evidence-based acceptance")
    p.add_argument("--summary", required=True)
    p.set_defaults(func=cmd_project_accept)

    p = sub.add_parser("recover", help="print recovery snapshot and next actions")
    p.set_defaults(func=cmd_recover)

    p = sub.add_parser("list", help="list orchestration projects")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("config-show", help="print effective default configuration")
    p.set_defaults(func=cmd_config_show)

    p = sub.add_parser("render", help="re-render derived Markdown from state.json")
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("metrics", help="aggregate execution metrics across projects")
    p.set_defaults(func=cmd_metrics)

    p = sub.add_parser("insights", help="write advisory self-improvement insights")
    p.set_defaults(func=cmd_insights)
    return parser


def emit(result: Any, as_json: bool = True) -> None:
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(result)


HUMAN_ONLY_COMMANDS = {"approval-grant", "approval-deny", "model-migrate", "model-violation-resolve", "session-bind"}
PLUGIN_ONLY_COMMANDS = {"model-runtime-record"}


def guard_invocation(args: argparse.Namespace, root: Path) -> None:
    if args.command in HUMAN_ONLY_COMMANDS:
        if os.environ.get("OPENCODE_SESSION_ID"):
            raise OrchError(
                f"{args.command} must be run by a human outside an OpenCode agent/test session; "
                "OPENCODE_SESSION_ID is set in this process environment"
            )
        if not sys.stdin.isatty():
            raise OrchError(
                f"{args.command} requires an interactive human terminal (TTY); non-interactive invocation refused"
            )
    if args.command in PLUGIN_ONLY_COMMANDS:
        token_path = root / PLUGIN_TOKEN_REL
        if token_path.is_file() and not token_path.is_symlink() and (token_path.stat().st_mode & 0o077) != 0:
            raise OrchError(f"{PLUGIN_TOKEN_REL} permissions must be 0600; plugin channel refused")
        token = read_plugin_token(root)
        supplied = os.environ.get("ORCHESTRATION_PLUGIN_TOKEN", "")
        if (os.environ.get("ORCHESTRATION_PLUGIN_INVOCATION") != "1" or not token
                or not supplied or not hmac.compare_digest(token, supplied)):
            raise OrchError(
                "model-runtime-record is an internal model-lock plugin command; "
                "direct invocation outside the authenticated plugin channel is refused"
            )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = new_root()
    try:
        guard_invocation(args, root)
        if args.command == "config-show":
            emit(args.func(root, args), True)
            return 0
        result = args.func(root, args)
        if isinstance(result, tuple):
            payload, code = result
            emit(payload, True)
            if not payload.get("ok") and code:
                print("VALIDATION FAILED: " + "; ".join(payload.get("errors", [])), file=sys.stderr)
            elif payload.get("warnings"):
                print("VALIDATION WARNINGS: " + "; ".join(payload["warnings"]), file=sys.stderr)
            return code
        emit(result, True)
        return 0
    except OrchError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
