"""Provider-free command-line tests for explicit backend transfer."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from story_writing_agents import _legacy_cli as cli_module
from story_writing_agents._legacy_cli import build_parser, main
from story_writing_agents.conversation_storage import ConversationStorageBackend

from tests.conversation_storage_migration_fixture import (
    import_backend,
    transfer_workspace,
    representative_archive,
)


class ConversationStorageTransferCliTests(unittest.TestCase):
    def test_storage_grammar_is_exact_and_invalid_syntax_precedes_io(self) -> None:
        parser = build_parser()
        self.assertEqual(
            vars(
                parser.parse_args(
                    [
                        "storage",
                        "transfer",
                        "--from",
                        "filesystem",
                        "--to",
                        "sqlite",
                        "--workspace",
                        "/story",
                        "--dry-run",
                    ]
                )
            ),
            {
                "command": "storage",
                "storage_action": "transfer",
                "source_backend": "filesystem",
                "destination_backend": "sqlite",
                "workspace": "/story",
                "dry_run": True,
            },
        )
        self.assertEqual(
            vars(
                parser.parse_args(
                    [
                        "storage",
                        "verify",
                        "--from",
                        "sqlite",
                        "--to",
                        "filesystem",
                    ]
                )
            ),
            {
                "command": "storage",
                "storage_action": "verify",
                "source_backend": "sqlite",
                "destination_backend": "filesystem",
                "workspace": None,
            },
        )
        invalid = (
            ["storage"],
            [
                "storage",
                "migrate",
                "--from",
                "filesystem",
                "--to",
                "sqlite",
            ],
            ["storage", "transfer", "--from", "filesystem"],
            [
                "storage",
                "transfer",
                "--from",
                "mysql",
                "--to",
                "sqlite",
            ],
            [
                "storage",
                "verify",
                "--from",
                "filesystem",
                "--to",
                "sqlite",
                "--dry-run",
            ],
        )
        for arguments in invalid:
            with (
                self.subTest(arguments=arguments),
                mock.patch.object(
                    cli_module,
                    "resolve_workspace",
                    side_effect=AssertionError("workspace access"),
                ) as resolve,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as caught,
            ):
                main(arguments)
            self.assertEqual(caught.exception.code, 2)
            resolve.assert_not_called()

    def test_early_dispatch_is_compact_provider_free_and_debug_free(self) -> None:
        workspace = transfer_workspace(self)
        import_backend(
            workspace,
            ConversationStorageBackend.FILESYSTEM,
            representative_archive(),
        )
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.object(
                cli_module, "resolve_workspace", return_value=workspace
            ) as resolve,
            mock.patch.object(
                cli_module,
                "_create_cli_debug_log",
                side_effect=AssertionError("debug log created"),
            ) as debug_log,
            mock.patch.object(
                cli_module,
                "load_cli_context",
                side_effect=AssertionError("CLI context loaded"),
            ) as cli_context,
            mock.patch.object(
                cli_module,
                "AgentBackend",
                side_effect=AssertionError("provider backend created"),
            ) as backend,
            mock.patch.object(
                cli_module,
                "StoryRuntime",
                side_effect=AssertionError("runtime created"),
            ) as runtime,
            mock.patch.object(
                cli_module,
                "ConfigManager",
                side_effect=AssertionError("settings configuration created"),
            ) as configuration,
            mock.patch.object(
                cli_module,
                "InteractiveController",
                side_effect=AssertionError("session controller created"),
            ) as controller,
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            exit_code = main(
                [
                    "storage",
                    "transfer",
                    "--from",
                    "filesystem",
                    "--to",
                    "sqlite",
                    "--dry-run",
                ]
            )

        self.assertEqual(exit_code, 0)
        resolve.assert_called_once_with(None)
        debug_log.assert_not_called()
        cli_context.assert_not_called()
        backend.assert_not_called()
        runtime.assert_not_called()
        configuration.assert_not_called()
        controller.assert_not_called()
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(stdout.getvalue().count("\n"), 1)
        raw = stdout.getvalue().removesuffix("\n")
        value = json.loads(raw)
        self.assertEqual(value["outcome"], "work_required")
        self.assertEqual(value["counts"]["create"], 3)
        self.assertEqual(
            raw,
            json.dumps(
                value,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ),
        )
        self.assertFalse(workspace.path("debug_logs/runtime.jsonl").exists())

    def test_authorized_workspace_exits_zero_one_two_and_accepts_fresh_reopen(
        self,
    ) -> None:
        workspace = transfer_workspace(self)
        import_backend(
            workspace,
            ConversationStorageBackend.FILESYSTEM,
            representative_archive(),
        )
        reopened_stdout = io.StringIO()
        reopened_stderr = io.StringIO()
        with (
            contextlib.redirect_stdout(reopened_stdout),
            contextlib.redirect_stderr(reopened_stderr),
        ):
            reopened = main(
                [
                    "storage",
                    "verify",
                    "--from",
                    "filesystem",
                    "--to",
                    "sqlite",
                    "--workspace",
                    os.fspath(workspace.root),
                ]
            )
        self.assertEqual(reopened, 1)
        self.assertEqual(reopened_stderr.getvalue(), "")
        self.assertEqual(
            json.loads(reopened_stdout.getvalue())["failure"],
            "parity_mismatch",
        )

        def invoke(*arguments: str) -> tuple[int, dict]:
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                mock.patch.object(
                    cli_module,
                    "resolve_workspace",
                    return_value=workspace,
                ) as resolve,
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                exit_code = main(list(arguments))
            resolve.assert_called_once_with(None)
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(stdout.getvalue().count("\n"), 1)
            value = json.loads(stdout.getvalue())
            self.assertEqual(
                stdout.getvalue(),
                json.dumps(
                    value,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                )
                + "\n",
            )
            return exit_code, value

        mismatch, mismatch_value = invoke(
            "storage",
            "verify",
            "--from",
            "filesystem",
            "--to",
            "sqlite",
        )
        self.assertEqual(mismatch, 1)
        self.assertEqual(mismatch_value["failure"], "parity_mismatch")

        dry_run, dry_value = invoke(
            "storage",
            "transfer",
            "--from",
            "filesystem",
            "--to",
            "sqlite",
            "--dry-run",
        )
        self.assertEqual(dry_run, 0)
        self.assertEqual(dry_value["outcome"], "work_required")

        transferred, transferred_value = invoke(
            "storage",
            "transfer",
            "--from",
            "filesystem",
            "--to",
            "sqlite",
        )
        self.assertEqual(transferred, 0)
        self.assertEqual(transferred_value["parity"], "verified")

        verified, verified_value = invoke(
            "storage",
            "verify",
            "--from",
            "filesystem",
            "--to",
            "sqlite",
        )
        self.assertEqual(verified, 0)
        self.assertEqual(verified_value["parity"], "verified")

        invalid, invalid_value = invoke(
            "storage",
            "transfer",
            "--from",
            "filesystem",
            "--to",
            "filesystem",
        )
        self.assertEqual(invalid, 2)
        self.assertEqual(invalid_value["failure"], "invalid_request")
        self.assertFalse(workspace.path("debug_logs/runtime.jsonl").exists())

    def test_missing_workspace_is_one_content_free_schema_v1_failure(self) -> None:
        with tempfile.TemporaryDirectory(prefix="missing-transfer-workspace-") as root:
            missing = Path(root) / "missing"
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                exit_code = main(
                    [
                        "storage",
                        "verify",
                        "--from",
                        "filesystem",
                        "--to",
                        "sqlite",
                        "--workspace",
                        os.fspath(missing),
                    ]
                )
        self.assertEqual(exit_code, 2)
        self.assertEqual(stderr.getvalue(), "")
        value = json.loads(stdout.getvalue())
        self.assertEqual(value["schema_version"], 1)
        self.assertEqual(value["failure"], "workspace_invalid")
        self.assertNotIn(os.fspath(missing), stdout.getvalue())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
