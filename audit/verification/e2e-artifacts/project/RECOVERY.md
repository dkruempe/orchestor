# Recovery Protocol

Read this file after STATE.md, then verify deliverables against the repository before assuming any task succeeded.

## Resume sequence

1. Read STATE.md and this RECOVERY.md.
2. Run `python3 orchestration/orchctl.py validate` and reconcile every failure.
3. For each IN_PROGRESS task, verify its session is still running and its files exist. Never trust status alone.
4. Resume from the latest verified checkpoint; do not repeat COMPLETED tasks or ACCEPTED waves.
5. Update state through orchctl only; never hand-edit state.json.

## Current snapshot

- Stage: `ACCEPTED`
- Plan version: `3`
- Current wave: `None`

## In-progress tasks to verify

- (none)

## Next concrete actions

- No further lifecycle action. Project accepted; report evidence and limitations.
