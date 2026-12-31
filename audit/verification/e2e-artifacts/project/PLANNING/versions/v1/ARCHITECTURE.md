# Architecture

_Plan version 1 — planner: implementation-planner_

## Overview

A tiny, single-module, standard-library-only command-line notes tool. The module demo_app/notes.py contains the CLI entry point (argparse subcommand dispatch with help text), pure add/list/delete functions over an in-memory list of {id, text} records, and a JSON persistence layer that loads the notes file and saves it atomically (write to a temporary file in the same directory, then os.replace onto the target). The on-disk format is a JSON array of objects {id: <int>, text: <string>}. Notes persist between processes because every mutation reloads the file, mutates in memory, and re-saves atomically. The notes file path is resolved from the NOTES_FILE environment variable with a local home-directory default (~/.notes.json). tests/test_notes.py is a standard-library unittest suite covering each operation, persistence across fresh loads, and the error/empty-state paths. There is no server, no database, no network, and no third-party package.

## Components

- **cli-dispatch (inside demo_app/notes.py)** — Parse argv with argparse, expose add/list/delete subcommands and --help/usage, dispatch to note operations, print results to stdout, write actionable errors to stderr, and return the process exit code (0 on success, non-zero on error).
- **json-store (inside demo_app/notes.py)** — load_notes(path) reads and parses the JSON array (treating a missing file as an empty store; a corrupt/unparseable file raises a handled error), and save_notes(path, notes) writes the array to a temporary file in the same directory and atomically replaces the target via os.replace.
- **note-ops (inside demo_app/notes.py)** — Pure CRUD helpers: add_note assigns a stable monotonic integer id (max(existing ids) + 1, starting at 1), list operations return notes with their ids, and delete_note removes a note by id (raising a handled error if the id is unknown).
- **tests/test_notes.py** — Standard-library unittest suite run via `python3 -m unittest discover -s tests -v` that exercises add/list/delete, empty state, blank-input and missing-id errors, unknown subcommands, corrupt-file handling, atomic-write validity, and persistence across a fresh load using a temporary NOTES_FILE path.

## Interfaces

- CLI contract: `python3 demo_app/notes.py add <text>`, `python3 demo_app/notes.py list`, `python3 demo_app/notes.py delete <id>`, and `python3 demo_app/notes.py --help` (with no arguments defaulting to help). Success exits 0; invalid/unknown subcommands, blank notes, missing ids, and unreadable/corrupt files exit non-zero with an actionable stderr message.
- On-disk data schema: a JSON array of objects, each `{"id": <int>, "text": <string>}`, encoded as UTF-8 and stored as a single file.
- File path configuration: the path is read from the NOTES_FILE environment variable when present; otherwise it defaults to the user's home-directory `~/.notes.json`.
- Module-level functions (all within demo_app/notes.py): load_notes(path) -> list, save_notes(path, notes) -> None, add_note(notes, text) -> dict, list_notes(notes) -> list, delete_note(notes, note_id) -> dict, and main(argv=None) -> int.

## Data flows

- add: argv -> parse subcommand -> load_notes(path) -> add_note(notes, text) -> save_notes(path, notes) via temp-file + os.replace -> stdout success message -> exit 0.
- list: argv -> parse subcommand -> load_notes(path) -> print each note as `id: text` -> exit 0; when the store is empty, print an explicit empty-state message and exit 0.
- delete: argv -> parse subcommand -> load_notes(path) -> delete_note(notes, id) (error and exit non-zero with a message if the id is unknown) -> save_notes(path, notes) -> stdout confirmation -> exit 0.
- error flow: blank/empty text, unknown subcommand, missing/unknown id, or corrupt/unreadable JSON file produce an actionable stderr message and a non-zero exit code without an unhandled traceback.
- fresh-process persistence flow: a subsequent CLI invocation (new process) reloads the same notes file, demonstrating that notes added earlier survive process exit.

## Integration points

- None external: no network, no third-party services, no package installation. The only integration is between the CLI entry point, the JSON store, the notes file, and the unittest test suite (which uses a temporary NOTES_FILE path).

## Dependency changes

- None: the implementation uses only the Python 3 standard library (argparse, json, os, pathlib, sys, tempfile, unittest); no new dependencies are added.

## Architectural decisions

### Use a local JSON file for storage

- Decision: Persist notes as a single JSON array on disk.
- Rationale: Zero dependencies, human-inspectable data, and trivially fits the tiny single-user scope; matches the original idea.
- Alternatives: SQLite, in-memory-only persistence

### Atomic write via temp-file + os.replace

- Decision: save_notes writes to a temporary file in the same directory and atomically replaces the target with os.replace.
- Rationale: Prevents partial-write corruption on crash or interruption; standard-library only; satisfies NFR-004.
- Alternatives: direct in-place file write, write then fsync only

### Monotonic integer note identifiers

- Decision: Note ids are integers generated as max(existing ids) + 1, starting at 1.
- Rationale: Short, stable, unique, and copy-pasteable; resolves open question Q-001 without introducing a dependency.
- Alternatives: UUID strings, short random tokens, timestamps

### NOTES_FILE environment override with home-directory default

- Decision: Read the file path from NOTES_FILE when set, otherwise default to ~/.notes.json (Path.home()).
- Rationale: Makes the store location user-controllable while remaining a sensible local default; resolves open question Q-002.
- Alternatives: fixed file in the current working directory, XDG data directory, hard-coded path only

### argparse subcommand CLI

- Decision: Use the standard-library argparse module for add/list/delete subcommands and generated --help.
- Rationale: Free help text and standard error handling with zero dependencies; satisfies FR-005.
- Alternatives: manual argv parsing, click or other third-party library

## Alternatives considered

- SQLite (rejected: heavier than needed for a tiny single-user tool and adds no benefit at this scale)
- in-memory-only persistence (rejected: violates FR-004/NFR-001 durability)
- UUID or random identifiers (rejected: more complexity than monotonic integers for the same stability/uniqueness guarantees)
- direct in-place file write (rejected: risks partial-write corruption, violating NFR-004)
- manual argv parsing (rejected: argparse gives standard help/error behavior for free)
