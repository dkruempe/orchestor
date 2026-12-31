"""Unit tests for pure recursive/prefix redaction and engine-text scrubbing."""
from __future__ import annotations

import ast
import copy
import json
import time
import unittest
from pathlib import Path

from dashboard import config as cfg
from dashboard import errors, redaction


def serialize(value: object) -> str:
    return json.dumps(value, sort_keys=True, default=str)


class RedactionStructureTests(unittest.TestCase):
    def test_session_prefix_redacted_in_nested_objects_lists_and_strings(self) -> None:
        canary = "ses_CANARY_AbC123xyz"
        payload = {
            "history": [
                {
                    "at": "2026-12-30T12:00:00+00:00",
                    "event": "task_assigned",
                    "details": {
                        "task": "T-001",
                        "session_id": canary,
                        "note": f"started {canary} and {canary} again",
                    },
                }
            ],
            "nested": {
                "items": [
                    {"value": f"prefix-{canary}-suffix"},
                    [f"deep-{canary}", {"deeper": [canary]}],
                ]
            },
            "tuple_value": (canary, "plain"),
            "count": 3,
            "enabled": True,
            "nothing": None,
        }
        snapshot = copy.deepcopy(payload)
        result = redaction.redact(payload)

        self.assertEqual(payload, snapshot, "redact must not mutate its input")
        dumped = serialize(result)
        self.assertNotIn(canary, dumped)
        self.assertNotIn("CANARY_AbC123xyz", dumped)
        self.assertIn("ses_<redacted>", dumped)
        self.assertEqual(result["count"], 3)
        self.assertIs(result["enabled"], True)
        self.assertIsNone(result["nothing"])
        self.assertEqual(result["history"][0]["details"]["task"], "T-001")
        self.assertIsInstance(result["nested"]["items"][1], list)
        self.assertEqual(result["tuple_value"][1], "plain")

    def test_all_session_like_keys_redact_ses_and_non_ses_values(self) -> None:
        ses_payload: dict[str, object] = {
            "session": "ses_session_Canary",
            "session_id": "ses_session_id_Canary",
            "source_session": "ses_source_Canary",
            "source_session_id": "ses_source_id_Canary",
            "parent_session": "ses_parent_Canary",
            "parent_session_id": "ses_parent_id_Canary",
            "child_session": "ses_child_Canary",
            "child_session_id": "ses_child_id_Canary",
            "orchestrator_sessions": ["ses_orch_a", "ses_orch_b"],
            "session_ref": "ses_ref_Canary",
            "Session_ID": "ses_upper_Case",
            "normal": "keep-me",
        }
        non_ses_payload: dict[str, object] = {
            "session": "plain-session-1",
            "session_id": "plain-session-2",
            "source_session": "plain-session-3",
            "source_session_id": "plain-session-4",
            "parent_session": "plain-parent",
            "parent_session_id": "plain-parent-id",
            "child_session": "plain-child",
            "child_session_id": "plain-child-id",
            "orchestrator_sessions": ["plain-orch", "ses_orch-mixed", "a" * 128],
            "session_ref": "plain-ref",
            "normal": "keep-me",
        }
        # Boundary values: empty string/None do not become fabricated ids.
        self.assertNotIn("plain-", serialize(redaction.redact(non_ses_payload)))

        ses_result = redaction.redact(ses_payload)
        ses_dump = serialize(ses_result)
        for raw in (
            "ses_session_Canary",
            "ses_session_id_Canary",
            "ses_source_Canary",
            "ses_source_id_Canary",
            "ses_parent_Canary",
            "ses_parent_id_Canary",
            "ses_child_Canary",
            "ses_child_id_Canary",
            "ses_orch_a",
            "ses_orch_b",
            "ses_ref_Canary",
            "ses_upper_Case",
        ):
            self.assertNotIn(raw, ses_dump)
        for key in (
            "session",
            "session_id",
            "source_session",
            "source_session_id",
            "parent_session",
            "parent_session_id",
            "child_session",
            "child_session_id",
            "session_ref",
            "Session_ID",
        ):
            self.assertEqual(ses_result[key], "ses_<redacted>")
        self.assertEqual(
            ses_result["orchestrator_sessions"],
            ["ses_<redacted>", "ses_<redacted>"],
        )
        self.assertEqual(ses_result["normal"], "keep-me")

        non_ses_result = redaction.redact(non_ses_payload)
        non_ses_dump = serialize(non_ses_result)
        for key in (
            "session",
            "session_id",
            "source_session",
            "source_session_id",
            "parent_session",
            "parent_session_id",
            "child_session",
            "child_session_id",
            "session_ref",
        ):
            self.assertEqual(non_ses_result[key], "<redacted-session>")
        self.assertEqual(
            non_ses_result["orchestrator_sessions"],
            ["<redacted-session>", "ses_<redacted>", "<redacted-session>"],
        )
        self.assertIn("<redacted-session>", non_ses_dump)
        self.assertNotIn("plain-", non_ses_dump)
        self.assertNotIn("a" * 128, non_ses_dump)
        self.assertEqual(non_ses_result["normal"], "keep-me")

        empty = redaction.redact({"session_id": "", "parent_session": None})
        self.assertEqual(empty, {"session_id": "", "parent_session": None})

    def test_history_details_session_and_nested_event_shapes(self) -> None:
        state = {
            "history": [
                {
                    "at": "2026-12-30T12:00:00+00:00",
                    "event": "task_session_recorded",
                    "details": {
                        "task": "T-002",
                        "session": "ses_history_canary",
                        "source_session": "plain-history-source",
                        "nested": {"session_ref": "plain-ref-canary"},
                    },
                },
                {
                    "at": "2026-12-30T12:00:01+00:00",
                    "event": "model_runtime_recorded",
                    "details": {
                        "task": None,
                        "session": "ses_model_event",
                        "observation": "MO-1",
                    },
                },
            ]
        }
        result = redaction.redact(state)
        dumped = serialize(result)
        for raw in (
            "ses_history_canary",
            "plain-history-source",
            "plain-ref-canary",
            "ses_model_event",
        ):
            self.assertNotIn(raw, dumped)
        first = result["history"][0]["details"]
        self.assertEqual(first["session"], "ses_<redacted>")
        self.assertEqual(first["source_session"], "<redacted-session>")
        self.assertEqual(first["nested"]["session_ref"], "<redacted-session>")
        self.assertEqual(first["task"], "T-002")
        self.assertEqual(result["history"][1]["details"]["observation"], "MO-1")

    def test_observations_delegations_tasks_reviews_migrations_violations_findings_failures(self) -> None:
        token_hash = "a" * 64
        plugin_sha = "b" * 64
        payload = {
            "project": {
                "model_lock": {
                    "model_id": "provider/model#default",
                    "plugin_sha256": plugin_sha,
                    "plugin_token_sha256": token_hash,
                    "plugin_token_path": "/home/u/repo/.opencode/plugins/.runtime-token",
                    "orchestrator_sessions": ["ses_orch_state", "plain-orch-state"],
                    "migrations": [
                        {
                            "version": 2,
                            "approval_id": "A-001",
                            "authorized_by": "human",
                            "session_ref": "plain-migration-session",
                            "note": "migrated by ses_migration_canary",
                        }
                    ],
                    "runtime_observations": [
                        {
                            "id": "MO-1",
                            "task_id": "T-001",
                            "session_id": "ses_obs_canary",
                            "parent_session_id": "plain-obs-parent",
                            "matched": True,
                        }
                    ],
                    "delegation_checks": [
                        {
                            "id": "MD-1",
                            "task_id": "T-001",
                            "parent_session_id": "ses_parent_canary",
                            "child_session_id": "plain-child-canary",
                            "result": "MATCH",
                        }
                    ],
                    "violations": [
                        {
                            "id": "MV-1",
                            "task_id": "T-001",
                            "session_id": "plain-violation-session",
                            "reason": "session_id=plain-inline-violation saw ses_inline_violation",
                            "remediation": "restart at /home/u/repo/orchestration/orchctl.py",
                        }
                    ],
                }
            },
            "tasks": {
                "T-001": {
                    "id": "T-001",
                    "status": "IN_PROGRESS",
                    "session_id": "ses_task_canary",
                    "source_session": "plain-task-source",
                    "model_verification": "VERIFIED",
                }
            },
            "reviews": [
                {
                    "id": "RV-1",
                    "reviewer": "code-reviewer",
                    "verdict": "FAIL",
                    "session_id": "ses_review_canary",
                    "findings": [
                        {
                            "id": "F-1",
                            "severity": "High",
                            "description": "leaked ses_finding_canary and token_path=.opencode/plugins/.runtime-token",
                            "evidence": "/tmp/opencode/review-evidence.json",
                            "session_ref": "plain-finding-session",
                            "component": "task T-001",
                        }
                    ],
                }
            ],
            "failures": [
                {
                    "id": "FAIL-1",
                    "task_id": "T-001",
                    "session_id": "ses_failure_canary",
                    "message": "failed reading /home/u/repo/.autonomous/projects/alpha/state.json; ses_failure_inline",
                }
            ],
        }
        snapshot = copy.deepcopy(payload)
        result = redaction.redact(payload)
        self.assertEqual(payload, snapshot)
        dumped = serialize(result)

        for raw in (
            token_hash,
            "plugin_token_sha256",
            "plugin_token_path",
            ".runtime-token",
            "ses_orch_state",
            "plain-orch-state",
            "plain-migration-session",
            "ses_migration_canary",
            "ses_obs_canary",
            "plain-obs-parent",
            "ses_parent_canary",
            "plain-child-canary",
            "plain-violation-session",
            "plain-inline-violation",
            "ses_inline_violation",
            "/home/u/repo/orchestration/orchctl.py",
            "ses_task_canary",
            "plain-task-source",
            "ses_review_canary",
            "ses_finding_canary",
            "/tmp/opencode/review-evidence.json",
            "plain-finding-session",
            "ses_failure_canary",
            "/home/u/repo/.autonomous/projects/alpha/state.json",
            "ses_failure_inline",
        ):
            self.assertNotIn(raw, dumped, f"canary remained in output: {raw}")

        lock = result["project"]["model_lock"]
        self.assertEqual(lock["plugin_sha256"], plugin_sha)
        self.assertEqual(lock["model_id"], "provider/model#default")
        self.assertEqual(lock["migrations"][0]["approval_id"], "A-001")
        self.assertEqual(lock["runtime_observations"][0]["id"], "MO-1")
        self.assertEqual(lock["delegation_checks"][0]["id"], "MD-1")
        self.assertEqual(lock["violations"][0]["id"], "MV-1")
        self.assertEqual(result["tasks"]["T-001"]["status"], "IN_PROGRESS")
        self.assertEqual(result["tasks"]["T-001"]["model_verification"], "VERIFIED")
        self.assertEqual(result["reviews"][0]["findings"][0]["id"], "F-1")
        self.assertEqual(result["reviews"][0]["findings"][0]["severity"], "High")
        self.assertEqual(result["failures"][0]["id"], "FAIL-1")
        self.assertIn("<token-path>", dumped)
        self.assertIn("<redacted-session>", dumped)

    def test_token_value_hash_path_fields_omitted_entirely(self) -> None:
        payload = {
            "plugin_token_sha256": "1" * 64,
            "token_sha256": "2" * 64,
            "runtime_token_sha256": "3" * 64,
            "token": "token-value-canary",
            "plugin_token": "plugin-token-canary",
            "runtime_token": "runtime-token-canary",
            "token_value": "value-field-canary",
            "token_hash": "4" * 64,
            "token_path": "/home/u/repo/.opencode/plugins/.runtime-token",
            "plugin_token_path": ".opencode/plugins/.runtime-token",
            "runtime_token_path": "./.opencode/plugins/.runtime-token",
            "token_file": ".opencode/plugins/.runtime-token",
            "secret": "secret-canary",
            "password": "password-canary",
            "plugin_sha256": "f" * 64,
            "nested": {
                "keep": 1,
                "token": "nested-token-canary",
                "plugin_token_sha256": "5" * 64,
                "history": [{"details": {"token_path": "/tmp/token", "session_id": "ses_keep_canary"}}],
            },
        }
        result = redaction.redact(payload)
        dumped = serialize(result)
        for key in (
            "plugin_token_sha256",
            "token_sha256",
            "runtime_token_sha256",
            "token",
            "plugin_token",
            "runtime_token",
            "token_value",
            "token_hash",
            "token_path",
            "plugin_token_path",
            "runtime_token_path",
            "token_file",
            "secret",
            "password",
        ):
            self.assertNotIn(key, result)
        self.assertNotIn("token", result["nested"])
        self.assertNotIn("plugin_token_sha256", result["nested"])
        self.assertNotIn("token_path", result["nested"]["history"][0]["details"])
        for raw in (
            "token-value-canary",
            "plugin-token-canary",
            "runtime-token-canary",
            "value-field-canary",
            "secret-canary",
            "password-canary",
            "nested-token-canary",
            ".runtime-token",
            "1" * 64,
            "2" * 64,
            "3" * 64,
            "4" * 64,
            "5" * 64,
        ):
            self.assertNotIn(raw, dumped)
        self.assertEqual(result["plugin_sha256"], "f" * 64)
        self.assertEqual(result["nested"]["keep"], 1)
        self.assertEqual(result["nested"]["history"][0]["details"]["session_id"], "ses_<redacted>")

    def test_dict_keys_containing_session_or_token_values_are_redacted(self) -> None:
        payload = {
            "ses_KEY_CANARY": "value",
            "nested": {"ses_NESTED_KEY": {"ok": True}},
            "session_key": "plain",
        }
        result = redaction.redact(payload)
        dumped = serialize(result)
        self.assertNotIn("ses_KEY_CANARY", dumped)
        self.assertNotIn("ses_NESTED_KEY", dumped)
        self.assertIn("ses_<redacted>", dumped)
        self.assertTrue(result["nested"]["ses_<redacted>"]["ok"])

    def test_session_segment_dynamic_keys_are_detected_and_redacted(self) -> None:
        self.assertTrue(redaction.is_session_key("parent_session_extra"))
        self.assertTrue(redaction.is_session_key("session_extra"))
        self.assertTrue(redaction.is_session_key("reviewer-session-extra"))
        self.assertFalse(redaction.is_session_key("mysession"))
        payload = {
            "parent_session_extra": "plain-parent-extra-canary",
            "session_extra": "plain-session-extra-canary",
            "reviewer-session-extra": "plain-hyphen-canary",
            "mysession": "keep-not-a-segment",
            "nested": {
                "foo_session_bar": ["plain-nested-list", "ses_nested_canary"]
            },
        }
        result = redaction.redact(payload)
        dumped = serialize(result)
        for raw in (
            "plain-parent-extra-canary",
            "plain-session-extra-canary",
            "plain-hyphen-canary",
            "plain-nested-list",
            "ses_nested_canary",
        ):
            self.assertNotIn(raw, dumped)
        self.assertEqual(result["parent_session_extra"], "<redacted-session>")
        self.assertEqual(result["session_extra"], "<redacted-session>")
        self.assertEqual(result["reviewer-session-extra"], "<redacted-session>")
        self.assertEqual(
            result["nested"]["foo_session_bar"],
            ["<redacted-session>", "ses_<redacted>"],
        )
        self.assertEqual(result["mysession"], "keep-not-a-segment")


class RedactionTextTests(unittest.TestCase):
    def test_token_paths_and_token_hashes_values_scrubbed_from_text(self) -> None:
        token_hash = "a" * 64
        plugin_sha = "b" * 64
        relative = "read .opencode/plugins/.runtime-token failed"
        dotted = "read ./.opencode/plugins/.runtime-token failed"
        absolute = "read /home/user/repo/.opencode/plugins/.runtime-token failed"
        windows = "read C:\\repo\\.opencode\\plugins\\.runtime-token failed"
        hash_text = f"plugin_token_sha256={token_hash}"
        json_hash = f'"plugin_token_sha256": "{token_hash}"'
        token_value = "runtime_token=TOKEN_CANARY_VALUE"
        context_hash = f"plugin channel token hash {token_hash}"
        field_path = "token_path=/home/user/repo/.opencode/plugins/.runtime-token"
        safe_plugin_sha = f"plugin_sha256={plugin_sha}"

        for raw in (relative, dotted, absolute, windows):
            with self.subTest(raw=raw):
                cleaned = redaction.scrub_engine_text(raw)
                self.assertNotIn(".runtime-token", cleaned)
                self.assertNotIn("/home/user", cleaned)
                self.assertNotIn("C:\\repo", cleaned)
                self.assertIn("<token-path>", cleaned)

        for raw in (hash_text, json_hash, token_value, context_hash):
            with self.subTest(raw=raw):
                cleaned = redaction.scrub_engine_text(raw)
                self.assertNotIn(token_hash, cleaned)
                self.assertNotIn("TOKEN_CANARY_VALUE", cleaned)
                self.assertNotIn("plugin_token_sha256", cleaned)
                self.assertNotIn("runtime_token=", cleaned)
                self.assertIn("<redacted-token>", cleaned)

        cleaned_field_path = redaction.scrub_engine_text(field_path)
        self.assertNotIn("token_path", cleaned_field_path)
        self.assertNotIn(".runtime-token", cleaned_field_path)
        self.assertEqual(cleaned_field_path, "<token-path>")

        # Non-token integrity hashes are preserved (plugin_sha256 is required by FR-005).
        cleaned_plugin_sha = redaction.scrub_engine_text(safe_plugin_sha)
        self.assertEqual(cleaned_plugin_sha, safe_plugin_sha)
        self.assertIn(plugin_sha, cleaned_plugin_sha)

    def test_generic_absolute_paths_scrubbed_but_relative_and_api_paths_preserved(self) -> None:
        text = (
            "state /home/user/orchestor/.autonomous/projects/alpha/state.json "
            "temp /tmp/opencode/canary.json "
            "srv /srv/repo/file.txt "
            "windows C:\\Users\\me\\secret.txt "
            "custom /var/custom/root/data.json "
            "docs dashboard/redaction.py oracle/docs/api.md /api/projects/alpha/activity"
        )
        cleaned = redaction.scrub_engine_text(text, data_root="/var/custom/root")
        for forbidden in (
            "/home/user",
            ".autonomous",
            "/tmp/opencode",
            "/srv/repo",
            "C:\\Users",
            "/var/custom/root",
            "data.json",
        ):
            self.assertNotIn(forbidden, cleaned)
        self.assertIn("<path>", cleaned)
        self.assertIn("dashboard/redaction.py", cleaned)
        self.assertIn("oracle/docs/api.md", cleaned)
        self.assertIn("/api/projects/alpha/activity", cleaned)

        data_only = redaction.scrub_engine_text("file /var/custom/root/x", data_root="/var/custom/root")
        self.assertNotIn("/var/custom/root", data_only)
        self.assertIn("<path>", data_only)

    def test_traceback_raw_stderr_and_log_strings_scrubbed(self) -> None:
        traceback_text = (
            "Traceback (most recent call last):\n"
            '  File "/home/user/orchestor/app.py", line 12, in run\n'
            "    raise RuntimeError('boom /home/user/secret')\n"
            "RuntimeError: cannot read .opencode/plugins/.runtime-token "
            "session_id=plain-traceback-session ses_TRACE_CANARY\n"
        )
        cleaned = redaction.scrub_engine_text(traceback_text)
        self.assertNotIn("Traceback", cleaned)
        self.assertNotIn('File "', cleaned)
        self.assertNotIn("raise RuntimeError", cleaned)
        self.assertNotIn("/home/user", cleaned)
        self.assertNotIn(".runtime-token", cleaned)
        self.assertNotIn("plain-traceback-session", cleaned)
        self.assertNotIn("ses_TRACE_CANARY", cleaned)
        self.assertNotIn("\n", cleaned)
        self.assertIn("<traceback removed>", cleaned)

        raw_stderr = (
            '  File "/home/user/app.py", line 4, in run\n'
            '    raise RuntimeError("boom")\n'
            "    at handler (/home/user/app.js:10:2)\n"
            "warning: session_id=plain-log-session token_path=.opencode/plugins/.runtime-token\n"
        )
        cleaned_stderr = redaction.scrub_engine_text(raw_stderr)
        for forbidden in (
            'File "',
            "raise RuntimeError",
            "at handler",
            "/home/user",
            "plain-log-session",
            ".runtime-token",
            "\n",
        ):
            self.assertNotIn(forbidden, cleaned_stderr)
        self.assertIn("warning:", cleaned_stderr)
        self.assertIn("session_id=<redacted-session>", cleaned_stderr)

        log_line = (
            "error: session ses_LOG_CANARY failed with token=LOG_TOKEN_CANARY "
            "reading /tmp/secret/file.json"
        )
        cleaned_log = redaction.scrub_engine_text(log_line)
        for forbidden in ("ses_LOG_CANARY", "LOG_TOKEN_CANARY", "/tmp/secret"):
            self.assertNotIn(forbidden, cleaned_log)
        self.assertIn("ses_<redacted>", cleaned_log)
        self.assertIn("<redacted-token>", cleaned_log)
        self.assertIn("<path>", cleaned_log)

    def test_markdown_redacts_sessions_tokens_and_absolute_paths_preserving_structure(self) -> None:
        markdown = (
            "# Project Notes\n\n"
            "- relative file: `dashboard/redaction.py`\n"
            "- api route: `/api/projects/alpha/activity`\n"
            "- external link: https://example.com/docs\n\n"
            "Session `ses_MD_CANARY` and session_id=plain-md-session.\n\n"
            "Token path: `.opencode/plugins/.runtime-token`\n"
            "Token hash: plugin_token_sha256=" + "c" * 64 + "\n"
            "Abs path: /home/user/orchestor/dashboard/redaction.py\n\n"
            "```text\n"
            "plain code ses_CODE_CANARY\n"
            "```\n"
        )
        snapshot = markdown
        redacted = redaction.redact_markdown(markdown)
        self.assertEqual(markdown, snapshot)
        for forbidden in (
            "ses_MD_CANARY",
            "plain-md-session",
            ".runtime-token",
            "c" * 64,
            "/home/user/orchestor",
            "ses_CODE_CANARY",
        ):
            self.assertNotIn(forbidden, redacted)
        self.assertIn("# Project Notes", redacted)
        self.assertIn("dashboard/redaction.py", redacted)
        self.assertIn("/api/projects/alpha/activity", redacted)
        self.assertIn("https://example.com/docs", redacted)
        self.assertIn("```text", redacted)
        self.assertEqual(redacted.count("\n"), markdown.count("\n"))
        self.assertEqual(redaction.redact_text(markdown), redacted)

    def test_session_pair_and_list_text_redaction(self) -> None:
        text = (
            'session_id=opaque-session-1; parent_session_id: "ses_parent-text"; '
            'source_session="plain-source"; orchestrator_sessions: ["plain-one", "ses_two"]; '
            'session_ref=ses_ref_text'
        )
        cleaned = redaction.redact_text(text)
        for forbidden in (
            "opaque-session-1",
            "ses_parent-text",
            "plain-source",
            "plain-one",
            "ses_two",
            "ses_ref_text",
        ):
            self.assertNotIn(forbidden, cleaned)
        self.assertIn("session_id=<redacted-session>", cleaned)
        self.assertIn("parent_session_id: \"ses_<redacted>\"", cleaned)
        self.assertIn("source_session=\"<redacted-session>\"", cleaned)
        self.assertIn("orchestrator_sessions: [\"<redacted-session>\", \"ses_<redacted>\"]", cleaned)
        self.assertIn("session_ref=ses_<redacted>", cleaned)

    def test_engine_text_handles_empty_and_bytes(self) -> None:
        self.assertEqual(redaction.scrub_engine_text(None), "")
        self.assertEqual(redaction.scrub_engine_text(""), "")
        self.assertEqual(redaction.scrub_engine_text(b"ses_BYTES_CANARY"), "ses_<redacted>")
        self.assertEqual(redaction.redact_text(None), "")
        self.assertEqual(redaction.redact_session_ids("ses_A and session_id=plain"), "ses_<redacted> and session_id=<redacted-session>")

    def test_free_text_dynamic_session_segment_keys_are_redacted(self) -> None:
        text = (
            "parent_session_extra=plain-dyn-1; session_extra=plain-dyn-2; "
            'reviewer_session=plain-review-3; foo_session_bar="ses_dyn_canary"; '
            "mysession=keep-embedded"
        )
        cleaned = redaction.redact_text(text)
        for raw in (
            "plain-dyn-1",
            "plain-dyn-2",
            "plain-review-3",
            "ses_dyn_canary",
        ):
            self.assertNotIn(raw, cleaned)
        self.assertIn("parent_session_extra=<redacted-session>", cleaned)
        self.assertIn("session_extra=<redacted-session>", cleaned)
        self.assertIn("reviewer_session=<redacted-session>", cleaned)
        self.assertIn('foo_session_bar="ses_<redacted>"', cleaned)
        self.assertIn("mysession=keep-embedded", cleaned)

    def test_accepted_residual_unlabeled_hex_only_in_token_context(self) -> None:
        self.assertIn("Accepted residual limitation", redaction.__doc__ or "")
        bare_hex = "0123456789abcdef" * 4
        self.assertEqual(
            redaction.scrub_engine_text("mismatch " + bare_hex + " observed"),
            "mismatch " + bare_hex + " observed",
        )
        in_token_context = redaction.scrub_engine_text("token hash " + bare_hex)
        self.assertNotIn(bare_hex, in_token_context)
        self.assertIn("<redacted-token>", in_token_context)


class RedactionSafetyTests(unittest.TestCase):
    def _complex_payload(self) -> dict[str, object]:
        return {
            "session_id": "ses_IDEMPOTENT_1",
            "source_session": "plain-idempotent-id",
            "plugin_token_sha256": "d" * 64,
            "plugin_sha256": "e" * 64,
            "orchestrator_sessions": ["ses_IDEMPOTENT_2", "plain-orch"],
            "history": [
                {
                    "details": {
                        "session": "ses_IDEMPOTENT_3",
                        "note": "token_path=.opencode/plugins/.runtime-token path=/home/u/repo/x",
                    }
                }
            ],
            "reviews": [{"findings": [{"description": "session_id=plain-nested token=" + "f" * 64}]}],
        }

    def test_redaction_and_scrubbing_are_idempotent(self) -> None:
        payload = self._complex_payload()
        once = redaction.redact(payload)
        twice = redaction.redact(once)
        self.assertEqual(once, twice)
        self.assertEqual(serialize(once), serialize(twice))

        text = (
            "Traceback (most recent call last):\n"
            '  File "/home/u/app.py", line 1, in f\n'
            "RuntimeError: session_id=plain-id .opencode/plugins/.runtime-token "
            "plugin_token_sha256=" + "a" * 64 + " ses_TEXT_CANARY\n"
        )
        text_once = redaction.scrub_engine_text(text)
        text_twice = redaction.scrub_engine_text(text_once)
        self.assertEqual(text_once, text_twice)

        markdown = (
            "# H\n\nsession_id=plain-md token_path=.opencode/plugins/.runtime-token "
            "/home/u/repo/x ses_MD\n"
        )
        md_once = redaction.redact_markdown(markdown)
        self.assertEqual(redaction.redact_markdown(md_once), md_once)
        self.assertEqual(redaction.redact_text(md_once), md_once)

        already = "ses_<redacted> session_id=<redacted-session> <token-path> <redacted-token> <path>"
        self.assertEqual(redaction.scrub_engine_text(already), already)

    def test_canary_absence_across_structured_text_and_markdown_boundaries(self) -> None:
        canaries = {
            "session": "ses_CANARY_MASTER_SESSION",
            "non_session": "CANARY_MASTER_NON_SES",
            "token": "CANARY_MASTER_TOKEN_VALUE",
            "hash": "1234567890abcdef" * 4,
            "path": "/home/canary/secret/repo/path/state.json",
            "token_path": "/home/canary/.opencode/plugins/.runtime-token",
        }
        payload = {
            "session_id": canaries["session"],
            "parent_session_id": canaries["non_session"],
            "token": canaries["token"],
            "plugin_token_sha256": canaries["hash"],
            "token_path": canaries["token_path"],
            "history": [
                {
                    "details": {
                        "session": canaries["non_session"],
                        "message": f"{canaries['session']} {canaries['path']} {canaries['token_path']}",
                    }
                }
            ],
        }
        outputs = [
            serialize(redaction.redact(payload)),
            redaction.scrub_engine_text(
                f"{canaries['session']} session_id={canaries['non_session']} "
                f"token={canaries['token']} plugin_token_sha256={canaries['hash']} "
                f"{canaries['token_path']} {canaries['path']}"
            ),
            redaction.redact_markdown(
                f"# Doc\n{canaries['session']} session_id={canaries['non_session']} "
                f"{canaries['token_path']} {canaries['path']} token={canaries['token']}"
            ),
        ]
        combined = "\n".join(outputs)
        for name, canary in canaries.items():
            with self.subTest(canary=name):
                self.assertNotIn(canary, combined)
        for placeholder in (
            "ses_<redacted>",
            "<redacted-session>",
            "<redacted-token>",
            "<token-path>",
            "<path>",
        ):
            self.assertIn(placeholder, combined)

    def test_module_has_no_file_io_subprocess_or_environment_access(self) -> None:
        source = Path(redaction.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_imports = {
            "os",
            "pathlib",
            "subprocess",
            "shutil",
            "tempfile",
            "socket",
            "io",
            "glob",
            "sys",
            "builtins",
        }
        forbidden_names = {"open", "eval", "exec", "compile", "__import__"}
        forbidden_attributes = {
            "read_text",
            "read_bytes",
            "write_text",
            "write_bytes",
            "open",
            "read",
            "write",
            "unlink",
            "subprocess",
            "system",
            "popen",
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(alias.name.split(".")[0], forbidden_imports)
            elif isinstance(node, ast.ImportFrom):
                root = (node.module or "").split(".")[0]
                self.assertNotIn(root, forbidden_imports)
                self.assertIn(node.module or "", {"config", "__future__", "typing", ""})
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, forbidden_names)
                elif isinstance(node.func, ast.Attribute):
                    self.assertNotIn(node.func.attr, forbidden_attributes)
        self.assertNotIn("open(", source)

    def test_functions_are_deterministic_and_pure(self) -> None:
        payload = self._complex_payload()
        snapshot = copy.deepcopy(payload)
        first = redaction.redact(payload)
        second = redaction.redact(payload)
        self.assertEqual(first, second)
        self.assertEqual(payload, snapshot)
        self.assertIsNot(first, payload)
        self.assertIsNot(first["history"], payload["history"])

        text = "session_id=plain deterministic /home/u/repo/.opencode/plugins/.runtime-token"
        first_text = redaction.scrub_engine_text(text)
        second_text = redaction.scrub_engine_text(text)
        self.assertEqual(first_text, second_text)
        self.assertEqual(text, "session_id=plain deterministic /home/u/repo/.opencode/plugins/.runtime-token")


class ErrorsSessionSanitizationTests(unittest.TestCase):
    def test_free_text_scrubs_all_session_identity_keys_and_plain_ids(self) -> None:
        plain_ids = (
            "plain-session-1",
            "plain-source-1",
            "plain-parent-1",
            "plain-child-1",
            "plain-ref-1",
            "plain-source-id-1",
            "plain-parent-id-1",
            "plain-child-id-1",
            "plain-list-1",
        )
        ses_ids = ("ses_LIST_CANARY", "ses_FREE_TEXT_CANARY")
        text = (
            "session=plain-session-1 source_session=plain-source-1 "
            'parent_session="plain-parent-1" child_session=plain-child-1 '
            "session_ref=plain-ref-1 source_session_id=plain-source-id-1 "
            "parent_session_id=plain-parent-id-1 child_session_id=plain-child-id-1 "
            'orchestrator_sessions: ["plain-list-1", "ses_LIST_CANARY"] '
            "ses_FREE_TEXT_CANARY"
        )
        cleaned = errors.sanitize_error_text(text, max_length=2000)
        for raw in (*plain_ids, *ses_ids):
            with self.subTest(raw=raw):
                self.assertNotIn(raw, cleaned)
        for expected in (
            "session=<redacted-session>",
            "source_session=<redacted-session>",
            'parent_session="<redacted-session>"',
            "child_session=<redacted-session>",
            "session_ref=<redacted-session>",
            'orchestrator_sessions: ["<redacted-session>", "ses_<redacted>"]',
            "ses_<redacted>",
        ):
            self.assertIn(expected, cleaned)
        self.assertEqual(errors.sanitize_error_text(cleaned, max_length=2000), cleaned)

    def test_error_envelope_scrubs_keyed_text_and_dynamic_detail_session_keys(self) -> None:
        env = errors.make_error(
            "internal_error",
            "failed source_session=plain-msg-source session_ref=plain-msg-ref",
            details={
                "session": "plain-detail-session",
                "source_session": "plain-detail-source",
                "parent_session": "plain-detail-parent",
                "child_session": "plain-detail-child",
                "session_ref": "plain-detail-ref",
                "orchestrator_sessions": ["plain-detail-list", "ses_DETAIL_CANARY"],
                "reviewer_session": "plain-dynamic-session",
                "nested": [{"child_session_id": "plain-nested-child"}],
                "note": "parent_session_id=plain-note-parent ses_NOTE_CANARY",
                "safe": "keep",
            },
            max_message_length=1000,
        )
        dumped = json.dumps(env["error"])
        for raw in (
            "plain-msg-source",
            "plain-msg-ref",
            "plain-detail-session",
            "plain-detail-source",
            "plain-detail-parent",
            "plain-detail-child",
            "plain-detail-ref",
            "plain-detail-list",
            "ses_DETAIL_CANARY",
            "plain-dynamic-session",
            "plain-nested-child",
            "plain-note-parent",
            "ses_NOTE_CANARY",
        ):
            with self.subTest(raw=raw):
                self.assertNotIn(raw, dumped)
        details = env["error"]["details"]
        for key in (
            "session",
            "source_session",
            "parent_session",
            "child_session",
            "session_ref",
            "orchestrator_sessions",
            "reviewer_session",
        ):
            self.assertNotIn(key, details)
        self.assertEqual(details["safe"], "keep")
        self.assertIn("<redacted-session>", details["note"])
        self.assertEqual(details["nested"], [{}])

    def test_dynamic_session_segment_detail_keys_omitted_and_free_text_scrubbed(self) -> None:
        env = errors.make_error(
            "internal_error",
            "parent_session_extra=plain-free-canary session_extra=plain-free-2",
            details={
                "parent_session_extra": "plain-session-canary",
                "session_extra": "plain-canary",
                "nested": {"foo_session_bar": "plain-nested-canary"},
                "safe": "keep",
            },
            max_message_length=1000,
        )
        dumped = json.dumps(env["error"])
        for raw in (
            "plain-free-canary",
            "plain-free-2",
            "plain-session-canary",
            "plain-canary",
            "plain-nested-canary",
        ):
            with self.subTest(raw=raw):
                self.assertNotIn(raw, dumped)
        details = env["error"]["details"]
        self.assertEqual(details, {"nested": {}, "safe": "keep"})
        for key in ("parent_session_extra", "session_extra", "foo_session_bar"):
            self.assertNotIn(key, details)
            self.assertNotIn(key, details["nested"])
        self.assertIn(
            "parent_session_extra=<redacted-session>",
            env["error"]["message"],
        )
        self.assertIn("session_extra=<redacted-session>", env["error"]["message"])

    def test_repeated_separated_exact_token_paths_redacted_idempotently(self) -> None:
        p = ".opencode/plugins/.runtime-token"
        cases = {
            "keep " + ("/" + p) * 3 + " tail": "keep " + "<token-path>" * 3 + " tail",
            "keep " + p + ("/" + p) * 2 + " tail": "keep "
            + "<token-path>" * 3
            + " tail",
            "keep " + p + ("\\" + p) * 2 + " tail": "keep "
            + "<token-path>" * 3
            + " tail",
            "keep " + p + ("/" + p + "\\" + p) * 2 + " tail": "keep "
            + "<token-path>" * 5
            + " tail",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                once = errors.sanitize_error_text(raw, max_length=1000)
                self.assertEqual(once, expected)
                self.assertNotIn(".runtime-token", once)
                self.assertNotIn(".opencode", once)
                self.assertEqual(
                    errors.sanitize_error_text(once, max_length=1000), once
                )


class RedactionLongLinePerformanceTests(unittest.TestCase):
    SMALL_BYTES = 64 * 1024
    NEAR_CAP_BYTES = cfg.DOCUMENT_SIZE_CAP_BYTES - 128
    SMALL_BUDGET_SECONDS = 0.1
    LARGE_BUDGET_SECONDS = 0.5

    def _entry_points(self) -> dict[str, object]:
        data_root = "/home/canary/root"
        return {
            "scrub_engine_text": lambda value: redaction.scrub_engine_text(
                value, data_root=data_root
            ),
            "redact_text": lambda value: redaction.redact_text(value, data_root=data_root),
            "redact_markdown": lambda value: redaction.redact_markdown(
                value, data_root=data_root
            ),
            "recursive_dict_list": lambda value: redaction.redact(
                {"value": value, "nested": [value]}, data_root=data_root
            ),
            "errors_sanitizer": lambda value: errors.sanitize_error_text(
                value, data_root=data_root, max_length=2000
            ),
        }

    @staticmethod
    def _long_lines(size: int) -> dict[str, str]:
        alphabet = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo0NTY3ODkw"
        base64_line = (alphabet * ((size // len(alphabet)) + 1))[:size]
        special_line = ("/x" * ((size - len("/dashboard")) // 2)) + "/dashboard"
        return {
            "alnum": "A" * size,
            "base64": base64_line,
            "token_literal_no_assignment": "token" + "A" * (size - 5),
            "slashes": "/" * size,
            "slash_segments": "/a" * (size // 2),
            "backslashes": "\\" * size,
            "special_root_path": special_line,
            "slash_dashboard_path": "/" * (size - len("dashboard")) + "dashboard",
            "slash_runtime_token_path": "/" * (size - len(".runtime-token"))
            + ".runtime-token",
        }

    @staticmethod
    def _prefixed_assignment(size: int, assignment: str) -> str:
        prefix = "A" * max(0, size - len(assignment) - 1)
        return f"{prefix} {assignment}"

    @classmethod
    def _adversarial_cases(cls, size: int) -> dict[str, str]:
        list_repeats = max(2, size // len("session=["))
        token_value = "B" * max(0, size - len("token="))
        session_start = "session_id=plain-session-canary "
        dynamic_start = "parent_session_extra=plain-session-canary "
        return {
            "alnum_then_runtime_token": "A" * (size - 14) + ".runtime-token",
            "slash_run_dashboardx": "/" * (size - 16) + " dashboardx",
            "slash_run_dashboard_service": "/" * (size - 10)
            + " dashboard-service",
            "slash_run_opencodeX_token_path": "/" * (size - 32)
            + ".opencodeX/plugins/.runtime-token",
            "slash_run_opencode_token_path": "/" * (size - 32)
            + ".opencode/plugins/.runtime-token",
            "slash_run_opencode_backslash_token_path": "/" * (size - 32)
            + ".opencode\\plugins\\.runtime-token",
            "token_value_near_cap": "token=" + token_value,
            "session_id_start_near_cap": session_start
            + "B" * max(0, size - len(session_start)),
            "dynamic_session_key_start_near_cap": dynamic_start
            + "B" * max(0, size - len(dynamic_start)),
            "prefix_token_assignment_near_cap": cls._prefixed_assignment(
                size, "token=TOKEN_CANARY"
            ),
            "prefix_session_id_assignment_near_cap": cls._prefixed_assignment(
                size, "session_id=plain-session-canary"
            ),
            "prefix_dynamic_session_key_near_cap": cls._prefixed_assignment(
                size, "parent_session_extra=plain-session-canary"
            ),
            "session_list_repeated_closed": "session=[" * list_repeats + "]",
            "session_list_repeated_open": "session=[" * list_repeats,
        }

    def _measure(self, callable_fn: object) -> tuple[object, float]:
        started = time.perf_counter()
        result = callable_fn()
        return result, time.perf_counter() - started

    def _measure_best(self, callable_fn: object, repeats: int = 3) -> tuple[object, float]:
        best = float("inf")
        result: object = None
        for _ in range(repeats):
            result, elapsed = self._measure(callable_fn)
            if elapsed < best:
                best = elapsed
        return result, best

    def test_long_unbroken_lines_complete_within_budget_across_entry_points(self) -> None:
        expected_text_output = {
            "slash_segments": "<path>",
            "special_root_path": "<path>",
            "slash_dashboard_path": "<path>",
            "slash_runtime_token_path": "<token-path>",
        }
        unchanged_cases = {
            "alnum",
            "base64",
            "token_literal_no_assignment",
            "slashes",
            "backslashes",
        }
        for size, budget, size_label in (
            (self.SMALL_BYTES, self.SMALL_BUDGET_SECONDS, "64KiB"),
            (self.NEAR_CAP_BYTES, self.LARGE_BUDGET_SECONDS, "near1MiB"),
        ):
            for case_name, text in self._long_lines(size).items():
                for entry_name, entry in self._entry_points().items():
                    with self.subTest(size=size_label, case=case_name, entry=entry_name):
                        result, elapsed = self._measure(lambda: entry(text))
                        self.assertLess(
                            elapsed,
                            budget,
                            f"{entry_name} on {size_label} {case_name} took {elapsed:.3f}s",
                        )
                        if entry_name == "recursive_dict_list":
                            self.assertEqual(result["value"], result["nested"][0])
                            if case_name in unchanged_cases:
                                self.assertEqual(result["value"], text)
                            else:
                                self.assertEqual(
                                    result["value"], expected_text_output[case_name]
                                )
                            if (case_name not in unchanged_cases) or size == self.SMALL_BYTES:
                                self.assertEqual(
                                    redaction.redact(
                                        result, data_root="/home/canary/root"
                                    ),
                                    result,
                                )
                        elif entry_name == "errors_sanitizer":
                            self.assertIsInstance(result, str)
                            self.assertLessEqual(len(result), 2000)
                            self.assertEqual(entry(result), result)
                        else:
                            self.assertIsInstance(result, str)
                            if case_name in unchanged_cases:
                                self.assertEqual(result, text)
                            else:
                                self.assertEqual(
                                    result, expected_text_output[case_name]
                                )
                                self.assertEqual(entry(result), result)

    SCALING_TINY_BYTES = 16 * 1024
    SCALING_SMALL_FACTOR = 12.0
    SCALING_SMALL_SLACK_SECONDS = 0.02
    SCALING_LARGE_FACTOR = 64.0
    SCALING_LARGE_SLACK_SECONDS = 0.15
    SCALING_BEST_OF = 2

    REPEATED_TOKEN_PATH = ".opencode/plugins/.runtime-token"
    REPEATED_TOKEN_PLACEHOLDER = "<token-path>"
    REPEATED_SMALL_BUDGET_SECONDS = 0.5
    REPEATED_LARGE_BUDGET_SECONDS = 4.0
    REPEATED_SCALING_SMALL_FACTOR = 12.0
    REPEATED_SCALING_SMALL_SLACK_SECONDS = 0.05
    REPEATED_SCALING_LARGE_FACTOR = 64.0
    REPEATED_SCALING_LARGE_SLACK_SECONDS = 1.5
    REPEATED_SCALING_BEST_OF = 2

    def _assert_adversarial_result(
        self, case_name: str, entry_name: str, text: str, result: object
    ) -> None:
        if entry_name == "errors_sanitizer":
            value = result
            self.assertIsInstance(value, str)
            self.assertLessEqual(len(value), 2000)
            self.assertEqual(
                errors.sanitize_error_text(
                    value, data_root="/home/canary/root", max_length=2000
                ),
                value,
            )
            if "plain-session-canary" in text:
                self.assertNotIn("plain-session-canary", value)
            if "runtime_token" in case_name or "token_path" in case_name:
                self.assertNotIn(".runtime-token", value)
            if case_name == "session_id_start_near_cap":
                self.assertIn("session_id=<redacted-session>", value)
            elif case_name == "dynamic_session_key_start_near_cap":
                self.assertIn("parent_session_extra=<redacted-session>", value)
            elif case_name == "session_list_repeated_closed":
                self.assertIn("<redacted-session>", value)
            elif case_name == "session_list_repeated_open":
                self.assertTrue(value.startswith("session=["))
            if case_name in (
                "prefix_token_assignment_near_cap",
                "prefix_session_id_assignment_near_cap",
                "prefix_dynamic_session_key_near_cap",
            ):
                # Re-run without truncation so the assignment after a long
                # prefix is actually observable, and assert exact prefix and
                # placeholder/residual behavior rather than just length/idempotence.
                full_limit = len(text) + 64
                full_value = errors.sanitize_error_text(
                    text,
                    data_root="/home/canary/root",
                    max_length=full_limit,
                )
                self.assertEqual(
                    errors.sanitize_error_text(
                        full_value,
                        data_root="/home/canary/root",
                        max_length=full_limit,
                    ),
                    full_value,
                )
                if case_name == "prefix_token_assignment_near_cap":
                    # Generic free-text token=<value> assignments are a
                    # documented accepted residual of errors.sanitize_error_text.
                    self.assertEqual(full_value, text)
                    self.assertTrue(full_value.endswith(" token=TOKEN_CANARY"))
                elif case_name == "prefix_session_id_assignment_near_cap":
                    prefix = text[: -len("session_id=plain-session-canary")]
                    self.assertEqual(
                        full_value,
                        prefix + "session_id=<redacted-session>",
                    )
                    self.assertNotIn("plain-session-canary", full_value)
                else:
                    prefix = text[
                        : -len("parent_session_extra=plain-session-canary")
                    ]
                    self.assertEqual(
                        full_value,
                        prefix + "parent_session_extra=<redacted-session>",
                    )
                    self.assertNotIn("plain-session-canary", full_value)
            return

        if entry_name == "recursive_dict_list":
            self.assertEqual(result["value"], result["nested"][0])
            value = result["value"]
        else:
            value = result
        self.assertIsInstance(value, str)
        if case_name == "alnum_then_runtime_token":
            self.assertTrue(value.endswith("<token-path>"))
            self.assertNotIn(".runtime-token", value)
        elif case_name in ("slash_run_dashboardx", "slash_run_dashboard_service"):
            self.assertEqual(value, text)
        elif case_name in (
            "slash_run_opencodeX_token_path",
            "slash_run_opencode_token_path",
            "slash_run_opencode_backslash_token_path",
        ):
            self.assertEqual(value, "<token-path>")
        elif case_name == "token_value_near_cap":
            self.assertTrue(value.startswith("<redacted-token>"))
            self.assertNotIn("token=", value)
        elif case_name == "session_id_start_near_cap":
            self.assertIn("session_id=<redacted-session>", value)
            self.assertNotIn("plain-session-canary", value)
        elif case_name == "dynamic_session_key_start_near_cap":
            self.assertIn("parent_session_extra=<redacted-session>", value)
            self.assertNotIn("plain-session-canary", value)
        elif case_name == "prefix_token_assignment_near_cap":
            self.assertIn("<redacted-token>", value)
            self.assertNotIn("TOKEN_CANARY", value)
            self.assertNotIn("token=", value)
        elif case_name == "prefix_session_id_assignment_near_cap":
            self.assertIn("session_id=<redacted-session>", value)
            self.assertNotIn("plain-session-canary", value)
        elif case_name == "prefix_dynamic_session_key_near_cap":
            self.assertIn("parent_session_extra=<redacted-session>", value)
            self.assertNotIn("plain-session-canary", value)
        elif case_name == "session_list_repeated_closed":
            self.assertIn("session=[<redacted-session>", value)
        elif case_name == "session_list_repeated_open":
            self.assertEqual(value, text)

    def test_adversarial_prefix_ordered_shapes_scale_linearly_and_stay_bounded(self) -> None:
        entries = self._entry_points()
        tiny_cases = self._adversarial_cases(self.SCALING_TINY_BYTES)
        small_cases = self._adversarial_cases(self.SMALL_BYTES)
        near_cap_cases = self._adversarial_cases(self.NEAR_CAP_BYTES)
        self.assertEqual(set(tiny_cases), set(small_cases))
        self.assertEqual(set(small_cases), set(near_cap_cases))

        for case_name in small_cases:
            for entry_name, entry in entries.items():
                with self.subTest(size="16KiB_vs_64KiB", case=case_name, entry=entry_name):
                    _tiny_result, tiny_seconds = self._measure_best(
                        lambda: entry(tiny_cases[case_name]), self.SCALING_BEST_OF
                    )
                    small_result, small_seconds = self._measure_best(
                        lambda: entry(small_cases[case_name]), self.SCALING_BEST_OF
                    )
                    self.assertLess(
                        small_seconds,
                        self.SMALL_BUDGET_SECONDS,
                        f"{entry_name} on 64KiB {case_name} took {small_seconds:.4f}s",
                    )
                    scaling_bound = (
                        tiny_seconds * self.SCALING_SMALL_FACTOR
                        + self.SCALING_SMALL_SLACK_SECONDS
                    )
                    self.assertLessEqual(
                        small_seconds,
                        scaling_bound,
                        f"superlinear scaling for {entry_name} {case_name}: "
                        f"16KiB={tiny_seconds:.5f}s 64KiB={small_seconds:.5f}s "
                        f"bound={scaling_bound:.5f}s",
                    )
                    self._assert_adversarial_result(
                        case_name, entry_name, small_cases[case_name], small_result
                    )
                    if entry_name == "recursive_dict_list":
                        self.assertEqual(
                            redaction.redact(
                                small_result, data_root="/home/canary/root"
                            ),
                            small_result,
                        )
                    else:
                        self.assertEqual(entry(small_result), small_result)
                with self.subTest(size="near1MiB", case=case_name, entry=entry_name):
                    large_text = near_cap_cases[case_name]
                    large_result, large_seconds = self._measure_best(
                        lambda: entry(large_text), self.SCALING_BEST_OF
                    )
                    self.assertLess(
                        large_seconds,
                        self.LARGE_BUDGET_SECONDS,
                        f"{entry_name} on near1MiB {case_name} took {large_seconds:.4f}s",
                    )
                    large_bound = (
                        small_seconds * self.SCALING_LARGE_FACTOR
                        + self.SCALING_LARGE_SLACK_SECONDS
                    )
                    self.assertLessEqual(
                        large_seconds,
                        large_bound,
                        f"superlinear near-cap scaling for {entry_name} {case_name}: "
                        f"64KiB={small_seconds:.5f}s near1MiB={large_seconds:.5f}s "
                        f"bound={large_bound:.5f}s",
                    )
                    self._assert_adversarial_result(
                        case_name, entry_name, large_text, large_result
                    )

    @classmethod
    def _repeated_token_path_cases(
        cls, size: int
    ) -> dict[str, tuple[str, int]]:
        p = cls.REPEATED_TOKEN_PATH
        block_len = len(p) + 1
        prefixed_k = max(1, size // block_len)
        separated_m = max(1, (size - len(p)) // block_len)
        mixed_m = separated_m
        cases = {
            "prefixed_slash": (("/" + p) * prefixed_k, prefixed_k),
            "separated_slash": (p + ("/" + p) * separated_m, separated_m + 1),
            "separated_backslash": (
                p + ("\\" + p) * separated_m,
                separated_m + 1,
            ),
            "mixed_separated": (
                p
                + "".join(
                    ("\\" if index % 2 == 0 else "/") + p
                    for index in range(mixed_m)
                ),
                mixed_m + 1,
            ),
        }
        for text, _count in cases.values():
            assert len(text) <= size
            assert len(text) > size - len(p) - 1
        return cases

    def _repeated_token_path_entry_points(self) -> dict[str, object]:
        data_root = "/home/canary/root"
        return {
            # max_length=0 disables truncation so every scrubbed placeholder is
            # observable; truncation behavior itself is covered by existing tests.
            "errors_sanitizer_full": lambda value: errors.sanitize_error_text(
                value, data_root=data_root, max_length=0
            ),
            "redact_text": lambda value: redaction.redact_text(
                value, data_root=data_root
            ),
            "redact_markdown": lambda value: redaction.redact_markdown(
                value, data_root=data_root
            ),
            "scrub_engine_text": lambda value: redaction.scrub_engine_text(
                value, data_root=data_root
            ),
            "recursive_dict_list": lambda value: redaction.redact(
                {"value": value, "nested": [value]}, data_root=data_root
            ),
        }

    def _assert_repeated_token_path_result(
        self,
        entry_name: str,
        result: object,
        expected: str,
        expected_count: int,
    ) -> None:
        if entry_name == "recursive_dict_list":
            self.assertIsInstance(result, dict)
            self.assertEqual(result["nested"], [expected])
            value = result["value"]
        else:
            value = result
        self.assertIsInstance(value, str)
        self.assertEqual(value, expected)
        self.assertEqual(value.count("<token-path>"), expected_count)
        self.assertNotIn(self.REPEATED_TOKEN_PATH, value)
        self.assertNotIn(".runtime-token", value)
        self.assertNotIn(".opencode", value)

    def test_repeated_separated_exact_token_paths_redacted_and_scale_linearly(self) -> None:
        entries = self._repeated_token_path_entry_points()
        tiny_cases = self._repeated_token_path_cases(self.SCALING_TINY_BYTES)
        small_cases = self._repeated_token_path_cases(self.SMALL_BYTES)
        near_cap_cases = self._repeated_token_path_cases(self.NEAR_CAP_BYTES)
        self.assertEqual(set(tiny_cases), set(small_cases))
        self.assertEqual(set(small_cases), set(near_cap_cases))

        for shape in small_cases:
            for entry_name, entry in entries.items():
                with self.subTest(size="16KiB_vs_64KiB", shape=shape, entry=entry_name):
                    tiny_text, tiny_count = tiny_cases[shape]
                    small_text, small_count = small_cases[shape]
                    tiny_result, tiny_seconds = self._measure_best(
                        lambda: entry(tiny_text), self.REPEATED_SCALING_BEST_OF
                    )
                    small_result, small_seconds = self._measure_best(
                        lambda: entry(small_text), self.REPEATED_SCALING_BEST_OF
                    )
                    self.assertLess(
                        small_seconds,
                        self.REPEATED_SMALL_BUDGET_SECONDS,
                        f"{entry_name} on 64KiB repeated {shape} took {small_seconds:.4f}s",
                    )
                    scaling_bound = (
                        tiny_seconds * self.REPEATED_SCALING_SMALL_FACTOR
                        + self.REPEATED_SCALING_SMALL_SLACK_SECONDS
                    )
                    self.assertLessEqual(
                        small_seconds,
                        scaling_bound,
                        f"superlinear scaling for repeated {shape} {entry_name}: "
                        f"16KiB={tiny_seconds:.5f}s 64KiB={small_seconds:.5f}s "
                        f"bound={scaling_bound:.5f}s",
                    )
                    expected_tiny = self.REPEATED_TOKEN_PLACEHOLDER * tiny_count
                    self._assert_repeated_token_path_result(
                        entry_name, tiny_result, expected_tiny, tiny_count
                    )
                    expected_small = self.REPEATED_TOKEN_PLACEHOLDER * small_count
                    self._assert_repeated_token_path_result(
                        entry_name, small_result, expected_small, small_count
                    )
                    if entry_name == "recursive_dict_list":
                        self.assertEqual(
                            redaction.redact(
                                small_result, data_root="/home/canary/root"
                            ),
                            small_result,
                        )
                    else:
                        self.assertEqual(entry(expected_small), expected_small)
                with self.subTest(size="near1MiB", shape=shape, entry=entry_name):
                    large_text, large_count = near_cap_cases[shape]
                    large_result, large_seconds = self._measure_best(
                        lambda: entry(large_text), self.REPEATED_SCALING_BEST_OF
                    )
                    self.assertLess(
                        large_seconds,
                        self.REPEATED_LARGE_BUDGET_SECONDS,
                        f"{entry_name} on near1MiB repeated {shape} took {large_seconds:.4f}s",
                    )
                    large_bound = (
                        small_seconds * self.REPEATED_SCALING_LARGE_FACTOR
                        + self.REPEATED_SCALING_LARGE_SLACK_SECONDS
                    )
                    self.assertLessEqual(
                        large_seconds,
                        large_bound,
                        f"superlinear near-cap scaling for repeated {shape} "
                        f"{entry_name}: 64KiB={small_seconds:.5f}s "
                        f"near1MiB={large_seconds:.5f}s bound={large_bound:.5f}s",
                    )
                    expected_large = self.REPEATED_TOKEN_PLACEHOLDER * large_count
                    self._assert_repeated_token_path_result(
                        entry_name, large_result, expected_large, large_count
                    )
                    if entry_name == "recursive_dict_list":
                        self.assertEqual(
                            redaction.redact(
                                large_result, data_root="/home/canary/root"
                            ),
                            large_result,
                        )
                    else:
                        self.assertEqual(entry(expected_large), expected_large)

    def test_near_cap_markdown_line_preserves_canaries_structure_and_budget(self) -> None:
        cap = cfg.DOCUMENT_SIZE_CAP_BYTES
        filler = "A" * (cap - 512)
        markdown = (
            "# Near Cap Markdown\n\n"
            "session_id=plain-near-cap-md ses_NEAR_CAP_CANARY "
            "token=NEAR_CAP_TOKEN /home/canary/near-cap/state.json "
            f"{filler}\n"
        )
        self.assertGreater(len(markdown), cap - 1024)
        self.assertLessEqual(len(markdown), cap)
        for fn_name, fn in (
            ("redact_markdown", redaction.redact_markdown),
            ("redact_text", redaction.redact_text),
        ):
            with self.subTest(fn=fn_name):
                result, elapsed = self._measure(
                    lambda: fn(markdown, data_root="/home/canary/root")
                )
                self.assertLess(
                    elapsed,
                    self.LARGE_BUDGET_SECONDS,
                    f"{fn_name} near-cap markdown took {elapsed:.3f}s",
                )
                for forbidden in (
                    "plain-near-cap-md",
                    "ses_NEAR_CAP_CANARY",
                    "NEAR_CAP_TOKEN",
                    "/home/canary/near-cap/state.json",
                ):
                    self.assertNotIn(forbidden, result)
                for expected in (
                    "# Near Cap Markdown",
                    "session_id=<redacted-session>",
                    "ses_<redacted>",
                    "<redacted-token>",
                    "<path>",
                ):
                    self.assertIn(expected, result)
                self.assertEqual(result.count("\n"), markdown.count("\n"))
                self.assertEqual(fn(result, data_root="/home/canary/root"), result)


if __name__ == "__main__":
    unittest.main()
