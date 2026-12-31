#!/usr/bin/env python3
"""Tiny standard-library-only command-line notes tool.

Notes are stored as a JSON array of ``{"id": <int>, "text": <string>}``
records in the file named by the ``NOTES_FILE`` environment variable, or in
``~/.notes.json`` when ``NOTES_FILE`` is unset. Writes go to a same-directory
temporary file created with ``tempfile.mkstemp`` (mode 0600) and are moved into
place atomically with ``os.replace``.

This module is both the importable library (``main`` and the CRUD/store
helpers) and the executable CLI (``python3 demo_app/notes.py ...``).
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path


DEFAULT_NOTES_FILENAME = ".notes.json"


class NotesError(Exception):
    """Error that represents a user-facing failure (never a traceback)."""


def _validate_notes(raw, target):
    """Validate the parsed JSON shape and return it unchanged.

    The on-disk format is a JSON list of objects, each with an integer
    (non-boolean) ``id`` and a string ``text``; ids must be unique.
    """
    if not isinstance(raw, list):
        raise NotesError(
            f"Malformed notes file {target}: top-level JSON value must be a list."
        )

    seen_ids = set()
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise NotesError(
                f"Malformed notes file {target}: entry {index} must be a JSON object."
            )
        if "id" not in entry or "text" not in entry:
            raise NotesError(
                f"Malformed notes file {target}: entry {index} must contain "
                "'id' and 'text'."
            )

        note_id = entry["id"]
        text = entry["text"]

        # ``type(x) is int`` deliberately rejects booleans (bool subclasses int).
        if type(note_id) is not int:
            raise NotesError(
                f"Malformed notes file {target}: entry {index} 'id' must be an "
                "integer (booleans are not allowed)."
            )
        if not isinstance(text, str):
            raise NotesError(
                f"Malformed notes file {target}: entry {index} 'text' must be a string."
            )
        if note_id in seen_ids:
            raise NotesError(
                f"Malformed notes file {target}: duplicate note id {note_id}."
            )
        seen_ids.add(note_id)

    return raw


def load_notes(path):
    """Load and shape-validate notes from ``path``.

    A genuinely absent file (``FileNotFoundError``) yields an empty list so a
    first run works cleanly. Any other ``OSError`` (for example an unreadable,
    invalid, or directory path), invalid UTF-8, unparseable JSON, or
    shape-invalid JSON raises :class:`NotesError` with an actionable message.
    """
    target = Path(path)
    try:
        with target.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return []
    except UnicodeDecodeError as exc:
        raise NotesError(
            f"Could not read notes file {target}: contents are not valid UTF-8."
        ) from exc
    except json.JSONDecodeError as exc:
        raise NotesError(
            f"Could not read notes file {target}: invalid JSON ({exc.msg})."
        ) from exc
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise NotesError(f"Could not read notes file {target}: {reason}.") from exc

    return _validate_notes(raw, target)


def save_notes(path, notes):
    """Atomically persist ``notes`` to ``path``.

    Uses one pinned recipe: create a temp file in the target directory with
    ``tempfile.mkstemp(dir=target.parent, prefix=target.name + '.',
    suffix='.tmp')`` (0600 by default), wrap its fd with
    ``os.fdopen(fd, 'w', encoding='utf-8')``, write the JSON, flush and close,
    then replace the target with ``os.replace(tmp_path, target)``. On any
    exception the temp file is unlinked if it still exists before the error is
    reported.
    """
    target = Path(path)
    fd = None
    tmp_path = None

    try:
        fd, tmp_name = tempfile.mkstemp(
            dir=target.parent,
            prefix=target.name + ".",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = None
            json.dump(notes, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
        os.replace(tmp_path, target)
        tmp_path = None
    except BaseException as exc:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass
        if isinstance(exc, (OSError, UnicodeError)):
            reason = exc.strerror if isinstance(exc, OSError) else str(exc)
            reason = reason or str(exc)
            raise NotesError(f"Could not write notes file {target}: {reason}.") from exc
        raise


def add_note(notes, text):
    """Append a note with a monotonic integer id and return the new record.

    The id is ``max(existing ids, default=0) + 1``, so an empty store assigns
    id 1 and no empty-sequence ValueError can occur. Blank or whitespace-only
    text is rejected via :class:`NotesError`.
    """
    if not isinstance(text, str) or not text.strip():
        raise NotesError("Note text must not be empty or whitespace-only.")

    next_id = max((note["id"] for note in notes), default=0) + 1
    note = {"id": next_id, "text": text}
    notes.append(note)
    return note


def list_notes(notes):
    """Return the stored note records (as a list)."""
    return list(notes)


def delete_note(notes, note_id):
    """Remove and return the note with integer ``note_id``.

    ``note_id`` must be an ``int`` (booleans are rejected), and an unknown id
    raises :class:`NotesError`.
    """
    if type(note_id) is not int:
        raise NotesError("Note id must be an integer.")

    for index, note in enumerate(notes):
        if note.get("id") == note_id:
            return notes.pop(index)

    raise NotesError(f"No note found with id {note_id}.")


def resolve_notes_path(env=None):
    """Resolve the notes file path from ``NOTES_FILE`` or the home default.

    ``env`` defaults to ``os.environ`` and is injectable for tests. When
    ``NOTES_FILE`` is set to a non-empty value it is used; otherwise the path
    is ``Path.home() / '.notes.json'``.
    """
    if env is None:
        env = os.environ
    raw_path = env.get("NOTES_FILE")
    if raw_path:
        return Path(raw_path)
    return Path.home() / DEFAULT_NOTES_FILENAME


def build_parser():
    """Build the argparse parser for the notes CLI."""
    parser = argparse.ArgumentParser(
        prog="notes.py",
        description=(
            "Store short text notes in a local JSON file. Notes are saved to "
            "the path in the NOTES_FILE environment variable, or to "
            "~/.notes.json by default."
        ),
        epilog=(
            "examples:\n"
            '  python3 demo_app/notes.py add "buy milk"\n'
            "  python3 demo_app/notes.py list\n"
            "  python3 demo_app/notes.py delete 1\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(
        dest="command", metavar="{add,list,delete}"
    )
    subparsers.required = True

    add_parser = subparsers.add_parser(
        "add",
        help="Add a new note",
        description='Add a new text note, for example: add "buy milk".',
    )
    add_parser.add_argument(
        "text",
        help="Note text (quote multi-word notes as a single argument)",
    )

    subparsers.add_parser(
        "list",
        help="List all stored notes",
        description="List all stored notes with their ids.",
    )

    delete_parser = subparsers.add_parser(
        "delete",
        help="Delete a note by id",
        description="Delete the note with the given integer id.",
    )
    delete_parser.add_argument(
        "id",
        type=int,
        help="Integer id of the note to delete",
    )
    return parser


def main(argv=None):
    """Run the CLI and return its process exit code."""
    parser = build_parser()
    argv_list = list(sys.argv[1:] if argv is None else argv)

    if not argv_list:
        parser.print_help(sys.stdout)
        return 0

    try:
        args = parser.parse_args(argv_list)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(f"Error: {code}", file=sys.stderr)
        return 2

    try:
        path = resolve_notes_path()

        if args.command == "add":
            if not args.text.strip():
                raise NotesError("Note text must not be empty or whitespace-only.")
            notes = load_notes(path)
            note = add_note(notes, args.text)
            save_notes(path, notes)
            print(f"Added note {note['id']}: {note['text']}")
            return 0

        if args.command == "list":
            notes = list_notes(load_notes(path))
            if not notes:
                print("No notes stored.")
                return 0
            for note in notes:
                print(f"{note['id']}: {note['text']}")
            return 0

        if args.command == "delete":
            notes = load_notes(path)
            removed = delete_note(notes, args.id)
            save_notes(path, notes)
            print(f"Deleted note {removed['id']}: {removed['text']}")
            return 0

        raise NotesError(f"Unknown command: {args.command}")
    except NotesError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        reason = exc.strerror or str(exc)
        print(f"Error: {reason}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
