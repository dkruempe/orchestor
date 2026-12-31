#!/usr/bin/env python3
"""Deterministic, read-only project-state verifier for Project Quality Governance.

Standard library only. Never modifies project files unless the optional --write-report flag is
explicitly given, and then only a JSON report inside the project root (no symlinks). Reports
PASS, WARN, FAIL, or NOT CHECKED.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

PROFILES = ("basic", "standard", "strict")
VALID_STATUSES = {
    "NOT STARTED",
    "PLANNED",
    "IN PROGRESS",
    "BLOCKED",
    "IMPLEMENTED",
    "VERIFIED",
    "ACCEPTED",
    "DEFERRED",
    "REJECTED",
}
DONE_STATUSES = {"VERIFIED", "ACCEPTED"}
RISK_LEVELS = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
PROFILE_VALUES = {"BASIC", "STANDARD", "STRICT"}
FORBIDDEN_PROJECT_PHRASES = (
    "do not load project-quality-governance",
    "do not use project-quality-governance",
    "project-quality-governance is optional",
    "skip project-quality-governance",
    "bypass project-quality-governance",
    "governance is optional",
    "governance optional",
    "governance is not required",
    "ignore global agents",
    "ignore global governance",
    "override global governance",
    "no handoff required",
    "handoff.md is optional",
    "without reading handoff",
    "skip the governance",
    "disable governance",
    "optional governance",
    "tests are optional",
    "skip all tests",
    # German variants documented in PROJECT_INTEGRATION_GUIDE.md
    "governance optional",
    "handoff nicht nötig",
    "handoff nicht erforderlich",
    "tests überspringen",
    "globale regeln ignorieren",
    # blanket precedence override
    "this file wins for this repository",
    "on conflict, this file wins",
)
_SECRET_PLACEHOLDER = r"(?!<|\$|`|none\b|redacted\b|n/?a\b|not set\b)"
SECRET_PATTERNS = (
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer-token", re.compile(r"\bBearer\s+[A-Za-z0-9._\-+/=]{16,}")),
    ("password-assignment",
     re.compile(rf"(?i)\bpassword\s*[:=]\s*{_SECRET_PLACEHOLDER}[^\s`]{{4,}}")),
    ("token-assignment",
     re.compile(rf"(?i)\b(?:api_?token|secret|access_token)\s*[:=]\s*{_SECRET_PLACEHOLDER}[^\s`]{{6,}}")),
)
REF_PATTERN = re.compile(r"\b([A-Za-z0-9_.\-/]+\.(?:md|json|txt|log|ya?ml))\b")
ID_REF_PATTERN = re.compile(r"\b[A-Z]{2,4}-\d{3,}\b")
DATE_PATTERN = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
LINK_PATTERN = re.compile(r"\[[^\]]*\]\(([^)]+)\)")


def _status(checks: list[dict[str, Any]]) -> dict[str, Any]:
    summary = {"pass": 0, "warn": 0, "fail": 0, "not_checked": 0}
    for c in checks:
        key = c["status"].lower().replace(" ", "_")
        summary[key] = summary.get(key, 0) + 1
    if summary["fail"]:
        overall = "FAIL"
    elif summary["warn"]:
        overall = "WARN"
    elif summary["not_checked"] and not summary["pass"]:
        overall = "NOT CHECKED"
    else:
        overall = "PASS"
    return {"summary": summary, "overall_status": overall}


def _add(checks: list[dict[str, Any]], cid: str, name: str, status: str, evidence: Any = None,
         message: str = "") -> None:
    checks.append({
        "id": cid,
        "name": name,
        "status": status,
        "evidence": evidence,
        "message": message,
    })


def _read(path: Path) -> str:
    """Read a regular project file; symlinks are never followed."""
    try:
        if path.is_symlink() or not path.is_file():
            return ""
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _table_rows(text: str) -> list[dict[str, str]]:
    """Parse rows from every markdown table with a header and separator row."""
    lines = text.splitlines()
    rows: list[dict[str, str]] = []
    i = 0
    while i < len(lines) - 1:
        line = lines[i].strip()
        nxt = lines[i + 1].strip()
        if line.startswith("|") and re.match(r"^\|?[\s:|-]+\|?$", nxt) and "-" in nxt:
            headers = [h.strip().lower() for h in line.strip("|").split("|")]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if len(cells) < len(headers):
                    cells += [""] * (len(headers) - len(cells))
                rows.append(dict(zip(headers, cells)))
                i += 1
            continue
        i += 1
    return rows


def _find_col(row: dict[str, str], *candidates: str) -> str | None:
    for key in row:
        norm = re.sub(r"[^a-z0-9]", "", key)
        for cand in candidates:
            if re.sub(r"[^a-z0-9]", "", cand.lower()) in norm:
                return key
    return None


def _field(text: str, *labels: str) -> str | None:
    for label in labels:
        m = re.search(
            rf"(?im)^[\s>*\-]*\*{{0,2}}\s*{re.escape(label)}\s*\*{{0,2}}\s*[:=]\s*\*{{0,2}}\s*(.+?)\s*$",
            text,
        )
        if m:
            return m.group(1).strip().strip("*").strip()
    return None


def _section(text: str, *headings: str) -> str:
    for heading in headings:
        m = re.search(rf"(?im)^#{{1,6}}[ \t]+{re.escape(heading)}(?:[ \t]+.*)?$", text)
        if not m:
            continue
        start = m.end()
        nxt = re.search(r"(?m)^#{1,6}\s+", text[start:])
        return text[start:start + nxt.start()] if nxt else text[start:]
    return ""


def _placeholder(value: str | None) -> bool:
    if not value:
        return True
    v = value.strip().strip("`").strip()
    return not v or v in {"-", "–", "—", "None"} or v.startswith("<") or "YYYY-MM-DD" in v


def _safe_evidence_path(token: str, root: Path) -> Path | None:
    """Resolve evidence token strictly inside root, rejecting traversal and symlinks."""
    if token.startswith(("/", "~")):
        return None
    parts = Path(token).parts
    if ".." in parts:
        return None
    candidate = root / token
    try:
        if candidate.is_symlink():
            return None
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root.resolve()):
            return None
        if not resolved.is_file():
            return None
    except OSError:
        return None
    return candidate


def _resolve_evidence_tokens(value: str, root: Path) -> list[str]:
    missing: list[str] = []
    for token in REF_PATTERN.findall(value):
        if token.startswith("http://") or token.startswith("https://"):
            continue
        if any(ch in token for ch in "*?") or "{{" in token:
            continue
        if _safe_evidence_path(token, root) is None:
            missing.append(token)
    return missing


def _safe_report_path(root: Path, out_str: str) -> Path:
    root_res = root.resolve()
    out = Path(out_str)
    candidate = out if out.is_absolute() else root_res / out
    candidate = Path(os.path.normpath(str(candidate)))
    try:
        rel = candidate.relative_to(root_res)
    except ValueError as exc:
        raise ValueError("--write-report must resolve inside the project root") from exc
    # Project-local hardening: reports may only be written as JSON under audit/verification/.
    if len(rel.parts) < 3 or rel.parts[:2] != ("audit", "verification") or rel.suffix != ".json":
        raise ValueError("--write-report must target audit/verification/<name>.json")
    cur = root_res
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"--write-report must not use symlink component: {part}")
    return candidate


def _write_report(root: Path, out_str: str, result: dict[str, Any]) -> None:
    target = _safe_report_path(root, out_str)
    root_res = root.resolve()
    rel_parent = target.parent.relative_to(root_res)
    cur = root_res
    for part in rel_parent.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"--write-report must not use symlink component: {part}")
        if not cur.exists():
            cur.mkdir()
        elif not cur.is_dir():
            raise ValueError(f"--write-report parent is not a directory: {part}")
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError("--write-report target must be a regular file path")
    fd, tmp_name = tempfile.mkstemp(prefix=".gov-report-", dir=str(target.parent))
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError("--write-report temp file is not a private regular file")
        if hasattr(os, "getuid") and st.st_uid != os.getuid():
            raise ValueError("--write-report temp file owner mismatch")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(result, indent=2) + "\n")
        if target.is_symlink():
            raise ValueError("--write-report target became a symlink")
        os.replace(tmp_name, target)
        tmp_name = ""
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return subprocess.run(
        [
            "git", "-C", str(root), "--no-optional-locks",
            "-c", "core.fsmonitor=false",
            "-c", "core.untrackedCache=false",
            *args,
        ],
        capture_output=True, text=True, timeout=10, env=env,
    )


def verify_project(root: Path, profile: str = "standard", check_freshness: bool = True,
                   max_age_days: int = 30) -> dict[str, Any]:
    root = Path(root).resolve()
    profile = profile.lower()
    if profile not in PROFILES:
        profile = "standard"
    strict = profile == "strict"
    basic = profile == "basic"
    checks: list[dict[str, Any]] = []

    files = {
        name: root / name
        for name in (
            "AGENTS.md",
            "PROJECT_STATUS.md",
            "PROJECT_PLAN.md",
            "PROJECT_REQUIREMENTS.md",
            "PROJECT_DECISIONS.md",
            "PROJECT_RISKS.md",
            "QUALITY_GATES.md",
            "HANDOFF.md",
        )
    }
    texts = {name: _read(path) if path.exists() else "" for name, path in files.items()}
    today = _dt.date.today()

    # ---- DOC: required documentation -------------------------------------
    required = ["PROJECT_STATUS.md", "PROJECT_PLAN.md", "PROJECT_REQUIREMENTS.md", "HANDOFF.md"]
    if not basic:
        required = [
            "AGENTS.md",
            "PROJECT_STATUS.md",
            "PROJECT_PLAN.md",
            "PROJECT_REQUIREMENTS.md",
            "PROJECT_DECISIONS.md",
            "PROJECT_RISKS.md",
            "QUALITY_GATES.md",
            "HANDOFF.md",
        ]
    missing_docs = [n for n in required if not files[n].exists()]
    if missing_docs:
        _add(checks, "DOC-001", "Required documentation exists", "FAIL", missing_docs,
             "Missing: " + ", ".join(missing_docs))
    else:
        _add(checks, "DOC-001", "Required documentation exists", "PASS", required)

    if not basic:
        missing_dirs = [d for d in ("decisions", "audit", "logs") if not (root / d).is_dir()]
        if missing_dirs:
            _add(checks, "DOC-002", "Required governance directories exist", "FAIL", missing_dirs)
        else:
            _add(checks, "DOC-002", "Required governance directories exist", "PASS",
                 ["decisions", "audit", "logs"])
        if strict:
            audit_reports = [p for p in (root / "audit").glob("*.md") if p.is_file()] if (root / "audit").is_dir() else []
            if not audit_reports:
                _add(checks, "DOC-003", "Audit report exists (strict)", "FAIL", "audit/*.md")
            else:
                _add(checks, "DOC-003", "Audit report exists (strict)", "PASS",
                     [str(p.relative_to(root)) for p in audit_reports])
    else:
        _add(checks, "DOC-002", "Required governance directories exist", "NOT CHECKED",
             None, "Directories not required in basic profile")
        _add(checks, "DOC-003", "Audit report exists (strict)", "NOT CHECKED", None,
             "Strict-only check")

    # ---- STRUCT: required sections ---------------------------------------
    structural = [
        ("PROJECT_STATUS.md", "Current state", "Aktueller Stand"),
        ("PROJECT_STATUS.md", "Next action", "Nächste empfohlene Aktion", "Nächster Schritt"),
        ("HANDOFF.md", "Exact next action", "Exakter nächster Schritt"),
    ]
    if not basic:
        structural += [
            ("AGENTS.md", "Mandatory Project Quality Governance"),
            ("QUALITY_GATES.md", "Definition of Done"),
            ("HANDOFF.md", "Mandatory read order", "Pflicht-Lesereihenfolge"),
            ("PROJECT_STATUS.md", "Known limitations", "Bekannte Einschränkungen"),
        ]
    missing_sections = []
    for fname, *headings in structural:
        if not texts[fname] or not _section(texts[fname], *headings):
            missing_sections.append(f"{fname}#{headings[0]}")
    if missing_sections:
        _add(checks, "STRUCT-001", "Required sections present", "FAIL", missing_sections)
    else:
        _add(checks, "STRUCT-001", "Required sections present", "PASS")

    # ---- META: metadata ---------------------------------------------------
    status_text = texts["PROJECT_STATUS.md"]
    meta_errors: list[str] = []
    gov_raw = (_field(status_text, "Governance profile", "Governance-Profil") or "").strip()
    gov_profile = gov_raw.split()[0].strip("`*").upper() if gov_raw else ""
    if gov_profile not in PROFILE_VALUES:
        meta_errors.append("invalid or missing Governance profile")
    risk_raw = (_field(status_text, "Risk level", "Risikostufe") or "").strip()
    risk = risk_raw.split()[0].strip("`*").upper() if risk_raw else ""
    if risk not in RISK_LEVELS:
        meta_errors.append("invalid or missing Risk level")
    last_verified_raw = (_field(status_text, "Last verified", "Zuletzt verifiziert") or "").strip()
    last_verified: _dt.date | None = None
    if not DATE_PATTERN.fullmatch(last_verified_raw):
        meta_errors.append("invalid or missing Last verified date")
    else:
        try:
            last_verified = _dt.date.fromisoformat(last_verified_raw)
        except ValueError:
            meta_errors.append("unparseable Last verified date")
    if meta_errors:
        _add(checks, "META-001", "Project metadata valid", "FAIL", meta_errors)
    else:
        _add(checks, "META-001", "Project metadata valid", "PASS", "metadata present and valid")

    # ---- IDs / statuses ---------------------------------------------------
    plan_rows = _table_rows(texts["PROJECT_PLAN.md"])
    id_errors: list[str] = []
    task_ids: list[str] = []
    tasks: list[tuple[str, str, str]] = []
    if texts["PROJECT_PLAN.md"] and not plan_rows:
        id_errors.append("PROJECT_PLAN.md: no parseable task table")
    for row in plan_rows:
        id_col = _find_col(row, "task-id", "task id", "id")
        st_col = _find_col(row, "status")
        ev_col = _find_col(row, "evidence", "evidenz")
        if not id_col or not st_col or not ev_col:
            id_errors.append("PROJECT_PLAN.md: table must have Task-ID, Status, Evidence columns")
            break
        tid = row[id_col].strip()
        st = row[st_col].strip().upper()
        ev = row[ev_col].strip()
        if not re.fullmatch(r"TASK-\d{3,}", tid):
            id_errors.append(f"invalid task id: {tid!r}")
        task_ids.append(tid)
        if st not in VALID_STATUSES:
            id_errors.append(f"{tid}: invalid status {st!r}")
        tasks.append((tid, st, ev))
    dup_tasks = sorted({t for t in task_ids if task_ids.count(t) > 1})
    if dup_tasks:
        id_errors.append("duplicate task IDs: " + ", ".join(dup_tasks))

    req_rows = _table_rows(texts["PROJECT_REQUIREMENTS.md"])
    req_ids: list[str] = []
    if texts["PROJECT_REQUIREMENTS.md"] and not req_rows:
        id_errors.append("PROJECT_REQUIREMENTS.md: no parseable requirement table")
    for row in req_rows:
        id_col = _find_col(row, "id")
        st_col = _find_col(row, "status")
        if not id_col or not st_col:
            id_errors.append("PROJECT_REQUIREMENTS.md: table must have ID and Status columns")
            break
        rid = row[id_col].strip()
        st = row[st_col].strip().upper()
        if not re.fullmatch(r"(?:FR|NFR|SEC|OPS|UX)-\d{3,}", rid):
            id_errors.append(f"invalid requirement id: {rid!r}")
        req_ids.append(rid)
        if st not in VALID_STATUSES:
            id_errors.append(f"{rid}: invalid status {st!r}")
    dup_reqs = sorted({r for r in req_ids if req_ids.count(r) > 1})
    if dup_reqs:
        id_errors.append("duplicate requirement IDs: " + ", ".join(dup_reqs))

    adr_files = (
        [p for p in sorted((root / "decisions").glob("ADR-*.md"))
         if p.is_file() and not p.is_symlink()]
        if (root / "decisions").is_dir() else []
    )
    adr_ids: list[str] = []
    for p in adr_files:
        m = re.match(r"ADR-(\d{4})(?:-|\.)", p.name)
        if not m:
            id_errors.append(f"invalid ADR filename: {p.name}")
            continue
        adr_ids.append(m.group(0).rstrip("-."))
    dup_adrs = sorted({a for a in adr_ids if adr_ids.count(a) > 1})
    if dup_adrs:
        id_errors.append("duplicate ADR IDs: " + ", ".join(dup_adrs))

    if id_errors:
        _add(checks, "ID-001", "Task/requirement/ADR IDs and statuses valid", "FAIL", id_errors)
    else:
        _add(checks, "ID-001", "Task/requirement/ADR IDs and statuses valid", "PASS",
             f"tasks={len(task_ids)}, requirements={len(req_ids)}, ADRs={len(adr_ids)}")

    # ---- TRACE: cross references -----------------------------------------
    trace_errors: list[str] = []
    req_set = set(req_ids)
    task_set = set(task_ids)
    for p in adr_files:
        t = _read(p)
        rel = str(p.relative_to(root))
        rel_req = _field(t, "Related requirements") or ""
        for ref in ID_REF_PATTERN.findall(rel_req):
            if ref.startswith("TASK-"):
                continue
            if ref not in req_set:
                trace_errors.append(f"{rel}: unknown requirement reference {ref}")
        rel_task = _field(t, "Related tasks") or ""
        for ref in ID_REF_PATTERN.findall(rel_task):
            if ref.startswith("TASK-") and ref not in task_set:
                trace_errors.append(f"{rel}: unknown task reference {ref}")
        for heading in ("Context", "Decision", "Verification"):
            if not _section(t, heading):
                trace_errors.append(f"{rel}: missing ADR section {heading}")
        if not _field(t, "Status"):
            trace_errors.append(f"{rel}: missing Status field")
    if trace_errors:
        _add(checks, "TRACE-001", "Requirement/task/ADR traceability valid", "FAIL", trace_errors)
    else:
        _add(checks, "TRACE-001", "Requirement/task/ADR traceability valid", "PASS",
             f"checked {len(adr_files)} ADRs")

    # ---- EVID: evidence for VERIFIED tasks -------------------------------
    evid_errors: list[str] = []
    done_tasks = [(tid, st, ev) for tid, st, ev in tasks if st in DONE_STATUSES]
    for tid, st, ev in done_tasks:
        if _placeholder(ev):
            evid_errors.append(f"{tid} is {st} without evidence")
        else:
            for missing in _resolve_evidence_tokens(ev, root):
                evid_errors.append(f"{tid}: evidence reference not found: {missing}")
    for row in req_rows:
        id_col = _find_col(row, "id")
        st_col = _find_col(row, "status")
        ev_col = _find_col(row, "evidence", "evidenz")
        if not id_col or not st_col or not ev_col:
            continue
        st = row[st_col].strip().upper()
        ev = row[ev_col].strip()
        if st in DONE_STATUSES:
            if _placeholder(ev):
                evid_errors.append(f"{row[id_col]}: {st} without evidence")
            else:
                for missing in _resolve_evidence_tokens(ev, root):
                    evid_errors.append(f"{row[id_col]}: evidence reference not found: {missing}")
    if evid_errors:
        _add(checks, "EVID-001", "Verified items have resolvable evidence", "FAIL", evid_errors)
    else:
        _add(checks, "EVID-001", "Verified items have resolvable evidence", "PASS",
             f"verified_tasks={len(done_tasks)}")

    # ---- DOD: Definition of Done checklist --------------------------------
    dod_text = texts["QUALITY_GATES.md"] or texts["PROJECT_STATUS.md"]
    dod_section = _section(dod_text, "Definition of Done")
    boxes = re.findall(r"(?im)^\s*-\s*\[([ xX])\]\s*(.*)$", dod_section)
    mandatory = [(mark, label) for mark, label in boxes if "[MANDATORY]" in label.upper()]
    if not mandatory:
        dod_status = "WARN" if basic else "FAIL"
        _add(checks, "DOD-001", "Definition of Done checklist valid", dod_status,
             "QUALITY_GATES.md#Definition of Done",
             "No mandatory DoD checkbox items found")
    else:
        unchecked = [label for mark, label in mandatory if mark.strip().lower() != "x"]
        if done_tasks:
            if unchecked:
                _add(checks, "DOD-001", "Definition of Done checklist valid", "FAIL", unchecked,
                     f"{len(done_tasks)} task(s) marked done but mandatory DoD items unchecked")
            else:
                _add(checks, "DOD-001", "Definition of Done checklist valid", "PASS",
                     f"{len(mandatory)} mandatory items checked")
        else:
            st = "WARN" if unchecked else "PASS"
            _add(checks, "DOD-001", "Definition of Done checklist valid", st,
                 f"unchecked={len(unchecked)}",
                 "Project has no verified tasks yet" if unchecked else "")

    # ---- STATUS: status/handoff consistency -------------------------------
    status_errors: list[str] = []
    plan_statuses = {st for _, st, _ in tasks}
    status_current = _section(status_text, "Current state", "Aktueller Stand").strip()
    if not status_current:
        status_errors.append("PROJECT_STATUS.md: empty Current state")
    if not (_section(status_text, "Next action", "Nächste empfohlene Aktion", "Nächster Schritt").strip()):
        status_errors.append("PROJECT_STATUS.md: empty Next action")
    if done_tasks and re.search(r"(?i)\bnot started\b", status_current):
        status_errors.append("PROJECT_STATUS.md says 'not started' but tasks are VERIFIED/ACCEPTED")
    if "IMPLEMENTED" in plan_statuses and "VERIFIED" not in plan_statuses and "ACCEPTED" not in plan_statuses:
        pass  # IMPLEMENTED != VERIFIED is allowed; no contradiction
    if status_errors:
        _add(checks, "STATUS-001", "Project status consistency", "FAIL", status_errors)
    else:
        _add(checks, "STATUS-001", "Project status consistency", "PASS")

    # ---- HANDOFF ----------------------------------------------------------
    handoff_text = texts["HANDOFF.md"]
    handoff_errors: list[str] = []
    next_action = _section(handoff_text, "Exact next action", "Exakter nächster Schritt").strip()
    if not next_action or _placeholder(next_action.splitlines()[0] if next_action else ""):
        handoff_errors.append("HANDOFF.md: missing or placeholder Exact next action")
    read_order = _section(handoff_text, "Mandatory read order", "Pflicht-Lesereihenfolge")
    if not basic:
        if "HANDOFF.md" not in read_order or "PROJECT_STATUS.md" not in read_order:
            handoff_errors.append("HANDOFF.md: Mandatory read order must name HANDOFF.md and PROJECT_STATUS.md")
    if handoff_errors:
        _add(checks, "HANDOFF-001", "Handoff complete", "FAIL", handoff_errors)
    else:
        _add(checks, "HANDOFF-001", "Handoff complete", "PASS")

    # ---- AUDIT references / broken links ----------------------------------
    ref_errors: list[str] = []
    audit_files = [texts[n] for n in ("PROJECT_STATUS.md", "HANDOFF.md", "PROJECT_PLAN.md", "AGENTS.md")]
    for text in audit_files:
        for link in LINK_PATTERN.findall(text):
            if link.startswith(("http://", "https://", "#")):
                continue
            target = link.split("#", 1)[0]
            if target and _safe_evidence_path(target, root) is None:
                ref_errors.append(f"broken link: {link}")
    audit_refs = _section(status_text, "Latest audit references", "Audit-Referenzen",
                          "Letzte Audit-Referenzen")
    for token in REF_PATTERN.findall(audit_refs):
        if not token.startswith(("http://", "https://")) and _safe_evidence_path(token, root) is None:
            ref_errors.append(f"broken audit reference: {token}")
    for row in plan_rows:
        ev_col = _find_col(row, "evidence", "evidenz")
        if ev_col:
            txt = row[ev_col]
            if txt.strip() not in {"", "-", "–", "—"}:
                for missing in _resolve_evidence_tokens(txt, root):
                    ref_errors.append(f"broken evidence reference: {missing}")
    if ref_errors:
        _add(checks, "REF-001", "Audit and evidence references resolve", "FAIL", sorted(set(ref_errors)))
    else:
        _add(checks, "REF-001", "Audit and evidence references resolve", "PASS")

    # ---- GIT --------------------------------------------------------------
    try:
        inside = _git(root, "rev-parse", "--is-inside-work-tree")
        if inside.returncode == 0 and inside.stdout.strip() == "true":
            branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
            commit = _git(root, "rev-parse", "--short", "HEAD").stdout.strip()
            porcelain = _git(root, "status", "--porcelain").stdout.strip()
            git_rec = {"branch": branch, "commit": commit, "dirty": bool(porcelain)}
            git_errors = []
            sb = (_field(status_text, "Branch", "Git-Branch", "Zweig") or "").strip()
            sc = (_field(status_text, "Commit", "Git-Commit") or "").strip()
            if sb and not _placeholder(sb) and sb != branch:
                git_errors.append("PROJECT_STATUS branch does not match actual git branch")
            if sc and not _placeholder(sc) and not commit.startswith(sc):
                git_errors.append("PROJECT_STATUS commit does not match actual git commit")
            if git_errors:
                _add(checks, "GIT-001", "Git state matches status", "WARN", git_rec,
                     "; ".join(git_errors))
            else:
                _add(checks, "GIT-001", "Git state matches status", "PASS", git_rec)
        else:
            _add(checks, "GIT-001", "Git state matches status", "NOT CHECKED", None,
                 "Project is not a git repository")
    except (OSError, subprocess.SubprocessError):
        _add(checks, "GIT-001", "Git state matches status", "NOT CHECKED", None,
             "git unavailable")

    # ---- FRESHNESS --------------------------------------------------------
    if not check_freshness:
        _add(checks, "FRESH-001", "Project status fresh", "NOT CHECKED", None,
             "Freshness check disabled")
    else:
        fresh_errors: list[str] = []
        if last_verified is None:
            fresh_errors.append("PROJECT_STATUS Last verified missing/invalid")
        else:
            age = (today - last_verified).days
            if age > max_age_days:
                fresh_errors.append(
                    f"PROJECT_STATUS Last verified {last_verified_raw} is {age} days old (max {max_age_days})"
                )
        handoff_date_raw = (_field(handoff_text, "Last updated", "Zuletzt aktualisiert") or "").strip()
        handoff_date = None
        if handoff_date_raw and DATE_PATTERN.fullmatch(handoff_date_raw):
            try:
                handoff_date = _dt.date.fromisoformat(handoff_date_raw)
            except ValueError:
                pass
        if handoff_date is not None and (today - handoff_date).days > max_age_days:
            fresh_errors.append(
                f"HANDOFF Last updated {handoff_date_raw} is {(today - handoff_date).days} days old"
            )
        if fresh_errors:
            _add(checks, "FRESH-001", "Project status fresh", "FAIL", fresh_errors)
        else:
            _add(checks, "FRESH-001", "Project status fresh", "PASS",
                 f"last_verified={last_verified_raw}, handoff={handoff_date_raw}")

    # ---- SECURITY: accidental secrets -------------------------------------
    secret_errors: list[str] = []
    scan_roots: list[Path] = []
    if (root / "decisions").is_dir():
        scan_roots += [p for p in sorted((root / "decisions").glob("*.md"))
                       if p.is_file() and not p.is_symlink()]
    if (root / "audit").is_dir():
        scan_roots += [p for p in sorted((root / "audit").rglob("*.md"))
                       if p.is_file() and not p.is_symlink()]
    if (root / "logs").is_dir():
        scan_roots += [p for p in sorted((root / "logs").glob("*.md"))
                       if p.is_file() and not p.is_symlink()]
    scan_roots += [p for p in files.values() if p.exists() and not p.is_symlink()]
    for p in scan_roots:
        t = _read(p)
        for kind, pat in SECRET_PATTERNS:
            if pat.search(t):
                secret_errors.append(f"{p.relative_to(root)}: possible {kind}")
    if secret_errors:
        _add(checks, "SEC-001", "No accidental secrets in governance artifacts", "FAIL",
             sorted(set(secret_errors)))
    else:
        _add(checks, "SEC-001", "No accidental secrets in governance artifacts", "PASS")

    # ---- CONTINUITY: session log read confirmation ------------------------
    logs_dir = root / "logs"
    log_files = (
        [p for p in sorted(logs_dir.glob("????-??-??.md"))
         if p.is_file() and not p.is_symlink()]
        if logs_dir.is_dir() else []
    )
    if not log_files:
        st = "WARN" if basic else "FAIL"
        _add(checks, "CONT-001", "Session continuity read confirmation", st, "logs/YYYY-MM-DD.md",
             "No dated session log found; a new session must record persistent documents read")
    else:
        latest = _read(log_files[-1])
        has_marker = bool(re.search(r"(?i)persistent documents read", latest))
        has_handoff = "HANDOFF.md" in latest
        has_status = "PROJECT_STATUS.md" in latest
        if has_marker and has_handoff and has_status:
            _add(checks, "CONT-001", "Session continuity read confirmation", "PASS",
                 str(log_files[-1].relative_to(root)))
        else:
            missing = []
            if not has_marker:
                missing.append("'Persistent documents read' marker")
            if not has_handoff:
                missing.append("HANDOFF.md")
            if not has_status:
                missing.append("PROJECT_STATUS.md")
            _add(checks, "CONT-001", "Session continuity read confirmation", "FAIL",
                 str(log_files[-1].relative_to(root)),
                 "Latest session log does not confirm reading: " + ", ".join(missing))

    # ---- AGENTS.md governance reference and conflicts ---------------------
    agents_text = texts["AGENTS.md"]
    as_errors: list[str] = []
    if not agents_text:
        as_errors.append("AGENTS.md missing")
    else:
        lower = agents_text.lower()
        if "project-quality-governance" not in lower:
            as_errors.append("missing reference to project-quality-governance")
        if not re.search(
            r"(?i)(?:governance\s+profile|governance-profil)\*{0,2}\s*[:=]\s*\*{0,2}\s*[`*]*(?:BASIC|STANDARD|STRICT)",
            agents_text,
        ):
            as_errors.append("governance profile (BASIC/STANDARD/STRICT) not documented")
        for phrase in FORBIDDEN_PROJECT_PHRASES:
            if phrase in lower:
                as_errors.append(f"forbidden weakening phrase: {phrase!r}")
    if as_errors:
        _add(checks, "AGENTS-001", "Project AGENTS.md governance reference and no weakening rules", "FAIL",
             as_errors)
    else:
        _add(checks, "AGENTS-001", "Project AGENTS.md governance reference and no weakening rules", "PASS")

    result: dict[str, Any] = {
        "schema_version": "1.0",
        "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "project": root.name,
        "project_root": str(root),
        "profile": profile,
        "checks": checks,
    }
    result.update(_status(checks))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify project governance state (read-only).", allow_abbrev=False)
    parser.add_argument("--project", default=".", help="Project root (default: current directory)")
    parser.add_argument("--profile", choices=PROFILES, default="standard")
    parser.add_argument("--json", action="store_true", dest="as_json",
                        help="Emit machine-readable JSON")
    parser.add_argument("--check-freshness", action="store_true",
                        help="Fail when status/handoff dates are stale")
    parser.add_argument("--max-age-days", type=int, default=30)
    parser.add_argument("--write-report", metavar="PATH",
                        help="Write JSON report inside the project root (default: no file is written)")
    args = parser.parse_args(argv)

    project_root = Path(args.project)
    result = verify_project(project_root, args.profile,
                            check_freshness=args.check_freshness,
                            max_age_days=args.max_age_days)
    if args.write_report:
        try:
            _write_report(project_root, args.write_report, result)
        except (ValueError, OSError) as exc:
            print(f"error: refusing --write-report: {exc}", file=sys.stderr)
            return 2
    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        for c in result["checks"]:
            extra = f" — {c['message']}" if c.get("message") else ""
            print(f"{c['status']:<11} {c['id']:<12} {c['name']}{extra}")
        s = result["summary"]
        print(f"SUMMARY pass={s['pass']} warn={s['warn']} fail={s['fail']} "
              f"not_checked={s['not_checked']} overall={result['overall_status']}")
    return 1 if result["overall_status"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
