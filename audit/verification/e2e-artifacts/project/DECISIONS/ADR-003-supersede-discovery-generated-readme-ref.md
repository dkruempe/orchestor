# ADR-003: Supersede discovery-generated README references; keep task inputs authoritative

Status: ACCEPTED
Date: 2026-12-29T22:14:16+00:00

## Context

The maintainability review of plan v2 (RV-014, F-029) found that REQUIREMENTS.md and ASSUMPTIONS.md are regenerated from the original discovery.json on every render and still mention a README, while ADR-002 already defers the README and T-001 is limited to demo_app/notes.py and tests/test_notes.py. These discovery-generated views cannot be hand-edited without being overwritten by orchctl render.

## Decision

Treat REQUIREMENTS.md, ASSUMPTIONS.md and the imported discovery snapshot as historical discovery artifacts; ADR-002 supersedes their README and Q-002 'documented in README' references for implementation. Task T-001 inputs are the approved plan (PLAN.md/TASKS/T-001.md and plan-vN.json), ADR-001, ADR-002 and this ADR, not the stale generated discovery views. User-facing documentation remains argparse --help text.

## Rationale

Preserves deterministic generated state and audit history while removing contradictory instructions from the implementer's authoritative inputs; no generated view is hand-edited.

## Consequences

No README deliverable; README mentions in REQUIREMENTS.md/ASSUMPTIONS.md/discovery.json remain as historical discovery text explicitly superseded by ADR-002/ADR-003. Future planners must not rely on those README lines.
