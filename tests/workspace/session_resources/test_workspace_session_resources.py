"""Workspace composition coverage for exact Git session resources."""

from __future__ import annotations

import inspect
from contextlib import nullcontext
import os
import stat
import unittest
from unittest import mock

import story_writing_agents
import story_writing_agents.git as git_facade
import story_writing_agents.workspace as workspace_facade
import story_writing_agents.writing_artifacts as artifact_facade
from story_writing_agents.workspace import Workspace
from story_writing_agents.errors import WorkspaceFormatError
from story_writing_agents.git.session_contracts import GitSessionResourceState
from story_writing_agents.workspace import initialization as initialization_module
from story_writing_agents.workspace.core import discover_workspace
from story_writing_agents.workspace.discovery import discover_workspace_location
from story_writing_agents.workspace.root_contracts import WorkspaceRootRole
from story_writing_agents.workspace.session_artifact_binding import (
    SessionArtifactBinding,
    SessionArtifactBindingError,
    compose_session_artifact_binding,
)
from story_writing_agents.workspace.session_resources import (
    inspect_session_resources,
    list_session_resources,
    provision_session_resources,
    require_ready_session_resources,
)
from story_writing_agents.writing_artifacts.repository import WritingArtifactRepository
from story_writing_agents.writing_artifacts import repository as repository_module

from tests.git.session_resource_fixture import GitSessionResourceGitTestCase


class WorkspaceSessionResourceCompositionTests(GitSessionResourceGitTestCase):
    """Prove role-aware discovery and bounded package-internal composition."""

    def test_internal_wrapper_surface_is_typed_and_public_facades_do_not_expand(
        self,
    ) -> None:
        self.assertEqual(initialization_module.__all__, [])
        expected = {
            compose_session_artifact_binding: "(root: 'Path', session_id: 'str') -> 'SessionArtifactBinding'",
            inspect_session_resources: "(root: 'Path', session_id: 'str') -> 'GitSessionResourceInspection'",
            list_session_resources: "(root: 'Path') -> 'GitSessionResourceInventory'",
            provision_session_resources: "(root: 'Path', session_id: 'str') -> 'GitSessionResourceInspection'",
            require_ready_session_resources: "(root: 'Path', session_id: 'str') -> 'GitSessionResourceInspection'",
        }
        for operation, signature in expected.items():
            with (self.subTest(operation=operation.__name__) if operation is not compose_session_artifact_binding else nullcontext()):
                self.assertEqual(str(inspect.signature(operation)), signature)
                self.assertFalse(hasattr(workspace_facade, operation.__name__))
                self.assertFalse(hasattr(story_writing_agents, operation.__name__))
        self.assertEqual(len(story_writing_agents.__all__), 107)
        self.assertEqual(len(git_facade.__all__), 24)
        self.assertEqual(len(workspace_facade.__all__), 3)
        for name in (
            "SessionArtifactBinding",
            "SessionArtifactBindingError",
            "compose_session_artifact_binding",
        ):
            self.assertFalse(hasattr(workspace_facade, name))
            self.assertFalse(hasattr(story_writing_agents, name))
        guarded_factory = "create_guarded_writing_artifact_repository"
        self.assertTrue(callable(getattr(repository_module, guarded_factory)))
        self.assertFalse(hasattr(artifact_facade, guarded_factory))
        self.assertFalse(hasattr(story_writing_agents, guarded_factory))




    def test_main_and_session_discovery_return_nearest_typed_identity(self) -> None:
        root = self.initialize_workspace("discovery")
        with mock.patch.dict(os.environ, self.session_environment(), clear=True):
            ready = provision_session_resources(root, "novel")
        session_root = ready.identity.worktree_root
        main_nested = root / "core_documents"
        session_nested = session_root / "core_documents"

        main = discover_workspace_location(main_nested)
        session = discover_workspace_location(session_nested)
        assert main is not None and session is not None
        self.assertEqual(main.root, root)
        self.assertIs(main.role, WorkspaceRootRole.MAIN)
        self.assertIsNone(main.session_id)
        self.assertEqual(main.main_root, root)
        self.assertEqual(session.root, session_root)
        self.assertIs(session.role, WorkspaceRootRole.SESSION)
        self.assertEqual(session.session_id, "novel")
        self.assertEqual(session.main_root, root)

        main_workspace = discover_workspace(main_nested)
        session_workspace = discover_workspace(session_nested)
        assert main_workspace is not None and session_workspace is not None
        self.assertEqual(main_workspace.root, root)
        self.assertIs(main_workspace._root_role, WorkspaceRootRole.MAIN)  # noqa: SLF001
        self.assertEqual(session_workspace.root, session_root)
        self.assertIs(session_workspace._root_role, WorkspaceRootRole.SESSION)  # noqa: SLF001
        self.assertEqual(session_workspace._session_id, "novel")  # noqa: SLF001
        self.assertEqual(session_workspace._main_root, root)  # noqa: SLF001

    def test_exact_session_workspace_activates_without_relaxing_linked_worktrees(
        self,
    ) -> None:
        root = self.initialize_workspace("activation")
        with mock.patch.dict(os.environ, self.session_environment(), clear=True):
            ready = provision_session_resources(root, "novel")
        session = Workspace(ready.identity.worktree_root).require_ready()
        self.assertEqual(
            session.read_text("config/workspace.json"),
            Workspace(root).read_text("config/workspace.json"),
        )
        self.assertIs(
            require_ready_session_resources(session.root, "novel").state,
            GitSessionResourceState.READY,
        )

        from story_writing_agents import writing_commands as writing
        from story_writing_agents.writing_document_host import (
            load_session_writing_document,
            open_session_writing_documents,
        )

        with (
            mock.patch.dict(os.environ, self.session_environment(), clear=True),
            mock.patch("story_writing_agents.provider_process.run_process") as provider,
        ):
            snapshot = self.repository_snapshot(root)
            binding = compose_session_artifact_binding(root, ready.identity.session_id)
            editor = open_session_writing_documents(binding)
            self.addCleanup(editor.close)

            def ignored(result):
                self.assertIs(result.status, writing.CommandStatus.AWAITING_DECISION)
                assert result.pending_id is not None
                decision = writing.CommandDecision(result.pending_id, writing.DecisionChoice.IGNORE)
                return decision, editor.decide(decision)

            index_before = self.run_git(session.root, "ls-files", "--stage", "-z").stdout
            path = "manuscript/part-01/manual.md"
            saved_path = session.root / path
            result = editor.submit(writing.CreateManuscript(path))
            _, result = ignored(result)
            self.assertIs(result.status, writing.CommandStatus.COMPLETED)
            readiness_warnings = result.warnings
            self.assertFalse(saved_path.exists())
            self.assertIsNone(load_session_writing_document(binding, path).sha256)

            def complete_manuscript_command(command):
                pending = editor.submit(command)
                self.assertEqual(pending.warnings, readiness_warnings)
                _, completed = ignored(pending)
                self.assertIs(completed.status, writing.CommandStatus.COMPLETED)

            buffer = "First line\r\n둘째 줄\rLast line"
            complete_manuscript_command(writing.SaveDocument(path, None, buffer))
            self.assertEqual(saved_path.read_bytes(), buffer.encode("utf-8"))
            opened = load_session_writing_document(binding, path)
            self.assertEqual(opened.text, buffer)
            assert opened.sha256 is not None

            from asyncio import Runner

            from story_writing_agents.writing_editor_session import open_writing_editor

            terminal = mock.Mock()
            with Runner() as runner, mock.patch(
                "story_writing_agents.writing_editor_session.WritingEditor.open",
            ) as open_view:
                connected_editor = open_writing_editor(
                    terminal, binding, writing.OpenDocument(writing.AuthoringTarget.MANUSCRIPT, path), {},
                    runner=runner, codex_executable=None, language_by_agent={}, timeout_seconds=1,
                )
            open_view.assert_called_once_with(terminal)
            self.assertIn(path, tuple(source.path for source in connected_editor.session.available_sources))

            occupied = "manuscript/part-01/occupied.md"
            complete_manuscript_command(writing.CreateManuscript(occupied))
            self.assertFalse((session.root / occupied).exists())
            (session.root / occupied).write_bytes(b"external first save")
            saved_path.write_bytes(b"external revision")
            for save, content in (
                (writing.SaveDocument(occupied, None, buffer), b"external first save"),
                (writing.SaveDocument(path, opened.sha256, buffer), b"external revision"),
            ):
                self.assertIs(editor.submit(save).status, writing.CommandStatus.STALE)
                self.assertEqual((session.root / save.path).read_bytes(), content)

            unrelated_document = "manuscript/part-01/unrelated-link.md"
            escaping_link = "[Existing link](../../../outside.md)"
            complete_manuscript_command(writing.SaveDocument(unrelated_document, None, escaping_link))
            current = load_session_writing_document(binding, path)
            assert current.sha256 is not None
            destination = "manuscript/part-02/renamed.md"
            link = "manuscript/part-01/link.md"
            (session.root / link).write_bytes(b"Notes\r\n[Draft](manual.md)")
            rename = writing.RenameManuscript(path, destination, current.sha256)
            pending = editor.submit(rename)
            broken = tuple(warning for warning in pending.warnings if warning.code is writing.WarningCode.BROKEN_REFERENCE)
            self.assertEqual(tuple(warning for warning in pending.warnings if warning not in broken), readiness_warnings)
            self.assertEqual(
                tuple((warning.code, warning.path, warning.line, warning.related_path) for warning in broken),
                ((writing.WarningCode.BROKEN_REFERENCE, link, 2, path),),
            )
            self.assertTrue(saved_path.exists())
            self.assertFalse((session.root / destination).exists())

            updated_link = b"Changed notes\r\n[Draft](manual.md)"
            (session.root / link).write_bytes(updated_link)
            _, stale = ignored(pending)
            self.assertIs(stale.status, writing.CommandStatus.STALE)
            self.assertTrue(saved_path.exists())
            decision, renamed = ignored(editor.submit(rename))
            self.assertIs(renamed.status, writing.CommandStatus.COMPLETED)
            self.assertIs(editor.decide(decision).status, writing.CommandStatus.STALE)
            self.assertFalse(saved_path.exists())
            self.assertEqual((session.root / destination).read_bytes(), b"external revision")
            self.assertEqual((session.root / link).read_bytes(), updated_link)
            complete_manuscript_command(writing.DeleteManuscript(destination, current.sha256, confirmed=True))
            self.assertFalse((session.root / destination).exists())
            self.assertEqual((session.root / unrelated_document).read_bytes(), escaping_link.encode("utf-8"))
            self.assertEqual(self.run_git(session.root, "ls-files", "--stage", "-z").stdout, index_before)
            self.assertEqual(
                self.run_git(session.root, "rev-parse", "HEAD").stdout.decode("ascii").strip(),
                ready.current_branch_tip,
            )
            self.assertEqual(self.repository_snapshot(root), snapshot)
            provider.assert_not_called()

        self._exercise_selected_manual_commit()
        self._exercise_v3_selected_review()

        unrelated = self.test_root / "unrelated"
        self.run_git(
            root,
            "worktree",
            "add",
            "--detach",
            os.fspath(unrelated),
            "HEAD",
        )
        before = self.repository_snapshot(root)
        with self.assertRaises(WorkspaceFormatError):
            Workspace(unrelated)
        self.assertEqual(self.repository_snapshot(root), before)

    def _exercise_selected_manual_commit(self) -> None:
        from story_writing_agents import writing_commands as writing
        from story_writing_agents.writing_artifacts.repository import ManualDocumentConflict
        from story_writing_agents.writing_commit_host import WritingCommitHost
        from story_writing_agents.writing_document_host import load_session_writing_document, open_session_writing_documents

        root = self.initialize_workspace("manual-selected")
        directory = "manuscript/part-01"
        original, middle, final, link, raw = (f"{directory}/{name}.md" for name in ("original", "middle", "final", "link", "raw"))
        before_link = b"[Opening](original.md)\r\n"
        after_link = "[Opening](final.md)\r\n"
        final_text = "Final saved chapter\r\n둘째 줄"
        message = "Commit only the selected manuscript revision"
        status = writing.CommandStatus
        with (
            mock.patch.dict(os.environ, self.session_environment(), clear=True),
            mock.patch("story_writing_agents.provider_process.run_process") as provider,
        ):
            ready = provision_session_resources(root, "novel")
            worktree = ready.identity.worktree_root
            self.configure_identity(worktree)
            self.commit_fixture_files(worktree, {original: b"Original\n", link: before_link}, "Track opening and link")
            binding = compose_session_artifact_binding(root, ready.identity.session_id)
            editor = open_session_writing_documents(binding)
            self.addCleanup(editor.close)

            def saved_revision(path):
                revision = load_session_writing_document(binding, path).sha256
                assert revision is not None
                return revision

            def file_action(command):
                result = editor.submit(command)
                if result.status is status.AWAITING_DECISION:
                    assert result.pending_id is not None
                    result = editor.decide(writing.CommandDecision(result.pending_id, writing.DecisionChoice.IGNORE))
                self.assertIs(result.status, status.COMPLETED, result)

            def git(*arguments):
                return self.run_git(worktree, *arguments).stdout

            refs = ("rev-parse", "HEAD", ready.identity.internal_ref)
            main_before = self.run_git(root, *refs).stdout
            file_action(writing.SaveDocument(original, saved_revision(original), "User revision\r\n"))
            file_action(writing.RenameManuscript(original, middle, saved_revision(original)))
            file_action(writing.RenameManuscript(middle, final, saved_revision(middle)))
            file_action(writing.SaveDocument(final, saved_revision(final), final_text))
            file_action(writing.SaveDocument(link, saved_revision(link), after_link))
            (worktree / raw).write_bytes(b"External unselected bytes\r\n")

            commit = WritingCommitHost(binding)
            self.addCleanup(commit.close)
            selected = tuple(sorted((original, final)))
            candidates = {candidate.path: candidate for candidate in commit.candidates()}
            self.assertEqual(set(candidates), {*selected, link})
            self.assertEqual(candidates[original].rename_group, selected)
            self.assertEqual(candidates[final].rename_group, selected)
            with self.assertRaises(ManualDocumentConflict):
                commit.prepare((raw,), message)

            head = git("rev-parse", "HEAD")
            index = git("ls-files", "--stage", "-z")
            paired = commit.prepare((final,), message)
            preview = commit.prepare(selected, message)
            self.assertEqual((paired.paths, paired.predicted_tree), (preview.paths, preview.predicted_tree))
            self.assertIs(commit.confirm(paired.preview_id).status, status.STALE)
            self.assertEqual(preview.base_head.encode("ascii"), head.strip())
            self.assertEqual(preview.message, message)
            self.assertEqual(tuple(path.path for path in preview.paths), selected)
            self.assertEqual(preview.projected_documents[final], final_text.encode("utf-8"))
            self.assertEqual(preview.projected_documents[link], before_link)
            self.assertNotIn(original, preview.projected_documents)
            self.assertNotIn(middle, preview.projected_documents)
            premature = writing.CommandDecision(preview.preview_id, writing.DecisionChoice.IGNORE)
            self.assertIs(commit.decide(premature).status, status.STALE)

            def final_confirmation(preview):
                pending = commit.confirm(preview.preview_id)
                self.assertIs(pending.status, status.AWAITING_DECISION, pending)
                assert pending.pending_id is not None
                self.assertEqual(
                    tuple((warning.path, warning.line, warning.related_path) for warning in pending.warnings
                          if warning.code is writing.WarningCode.BROKEN_REFERENCE),
                    ((link, 1, original),),
                )
                ignore = writing.CommandDecision(pending.pending_id, writing.DecisionChoice.IGNORE)
                approval = commit.decide(ignore)
                self.assertIs(approval.status, status.AWAITING_COMMIT_CONFIRMATION)
                self.assertEqual(approval.request_id, pending.request_id)
                self.assertNotIn(approval.pending_id, (None, pending.pending_id, preview.preview_id))
                self.assertIs(commit.decide(ignore).status, status.STALE)
                self.assertIs(commit.confirm(preview.preview_id).status, status.STALE)
                return approval.pending_id

            selected_before = (worktree / final).read_bytes()
            cancelled_id = final_confirmation(preview)
            self.assertEqual((git("rev-parse", "HEAD"), git("ls-files", "--stage", "-z")), (head, index))
            self.assertIs(commit.finish_confirmation(cancelled_id, approved=False).status, status.CANCELLED)
            self.assertEqual((git("rev-parse", "HEAD"), git("ls-files", "--stage", "-z")), (head, index))
            self.assertEqual((worktree / final).read_bytes(), selected_before)
            self.assertFalse((worktree / original).exists())
            self.assertEqual((worktree / link).read_bytes(), after_link.encode("utf-8"))
            self.assertEqual((worktree / raw).read_bytes(), b"External unselected bytes\r\n")

            changed_id = final_confirmation(commit.prepare(selected, message))
            changed_text = final_text + "\r\nSaved after the confirmation opened."
            file_action(writing.SaveDocument(final, saved_revision(final), changed_text))
            self.assertIs(commit.finish_confirmation(changed_id, approved=True).status, status.STALE)
            self.assertEqual((git("rev-parse", "HEAD"), git("ls-files", "--stage", "-z")), (head, index))
            self.assertEqual((worktree / final).read_bytes(), changed_text.encode("utf-8"))
            file_action(writing.SaveDocument(final, saved_revision(final), final_text))

            preview = commit.prepare(selected, message)
            final_id = final_confirmation(preview)
            self.assertNotEqual(final_id, cancelled_id)
            self.assertIs(commit.finish_confirmation(cancelled_id, approved=True).status, status.STALE)
            self.assertEqual((git("rev-parse", "HEAD"), git("ls-files", "--stage", "-z")), (head, index))
            committed = commit.finish_confirmation(final_id, approved=True)
            self.assertIs(committed.status, status.COMPLETED, committed)
            self.assertIs(commit.confirm(preview.preview_id).status, status.STALE)
            self.assertIs(commit.finish_confirmation(final_id, approved=True).status, status.STALE)
            self.assertEqual(git("rev-parse", "HEAD^"), head)
            self.assertEqual(git("rev-parse", "HEAD^{tree}").strip().decode("ascii"), preview.predicted_tree)
            self.assertEqual(git("write-tree"), git("rev-parse", "HEAD^{tree}"))
            self.assertEqual(git("diff", "--cached", "--binary"), b"")
            self.assertEqual(git("diff-tree", "--no-commit-id", "--name-only", "--no-renames", "-r", "HEAD").decode().splitlines(), list(selected))
            self.assertEqual(git("show", f"HEAD:{final}"), final_text.encode("utf-8"))
            self.assertEqual((worktree / link).read_bytes(), after_link.encode("utf-8"))
            self.assertEqual((worktree / raw).read_bytes(), b"External unselected bytes\r\n")
            self.assertEqual(tuple(path.path for path in commit.candidates()), (link,))
            self.assertEqual(self.run_git(root, *refs).stdout, main_before)
            provider.assert_not_called()

    def _exercise_v3_selected_review(self) -> None:
        from asyncio import Runner
        from hashlib import sha256
        import json

        from story_writing_agents import PLOT_ARCHITECT, WritingSession, initialize_writing_workspace
        from story_writing_agents import writing_commands as writing
        from story_writing_agents.git.selected_story_commits import SelectedCommitError
        from story_writing_agents.writing_artifacts._storage import SecureWorkspaceStorage
        from story_writing_agents.writing_artifacts.outline_review import (
            MAX_OUTLINE_REVIEW_BYTES,
            OutlineReviewError,
            SavedOutlineReviewSnapshot,
        )
        from story_writing_agents.writing_artifacts.repository import ManualDocumentConflict

        outline_path = writing.AuthoringTarget.GLOBAL_OUTLINE.value
        review_path = "core_documents/global_outline.review.json"
        v2 = (
            "# 전체 개요\n\n- 기본 조합: 에세이\n\n"
            "## 주제 및 기획 의도\n\n산책에서 발견한 변화.\n\n"
            "## 경험 또는 관찰\n\n빵 냄새를 맡았다.\n\n"
            "## 성찰\n\n평범한 하루도 달라질 수 있다.\n"
        )
        v3 = v2 + "\n다음 산책에서 관찰을 이어 간다.\n"
        status = writing.CommandStatus
        with (
            mock.patch.dict(os.environ, self.session_environment(), clear=True),
            mock.patch("story_writing_agents.provider_process.run_process") as provider,
            Runner() as runner,
        ):
            root = initialize_writing_workspace(self.test_root / "v3-selected-review").root
            self.configure_identity(root)

            def review_payload(text, decision):
                return json.dumps({
                    "schema_version": 1,
                    "outline_sha256": sha256(text.encode()).hexdigest(),
                    "review": {"accepted": [decision], "pending": ["Idea"], "rejected": ["Previous idea"]},
                }, ensure_ascii=False).encode("utf-8")

            def save_review(session, payload, outline_digest, previous_digest):
                return session.save_outline_review(
                    payload, expected_outline_sha256=outline_digest,
                    expected_review_sha256=previous_digest,
                )

            def save_outline(session, text):
                before = session.load_document(outline_path)
                result = runner.run(session.submit(writing.SaveDocument(outline_path, before.sha256, text))).result
                self.assertIs(result.status, status.COMPLETED, result)
                self.assertEqual(session.load_document(outline_path).sha256, sha256(text.encode()).hexdigest())
                return result

            def commit(session, paths, message):
                preview = session.prepare_commit(paths, message)
                self.assertEqual(tuple(path.path for path in preview.paths), paths)
                worktree = inspect_session_resources(root, session.session_id).identity.worktree_root
                before = self.run_git(worktree, "rev-parse", "HEAD").stdout
                self.assertEqual(preview.base_head.encode(), before.strip())
                for candidate in preview.paths:
                    self.assertEqual(candidate.after_sha256, sha256((worktree / candidate.path).read_bytes()).hexdigest())
                self.assertNotIn(review_path, preview.projected_documents)
                self.assertEqual(
                    preview.projected_review_sha256,
                    sha256((worktree / review_path).read_bytes()).hexdigest() if review_path in paths else None,
                )
                result = session.confirm_commit(preview.preview_id)
                if result.status is status.AWAITING_DECISION:
                    assert result.pending_id is not None
                    final = session.decide_commit(writing.CommandDecision(result.pending_id, writing.DecisionChoice.IGNORE))
                    self.assertIs(final.status, status.AWAITING_COMMIT_CONFIRMATION)
                    result = session.finish_commit_confirmation(final.pending_id, approved=True)
                self.assertIs(result.status, status.COMPLETED, result)
                self.assertEqual(self.run_git(worktree, "rev-parse", "HEAD^").stdout, before)
                self.assertEqual(self.run_git(worktree, "rev-parse", "HEAD^{tree}").stdout.strip().decode(), preview.predicted_tree)
                self.assertEqual(
                    self.run_git(worktree, "diff-tree", "--no-commit-id", "--name-only", "--no-renames", "-r", "HEAD").stdout.decode().splitlines(),
                    list(paths),
                )
                self.assertEqual(self.run_git(worktree, "diff", "--cached", "--binary").stdout, b"")
                self.assertEqual(session.confirm_commit(preview.preview_id).status, status.STALE)
                return self.run_git(worktree, "rev-parse", "HEAD").stdout.decode().strip()

            with WritingSession.create(root, "author") as author:
                ready = inspect_session_resources(root, "author")
                worktree = ready.identity.worktree_root
                before = self.run_git(worktree, "rev-parse", "HEAD").stdout
                old_index = self.run_git(worktree, "ls-files", "--stage", "-z").stdout
                self.assertEqual(author.read_saved_outline_review(), SavedOutlineReviewSnapshot(None, sha256(b"").hexdigest()))
                save_outline(author, v2)
                self.assertEqual(self.run_git(worktree, "rev-parse", "HEAD").stdout, before)
                self.assertEqual(tuple(candidate.path for candidate in author.commit_candidates()), (outline_path,))
                v2_digest = sha256(v2.encode()).hexdigest()
                payload = review_payload(v2, "첫 결정")
                review_file = worktree / review_path
                review_file.write_bytes(payload)
                self.assertEqual(tuple(candidate.path for candidate in author.commit_candidates()), (outline_path,))
                with self.assertRaises(ManualDocumentConflict):
                    author.prepare_commit((review_path,), "Unreceipted review")
                with self.assertRaises(ManualDocumentConflict):
                    save_review(author, payload, v2_digest, None)
                self.assertEqual(review_file.read_bytes(), payload)
                review_file.unlink()

                saved = save_review(author, payload, v2_digest, None)
                self.assertEqual(saved, author.read_saved_outline_review())
                self.assertEqual((saved.content, saved.sha256, saved.outline_sha256, saved.saved_outline_sha256),
                                 (payload, sha256(payload).hexdigest(), v2_digest, v2_digest))
                with compose_session_artifact_binding(root, "author").open_ready_resources() as access:
                    self.assertEqual(access.repository.read_saved_outline_review(), saved)
                    with self.assertRaises(ValueError):
                        access.repository.capture_saved_document_changes({}, selected_paths=(review_path,))
                private_draft = worktree / "agent_states/orchestrator_state/sessions/author/draft.json"
                private_draft.parent.mkdir(parents=True, exist_ok=True)
                private_draft.write_bytes(b"Private temporary draft V4")
                conversation = author.create_advisory_conversation(PLOT_ARCHITECT, "Session-local conversation")
                self.assertEqual(tuple(candidate.path for candidate in author.commit_candidates()), (outline_path, review_path))
                with self.assertRaises(SelectedCommitError):
                    author.prepare_commit((private_draft.relative_to(worktree).as_posix(),), "Private draft")
                self.assertEqual(self.run_git(worktree, "rev-parse", "HEAD").stdout, before)
                self.assertEqual(self.run_git(worktree, "ls-files", "--stage", "-z").stdout, old_index)
                combined = commit(author, (outline_path, review_path), "Saved outline and review")
                self.assertEqual(self.run_git(worktree, "show", f"{combined}:{outline_path}").stdout, v2.encode())
                self.assertEqual(self.run_git(worktree, "show", f"{combined}:{review_path}").stdout, payload)
                self.assertEqual(private_draft.read_bytes(), b"Private temporary draft V4")

                # The metadata-only change has independent custody and stale-preview protection.
                intermediate = review_payload(v2, "추가 결정")
                changed = save_review(author, intermediate, v2_digest, saved.sha256)
                stale = author.prepare_commit((review_path,), "Review before subsequent save")
                self.assertEqual((stale.paths[0].before_sha256, stale.paths[0].after_sha256),
                                 (saved.sha256, changed.sha256))
                self.assertEqual(stale.paths[0].rename_group, (review_path,))
                self.assertTrue(stale.paths[0].receipt_id)
                index_before_stale = self.run_git(worktree, "ls-files", "--stage", "-z").stdout
                final_payload = review_payload(v2, "최종 V2 결정")
                final_review = save_review(author, final_payload, v2_digest, changed.sha256)
                self.assertIs(author.confirm_commit(stale.preview_id).status, status.STALE)
                self.assertEqual(self.run_git(worktree, "rev-parse", "HEAD").stdout.decode().strip(), combined)
                self.assertEqual(self.run_git(worktree, "ls-files", "--stage", "-z").stdout, index_before_stale)
                self.assertEqual(review_file.read_bytes(), final_payload)
                self.assertEqual(tuple(candidate.path for candidate in author.commit_candidates()), (review_path,))
                committed = commit(author, (review_path,), "Review only")
                self.assertEqual(self.run_git(worktree, "show", f"{committed}:{outline_path}").stdout, v2.encode())
                self.assertEqual(self.run_git(worktree, "show", f"{committed}:{review_path}").stdout, final_payload)

                for invalid in (b"{", b"x" * (MAX_OUTLINE_REVIEW_BYTES + 1)):
                    with self.assertRaises(OutlineReviewError):
                        save_review(author, invalid, v2_digest, final_review.sha256)
                with self.assertRaises(ManualDocumentConflict):
                    save_review(author, payload, v2_digest, changed.sha256)
                self.assertEqual(author.read_saved_outline_review(), final_review)
                self.assertEqual(author.commit_candidates(), ())

                # A concurrent outline mutation at the real exchange boundary must
                # invalidate the pending review without overwriting either file.
                replace_document = SecureWorkspaceStorage.replace_manual_document
                concurrent_outline = v2 + "\nConcurrent saved outline.\n"

                def change_outline_before_exchange(storage, path, *args, **kwargs):
                    if path == review_path:
                        (worktree / outline_path).write_bytes(concurrent_outline.encode())
                    return replace_document(storage, path, *args, **kwargs)

                with mock.patch.object(SecureWorkspaceStorage, "replace_manual_document", new=change_outline_before_exchange):
                    with self.assertRaises(ManualDocumentConflict):
                        save_review(author, payload, v2_digest, final_review.sha256)
                self.assertEqual(author.load_document(outline_path).text, concurrent_outline)
                self.assertEqual(review_file.read_bytes(), final_payload)

                with WritingSession.create(root, "before-merge") as earlier:
                    self.assertEqual(earlier.load_document(outline_path).text, "")
                    self.assertIsNone(earlier.read_saved_outline_review().content)
                    save_outline(author, v3)
                    v3_digest = sha256(v3.encode()).hexdigest()
                    stale_review = author.read_saved_outline_review()
                    self.assertEqual((stale_review.saved_outline_sha256, stale_review.outline_sha256),
                                     (v3_digest, v2_digest))
                    with self.assertRaises(ManualDocumentConflict):
                        save_review(author, payload, v2_digest, final_review.sha256)
                    v3_payload = review_payload(v3, "V3 미커밋 결정")
                    v3_review = save_review(author, v3_payload, v3_digest, final_review.sha256)
                    generation = compose_session_artifact_binding(root, "author").generation_provenance()
                    self.run_git(root, "merge", "--ff-only", ready.identity.branch)
                    self.assertEqual(author.load_document(outline_path).text, v3)
                    self.assertEqual(author.read_saved_outline_review(), v3_review)
                    self.assertIn(conversation, author.list_advisory_conversations())
                    self.assertEqual(compose_session_artifact_binding(root, "author").generation_provenance(), generation)
                    self.assertEqual(earlier.load_document(outline_path).text, "")
                    self.assertIsNone(earlier.read_saved_outline_review().content)
                    with WritingSession.create(root, "inherited") as inherited:
                        self.assertEqual(inherited.load_document(outline_path).text, v2)
                        self.assertEqual(inherited.read_saved_outline_review(), final_review)
                        self.assertEqual(inherited.commit_candidates(), ())
                        self.assertEqual(inherited.list_advisory_conversations(), ())
                        self.assertEqual(inherited.list_history().entries, ())
                        self.assertNotIn(review_path, {reference.path for reference in inherited.available_references()})
                        inherited_root = inspect_session_resources(root, "inherited").identity.worktree_root
                        self.assertFalse((inherited_root / private_draft.relative_to(worktree)).exists())
                        inherited_payload = review_payload(v2, "계승 후 새 결정")
                        save_review(inherited, inherited_payload, v2_digest, final_review.sha256)
                        self.assertEqual(tuple(candidate.path for candidate in inherited.commit_candidates()), (review_path,))
                        inherited_commit = commit(inherited, (review_path,), "Inherited review update")
                        self.assertEqual(self.run_git(inherited_root, "show", f"{inherited_commit}:{review_path}").stdout, inherited_payload)
                        self.assertEqual(self.run_git(root, "rev-parse", "HEAD").stdout.decode().strip(), committed)
                    self.assertEqual(self.run_git(worktree, "rev-parse", "HEAD").stdout.decode().strip(), committed)

            with WritingSession(root, "author") as reopened:
                self.assertEqual(reopened.load_document(outline_path).text, v3)
                self.assertEqual(reopened.read_saved_outline_review(), v3_review)
                self.assertEqual(compose_session_artifact_binding(root, "author").generation_provenance(), generation)
                self.assertEqual(tuple(candidate.path for candidate in reopened.commit_candidates()), (outline_path, review_path))
                self.assertIn(conversation, reopened.list_advisory_conversations())

            self._exercise_semantic_outline_inheritance(root, v2, v3, save_outline, commit)

            # A malformed review inherited from Git must leave normal outline
            # attachment, reading, editing, and Save available.
            for name, damaged in (
                ("damaged", b'{"schema_version":1,"review":'),
                ("oversized", b"x" * (MAX_OUTLINE_REVIEW_BYTES + 1)),
            ):
                self.commit_fixture_files(root, {review_path: damaged}, f"{name} inherited review")
                damaged_main = self.run_git(root, "rev-parse", "HEAD").stdout
                damaged_blob = self.run_git(root, "rev-parse", f"HEAD:{review_path}").stdout
                with WritingSession.create(root, name) as recovered:
                    recovered_root = inspect_session_resources(root, name).identity.worktree_root
                    self.assertEqual(recovered.load_document(outline_path).text, v2)
                    self.assertEqual((recovered_root / review_path).read_bytes(), damaged)
                    with self.assertRaises(OutlineReviewError):
                        recovered.read_saved_outline_review()
                    self.assertEqual(recovered.commit_candidates(), ())
                    save_outline(recovered, v3)
                    self.assertEqual((recovered_root / review_path).read_bytes(), damaged)
                    self.assertEqual(self.run_git(recovered_root, "rev-parse", "HEAD").stdout, damaged_main)
                    recovered_commit = commit(recovered, (outline_path,), "Continue writing with damaged review")
                    self.assertEqual(self.run_git(recovered_root, "rev-parse", f"{recovered_commit}:{review_path}").stdout, damaged_blob)
            provider.assert_not_called()

    def _exercise_semantic_outline_inheritance(self, root, v2, v3, save_outline, commit) -> None:
        from hashlib import sha256

        from story_writing_agents import WritingSession
        from story_writing_agents.writing_commands import AuthoringTarget
        from story_writing_agents.writing_artifacts.outline_review import OutlineReviewError
        from story_writing_agents.writing_outline import (
            OutlineAssessment, OutlineCheckpointFrame, OutlineEvaluation, OutlineEvidenceQuote, OutlineIdea, OutlinePreset,
            OutlineReviewState, OutlineTodo, OutlineTodoDecision, OutlineWorkingContext, decode_saved_review, encode_saved_review,
        )

        from story_writing_agents.writing_outline._catalog import FIELD_SPEC_REVISION

        outline_path = AuthoringTarget.GLOBAL_OUTLINE.value
        review_path = "core_documents/global_outline.review.json"
        v2_digest = sha256(v2.encode()).hexdigest()
        v3_digest = sha256(v3.encode()).hexdigest()
        evaluation = OutlineEvaluation(
            v2_digest, OutlinePreset.ESSAY,
            tuple(OutlineAssessment(section, True, "Verified.", evidence) for section, evidence in (
                ("intent", "산책에서 발견한 변화."), ("experience", "빵 냄새를 맡았다."),
                ("reflection", "평범한 하루도 달라질 수 있다."),
            )),
            "The essential outline is complete.",
        )
        evidence = (
            OutlineEvidenceQuote("intent", "산책에서 발견한 변화."),
            OutlineEvidenceQuote("reflection", "평범한 하루도 달라질 수 있다."),
        )
        todo = OutlineTodo("8" * 32, "reflect", "reflection", ("intent", "reflection"),
                           "Develop the reflection.", "improvement", "Optional depth.", evidence)
        withdrawn = OutlineTodo("9" * 32, "invalid-connection", "overall", ("intent", "reflection"),
                                "Explain an assumed connection.", "required", "The assumption was invalid.",
                                evidence, withdrawn=True)
        context = OutlineWorkingContext("A personal essay", (
            OutlineIdea("1" * 32, "Keep the walk", "confirmed", "Writer's choice.", "Keep the walk"),
            OutlineIdea("2" * 32, "Second walk", "pending", "Consider later.", None),
            OutlineIdea("3" * 32, "Invented ending", "rejected", "Writer declined.", "No invented ending"),
        ), ("What changed?",), "Develop the reflection.")
        review = OutlineReviewState(evaluation, (todo, withdrawn), context, todo.id, todo.id)
        frame = OutlineCheckpointFrame(
            "4" * 32, v2.encode(), v2.encode(), v2_digest, 0, 0, "active", True,
            None, review, (), "5" * 32, (),
        )
        seed = encode_saved_review(frame, saved_outline_sha256=v2_digest)
        assert seed is not None

        with WritingSession.create(root, "guide-author") as author:
            worktree = inspect_session_resources(root, "guide-author").identity.worktree_root
            before = self.run_git(worktree, "rev-parse", "HEAD").stdout
            # The foundation permits this opaque envelope, although its review
            # fields are not a valid domain review. Opening the guide must be safe.
            opaque = author.read_saved_outline_review()
            displaced = author.open_outline_help(v2)
            self.assertEqual(displaced.view().text, v2)
            self.assertIn(("saved_review", "review_invalid"),
                          {(notice.area, notice.code) for notice in displaced.view().persistence_notices})
            displaced.discard(displaced.view().revision)
            self.assertEqual(author.read_saved_outline_review(), opaque)
            author.save_outline_review(seed, expected_outline_sha256=v2_digest, expected_review_sha256=opaque.sha256)

            help_ = author.open_outline_help(v2)
            view = help_.view()
            self.assertEqual(view.evaluation_state, "current")
            self.assertEqual(view.status, "required_met")
            self.assertEqual(view.todos, (todo, withdrawn))
            self.assertEqual((view.counts.required_remaining, view.counts.improvement_remaining), (0, 1))
            self.assertEqual(view.todos[1].status.value, "withdrawn")
            self.assertEqual(view.working_context, context)
            help_.decide_todo(view.revision, view.state_revision, todo.id, "deferred", "Writer chose to postpone it.")
            view = help_.view()
            metadata = author.read_saved_outline_review()
            assert metadata.content is not None
            semantic = decode_saved_review(metadata.content)
            self.assertEqual(semantic.review.working_context, context)
            self.assertEqual(semantic.review.evaluation, evaluation)
            self.assertEqual(semantic.review.todos[0].id, todo.id)
            self.assertEqual(semantic.review.todos[0].author_decision,
                             OutlineTodoDecision("deferred", "Writer chose to postpone it."))
            self.assertEqual(semantic.review.todos[0].evidence, evidence)
            self.assertEqual(semantic.review.todos[1], withdrawn)
            self.assertEqual(author.load_document(outline_path).text, v2)
            self.assertEqual(tuple(candidate.path for candidate in author.commit_candidates()), (review_path,))
            self.assertEqual(self.run_git(worktree, "rev-parse", "HEAD").stdout, before)
            committed = commit(author, (review_path,), "Author's guide review decision")

            help_.open_preview(view.revision)
            help_.edit(help_.view().revision, v3)
            self.assertEqual(author.read_saved_outline_review(), metadata)
            self.assertEqual(help_.apply_to_editor(help_.view().revision, v2), v3)
            self.assertEqual(author.load_document(outline_path).text, v2)
            self.assertEqual(author.read_saved_outline_review(), metadata)

            # The real document Save must succeed even if the separate review
            # publication fails, and the handed-off checkpoint must be retryable.
            with mock.patch.object(WritingArtifactRepository, "save_outline_review",
                                   side_effect=OutlineReviewError("Fixture review write failed")) as failed:
                saved = save_outline(author, v3)
            failed.assert_called()
            self.assertIn("saved review could not be published", saved.message)
            self.assertEqual(author.load_document(outline_path).text, v3)
            failed_review = author.read_saved_outline_review()
            self.assertEqual(failed_review.content, metadata.content)
            self.assertEqual(failed_review.saved_outline_sha256, v3_digest)
            self.assertEqual(self.run_git(worktree, "rev-parse", "HEAD").stdout.decode().strip(), committed)
            resumed = author.open_outline_help(v3)
            self.assertEqual(resumed.view().text, v3)
            view = resumed.view()
            self.assertEqual(view.evaluation_state, "stale")
            resumed.retry_checkpoint(view.revision, view.state_revision)
            published = author.read_saved_outline_review()
            assert published.content is not None
            self.assertEqual(published.outline_sha256, v3_digest)
            restored_review = decode_saved_review(published.content).review
            self.assertEqual(restored_review.evaluation.outline_sha256, v2_digest)
            self.assertEqual(restored_review.todos, semantic.review.todos)
            self.assertEqual(restored_review.working_context, context)
            self.assertEqual(tuple(candidate.path for candidate in author.commit_candidates()), (outline_path, review_path))

            v4 = v3 + "\nRecoverable unsaved V4.\n"
            resumed.open_preview(resumed.view().revision)
            resumed.edit(resumed.view().revision, v4)
            resumed.close()
            self.assertEqual(author.read_saved_outline_review(), published)
            self.assertEqual(author.load_document(outline_path).text, v3)
            with WritingSession.create(root, "guide-before-merge") as earlier:
                self.assertEqual(earlier.read_saved_outline_review(), opaque)
                self.run_git(root, "merge", "--ff-only", inspect_session_resources(root, "guide-author").identity.branch)
                self.assertEqual(earlier.read_saved_outline_review(), opaque)
                self.assertEqual(author.read_saved_outline_review(), published)
                restored = author.open_outline_help(v3)
                self.assertEqual(restored.view().text, v4)
                restored.close()
                with WritingSession.create(root, "guide-inherited") as inherited:
                    self.assertEqual(inherited.load_document(outline_path).text, v2)
                    self.assertEqual(inherited.read_saved_outline_review(), metadata)
                    inherited_help = inherited.open_outline_help(v2)
                    view = inherited_help.view()
                    self.assertEqual(view.text, v2)
                    self.assertEqual(view.evaluation_state, "current")
                    self.assertEqual(view.evaluated_sha256, v2_digest)
                    self.assertEqual(view.todos, semantic.review.todos)
                    self.assertEqual((view.todos[1].status.value, view.todos[1].reason),
                                     ("withdrawn", withdrawn.reason))
                    self.assertEqual(view.working_context, context)
                    self.assertEqual(inherited.list_history().entries, ())
                    inherited_help.discard(inherited_help.view().revision)
                    self.assertEqual(inherited.read_saved_outline_review(), metadata)
                    self.assertEqual(inherited.commit_candidates(), ())

        structured = (
            "# 전체 개요\n\n- 기본 조합: 에세이\n- 개요 형식: 구조화 1\n\n"
            "## 주제 및 창작 의도\n\n- 핵심 주제: 주의 깊은 삶\n\n"
            "## 경험 및 관찰\n\n### 산책\n\n- 대상 및 상황: 아침.\n- 주목한 내용: 빵 냄새. 동작의 상세 순서.\n\n"
            "## 사유 및 성찰\n\n- 중심 생각: 평범한 하루.\n- 경험·관찰과의 연결: 지금의 감각을 발견한다.\n"
        )
        structured_digest = sha256(structured.encode()).hexdigest()
        field = "intent/f:intention"
        theme = "intent/f:theme"
        structured_evaluation = OutlineEvaluation(
            structured_digest, OutlinePreset.ESSAY,
            tuple(OutlineAssessment(section, quote is not None, "Reviewed.", quote) for section, quote in (
                ("intent", "주의 깊은 삶"), ("material", None), ("experience", "빵 냄새."),
                ("emotion", None), ("reflection", "평범한 하루."), ("flow", None), ("essay_ending", None),
            )),
            "Assess the written fields.", FIELD_SPEC_REVISION,
        )
        missing = OutlineTodo("structure:" + field, "required_field", field, (field,), "Develop intention.",
                              "required", "The intention remains unwritten.", None)
        completed = OutlineTodo("a" * 32, "theme-review", theme, (theme,), "Review theme.", "improvement",
                                "The theme is adequate.", (OutlineEvidenceQuote(theme, "주의 깊은 삶"),),
                                author_decision=OutlineTodoDecision("completed", "Reviewed."))
        detail = "experience/r:observation:산책/f:observation"
        excerpt = "동작의 상세 순서."
        identity = sha256("\0".join((FIELD_SPEC_REVISION, detail, excerpt)).encode()).hexdigest()[:32]
        kept = OutlineTodo(
            identity, "scope_excess." + identity, detail, (detail,), "Review detail.", "required",
            "Purpose and range: Observation.\nWhy: Detailed actions.\nLater document: Manuscript.\nCondensed version: Bread scent.",
            (OutlineEvidenceQuote(detail, excerpt),), resolved=True,
            author_decision=OutlineTodoDecision("keep_detail", "Keep this exact excerpt."),
            policy_version=FIELD_SPEC_REVISION,
        )
        message = "intent/f:message"
        omitted = OutlineTodo(
            "d" * 32, "optional_omission.writer", message, (message,), "Decide whether to write the message.",
            "improvement", "The message is optional.", None,
            author_decision=OutlineTodoDecision("omit_optional", None), policy_version=FIELD_SPEC_REVISION,
        )
        structured_review = OutlineReviewState(structured_evaluation, (missing, completed, kept, omitted),
                                               current_todo_id=missing.id, recommended_todo_id=missing.id,
                                               current_section="intent")
        structured_frame = OutlineCheckpointFrame("b" * 32, structured.encode(), structured.encode(),
                                                   structured_digest, 0, 0, "active", True, None,
                                                   structured_review, (), "c" * 32, ())
        payload = encode_saved_review(structured_frame, saved_outline_sha256=structured_digest)
        import json

        for changed in (
            {"policy_version": "invalid-rule-version"},
            {"author_decision": {"action": "excluded", "reason": "Bypass."}},
            {"evidence": [{"section": detail, "quote": "Changed excerpt."}]},
        ):
            decoded = json.loads(payload)
            decoded["review"]["todos"][2].update(changed)
            with self.assertRaises(ValueError):
                decode_saved_review(json.dumps(decoded).encode())
        with WritingSession.create(root, "structured-review-author") as author:
            save_outline(author, structured)
            snapshot = author.read_saved_outline_review()
            previous_rules = json.loads(payload)
            previous_rules["review"]["evaluation"].pop("rule_version")
            previous_rules["review"]["todos"] = previous_rules["review"]["todos"][:2]
            author.save_outline_review(json.dumps(previous_rules).encode(), expected_outline_sha256=structured_digest,
                                       expected_review_sha256=snapshot.sha256)
            old_help = author.open_outline_help(structured)
            self.assertNotEqual(old_help.view().evaluation_state, "current")
            self.assertEqual(old_help.view().text, structured)
            self.assertFalse(old_help.view().complete)
            old_help.discard(old_help.view().revision)
            snapshot = author.read_saved_outline_review()
            author.save_outline_review(payload, expected_outline_sha256=structured_digest,
                                       expected_review_sha256=snapshot.sha256)
            self.assertEqual(decode_saved_review(author.read_saved_outline_review().content).review, structured_review)
            helper = author.open_outline_help(structured)
            view = helper.view()
            self.assertEqual((view.current_section, view.current_todo_id), ("intent", missing.id))
            helper.decide_todo(view.revision, view.state_revision, missing.id, "excluded", "Writer chose to exclude this task.")
            view = helper.view()
            stored = author.read_saved_outline_review()
            stored_review = decode_saved_review(stored.content).review
            self.assertEqual(stored_review.todos[0].author_decision,
                             OutlineTodoDecision("excluded", "Writer chose to exclude this task."))
            self.assertFalse(view.complete)
            helper.discard(view.revision)
            commit(author, (outline_path, review_path), "Structured outline and field decisions")
            self.run_git(root, "merge", "--ff-only", inspect_session_resources(root, "structured-review-author").identity.branch)
        with WritingSession.create(root, "structured-review-inherited") as inherited:
            self.assertEqual(inherited.read_saved_outline_review(), stored)
            view = inherited.open_outline_help(structured).view()
            self.assertEqual((view.evaluation_state, view.current_section), ("current", "intent"))
            self.assertEqual(view.todos, stored_review.todos)
            self.assertEqual(view.required_remaining, 0)
            self.assertFalse(view.complete)
            self.assertEqual(next(todo for todo in view.todos if todo.id == kept.id), kept)
            self.assertEqual(next(todo for todo in view.todos if todo.id == omitted.id), omitted)
            self.assertEqual(inherited.list_history().entries, ())
            self.assertEqual(inherited.commit_candidates(), ())
        # The caller's malformed-review recovery cases still use the legacy main snapshot.
        self.commit_fixture_files(root, {outline_path: v2.encode(), review_path: metadata.content},
                                  "Restore legacy outline and review fixture")

    def test_session_workspace_treats_unknown_provider_tree_as_opaque(
        self,
    ) -> None:
        root = self.initialize_workspace("opaque-session")
        with mock.patch.dict(os.environ, self.session_environment(), clear=True):
            ready = provision_session_resources(root, "novel")
        session_root = ready.identity.worktree_root
        provider = (
            session_root
            / "agent_states/orchestrator_state/provider_sessions/.antigravity"
        )
        opaque = provider / "sessions/novel/provider/opaque-unreadable"
        opaque.mkdir(parents=True)
        opaque.joinpath("private.bin").write_bytes(b"private provider bytes\n")
        outside = self.test_root / "outside-session-provider"
        outside.write_bytes(b"outside session provider bytes\n")
        nested_link = provider / "sessions/novel/provider/native-link"
        nested_link.symlink_to(outside)
        native_pipe = provider / "provider-native.pipe"
        os.mkfifo(native_pipe)
        untracked = session_root / "private-untracked.txt"
        untracked.write_bytes(b"private untracked session bytes\n")
        story = session_root / "core_documents/global_outline.md"
        original_story = story.read_bytes()
        unstaged_story = original_story + b"\nUnstaged session story change.\n"
        story.write_bytes(unstaged_story)
        opaque.chmod(0)
        self.addCleanup(opaque.chmod, 0o700)

        selected = (
            provider,
            opaque,
            nested_link,
            native_pipe,
            untracked,
            story,
            outside,
        )

        def identities() -> tuple[tuple[int, int, int], ...]:
            return tuple(
                (
                    stat.S_IFMT(value.st_mode) | stat.S_IMODE(value.st_mode),
                    value.st_size,
                    value.st_mtime_ns,
                )
                for value in (path.lstat() for path in selected)
            )

        before = identities()
        status = self.run_git(
            session_root,
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
        ).stdout
        self.assertIn(b"private-untracked.txt", status)
        self.assertIn(b"core_documents/global_outline.md", status)
        self.assertNotIn(b".antigravity", status)
        with (
            mock.patch.object(
                initialization_module,
                "_root_names",
                side_effect=AssertionError("ready session root was enumerated"),
            ),
            mock.patch.object(
                initialization_module,
                "_snapshot_relative_files",
                side_effect=AssertionError("ready session tree was enumerated"),
            ),
        ):
            reopened = Workspace(session_root).require_ready()

        self.assertEqual(reopened.root, session_root)
        self.assertEqual(identities(), before)
        self.assertEqual(story.read_bytes(), unstaged_story)
        self.assertEqual(os.readlink(nested_link), os.fspath(outside))
        self.assertEqual(outside.read_bytes(), b"outside session provider bytes\n")

    def test_session_workspace_staged_unknown_is_recovery_without_mutation(
        self,
    ) -> None:
        root = self.initialize_workspace("session-staged-unknown")
        with mock.patch.dict(os.environ, self.session_environment(), clear=True):
            ready = provision_session_resources(root, "novel")
        session_root = ready.identity.worktree_root
        unknown = session_root / "staged-private.txt"
        unknown.write_bytes(b"staged private session bytes\n")
        self.run_git(session_root, "add", "--", unknown.name)

        def session_snapshot() -> tuple[bytes, bytes, bytes]:
            return (
                self.run_git(
                    session_root,
                    "status",
                    "--porcelain=v2",
                    "-z",
                    "--untracked-files=all",
                ).stdout,
                self.run_git(session_root, "ls-files", "--stage", "-z").stdout,
                unknown.read_bytes(),
            )

        before_main = self.repository_snapshot(root)
        before_session = session_snapshot()
        with self.assertRaises(WorkspaceFormatError) as caught:
            Workspace(session_root)

        self.assertIn("recovery", str(caught.exception))
        self.assertNotIn("staged private session bytes", str(caught.exception))
        self.assertEqual(self.repository_snapshot(root), before_main)
        self.assertEqual(session_snapshot(), before_session)

    def test_session_workspace_missing_required_configuration_is_recovery(
        self,
    ) -> None:
        root = self.initialize_workspace("session-required-path")
        with mock.patch.dict(os.environ, self.session_environment(), clear=True):
            ready = provision_session_resources(root, "novel")
        session_root = ready.identity.worktree_root
        required = session_root / "config/agent_configs.json"
        required.unlink()
        before = self.repository_snapshot(root)

        with self.assertRaises(WorkspaceFormatError):
            Workspace(session_root)

        self.assertEqual(self.repository_snapshot(root), before)
        self.assertFalse(required.exists())

    def test_moved_session_worktree_is_recovery_required_and_never_cleaned(
        self,
    ) -> None:
        root = self.initialize_workspace("moved")
        with mock.patch.dict(os.environ, self.session_environment(), clear=True):
            ready = provision_session_resources(root, "novel")
        original = ready.identity.worktree_root
        moved = self.test_root / "preserved-moved-session"
        original.rename(moved)
        private = moved / "private.txt"
        private.write_bytes(b"preserve moved bytes\n")
        before = self.repository_snapshot(root)

        inspected = inspect_session_resources(root, "novel")
        self.assertIs(inspected.state, GitSessionResourceState.RECOVERY_REQUIRED)
        with self.assertRaises(WorkspaceFormatError):
            Workspace(root)
        self.assertEqual(self.repository_snapshot(root), before)
        self.assertEqual(private.read_bytes(), b"preserve moved bytes\n")
        self.assertFalse(original.exists())

    def test_multiple_exact_sessions_are_sorted_and_main_remains_ready(self) -> None:
        root = self.initialize_workspace("multiple")
        with mock.patch.dict(os.environ, self.session_environment(), clear=True):
            provision_session_resources(root, "zeta")
            provision_session_resources(root, "alpha")
        inventory = list_session_resources(root)
        self.assertEqual(
            tuple(value.identity.session_id for value in inventory.sessions),
            ("alpha", "zeta"),
        )
        self.assertTrue(
            all(
                value.state is GitSessionResourceState.READY
                for value in inventory.sessions
            )
        )
        self.assertEqual(Workspace(root).require_ready().root, root)


if __name__ == "__main__":
    unittest.main()
