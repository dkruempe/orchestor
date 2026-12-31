# Requirements Specification

## Original idea

Build a tiny standalone command-line notes tool with add/list/delete and local JSON persistence

## Interpreted objective

Build a minimal, standalone, dependency-free command-line notes tool that lets a single local user add, list, and delete text notes, persisted to a local JSON file so notes survive process exit. The tool favors simplicity and zero-install operation over features: one Python stdlib-only script, a small test suite, and clear CLI output.

## Functional requirements

### FR-001 — User can add a new text note from the command line

- Priority: must
- Acceptance criteria:
  - Running the CLI 'add' subcommand with non-empty text succeeds with exit code 0 and reports success
  - The added note text appears in a subsequent 'list' invocation

### FR-002 — User can list all stored notes from the command line

- Priority: must
- Acceptance criteria:
  - Running the CLI 'list' subcommand prints every stored note with a stable unique identifier
  - With no notes stored, 'list' exits 0 and prints an explicit empty-state message

### FR-003 — User can delete a stored note by its identifier

- Priority: must
- Acceptance criteria:
  - Running the CLI 'delete' subcommand with an existing note id removes that note and exits 0
  - The deleted note no longer appears in a subsequent 'list' invocation

### FR-004 — Notes are persisted to a local JSON file and survive process restart

- Priority: must
- Acceptance criteria:
  - After 'add', the notes data is written to a JSON file on disk
  - Re-running the CLI in a fresh process (simulating restart) loads previously added notes

### FR-005 — The tool exposes a clear CLI interface with subcommands and help text

- Priority: must
- Acceptance criteria:
  - Running with no arguments or with '--help' prints usage covering add/list/delete
  - Running with an unknown subcommand exits non-zero with an actionable message

## Non-functional requirements

### NFR-001 — Stored notes are durably persisted across restarts

- Category: reliability
- Acceptance criteria:
  - A note written before process exit is fully readable after a fresh process starts
  - A partial/corrupt JSON file is detected and reported without crashing the CLI (graceful error with non-zero exit)

### NFR-002 — No third-party dependencies; Python standard library only

- Category: maintainability
- Acceptance criteria:
  - The implementation imports only Python standard-library modules
  - The tool runs with only a Python 3 interpreter available (no pip install)

### NFR-003 — Invalid input produces a non-zero exit code and an actionable message

- Category: error_handling
- Acceptance criteria:
  - Adding an empty/blank note fails with a non-zero exit and an explanatory message
  - Deleting a non-existent note id fails with a non-zero exit and an explanatory message

### NFR-004 — Writes to the notes file avoid partial-write corruption

- Category: data_integrity
- Acceptance criteria:
  - The persist operation writes to a temporary file and atomically replaces the target file
  - After a successful write, the on-disk JSON is valid

### NFR-005 — CLI operations complete quickly for a tiny local dataset

- Category: performance
- Acceptance criteria:
  - Each add/list/delete operation completes in well under one second for up to a few hundred notes

## User stories

### US-001

As a local command-line user, I want quickly capture a thought or task as a text note, so that not lose the information and retrieve it later.

- Acceptance criteria:
  - User runs 'add <text>' and the note becomes visible via 'list'

### US-002

As a local command-line user, I want see all notes I have stored, so that review my captured notes at a glance with clear identifiers.

- Acceptance criteria:
  - User runs 'list' and sees each note with its unique id and text

### US-003

As a local command-line user, I want remove a note I no longer need, so that keep my notes collection tidy and relevant.

- Acceptance criteria:
  - User runs 'delete <id>' and the note is gone from subsequent 'list' output

### US-004

As a local command-line user, I want have my notes persist between invocations, so that not lose data when I close the terminal or reopen the tool.

- Acceptance criteria:
  - Notes added in one invocation are present in a later, fresh invocation

## Discovery area coverage (twenty areas)

- **functional_requirements**: FR-001 (add), FR-002 (list), FR-003 (delete), FR-004 (local JSON persistence), FR-005 (CLI interface/help) fully cover the original idea; each has measurable acceptance criteria.
- **non_functional_requirements**: NFR-001 durability, NFR-002 stdlib-only maintainability, NFR-003 error handling, NFR-004 atomic-write data integrity, NFR-005 performance for tiny data.
- **intended_users**: A single local command-line user who wants a lightweight, dependency-free way to capture and retrieve text notes.
- **user_journeys**: Capture a note (add), review stored notes (list), remove a stale note (delete), and reopen the tool later to find notes still present (persistence).
- **business_objectives**: Provide a tiny, zero-friction, offline personal notes utility; no commercial or multi-user objective.
- **expected_behavior**: Subcommands add/list/delete with clear output, unique stable ids in list, help on --help/no-args, empty-state message when no notes exist.
- **edge_cases**: Blank/empty note text, deleting a non-existent id, listing when empty, non-integer/unknown id formats, missing or corrupt JSON file on first run, path-unwritable filesystem.
- **error_handling**: Non-zero exit codes with actionable messages for invalid subcommands, blank notes, missing note ids, and corrupt/unreadable JSON; no unhandled tracebacks for expected cases.
- **security_requirements**: N/A beyond local-single-user basics: no secrets support, no network, no injection surface (no shell/command execution); store file with default user permissions; do not log note contents to sensitive sinks.
- **performance_expectations**: Each operation well under one second for a few hundred notes; full-file JSON rewrite is acceptable at this scale.
- **scalability**: N/A: single-user local tool; not designed for large datasets or concurrent writers; scope documented as tiny.
- **integration_requirements**: N/A: no external services, APIs, or packages; the only integration is between the CLI entry point, the JSON store, and the unittest test suite.
- **data_requirements**: Notes stored as JSON array of {id, text}; stable unique ids; atomic replacement on write; corrupt-file detection on read; overridable file path via environment variable.
- **infrastructure_requirements**: Python 3 interpreter with standard library only; no server, database, or container required.
- **operational_requirements**: No daemon or service; the notes file is user-managed; operation is a simple CLI invocation; no logging infrastructure beyond stderr messages.
- **ux_ui_expectations**: Simple text-based CLI with clear usage/help, predictable subcommand output, empty-state message, and copy-pasteable delete ids.
- **accessibility**: N/A: terminal text output with no color-only signaling; help and errors are plain, readable text suitable for screen readers and log capture.
- **maintainability**: Single small module (demo_app/notes.py) with clear separation of store/CLI concerns, plus unittest coverage and a README with usage examples.
- **testing_requirements**: Unit tests at tests/test_notes.py covering add/list/delete, persistence across fresh load, empty state, blank input, missing id, and corrupt file; run via `python3 -m unittest discover -s tests -v`.
- **deployment_lifecycle**: Local script deployment only: no install step, no CI/CD, no release pipeline; run directly with python3.

## Constraints

- Implementation must use only the Python standard library; no third-party packages or Node plugins
- The delivered CLI must be standalone and runnable as `python3 demo_app/notes.py <subcommand> ...`
- Tests must run via `python3 -m unittest discover -s tests -v` with standard-library unittest
- The tool must operate fully offline with no network or external service dependency
- Production code is constrained to demo_app/notes.py and tests to tests/test_notes.py

## Success criteria

- All FR-001..FR-005 and US-001..US-004 acceptance criteria are demonstrated by passing unit tests
- The full test suite passes with exit code 0 via `python3 -m unittest discover -s tests -v`
- Notes added in one process are readable after a simulated restart (fresh process)
- Invalid input and corrupt files produce non-zero exits and actionable messages without crashing
- The tool imports only Python standard-library modules

## Out of scope

- Editing existing notes
- Searching or tagging notes
- Multi-user usage, cloud sync, or backup
- Concurrent/multi-process locking and conflict resolution
- Encryption or secret storage features
- GUI or web interface
- Package distribution (pip/installer)

## Risks

- Concurrent CLI invocations writing the same JSON file could interleave and lose data (mitigated by single-process assumption and atomic replace; no in-process locking in v1)
- A hand-edited or truncated notes.json could fail to parse, causing data loss (mitigated by graceful corrupt-file detection with a clear error message)
- Large numbers of notes could make full-file rewrite slower, though acceptable for the tiny-use case (mitigated by documented scope limit)
- FilePath collisions or permissions issues could prevent writes (mitigated by actionable error messages and non-zero exit codes)

## Assumptions

- Single local user; no multi-user or concurrent-access requirements
- Python 3 (standard library) is available on the user's machine
- Notes are short plain-text strings passed as command-line arguments; no embedded newlines, markdown rendering, or attachments in v1
- The JSON storage file is user-owned and resides in a user-writable local location (e.g., a file path configurable via environment variable, defaulting to a sensible local path)
- Lossless persistence of note ordering is not required; ordering may follow insertion order as a convention
- Note ids are short, stable, unique identifiers generated by the tool (e.g., incrementing integer or short random id)
- Security requirements are minimal since the tool is a local, single-user utility

## Resolved questions

- Storage: local JSON file; rationale: zero dependencies and human-inspectable data per the original idea
- Language/stack: Python standard-library-only CLI; rationale: matches repo convention (stdlib only, no third-party packages) and 'standalone/tiny' goal
- Persistence durability: atomic temp-file-and-replace writes; rationale: prevents partial-write corruption for a single-process tool
- Scope: add, list, delete only; rationale: literal reading of the original idea; no edit/search/sync

## Open technical questions

- id: Q-001; question: What identifier scheme should notes use?; resolution: Assume a short unique identifier (e.g., incrementing integer or short random token). Resolved prior to implementation in the plan; acceptance criteria require stability and uniqueness regardless of scheme.
- id: Q-002; question: Where should the JSON file be stored by default?; resolution: Assume an overridable path via an environment variable (e.g., NOTES_FILE) with a local home-directory default. The exact default is finalized by the planner; documented in the README.
- id: Q-003; question: Should notes support editing or searching?; resolution: Deferred; out of scope for v1. Add/list/delete only, per the original idea.
- id: Q-004; question: How should concurrent CLI invocations be handled?; resolution: Assume single-process usage. Atomic write prevents data loss on normal operation; explicit multi-process locking is out of scope for v1 and recorded as an accepted risk.
- id: Q-005; question: Should note text allow newlines or multi-word input only?; resolution: Assume single-line text captured via quoted shell argument; multi-word text works, embedded newlines are not a supported input path in v1.
