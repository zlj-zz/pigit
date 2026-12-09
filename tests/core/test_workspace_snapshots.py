"""
Module: tests/core/test_workspace_snapshots.py
Description: Tests for workspace status parsing and the parallel probe.
Author: Zev
Date: 2026-12-08
"""

from __future__ import annotations

import shutil
import subprocess
from unittest.mock import Mock

import pytest

from pigit.ext.executor_factory import LocalExecutor, MockExecutor
from pigit.workspace import (
    MAX_TRACKED_FILES,
    WorkspaceRepoState,
    WorkspaceSnapshots,
    first_usable_repo,
    parse_porcelain_status,
)
from pigit.workspace_config import WorkspaceConfig, WorkspaceRepo

needs_git = pytest.mark.skipif(
    shutil.which("git") is None, reason="git is required for this test"
)


def _config(*members: tuple[str, str], root: str = "") -> WorkspaceConfig:
    """Build a workspace config from ``(name, path)`` pairs.

    Args:
        *members: Name and absolute path of each member.
        root: Workspace root; only used by callers that assert on it.
    """
    return WorkspaceConfig(
        root=root,
        repos=[WorkspaceRepo(name=name, path=path) for name, path in members],
    )


def _git(repo, *args: str) -> None:
    """Run one git command inside ``repo`` with throwaway identity."""
    subprocess.run(
        [
            "git",
            "-c",
            "user.email=test@example.com",
            "-c",
            "user.name=Test",
            "-c",
            "init.defaultBranch=main",
            *args,
        ],
        cwd=str(repo),
        check=True,
        capture_output=True,
    )


# ---- parsing ----


def test_parse_clean_branch_only():
    parsed = parse_porcelain_status("## main\0")

    assert parsed.branch == "main"
    assert parsed.upstream == ""
    assert (parsed.ahead, parsed.behind) == (None, None)
    assert parsed.files == []


def test_parse_ahead_and_behind():
    parsed = parse_porcelain_status("## main...origin/main [ahead 2, behind 1]\0")

    assert parsed.branch == "main"
    assert parsed.upstream == "origin/main"
    assert (parsed.ahead, parsed.behind) == (2, 1)


def test_parse_detached_head():
    parsed = parse_porcelain_status("## HEAD (no branch)\0")

    assert parsed.branch == "detached"
    assert parsed.upstream == ""


def test_parse_unborn_branch():
    parsed = parse_porcelain_status("## No commits yet on main\0")

    assert parsed.branch == "main"


def test_parse_counts_each_status_kind():
    raw = "## main\0 M a.txt\0M  b.txt\0MM c.txt\0?? new.txt\0UU d.txt\0"

    parsed = parse_porcelain_status(raw)

    assert parsed.staged == 2  # b.txt, c.txt
    assert parsed.modified == 2  # a.txt, c.txt
    assert parsed.untracked == 1
    assert parsed.conflicts == 1


def test_parse_rename_does_not_invent_a_file():
    raw = "## main\0R  renamed.txt\0b.txt\0M  c.txt\0"

    parsed = parse_porcelain_status(raw)

    assert [path for _xy, path in parsed.files] == ["renamed.txt", "c.txt"]
    assert parsed.staged == 2


def test_parse_keeps_paths_with_spaces_and_cjk():
    raw = "## main\0?? a dir/文件.py\0?? b.txt\0"

    parsed = parse_porcelain_status(raw)

    assert [path for _xy, path in parsed.files] == ["a dir/文件.py", "b.txt"]


def test_parse_truncates_files_but_not_counts():
    changes = "".join(f" M f{index}.txt\0" for index in range(MAX_TRACKED_FILES + 25))

    parsed = parse_porcelain_status("## main\0" + changes)

    assert parsed.modified == MAX_TRACKED_FILES + 25
    assert len(parsed.files) == MAX_TRACKED_FILES


def test_parse_without_branch_header():
    parsed = parse_porcelain_status(" M a.txt\0")

    assert parsed.branch == ""
    assert parsed.modified == 1


# ---- state helpers ----


def test_meta_matches_switcher_shape():
    state = WorkspaceRepoState(
        name="api", path="/tmp/api", state="ok", branch="main", ahead=2, staged=3
    )

    assert state.meta() == {
        "branch": "main",
        "ahead": 2,
        "behind": None,
        "dirty": True,
        "staged": True,
        "untracked": False,
        "commit_msg": "",
    }


def test_changes_sums_every_kind():
    state = WorkspaceRepoState(
        name="api", path="/tmp/api", state="ok", staged=1, modified=2, untracked=3
    )

    assert state.changes() == 6
    assert state.dirty is True


# ---- probe without git ----


def test_probe_classifies_missing_and_not_a_dir_without_git(tmp_path):
    a_file = tmp_path / "plain.txt"
    a_file.write_text("x")
    executor = MockExecutor()
    config = _config(
        ("gone", str(tmp_path / "gone")),
        ("file", str(a_file)),
    )

    states = WorkspaceSnapshots(config, executor).probe()

    assert [state.state for state in states] == ["missing", "not_a_dir"]
    assert executor.parallel_calls == []


def test_as_managed_map_is_keyed_by_name(tmp_path):
    state = WorkspaceRepoState(
        name="api",
        path=str(tmp_path),
        state="ok",
        branch="dev",
        ahead=1,
        staged=2,
    )
    config = _config(("api", str(tmp_path)))

    class _Fixed(WorkspaceSnapshots):
        def probe(self):
            return [state]

    assert _Fixed(config, MockExecutor()).as_managed_map() == {
        "api": {
            "path": str(tmp_path),
            "meta": {
                "branch": "dev",
                "ahead": 1,
                "behind": None,
                "dirty": True,
                "staged": True,
                "untracked": False,
                "commit_msg": "",
            },
        }
    }


# ---- probe against real repositories ----


@needs_git
def test_probe_reads_branch_and_counts(tmp_path):
    repo = tmp_path / "api"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.txt").write_text("a\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")

    (repo / "a.txt").write_text("changed\n")
    (repo / "staged.txt").write_text("s\n")
    _git(repo, "add", "staged.txt")
    (repo / "new.txt").write_text("n\n")

    (state,) = WorkspaceSnapshots(_config(("api", str(repo))), LocalExecutor()).probe()

    assert state.state == "ok"
    assert state.branch == "main"
    assert state.staged == 1
    assert state.modified == 1
    assert state.untracked == 1
    assert state.dirty is True
    assert {path for _xy, path in state.files} == {"a.txt", "staged.txt", "new.txt"}


@needs_git
def test_probe_reports_clean_repo_as_not_dirty(tmp_path):
    repo = tmp_path / "docs"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "readme.md").write_text("hi\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")

    (state,) = WorkspaceSnapshots(_config(("docs", str(repo))), LocalExecutor()).probe()

    assert state.state == "ok"
    assert state.dirty is False
    assert state.changes() == 0


@needs_git
def test_probe_marks_plain_directory_as_not_repo(tmp_path):
    plan = tmp_path / "notes"
    plan.mkdir()
    (plan / "todo.md").write_text("x")

    (state,) = WorkspaceSnapshots(_config(("notes", str(plan))), LocalExecutor()).probe()

    assert state.state == "not_repo"
    assert state.error


@needs_git
def test_probe_keeps_config_order(tmp_path):
    first = tmp_path / "one"
    second = tmp_path / "two"
    for repo in (first, second):
        repo.mkdir()
        _git(repo, "init", "-q")

    states = WorkspaceSnapshots(
        _config(("two", str(second)), ("one", str(first))), LocalExecutor()
    ).probe()

    assert [state.name for state in states] == ["two", "one"]


# ---- first usable repo ----


def _confirms(*paths: str):
    """GitApi double confirming exactly *paths* as repository roots."""
    git_api = Mock()
    git_api.confirm_repo.side_effect = lambda path: (
        (path, "") if path in paths else ("", "")
    )
    return git_api


def test_first_usable_repo_prefers_default(tmp_path):
    first = tmp_path / "api"
    second = tmp_path / "web"
    first.mkdir()
    second.mkdir()
    workspace = _config(("api", str(first)), ("web", str(second)))
    workspace.default = "web"

    assert first_usable_repo(workspace, _confirms(str(first), str(second))) == str(second)


def test_first_usable_repo_skips_a_default_that_is_gone(tmp_path):
    api = tmp_path / "api"
    api.mkdir()
    workspace = _config(("gone", str(tmp_path / "gone")), ("api", str(api)))
    workspace.default = "gone"

    assert first_usable_repo(workspace, _confirms(str(api))) == str(api)


def test_first_usable_repo_returns_empty_when_nothing_confirms(tmp_path):
    api = tmp_path / "api"
    api.mkdir()
    workspace = _config(("api", str(api)))

    assert first_usable_repo(workspace, _confirms()) == ""


# ---- diff loading for one file of any repository ----


def _diff_git(text: str = "diff --git a/x b/x") -> Mock:
    """GitApi double whose ``load_file_diff`` records its call."""
    git_api = Mock()
    git_api.load_file_diff.return_value = text
    return git_api


@pytest.mark.parametrize(
    ("xy", "tracked", "cached", "diff_type"),
    [
        (" M", True, False, "unstaged"),  # worktree change
        ("M ", True, True, "staged"),  # index change
        ("MM", True, False, "unstaged"),  # both: the worktree side wins
        ("A ", True, True, "staged"),  # new file, already added
        (" D", True, False, "unstaged"),  # deleted, not staged
        ("D ", True, True, "staged"),  # deleted from the index
        ("R ", True, True, "staged"),  # rename
        ("??", False, False, "unstaged"),  # untracked
        ("UU", True, False, "unstaged"),  # conflict
    ],
)
def test_load_diff_derives_the_same_side_the_status_panel_does(
    xy, tracked, cached, diff_type
):
    from pigit.workspace import load_diff

    git_api = _diff_git()

    lines, result = load_diff(git_api, "/repo", "src/x.py", xy)

    kwargs = git_api.load_file_diff.call_args.kwargs
    assert kwargs["tracked"] is tracked
    assert kwargs["cached"] is cached
    assert kwargs["path"] == "/repo"
    assert result.value == diff_type
    assert lines == ["diff --git a/x b/x"]


def test_load_diff_treats_a_failed_diff_as_no_diff():
    """``load_file_diff`` reports failure as text; painting it would look like
    a one-line change."""
    from pigit.workspace import load_diff

    lines, diff_type = load_diff(_diff_git("Can't get diff."), "/repo", "x", " M")

    assert lines == []
    assert diff_type.value == "unstaged"


def test_load_diff_survives_a_status_shorter_than_two_columns():
    from pigit.workspace import load_diff

    lines, _diff_type = load_diff(_diff_git(), "/repo", "x", "")

    assert lines == ["diff --git a/x b/x"]


@needs_git
def test_an_untracked_directory_is_listed_file_by_file(tmp_path):
    """``-u`` keeps the overview counting the same files the Status panel does,
    and a directory cannot be diffed at all."""
    repo = tmp_path / "api"
    (repo / "newdir").mkdir(parents=True)
    _git(repo, "init", "-q")
    (repo / "newdir" / "a.py").write_text("a")
    (repo / "newdir" / "b.py").write_text("b")

    (state,) = WorkspaceSnapshots(_config(("api", str(repo))), LocalExecutor()).probe()

    assert state.untracked == 2
    assert sorted(rel for _xy, rel in state.files) == [
        "newdir/a.py",
        "newdir/b.py",
    ]
