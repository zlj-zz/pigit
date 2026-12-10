# -*- coding: utf-8 -*-
"""
Module: tests/app/test_merge_workflow_rewind.py
Description: MergeWorkflow records a rewind point only for successful merges.
Author: Zev
Date: 2026-08-29
"""

from __future__ import annotations

from unittest.mock import Mock, patch

from pigit.app_merge_workflow import MergeWorkflow
from pigit.git.api import GitError
from pigit.termui.widgets import AlertDialogBody
from pigit.viewmodels.base import WorktreeGate


def _workflow(*, git: Mock, record: Mock) -> MergeWorkflow:
    return MergeWorkflow(
        store=Mock(),
        network=Mock(),
        get_git=lambda: git,
        navigate_product=Mock(),
        get_branch_panel=Mock(),
        get_alert_dialog=lambda: Mock(),
        get_refresh_git_vms=Mock(),
        get_schedule_reload_header=Mock(),
        get_record_rewind=lambda: record,
        get_worktree_gate=lambda: WorktreeGate(),
        get_merge_task=lambda: Mock(),
    )


def test_merge_success_records_rewind_with_pre_merge_sha():
    record = Mock()
    git = Mock()
    git.resolve_head_sha.return_value = "premerge0123456789"
    workflow = _workflow(git=git, record=record)
    outcome = workflow._merge_worker("feat", "main", "feat")
    assert outcome.ok is True
    with patch("pigit.app_merge_workflow.show_spinner"):
        workflow._apply_merge_outcome(outcome, "feat", "main", "feat")
    git.checkout_branch.assert_called_once_with("main")
    git.pull.assert_called_once()
    git.merge.assert_called_once_with("feat")
    # pre_sha is the target's pre-merge HEAD, captured before the merge ran.
    record.assert_called_once_with("Merge feat into main", "premerge0123456789")


def test_merge_conflict_does_not_record():
    record = Mock()
    git = Mock()
    git.resolve_head_sha.return_value = "premerge0123456789"
    git.merge.side_effect = GitError("Merge conflict: CONFLICT (content)")
    workflow = _workflow(git=git, record=record)
    with (
        patch("pigit.app_merge_workflow.show_spinner"),
        patch("pigit.app_merge_workflow.hide_spinner"),
        patch("pigit.app_merge_workflow.show_toast"),
    ):
        outcome = workflow._merge_worker("feat", "main", "feat")
        assert outcome.ok is False and outcome.conflict is True
    record.assert_not_called()
    # No checkout back: an unmerged index cannot be left behind, and staying on
    # the target is what continue-merge resumes from.
    git.checkout_branch.assert_called_once_with("main")


def test_failed_checkout_back_says_so():
    """The caller re-raises the original error, so a failed return to source
    must be reported — otherwise the user believes they are back on it."""
    record = Mock()
    git = Mock()
    git.pull.side_effect = GitError("Pull failed")
    git.checkout_branch.side_effect = [None, GitError("worktree locked")]
    workflow = _workflow(git=git, record=record)
    outcome = workflow._merge_worker("feat", "main", "feat")
    assert outcome.ok is False and outcome.step == "pull"
    with patch("pigit.app_merge_workflow.show_toast") as toast:
        workflow._apply_merge_outcome(outcome, "feat", "main", "feat")
    assert any("Could not return to feat" in str(c) for c in toast.call_args_list)


def test_pull_failure_does_not_record():
    record = Mock()
    git = Mock()
    git.pull.side_effect = GitError("Pull failed")
    workflow = _workflow(git=git, record=record)
    with patch("pigit.app_merge_workflow.show_toast"):
        outcome = workflow._merge_worker("feat", "main", "feat")
        assert outcome.ok is False and outcome.step == "pull"
        assert outcome.conflict is False
        workflow._apply_merge_outcome(outcome, "feat", "main", "feat")
    record.assert_not_called()
    git.merge.assert_not_called()
    git.resolve_head_sha.assert_not_called()


def test_merging_into_the_current_branch_does_not_check_out_or_return():
    """The user stands on the branch that receives the commits, so the
    sequence must neither move HEAD there nor move it back."""
    record = Mock()
    git = Mock()
    git.resolve_head_sha.return_value = "premerge0123456789"
    workflow = _workflow(git=git, record=record)
    outcome = workflow._merge_worker("feature", "main", "main")

    with (
        patch("pigit.app_merge_workflow.show_spinner"),
        patch.object(workflow, "confirm_push_and_finish") as confirm,
    ):
        workflow._apply_merge_outcome(outcome, "feature", "main", "main")

    git.checkout_branch.assert_not_called()
    git.pull.assert_called_once()
    git.merge.assert_called_once_with("feature")
    record.assert_called_once_with("Merge feature into main", "premerge0123456789")
    confirm.assert_called_once_with("main", "main")


def test_a_conflict_while_merging_in_records_the_branch_to_return_to():
    git = Mock()
    git.merge.side_effect = GitError("Merge conflict: CONFLICT (content)")
    workflow = _workflow(git=git, record=Mock())

    with (
        patch("pigit.app_merge_workflow.show_toast"),
        patch.object(workflow, "_navigate_product"),
    ):
        outcome = workflow._merge_worker("feature", "main", "main")
        workflow._apply_merge_outcome(outcome, "feature", "main", "main")

    workflow._store.set_branch_conflict.assert_called_once_with(
        "feature", "main", "main"
    )
    git.checkout_branch.assert_not_called()


def test_finishing_on_the_merged_branch_does_not_check_out_again():
    git = Mock()
    workflow = _workflow(git=git, record=Mock())

    with patch("pigit.app_merge_workflow.show_toast"):
        workflow.finish_merge_checkout("main", "main")

    git.checkout_branch.assert_not_called()
    workflow._store.clear.assert_called_once()


def test_a_failure_after_merging_in_does_not_try_to_return():
    git = Mock()
    git.pull.side_effect = GitError("Pull failed")
    workflow = _workflow(git=git, record=Mock())

    with patch("pigit.app_merge_workflow.show_toast"):
        outcome = workflow._merge_worker("feature", "main", "main")

    assert outcome.checkout_back_failed == ""
    git.checkout_branch.assert_not_called()


def test_continue_merge_returns_to_the_recorded_branch():
    git = Mock()
    git.is_merge_in_progress.return_value = True
    workflow = _workflow(git=git, record=Mock())
    workflow._store.state = {"source": "feature", "target": "main", "back": "release"}

    with patch.object(workflow, "confirm_push_and_finish") as confirm:
        workflow.continue_merge()

    git.commit_no_edit.assert_called_once()
    confirm.assert_called_once_with("main", "release")


def test_legacy_state_without_back_returns_to_the_source_branch():
    git = Mock()
    git.is_merge_in_progress.return_value = True
    workflow = _workflow(git=git, record=Mock())
    workflow._store.state = {"source": "feature", "target": "main"}

    with patch.object(workflow, "confirm_push_and_finish") as confirm:
        workflow.continue_merge()

    confirm.assert_called_once_with("main", "feature")


def test_a_destination_without_upstream_is_not_pulled():
    git = Mock()
    git.has_upstream.return_value = False
    git.resolve_head_sha.return_value = "sha"
    workflow = _workflow(git=git, record=Mock())

    outcome = workflow._merge_worker("origin/main", "topic", "topic")

    assert outcome.ok is True
    git.pull.assert_not_called()
    git.merge.assert_called_once_with("origin/main")


# ---- confirmation prompt ----


def _idle_git() -> Mock:
    """A git stub whose bisect/sequencer guards report nothing running."""
    git = Mock()
    git.bisect_status.return_value = None
    git.sequencer_in_progress.return_value = None
    return git


def _prompt_for(source: str, target: str, back: str) -> tuple[str, dict]:
    """The message and kwargs the workflow would show for one merge."""
    dialog = Mock()
    dialog.alert.return_value = True
    workflow = _workflow(git=_idle_git(), record=Mock())
    workflow._get_alert_dialog = lambda: dialog

    workflow.on_merge_request(source, target, back)

    return dialog.alert.call_args[0][0], dialog.alert.call_args.kwargs


def test_merging_out_names_the_direction_and_the_outcome():
    # The branch panel's M: the current branch is both source and destination
    # of the return trip.
    message, kwargs = _prompt_for("feature", "main", "feature")

    assert kwargs["title"] == "⇄ Merge out"
    assert kwargs["kind"].name == "WARNING"
    assert "feature  →  main" in message
    assert "You end on feature." in message


def test_merging_in_names_the_direction_and_the_outcome():
    # The branch panel's m and the palette: merging into the branch in use.
    message, kwargs = _prompt_for("origin/main", "topic", "topic")

    assert kwargs["title"] == "⇄ Merge in"
    assert "origin/main  →  topic" in message
    assert "You end on topic." in message


def test_the_titles_two_directions_differ():
    out_title = _prompt_for("feature", "main", "feature")[1]["title"]
    in_title = _prompt_for("origin/main", "topic", "topic")[1]["title"]

    assert out_title != in_title


def test_every_prompt_line_survives_the_smallest_terminal():
    """The app's minimum is 65x10, where the body holds six rows: the arrow line
    and the outcome must both be painted, not scrolled off."""
    for source, target, back in (
        ("feature", "main", "feature"),
        ("origin/main", "topic", "topic"),
        (
            "origin/feature/user-authentication",
            "release/2.2-candidate",
            "release/2.2-candidate",
        ),
    ):
        body = AlertDialogBody(shell=Mock(), on_result=lambda ok: None)
        body.resize((65, 10))
        body.prepare(MergeWorkflow._merge_prompt(source, target, back), lambda ok: None)
        body._rebuild_frame()

        painted = "".join(seg.text for row in body._content_rows for seg in row)
        assert body._body_lines <= body._max_body_rows()
        assert f"{source}" in painted
        assert f"You end on {back}." in painted
        assert "A push prompt follows." in painted
