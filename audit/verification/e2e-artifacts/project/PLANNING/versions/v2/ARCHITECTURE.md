# Architecture

_Plan version 2 — planner: implementation-planner_

## Overview

A tiny, single-module, standard-library-only command-line notes tool. demo_app/notes.py contains the CLI entry point (argparse subcommand dispatch with help text), pure add/list/delete functions over an in-memory list of {id, text} records, a testable path resolver (resolve_notes_path), and a JSON persistence layer that loads with shape validation and saves atomically (write a 0600-restricted temp file in the same directory via tempfile.mkstemp/NamedTemporaryFile, then os.replace onto the target). The on-disk format is a JSON array of objects {id: <int>, text: <string>}. Per ADR-001 architecture scope and ADR-002 documentation deferral, there is no README, no server, no database, no network, and no third-party package; the argparse --help/usage text is the sole user-facing documentation surface. Tests/test_notes.py is a standard-library unittest suite that computes the repo root via Path(__file__).resolve().parents[1], inserts it into sys.path, imports demo_app.notes as a namespace package (no __init__.py required), and exercises CLI behavior end to end via subprocess (sys.executable + repo-root-relative demo_app/notes.py) against a temporary NOTES_FILE path.

## Components

- **cli-dispatch (inside demo_app/notes.py)** — Parse argv with argparse and expose add/list/delete subcommands plus --help/usage. `delete` id is pinned with argparse `type=int`, so a non-integer/malformed id is rejected with an actionable, non-zero, no-traceback error. Running with no arguments prints help/usage to stdout and exits 0 (explicitly not argparse's default stderr/exit-2). Dispatch to note operations, print results (including the assigned id on add) to stdout, write actionable errors to stderr, and return the process exit code (0 on success, non-zero on error).
- **path-resolver (inside demo_app/notes.py)** — resolve_notes_path(env=None) -> Path returns the notes file path: NOTES_FILE from the provided environment mapping (default os.environ) when set and non-empty, otherwise Path.home() / '.notes.json'. Kept as a small, injectable pure function so the default-path behavior is unit-testable without touching the real home directory.
- **json-store (inside demo_app/notes.py)** — load_notes(path) reads and parses the JSON array, treating a missing file as an empty store; it validates the parsed value is a list of dicts each with an `id` that is an int (not bool) and a `text` that is a str, and raises the same handled error path used for unparseable JSON on any shape mismatch. save_notes(path, notes) serializes the array, writes it to a temporary file created in the target directory via tempfile.mkstemp/NamedTemporaryFile (0600 restrictive default, same-directory atomic rename), and atomically replaces the target via os.replace.
- **note-ops (inside demo_app/notes.py)** — Pure CRUD helpers. add_note(notes, text) assigns a stable monotonic integer id using max(existing ids, default=0) + 1 (first note id 1, no ValueError on an empty store). list_notes(notes) returns notes with their ids. delete_note(notes, note_id: int) expects an int and removes the note by id, raising a handled error (no traceback) if the id is unknown.
- **tests/test_notes.py** — Standard-library unittest suite run via `python3 -m unittest discover -s tests -v`. It computes REPO_ROOT = Path(__file__).resolve().parents[1], inserts REPO_ROOT into sys.path, imports demo_app.notes as a namespace package, and drives CLI behavior via subprocess (sys.executable + REPO_ROOT/'demo_app'/'notes.py') with a temporary NOTES_FILE/cwd. It covers add/list/delete (including add echoing the assigned id), empty state, blank input, non-integer and unknown delete ids, no-args help on stdout/exit 0, unknown subcommand, corrupt and parseable-but-malformed JSON, atomic-write observability (os.replace spy + no leftover temp files), restrictive file mode after first create and rewrite, first-note id 1 and monotonic increment, unwritable/invalid-path write failure, a ~250-note NFR-005 timing assertion, and fresh-process persistence.

## Interfaces

- CLI contract: `python3 demo_app/notes.py add <text>`, `python3 demo_app/notes.py list`, `python3 demo_app/notes.py delete <id>`, and `python3 demo_app/notes.py --help`. Running with no arguments prints the same help/usage to stdout and exits 0 (not argparse's stderr/exit-2 default). Success exits 0; add prints `Added note <id>: <text>` (echoing the assigned integer id) to stdout. Invalid/unknown subcommands, blank notes, non-integer and unknown ids, and unreadable/corrupt/malformed files exit non-zero with an actionable stderr message and no traceback.
- `delete <id>` id handling: the id argument is pinned with argparse `type=int`. A non-integer/malformed id (e.g. `delete abc`) is rejected by argparse with an actionable stderr message and a non-zero exit, never an unhandled ValueError traceback. `delete_note(notes, note_id: int)` documents that it expects an int and raises a handled error (no traceback) for an unknown id.
- On-disk data schema: a JSON array of objects, each `{"id": <int>, "text": <string>}`, encoded as UTF-8, stored in a single file. load_notes validates this shape (list of dicts; id is int not bool; text is str) and rejects any deviation via the handled error path.
- File path configuration: resolve_notes_path(env=None) -> Path reads NOTES_FILE from the environment when present; otherwise it defaults to Path.home() / '.notes.json'.
- Atomic-write and permissions contract: save_notes creates the temp file in the target directory via tempfile.mkstemp/NamedTemporaryFile (0600 restrictive default) and then os.replace onto the target. os.replace transfers the temp file's permission bits and does NOT preserve any pre-existing custom permissions on the old target; the result has no group/other bits.
- Module-level functions (all within demo_app/notes.py): load_notes(path) -> list, save_notes(path, notes) -> None, add_note(notes, text) -> dict, list_notes(notes) -> list, delete_note(notes, note_id: int) -> dict, resolve_notes_path(env=None) -> Path, and main(argv=None) -> int.
- Test import/invocation convention (deterministic under `python3 -m unittest discover -s tests -v`): tests/test_notes.py computes REPO_ROOT = Path(__file__).resolve().parents[1], inserts REPO_ROOT into sys.path, and imports `demo_app.notes` (a namespace package that imports without demo_app/__init__.py). CLI behaviors are exercised via subprocess using sys.executable and REPO_ROOT-relative 'demo_app/notes.py' with a temporary NOTES_FILE path (tempfile.TemporaryDirectory) and, where needed, a temporary cwd; fresh-process persistence is therefore tested by launching separate processes. No extra files, __init__.py, or discover `-t` flags are required.

## Data flows

- add: argv -> parse subcommand -> load_notes(path) (shape-validated) -> add_note(notes, text) (id = max(ids, default=0)+1) -> save_notes(path, notes) via temp save + os.replace -> stdout `Added note <id>: <text>` -> exit 0.
- list: argv -> parse subcommand -> load_notes(path) -> print each note as `id: text` -> exit 0; when the store is empty, print an explicit empty-state message and exit 0.
- delete: argv -> parse subcommand with `type=int` id -> load_notes(path) -> delete_note(notes, note_id) (handled error + exit non-zero + stderr message if unknown) -> save_notes(path, notes) -> stdout confirmation -> exit 0.
- error flow: blank/empty text, unknown subcommand, non-integer or missing/unknown id, corrupt/unparseable JSON, or parseable-but-malformed JSON (wrong top-level type or entry type) all produce an actionable stderr message and a non-zero exit code without an unhandled traceback; unwritable/invalid NOTES_FILE paths (e.g. a path whose parent is a regular file) also produce an actionable stderr message and a non-zero exit.
- fresh-process persistence flow: a subsequent CLI invocation (new process, via subprocess in tests) reloads the same notes file, demonstrating that notes added earlier survive process exit.

## Integration points

- None external: no network, no third-party services, no package installation. The only integration is between the CLI entry point, the JSON store, the notes file, and the unittest test suite (which uses a temporary NOTES_FILE path and subprocess invocations).

## Dependency changes

- None: the implementation uses only the Python 3 standard library (argparse, json, os, pathlib, stat, sys, tempfile, time, unittest, unittest.mock); no new dependencies are added.

## Architectural decisions

### Use a local JSON file for storage

- Decision: Persist notes as a single JSON array on disk.
- Rationale: Zero dependencies, human-inspectable data, and trivially fits the tiny single-user scope; matches the original idea.
- Alternatives: SQLite, in-memory-only persistence

### Atomic write via same-directory temp file + os.replace

- Decision: save_notes writes to a temp file created in the target directory via tempfile.mkstemp/NamedTemporaryFile (0600 restrictive default) and atomically replaces the target with os.replace.
- Rationale: Prevents partial-write corruption on crash or interruption and keeps the notes file free of group/other permission bits; standard-library only; satisfies NFR-004.
- Alternatives: direct in-place file write, write then fsync only, plain open() temp file (0644-by-default, rejected to avoid permission widening)

### Monotonic integer note identifiers (with empty-store guard)

- Decision: Note ids are integers generated as max(existing ids, default=0) + 1, so the first note has id 1 and no empty-store ValueError can occur.
- Rationale: Short, stable, unique, and copy-pasteable; resolves open question Q-001 without introducing a dependency.
- Alternatives: UUID strings, short random tokens, timestamps

### NOTES_FILE environment override with home-directory default

- Decision: resolve_notes_path(env=None) reads the path from NOTES_FILE when set, otherwise defaults to Path.home() / '.notes.json'.
- Rationale: Makes the store location user-controllable while remaining a sensible local default; resolves open question Q-002.
- Alternatives: fixed file in the current working directory, XDG data directory, hard-coded path only

### argparse subcommand CLI with type=int delete id and stdout no-args help

- Decision: Use argparse for add/list/delete subcommands and generated --help; pin delete id to `type=int` so malformed ids are rejected cleanly, and make a no-arguments invocation print help to stdout and exit 0 instead of argparse's stderr/exit-2 default.
- Rationale: Free, predictable help and error handling with zero dependencies; satisfies FR-005 and NFR-003 without unhandled tracebacks.
- Alternatives: manual argv parsing (unbounded int coercion), click or other third-party library

### Strict JSON shape validation on load

- Decision: load_notes validates the parsed value is a list of dicts each with an int (not bool) id and a str text, raising the handled error path on any mismatch.
- Rationale: Protects CRUD logic from parseable-but-malformed files, preventing unhandled TypeError/KeyError/ValueError tracebacks per NFR-001/NFR-003.
- Alternatives: trust json.loads result without shape checks, schema library (rejected: third-party)

### Inline --help is the documentation surface; standalone README deferred (ADR-002)

- Decision: No standalone README is produced for this v1 delivery. User-facing usage is provided by argparse --help/usage text (which documents the ~/.notes.json default), and inline code comments in demo_app/notes.py. This supersedes the discovery/requirements/maintainability-area mentions of a 'README with usage examples' and the Q-002 'documented in the README' phrasing (REQUIREMENTS.md:133/190, ASSUMPTIONS.md:23, discovery.json:153/224).
- Rationale: Honors the user's explicit minimal-scope constraint (production code demo_app/notes.py and tests/test_notes.py only) and the approved task owned paths; recorded as ACCEPTED in DECISIONS/ADR-002-readme-documentation-deferred-out-of-sco.md.
- Alternatives: add a README.md deliverable (rejected: would add a third owned path outside the two concrete files)

## Alternatives considered

- SQLite (rejected: heavier than needed for a tiny single-user tool and adds no benefit at this scale)
- in-memory-only persistence (rejected: violates FR-004/NFR-001 durability)
- UUID or random identifiers (rejected: more complexity than monotonic integers for the same stability/uniqueness guarantees)
- direct in-place file write (rejected: risks partial-write corruption, violating NFR-004)
- manual argv parsing without a type gate (rejected: risks unhandled ValueError tracebacks on non-integer ids, violating NFR-003)
- plain tempfile.NamedTemporaryFile without pinned mode or a 0644 open() temp file (rejected: could widen file permissions, violating the restrictive-permissions intent)
- a standalone README deliverable (rejected per ADR-002: --help text is the documentation surface for v1)
