---
description: Show orchestration project status, validation, and next actions
---

Run `python3 orchestration/orchctl.py status`, then `python3 orchestration/orchctl.py validate` and
`python3 orchestration/orchctl.py recover` from the repository root (pass `--project <id>` before the
subcommand if multiple projects exist). Summarize stage, plan version, current wave, running tasks
and sessions, blockers, open blocking findings, validation result, and exact next actions. Do not
change state.
