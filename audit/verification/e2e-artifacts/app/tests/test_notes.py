"""Standard-library unittest suite for demo_app/notes.py.

Run from the repository root with:

    python3 -m unittest discover -s tests -v

The suite drives the CLI end to end through subprocesses against a temporary
NOTES_FILE, and also asserts the direct helper contracts and atomic-write
mechanics in-process.
"""

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from demo_app import notes as notes_module


NOTES_SCRIPT = REPO_ROOT / "demo_app" / "notes.py"


class NotesTestBase(unittest.TestCase):
    """Shared temporary notes file and subprocess helper."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        self.notes_file = self.tmp_path / "notes.json"

    def run_cli(self, *args, env=None, cwd=None, notes_file=None):
        """Run demo_app/notes.py in a fresh Python process."""
        env_vars = os.environ.copy()
        env_vars.pop("NOTES_FILE", None)
        target = self.notes_file if notes_file is None else Path(notes_file)
        env_vars["NOTES_FILE"] = str(target)
        if env:
            for key, value in env.items():
                if value is None:
                    env_vars.pop(key, None)
                else:
                    env_vars[key] = value
        return subprocess.run(
            [sys.executable, str(NOTES_SCRIPT), *args],
            capture_output=True,
            text=True,
            env=env_vars,
            cwd=str(cwd) if cwd is not None else str(self.tmp_path),
        )

    def assert_cli_error(self, proc):
        """Assert a clean, actionable non-zero CLI failure."""
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("Traceback (most recent call last)", proc.stderr)
        self.assertTrue(proc.stderr.strip(), "expected an actionable stderr message")

    def assert_no_temp_files(self):
        self.assertEqual(list(self.tmp_path.glob("*.tmp")), [])


class CliBehaviorTests(NotesTestBase):
    def test_add_list_delete_and_add_echoes_assigned_id(self):
        added = self.run_cli("add", "buy milk")
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertEqual(added.stdout.strip(), "Added note 1: buy milk")
        self.assertEqual(added.stderr, "")
        self.assertTrue(self.notes_file.exists())

        added_second = self.run_cli("add", "second note")
        self.assertEqual(added_second.returncode, 0, added_second.stderr)
        self.assertIn("2", added_second.stdout)
        self.assertIn("second note", added_second.stdout)

        listed = self.run_cli("list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("1: buy milk", listed.stdout)
        self.assertIn("2: second note", listed.stdout)

        deleted = self.run_cli("delete", "1")
        self.assertEqual(deleted.returncode, 0, deleted.stderr)
        self.assertIn("1", deleted.stdout)
        self.assertIn("buy milk", deleted.stdout)

        listed_after = self.run_cli("list")
        self.assertEqual(listed_after.returncode, 0, listed_after.stderr)
        self.assertNotIn("buy milk", listed_after.stdout)
        self.assertIn("2: second note", listed_after.stdout)

        on_disk = json.loads(self.notes_file.read_text(encoding="utf-8"))
        self.assertEqual(on_disk, [{"id": 2, "text": "second note"}])
        self.assert_no_temp_files()

    def test_fresh_process_persistence(self):
        first = self.run_cli("add", "persisted across processes")
        self.assertEqual(first.returncode, 0, first.stderr)

        # Each run_cli call is a brand-new interpreter process.
        second = self.run_cli("list")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("1: persisted across processes", second.stdout)

        third = self.run_cli("delete", "1")
        self.assertEqual(third.returncode, 0, third.stderr)
        fourth = self.run_cli("list")
        self.assertEqual(fourth.returncode, 0, fourth.stderr)
        self.assertNotIn("persisted across processes", fourth.stdout)
        self.assertIn("No notes", fourth.stdout)

    def test_empty_store_list_exits_zero_with_explicit_message(self):
        self.assertFalse(self.notes_file.exists())
        proc = self.run_cli("list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("No notes", proc.stdout)
        self.assertEqual(proc.stderr, "")
        self.assertFalse(self.notes_file.exists())

    def test_first_note_id_is_one_and_ids_increment_monotonically(self):
        first = self.run_cli("add", "first")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Added note 1:", first.stdout)

        second = self.run_cli("add", "second")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("Added note 2:", second.stdout)

        deleted = self.run_cli("delete", "1")
        self.assertEqual(deleted.returncode, 0, deleted.stderr)

        third = self.run_cli("add", "third")
        self.assertEqual(third.returncode, 0, third.stderr)
        self.assertIn("Added note 3:", third.stdout)

        on_disk = json.loads(self.notes_file.read_text(encoding="utf-8"))
        self.assertEqual([note["id"] for note in on_disk], [2, 3])

    def test_add_empty_and_whitespace_only_rejected(self):
        for blank in ("", "   ", "\t  "):
            with self.subTest(blank=repr(blank)):
                proc = self.run_cli("add", blank)
                self.assert_cli_error(proc)
                self.assertIn("empty", proc.stderr.lower())
                self.assertFalse(self.notes_file.exists())

    def test_delete_missing_id_rejected(self):
        proc = self.run_cli("delete")
        self.assert_cli_error(proc)

    def test_delete_non_integer_id_rejected(self):
        proc = self.run_cli("delete", "abc")
        self.assert_cli_error(proc)
        self.assertIn("int", proc.stderr.lower())

    def test_delete_unknown_id_rejected(self):
        added = self.run_cli("add", "keep me")
        self.assertEqual(added.returncode, 0, added.stderr)

        proc = self.run_cli("delete", "999")
        self.assert_cli_error(proc)
        self.assertIn("999", proc.stderr)

        listed = self.run_cli("list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("1: keep me", listed.stdout)

    def test_unknown_subcommand_rejected(self):
        proc = self.run_cli("frobnicate")
        self.assert_cli_error(proc)

    def test_no_args_prints_help_to_stdout_and_exits_zero(self):
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertIn("usage:", proc.stdout.lower())
        for command in ("add", "list", "delete"):
            self.assertIn(command, proc.stdout)
        self.assertIn("NOTES_FILE", proc.stdout)
        self.assertIn("~/.notes.json", proc.stdout)

    def test_help_includes_quoted_multiword_add_example(self):
        proc = self.run_cli("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertIn('add "buy milk"', proc.stdout)
        self.assertIn("list", proc.stdout)
        self.assertIn("delete", proc.stdout)
        self.assertIn("NOTES_FILE", proc.stdout)
        self.assertIn("~/.notes.json", proc.stdout)

    def test_corrupt_unparseable_json_reported_without_traceback(self):
        self.notes_file.write_text("{ this is not valid json", encoding="utf-8")
        proc = self.run_cli("list")
        self.assert_cli_error(proc)
        self.assertIn("json", proc.stderr.lower())

        with self.assertRaises(notes_module.NotesError):
            notes_module.load_notes(self.notes_file)

    def test_non_utf8_file_reported_without_traceback(self):
        self.notes_file.write_bytes(b"\xff\xfe\x00not utf8")
        proc = self.run_cli("list")
        self.assert_cli_error(proc)
        self.assertIn("utf-8", proc.stderr.lower())

        with self.assertRaises(notes_module.NotesError):
            notes_module.load_notes(self.notes_file)

    def test_parseable_but_malformed_json_rejected(self):
        malformed_cases = [
            ("top-level object", '{"id": 1, "text": "x"}'),
            ("array of ints", "[1, 2, 3]"),
            ("entry missing id", '[{"text": "no id"}]'),
            ("entry missing text", '[{"id": 1}]'),
            ("string id", '[{"id": "1", "text": "x"}]'),
            ("float id", '[{"id": 1.5, "text": "x"}]'),
            ("null id", '[{"id": null, "text": "x"}]'),
            ("non-string text", '[{"id": 1, "text": 123}]'),
            ("null text", '[{"id": 1, "text": null}]'),
            ("non-object entry", '["just a string"]'),
        ]
        for name, content in malformed_cases:
            with self.subTest(case=name):
                self.notes_file.write_text(content, encoding="utf-8")
                proc = self.run_cli("list")
                self.assert_cli_error(proc)
                with self.assertRaises(notes_module.NotesError):
                    notes_module.load_notes(self.notes_file)

    def test_boolean_ids_rejected(self):
        for raw_id in ("true", "false"):
            with self.subTest(id=raw_id):
                self.notes_file.write_text(
                    f'[{{"id": {raw_id}, "text": "bool id"}}]',
                    encoding="utf-8",
                )
                proc = self.run_cli("list")
                self.assert_cli_error(proc)
                with self.assertRaises(notes_module.NotesError):
                    notes_module.load_notes(self.notes_file)

    def test_duplicate_ids_rejected(self):
        self.notes_file.write_text(
            '[{"id": 1, "text": "first"}, {"id": 1, "text": "duplicate"}]',
            encoding="utf-8",
        )
        proc = self.run_cli("list")
        self.assert_cli_error(proc)
        self.assertIn("duplicate", proc.stderr.lower())
        with self.assertRaises(notes_module.NotesError):
            notes_module.load_notes(self.notes_file)


class PersistenceAndPathTests(NotesTestBase):
    def test_missing_file_yields_empty_store(self):
        self.assertEqual(notes_module.load_notes(self.notes_file), [])

        proc = self.run_cli("list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("No notes", proc.stdout)

    def test_invalid_paths_reported_as_errors_not_empty_store(self):
        blocker = self.tmp_path / "regular-file"
        blocker.write_text("not a directory", encoding="utf-8")
        parent_is_file = blocker / "notes.json"

        with self.assertRaises(notes_module.NotesError):
            notes_module.load_notes(parent_is_file)
        proc = self.run_cli("list", notes_file=parent_is_file)
        self.assert_cli_error(proc)

        path_is_directory = self.tmp_path / "notes-dir"
        path_is_directory.mkdir()
        with self.assertRaises(notes_module.NotesError):
            notes_module.load_notes(path_is_directory)
        proc = self.run_cli("list", notes_file=path_is_directory)
        self.assert_cli_error(proc)

    def test_atomic_write_spy_uses_same_directory_tmp_and_os_replace(self):
        notes = [{"id": 1, "text": "atomic"}]
        with patch.object(
            notes_module.os, "replace", wraps=os.replace
        ) as replace_spy:
            notes_module.save_notes(self.notes_file, notes)

        self.assertEqual(replace_spy.call_count, 1)
        tmp_arg, target_arg = replace_spy.call_args.args
        tmp_path = Path(tmp_arg)
        target_path = Path(target_arg)
        self.assertEqual(target_path, self.notes_file)
        self.assertEqual(tmp_path.parent, self.notes_file.parent)
        self.assertTrue(tmp_path.name.startswith(self.notes_file.name + "."))
        self.assertTrue(tmp_path.name.endswith(".tmp"))
        self.assertFalse(tmp_path.exists())
        self.assert_no_temp_files()
        self.assertEqual(
            json.loads(self.notes_file.read_text(encoding="utf-8")), notes
        )

    def test_save_notes_unlinks_temp_file_on_exception(self):
        self.notes_file.write_text('[{"id": 1, "text": "old"}]', encoding="utf-8")
        with patch.object(
            notes_module.os, "replace", side_effect=OSError("simulated failure")
        ):
            with self.assertRaises(notes_module.NotesError):
                notes_module.save_notes(
                    self.notes_file, [{"id": 1, "text": "new"}]
                )

        self.assert_no_temp_files()
        self.assertEqual(
            self.notes_file.read_text(encoding="utf-8"),
            '[{"id": 1, "text": "old"}]',
        )

    def test_no_named_temporary_file_in_implementation(self):
        source = NOTES_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("NamedTemporaryFile", source)
        self.assertIn("tempfile.mkstemp", source)
        self.assertIn("os.fdopen", source)
        self.assertIn("os.replace", source)

    def test_restrictive_permissions_after_create_and_rewrite(self):
        first = self.run_cli("add", "first")
        self.assertEqual(first.returncode, 0, first.stderr)
        mode_after_create = stat.S_IMODE(os.stat(self.notes_file).st_mode)
        self.assertEqual(mode_after_create & 0o077, 0)

        # Simulate a widened pre-existing file; atomic replace must not carry it.
        os.chmod(self.notes_file, 0o666)
        second = self.run_cli("add", "second")
        self.assertEqual(second.returncode, 0, second.stderr)
        mode_after_rewrite = stat.S_IMODE(os.stat(self.notes_file).st_mode)
        self.assertEqual(mode_after_rewrite & 0o077, 0)
        self.assert_no_temp_files()

    def test_invalid_path_write_failure_is_clean_error(self):
        blocker = self.tmp_path / "regular-file"
        blocker.write_text("not a directory", encoding="utf-8")
        parent_is_file = blocker / "notes.json"
        proc = self.run_cli("add", "cannot write", notes_file=parent_is_file)
        self.assert_cli_error(proc)
        self.assertFalse(parent_is_file.exists())

        path_is_directory = self.tmp_path / "notes-dir"
        path_is_directory.mkdir()
        proc_dir = self.run_cli(
            "add", "cannot write", notes_file=path_is_directory
        )
        self.assert_cli_error(proc_dir)
        self.assertTrue(path_is_directory.is_dir())
        self.assert_no_temp_files()

        with self.assertRaises(notes_module.NotesError):
            notes_module.save_notes(
                path_is_directory, [{"id": 1, "text": "x"}]
            )
        self.assert_no_temp_files()

    def test_default_path_resolution_uses_mocked_home_without_real_home(self):
        fake_home = Path("/fake/home/for/tests")
        with patch.object(Path, "home", return_value=fake_home):
            self.assertEqual(
                notes_module.resolve_notes_path(env={}),
                fake_home / ".notes.json",
            )
            self.assertEqual(
                notes_module.resolve_notes_path(env={"NOTES_FILE": ""}),
                fake_home / ".notes.json",
            )
            self.assertEqual(
                notes_module.resolve_notes_path(
                    env={"NOTES_FILE": "/tmp/custom-notes.json"}
                ),
                Path("/tmp/custom-notes.json"),
            )

        isolated_home = self.tmp_path / "isolated-home"
        isolated_home.mkdir()
        proc = self.run_cli(
            "add",
            "home note",
            env={"NOTES_FILE": None, "HOME": str(isolated_home)},
            cwd=isolated_home,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        default_file = isolated_home / ".notes.json"
        self.assertTrue(default_file.exists())
        self.assertEqual(
            json.loads(default_file.read_text(encoding="utf-8")),
            [{"id": 1, "text": "home note"}],
        )
        self.assertFalse(self.notes_file.exists())


class HelperContractTests(NotesTestBase):
    def test_add_note_returned_dict_and_monotonic_ids(self):
        notes = []
        first = notes_module.add_note(notes, "first")
        self.assertEqual(first, {"id": 1, "text": "first"})
        self.assertEqual(notes, [{"id": 1, "text": "first"}])

        second = notes_module.add_note(notes, "second")
        self.assertEqual(second, {"id": 2, "text": "second"})
        self.assertEqual([item["id"] for item in notes], [1, 2])

        # Gaps do not cause id reuse: max(existing)+1.
        notes_with_gap = [{"id": 5, "text": "five"}]
        next_note = notes_module.add_note(notes_with_gap, "six")
        self.assertEqual(next_note, {"id": 6, "text": "six"})

    def test_add_note_rejects_blank_text(self):
        notes = []
        for blank in ("", "   "):
            with self.subTest(blank=repr(blank)):
                with self.assertRaises(notes_module.NotesError):
                    notes_module.add_note(notes, blank)
        self.assertEqual(notes, [])

    def test_list_notes_returns_stored_list(self):
        notes = [{"id": 1, "text": "a"}, {"id": 2, "text": "b"}]
        self.assertEqual(notes_module.list_notes(notes), notes)
        self.assertEqual(notes_module.list_notes([]), [])

    def test_delete_note_returns_removed_record_and_errors_for_unknown(self):
        notes = [{"id": 1, "text": "one"}, {"id": 2, "text": "two"}]
        removed = notes_module.delete_note(notes, 1)
        self.assertEqual(removed, {"id": 1, "text": "one"})
        self.assertEqual(notes, [{"id": 2, "text": "two"}])

        with self.assertRaises(notes_module.NotesError):
            notes_module.delete_note(notes, 99)
        with self.assertRaises(notes_module.NotesError):
            notes_module.delete_note(notes, "2")
        with self.assertRaises(notes_module.NotesError):
            notes_module.delete_note(notes, True)


class PerformanceTests(NotesTestBase):
    def test_nfr005_add_list_delete_under_one_second_with_250_notes(self):
        seeded = []
        for index in range(250):
            notes_module.add_note(seeded, f"seed note {index}")
        notes_module.save_notes(self.notes_file, seeded)
        self.assertEqual(len(notes_module.load_notes(self.notes_file)), 250)

        # Timed add wraps the full load + mutate + save round-trip.
        start = time.perf_counter()
        loaded = notes_module.load_notes(self.notes_file)
        added = notes_module.add_note(loaded, "timed add")
        notes_module.save_notes(self.notes_file, loaded)
        add_elapsed = time.perf_counter() - start
        self.assertLess(add_elapsed, 1.0, f"add took {add_elapsed:.4f}s")
        self.assertEqual(added["id"], 251)

        # Timed list wraps load_notes + list_notes.
        start = time.perf_counter()
        listed = notes_module.list_notes(notes_module.load_notes(self.notes_file))
        list_elapsed = time.perf_counter() - start
        self.assertLess(list_elapsed, 1.0, f"list took {list_elapsed:.4f}s")
        self.assertEqual(len(listed), 251)

        # Timed delete wraps the full load + mutate + save round-trip.
        start = time.perf_counter()
        loaded = notes_module.load_notes(self.notes_file)
        removed = notes_module.delete_note(loaded, 251)
        notes_module.save_notes(self.notes_file, loaded)
        delete_elapsed = time.perf_counter() - start
        self.assertLess(delete_elapsed, 1.0, f"delete took {delete_elapsed:.4f}s")
        self.assertEqual(removed, {"id": 251, "text": "timed add"})
        self.assertEqual(len(notes_module.load_notes(self.notes_file)), 250)


if __name__ == "__main__":
    unittest.main()
