# ADR-002: README documentation deferred out of scope for minimal note tool delivery

Status: ACCEPTED
Date: 2026-12-29T22:03:16+00:00

## Context

Discovery mentioned a README with usage examples and Q-002 said the default path is documented in the README. The user explicitly constrained the implementation to demo_app/notes.py and tests/test_notes.py, and the approved task owns only demo_app/** and tests/**.

## Decision

Defer a standalone README for this delivery. User-facing usage is provided by argparse --help/usage text and inline docstrings in demo_app/notes.py. No README file is created or required by task T-001.

## Rationale

Honors the user's minimal-scope and owned-path constraint while keeping user-facing help discoverable via the CLI. Discovery's README mention was an assumption, not a required functional requirement.

## Consequences

No README artifact in this delivery; help text is the documentation surface. A future task could add a README if desired.
