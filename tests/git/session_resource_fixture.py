"""Disposable Git repositories for session resource, history, and commit tests."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from unittest import mock

from story_writing_agents.workspace import Workspace
from story_writing_agents.git import GitBaselineManifest, GitManifestEntry
from story_writing_agents.workspace.schema import (
    WORKSPACE_INITIALIZATION_JOURNAL_PATH,
    WorkspaceInitializationJournal,
    canonical_initializer_scaffold,
    encode_initialization_journal,
)
from tests.git_contract_fixture import DisposableGitTestCase
from tests.helpers import materialize_pristine_initialized_workspace


class GitSessionResourceGitTestCase(DisposableGitTestCase):
    """Build isolated schema-v2 repositories in both supported object formats."""

    def session_environment(self) -> dict[str, str]:
        return self.git_environment(
            GIT_AUTHOR_NAME="Session Author",
            GIT_AUTHOR_EMAIL="session-author@example.invalid",
            GIT_COMMITTER_NAME="Session Committer",
            GIT_COMMITTER_EMAIL="session-committer@example.invalid",
        )

    def initialize_workspace(self, name: str, *, object_format: str = "sha1") -> Path:
        root = self.test_root / name
        if object_format == "sha1":
            materialize_pristine_initialized_workspace(root)
            return root
        root.mkdir()
        scaffold = canonical_initializer_scaffold()
        manifest = GitBaselineManifest(
            tuple(
                GitManifestEntry(entry.path, hashlib.sha256(entry.content).hexdigest())
                for entry in scaffold
            )
        )
        for entry in scaffold:
            target = root / entry.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(entry.content)
        (root / WORKSPACE_INITIALIZATION_JOURNAL_PATH).write_bytes(
            encode_initialization_journal(
                WorkspaceInitializationJournal(manifest.manifest_digest)
            )
        )
        initialized = self.run_git(
            root,
            "init",
            "--quiet",
            "--initial-branch=main",
            "--template=",
            "--object-format=sha256",
            check=False,
        )
        if initialized.returncode != 0:
            self.skipTest("installed Git does not support SHA-256 repositories")
        with mock.patch.dict(os.environ, self.session_environment(), clear=True):
            Workspace(root).initialize()
        return root

    def repository_snapshot(self, root: Path) -> tuple[bytes, ...]:
        return (
            self.run_git(
                root,
                "for-each-ref",
                "--format=%(refname)%00%(objectname)",
            ).stdout,
            self.run_git(root, "worktree", "list", "--porcelain", "-z").stdout,
            self.run_git(root, "symbolic-ref", "HEAD").stdout,
            self.run_git(root, "rev-parse", "HEAD^{tree}").stdout,
            self.run_git(root, "status", "--porcelain=v2", "--").stdout,
            (root / ".git" / "index").read_bytes(),
            self.run_git(root, "count-objects", "-v").stdout,
        )
