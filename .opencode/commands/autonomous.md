---
description: Start or resume an autonomous orchestration project from a short idea
agent: autonomous-orchestrator
---

You are running the autonomous multi-agent engineering lifecycle for the following user idea:

$ARGUMENTS

Follow the `autonomous-orchestration` skill and your system prompt exactly.

1. From the repository root, run `python3 orchestration/orchctl.py list` and
   `python3 orchestration/orchctl.py recover` to check for an existing project that matches this
   idea. If the user asked to resume, use that project. If this is a new idea, run
   `python3 orchestration/orchctl.py init --idea "<verbatim idea>"`.
2. If resuming, read `STATE.md`, `RECOVERY.md`, run `validate`, reconcile with the repository, and
   continue from the last verified checkpoint without repeating completed work.
3. Otherwise begin at DISCOVERY: delegate `idea-discovery`, import its specification, commission and
   review the plan, execute waves, enforce quality gates, and perform final acceptance.
4. Never ask the user routine technical questions. Stop only at a genuine safety boundary or when
   human approval is required, and persist the request with `orchctl approval-request`.
5. Report stage, evidence, delegated sessions, verification commands/exit codes, residual risks and
   next actions.
