# ADR-001: Minimal stdlib JSON CLI architecture

Status: ACCEPTED
Date: 2026-12-29T21:54:37+00:00

## Context

Discovery for a tiny standalone notes CLI (add/list/delete + local JSON persistence) requires choosing language, dependencies, storage, and scope.

## Decision

Implement a single Python standard-library CLI module at demo_app/notes.py with add/list/delete subcommands, local JSON file persistence (path overridable via NOTES_FILE env var), atomic temp-file replace writes, and unittest coverage at tests/test_notes.py. Add/list/delete only.

## Rationale

Matches original idea, repository convention of stdlib-only Python, and minimal/standalone goal; no install or dependencies required.

## Consequences

Single small module with tests; no edit/search/sync, no multi-process locking; full-file rewrite acceptable for tiny datasets.
