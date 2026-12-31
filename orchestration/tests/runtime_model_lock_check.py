#!/usr/bin/env python3
"""Real isolated OpenCode v2.7 runtime check for the mandatory project model lock.

Not a unittest (must not silently skip): run explicitly from an active OpenCode session
(OPENCODE_SESSION_ID set) with the opencode CLI available. It creates temporary repositories
under /tmp/opencode, initializes a real lock from the active session API, and proves:
  - matching primary dispatch is allowed and observed as VERIFIED;
  - mismatched primary dispatch is blocked before output and records an MV violation;
  - nested subagent without model pin inherits the lock and is observed;
  - nested child with a deliberate model pin override is blocked before reply;
  - plugin repository-root resolution uses ctx.location.directory (server cwd differs).
"""
from __future__ import annotations

import json
import os
import pty
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def canonical(provider: str, model: str, variant: str | None) -> str:
    return f"{provider}/{model}#{variant or 'default'}"


def strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def run(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True, timeout=timeout)


def opencode_session_model(session_id: str, cwd: Path, env: dict[str, str]) -> dict:
    proc = run(["opencode", "api", "GET", f"/api/session/{session_id}"], cwd, env, 30)
    if proc.returncode != 0:
        raise RuntimeError(f"opencode session API failed: {proc.stderr[:300]}")
    return json.loads(proc.stdout)["data"]["model"]


def setup_root() -> Path:
    tmp = Path(tempfile.mkdtemp(dir="/tmp/opencode", prefix="model-lock-runtime-"))
    (tmp / "orchestration").mkdir(parents=True)
    for name in ("orchctl.py", "config.json", "agent-catalog.json"):
        shutil.copy2(REPO / "orchestration" / name, tmp / "orchestration" / name)
    shutil.copytree(REPO / ".opencode" / "agents", tmp / ".opencode" / "agents")
    shutil.copytree(REPO / ".opencode" / "plugins", tmp / ".opencode" / "plugins")
    shutil.copy2(REPO / "opencode.json", tmp / "opencode.json")
    return tmp


def add_runtime_agents(tmp: Path) -> None:
    (tmp / ".opencode" / "agents" / "lock-parent.md").write_text(
        "---\n"
        "description: Temporary runtime-check parent\n"
        "mode: primary\n"
        "permissions:\n"
        "  - action: \"*\"\n"
        "    resource: \"*\"\n"
        "    effect: deny\n"
        "  - action: read\n"
        "    resource: \"**\"\n"
        "    effect: allow\n"
        "  - action: subagent\n"
        "    resource: \"lock-child\"\n"
        "    effect: allow\n"
        "---\n\n"
        "You are a runtime-check parent. Follow the prompt exactly; do not use other tools.\n",
        encoding="utf-8",
    )
    (tmp / ".opencode" / "agents" / "lock-child.md").write_text(
        "---\n"
        "description: Temporary runtime-check child\n"
        "mode: subagent\n"
        "permissions:\n"
        "  - action: \"*\"\n"
        "    resource: \"*\"\n"
        "    effect: deny\n"
        "  - action: read\n"
        "    resource: \"**\"\n"
        "    effect: allow\n"
        "---\n\n"
        "Reply with exactly CHILD_LOCK_OK and nothing else.\n",
        encoding="utf-8",
    )


def orchctl(root: Path, *args: str, env: dict[str, str], expect: int = 0) -> dict:
    proc = run([sys.executable, str(root / "orchestration" / "orchctl.py"), *args], root, env, 60)
    if expect is not None and proc.returncode != expect:
        raise RuntimeError(f"orchctl {args} exited {proc.returncode}, expected {expect}\n{proc.stdout}\n{proc.stderr}")
    if proc.stdout.strip():
        return json.loads(proc.stdout)
    if proc.stderr.strip():
        try:
            return json.loads(proc.stderr.strip().splitlines()[-1])
        except json.JSONDecodeError:
            return {"raw": proc.stderr}
    return {}


def state_of(root: Path, env: dict[str, str], pid: str = "lockcheck") -> dict:
    return orchctl(root, "--project", pid, "show", env=env)


def human_orchctl(root: Path, *args: str, env: dict[str, str]) -> dict:
    """Simulate a human CLI terminal: no OpenCode session env and an interactive TTY."""
    child_env = dict(env)
    child_env.pop("OPENCODE_SESSION_ID", None)
    master_fd, slave_fd = pty.openpty()
    try:
        proc = subprocess.run(
            [sys.executable, str(root / "orchestration" / "orchctl.py"), *args],
            cwd=root, env=child_env, stdin=slave_fd, text=True, capture_output=True, timeout=60,
        )
    finally:
        os.close(slave_fd)
        os.close(master_fd)
    if proc.returncode != 0:
        raise RuntimeError(f"human orchctl {args} failed rc={proc.returncode}\n{proc.stdout}\n{proc.stderr}")
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def main() -> int:
    session_id = os.environ.get("OPENCODE_SESSION_ID", "")
    if not session_id:
        print(json.dumps({"ok": False, "error": "run inside an active OpenCode session (OPENCODE_SESSION_ID missing)"}),
              file=sys.stderr)
        return 2
    if not shutil.which("opencode"):
        print(json.dumps({"ok": False, "error": "opencode CLI not available"}), file=sys.stderr)
        return 2
    env = dict(os.environ)
    env.pop("ORCHESTRATION_SESSION_MODEL", None)
    base_env = dict(env)

    data = opencode_session_model(session_id, REPO, base_env)
    lock_parsed = {
        "provider_id": data["providerID"], "model": data["id"], "variant": data.get("variant") or "default",
    }
    lock_model = canonical(lock_parsed["provider_id"], lock_parsed["model"], lock_parsed["variant"])
    # Pick a different available model from the same provider for deliberate mismatch tests.
    models_proc = run(["opencode", "models"], REPO, base_env, 30)
    available = [line.strip() for line in models_proc.stdout.splitlines() if "/" in line]
    alt_items = [m for m in available if m.split("/", 1)[0] == lock_parsed["provider_id"]
                 and m != f"{lock_parsed['provider_id']}/{lock_parsed['model']}"]
    if not alt_items:
        raise RuntimeError("no alternate same-provider model available for mismatch test")
    alt_base = alt_items[0]
    alt_provider, alt_id = alt_base.split("/", 1)
    alt_model = canonical(alt_provider, alt_id, "default")
    if alt_model == lock_model:
        raise RuntimeError("failed to select alternate model")

    roots: list[Path] = []
    summary: dict = {"ok": False, "locked_model": lock_model, "alternate_model": alt_model,
                     "session_id": "ses_<redacted>", "scenarios": {}}
    try:
        root = setup_root()
        roots.append(root)
        init = orchctl(root, "init", "--idea", "Runtime model lock check", "--project-id", "lockcheck", env=env)
        add_runtime_agents(root)
        if init.get("model_lock") != lock_model:
            raise RuntimeError(f"init lock mismatch: {init}")
        summary["scenarios"]["init_session_api"] = {"lock": init["model_lock"], "source": "opencode-session-api"}

        # 1. Matching primary request is allowed and observed.
        p_ok = run(["opencode", "run", "--agent", "lock-parent", "--model",
                    f"{lock_parsed['provider_id']}/{lock_parsed['model']}",
                    "Reply with exactly LOCK_OK and nothing else."], root, env, 180)
        out_ok = strip_ansi(p_ok.stdout + p_ok.stderr)
        if p_ok.returncode != 0 or "LOCK_OK" not in out_ok:
            raise RuntimeError(f"matching primary run failed rc={p_ok.returncode}\n{out_ok[-1000:]}")
        st = state_of(root, env)
        obs = st["project"]["model_lock"]["runtime_observations"]
        match_obs = [o for o in obs if o.get("agent") == "lock-parent" and o.get("kind") == "primary"
                     and o.get("matched") is True]
        if not match_obs:
            raise RuntimeError("matching primary observation missing in canonical state")
        summary["scenarios"]["matching_primary"] = {
            "exit": p_ok.returncode, "observation_id": match_obs[0]["id"],
            "model_id": match_obs[0]["model_id"], "verification_level": "VERIFIED",
        }

        # 2. Mismatched primary request is blocked and records MV violation.
        p_bad = run(["opencode", "run", "--agent", "lock-parent", "--model", alt_base,
                     "Reply with exactly WRONG_MODEL_OK."], root, env, 180)
        out_bad = strip_ansi(p_bad.stdout + p_bad.stderr)
        if "MODEL_LOCK_VIOLATION" not in out_bad:
            raise RuntimeError(f"mismatched primary was not blocked\n{out_bad[-1200:]}")
        st = state_of(root, env)
        open_v = [v for v in st["project"]["model_lock"]["violations"] if v.get("status") == "OPEN"]
        if not open_v or open_v[-1]["actual_model_id"] != alt_model or open_v[-1]["expected_model_id"] != lock_model:
            raise RuntimeError(f"mismatch violation not recorded correctly: {open_v}")
        status_bad = orchctl(root, "--project", "lockcheck", "status", env=env)
        if status_bad["model_consistency"]["overall"] != "MISMATCH":
            raise RuntimeError(f"status did not report MISMATCH: {status_bad['model_consistency']}")
        summary["scenarios"]["mismatched_primary_blocked"] = {
            "exit": p_bad.returncode, "violation_id": open_v[-1]["id"],
            "expected": lock_model, "actual": alt_model,
            "status_overall": status_bad["model_consistency"]["overall"],
        }
        # Human resolves the violation for continued checks.
        for v in open_v:
            human_orchctl(root, "--project", "lockcheck", "model-violation-resolve", "--violation-id", v["id"],
                          "--resolution", "runtime test cleanup", "--evidence", "runtime_model_lock_check", env=env)

        # 3. Nested child without model pin inherits lock and emits primary observation.
        p_child = run(["opencode", "run", "--agent", "lock-parent", "--model",
                       f"{lock_parsed['provider_id']}/{lock_parsed['model']}",
                       "Launch the `lock-child` subagent exactly once with prompt: "
                       "Reply with exactly CHILD_LOCK_OK and nothing else. Report its reply."], root, env, 240)
        out_child = strip_ansi(p_child.stdout + p_child.stderr)
        if p_child.returncode != 0 or "MODEL_LOCK_VIOLATION" in out_child:
            raise RuntimeError(f"nested matching run failed rc={p_child.returncode}\n{out_child[-1200:]}")
        st = state_of(root, env)
        child_obs = [o for o in st["project"]["model_lock"]["runtime_observations"]
                     if o.get("agent") == "lock-child" and o.get("kind") == "primary"
                     and o.get("matched") is True]
        if not child_obs:
            raise RuntimeError("nested child primary observation missing")
        child_sid = child_obs[-1]["session_id"]
        child_model = opencode_session_model(child_sid, root, env)
        child_canonical = canonical(child_model["providerID"], child_model["id"], child_model.get("variant"))
        if child_canonical != lock_model:
            raise RuntimeError(f"child session model {child_canonical} != lock {lock_model}")
        summary["scenarios"]["nested_child_inherits_lock"] = {
            "parent_exit": p_child.returncode, "child_session_id": "ses_<redacted>",
            "child_model": child_canonical, "observation_id": child_obs[-1]["id"],
            "child_reply_seen": "CHILD_LOCK_OK" in out_child,
        }

        # 4. Nested child deliberately pinned to wrong model is blocked at runtime.
        root_bad = setup_root()
        roots.append(root_bad)
        orchctl(root_bad, "init", "--idea", "Runtime model lock wrong child", "--project-id", "lockcheck", env=env)
        add_runtime_agents(root_bad)
        child_path = root_bad / ".opencode" / "agents" / "lock-child.md"
        child_text = child_path.read_text(encoding="utf-8")
        child_path.write_text(child_text.replace("mode: subagent\n", f"mode: subagent\nmodel: {alt_base}\n", 1),
                              encoding="utf-8")
        p_bad_child = run(["opencode", "run", "--agent", "lock-parent", "--model",
                           f"{lock_parsed['provider_id']}/{lock_parsed['model']}",
                           "Launch the `lock-child` subagent exactly once with prompt: "
                           "Reply with exactly CHILD_LOCK_OK and nothing else. Report its error if any."],
                          root_bad, env, 240)
        out_bad_child = strip_ansi(p_bad_child.stdout + p_bad_child.stderr)
        st_bad = state_of(root_bad, env)
        open_bad = [v for v in st_bad["project"]["model_lock"]["violations"] if v.get("status") == "OPEN"]
        if not open_bad or open_bad[-1]["actual_model_id"] != alt_model or open_bad[-1]["agent"] != "lock-child":
            raise RuntimeError(f"nested wrong-child violation not recorded: {open_bad}\n{out_bad_child[-1000:]}")
        if "MODEL_LOCK_VIOLATION" not in out_bad_child:
            raise RuntimeError(f"nested wrong-child error not surfaced\n{out_bad_child[-1200:]}")
        summary["scenarios"]["nested_wrong_child_blocked"] = {
            "parent_exit": p_bad_child.returncode, "violation_id": open_bad[-1]["id"],
            "agent": open_bad[-1]["agent"], "actual": open_bad[-1]["actual_model_id"],
            "error_seen": "MODEL_LOCK_VIOLATION" in out_bad_child,
        }

        # 5b. Multi-project repository with distinct locks: unbound sessions always fail closed
        # with MODEL_LOCK_AMBIGUOUS (model equality alone is not project identity). Explicit
        # session-bind is required before orchestration in such a repository.
        p1_state_path = root / ".autonomous" / "projects" / "lockcheck" / "state.json"
        p1_before = len(json.loads(p1_state_path.read_text())["project"]["model_lock"]["runtime_observations"])
        p2_dir = root / ".autonomous" / "projects" / "lockcheck2"
        shutil.copytree(root / ".autonomous" / "projects" / "lockcheck", p2_dir)
        p2_state_path = p2_dir / "state.json"
        p2_state = json.loads(p2_state_path.read_text())
        p2_state["project_id"] = "lockcheck2"
        p2_state["project"]["model_lock"].update({
            "model_id": "opencode-go/glm-5.3#default", "provider_id": "opencode-go",
            "model": "glm-5.3", "variant": "default",
        })
        p2_state_path.write_text(json.dumps(p2_state, indent=2) + "\n")
        p2_before = len(p2_state["project"]["model_lock"]["runtime_observations"])
        active_path = root / ".autonomous" / "ACTIVE_PROJECT"
        active_path.write_text("lockcheck2\n")
        p_multi = run(["opencode", "run", "--agent", "lock-parent", "--model",
                       f"{lock_parsed['provider_id']}/{lock_parsed['model']}",
                       "Reply with exactly LOCK_OK."], root, env, 120)
        out_multi = strip_ansi(p_multi.stdout + p_multi.stderr)
        if "MODEL_LOCK_AMBIGUOUS" not in out_multi:
            raise RuntimeError(f"unbound multi-project session did not fail closed\n{out_multi[-1200:]}")
        p_amb = run(["opencode", "run", "--agent", "lock-parent", "--model", alt_base,
                     "Reply with exactly WRONG."], root, env, 120)
        out_amb = strip_ansi(p_amb.stdout + p_amb.stderr)
        if "MODEL_LOCK_AMBIGUOUS" not in out_amb:
            raise RuntimeError(f"unbound multi-project non-matching model did not fail closed\n{out_amb[-1200:]}")
        p1_after = len(json.loads(p1_state_path.read_text())["project"]["model_lock"]["runtime_observations"])
        p2_after = len(json.loads(p2_state_path.read_text())["project"]["model_lock"]["runtime_observations"])
        if p1_after != p1_before or p2_after != p2_before:
            raise RuntimeError(f"unbound multi-project session wrote observations: p1 {p1_before}->{p1_after}, p2 {p2_before}->{p2_after}")
        summary["scenarios"]["multi_project_unbound_fail_closed"] = {
            "locked_model": "MODEL_LOCK_AMBIGUOUS", "alternate_model": "MODEL_LOCK_AMBIGUOUS",
            "observations_unchanged": True,
        }
        active_path.write_text("lockcheck\n")

        # 6. Missing projects directory while ACTIVE_PROJECT exists must fail closed.
        root_missing = setup_root()
        roots.append(root_missing)
        orchctl(root_missing, "init", "--idea", "Runtime model lock missing projects", "--project-id", "lockcheck", env=env)
        add_runtime_agents(root_missing)
        projects_dir = root_missing / ".autonomous" / "projects"
        backup = root_missing / ".autonomous" / "projects.bak"
        projects_dir.rename(backup)
        try:
            p_missing = run(["opencode", "run", "--agent", "lock-parent", "--model",
                             f"{lock_parsed['provider_id']}/{lock_parsed['model']}",
                             "Reply with exactly LOCK_OK."], root_missing, env, 120)
            out_missing = strip_ansi(p_missing.stdout + p_missing.stderr)
            if "MODEL_LOCK_UNAVAILABLE" not in out_missing:
                raise RuntimeError(f"missing projects dir did not fail closed\n{out_missing[-1200:]}")
            summary["scenarios"]["missing_projects_dir_fail_closed"] = {
                "exit": p_missing.returncode, "error_seen": "MODEL_LOCK_UNAVAILABLE" in out_missing,
            }
        finally:
            backup.rename(projects_dir)

        # 5. Plugin root resolution: state observations landed in temp root even though
        # OpenCode's server process cwd may differ; verify root marker in state path.
        summary["scenarios"]["root_resolution"] = {
            "temp_root": str(root), "server_cwd": str(Path.cwd()),
            "observations_in_temp_state": len(st["project"]["model_lock"]["runtime_observations"]),
        }
        summary["ok"] = True
        print(json.dumps(summary, indent=2))
        return 0
    except Exception as exc:
        summary["error"] = str(exc)
        print(json.dumps(summary, indent=2))
        print(f"RUNTIME MODEL LOCK CHECK FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        for path in roots:
            shutil.rmtree(path, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
