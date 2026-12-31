# Architecture (development pointer)

Canonical architecture: `../audit/02_architecture.md`, `../audit/03_agent_model.md`,
`../audit/04_state_management.md`, `../audit/05_security_and_permissions.md`.
Summary: OpenCode native primary orchestrator + 28 subagents, project skill/command, deterministic
stdlib CLI `orchestration/orchctl.py` owning `.autonomous/projects/<id>/state.json` and derived views;
ownership isolation with one active wave; deny-all permissions with allowlists; baseline evidence.
