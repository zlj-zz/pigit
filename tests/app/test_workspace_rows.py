"""
Module: tests/app/test_workspace_rows.py
Description: Row model of the workspace overview: grouping, quota, labels.
Author: Zev
Date: 2026-12-08
"""

from __future__ import annotations

from pigit.app_workspace_rows import (
    build_workspace_rows,
    file_label,
    repo_summary,
)
from pigit.workspace import WorkspaceRepoState


def _state(
    name: str,
    *,
    files: list[tuple[str, str]] | None = None,
    state: str = "ok",
    branch: str = "main",
    staged: int = 0,
    modified: int = 0,
    untracked: int = 0,
    conflicts: int = 0,
    error: str = "",
) -> WorkspaceRepoState:
    """One snapshot with the given file list and counts."""
    files = files or []
    return WorkspaceRepoState(
        name=name,
        path=f"/work/{name}",
        state=state,
        branch=branch,
        staged=staged,
        modified=modified,
        untracked=untracked,
        conflicts=conflicts,
        files=files,
        error=error,
    )


def _dirty(name: str, count: int) -> WorkspaceRepoState:
    """A dirty repo whose file list and counts agree."""
    files = [(" M", f"{name}/file{index}.py") for index in range(count)]
    return _state(name, files=files, modified=count)


# ---- labels ----


def test_file_label_covers_every_kind():
    assert file_label("A ") == "Staged"
    assert file_label(" M") == "Modified"
    assert file_label("MM") == "Mixed"
    assert file_label(" D") == "Deleted"
    assert file_label("??") == "Untracked"
    assert file_label("UU") == "Conflict"
    assert file_label("  ") == ""


def test_repo_summary_reports_clean_and_counts():
    assert repo_summary(_state("api")) == "clean"
    summary = repo_summary(
        _state("web", staged=2, modified=3, untracked=1, files=[(" M", "a")])
    )
    assert summary == "2 staged · 3 modified · 1 untracked"


def test_repo_summary_reports_why_a_repo_is_unusable():
    state = _state("gone", state="missing", error="path not found")

    assert repo_summary(state) == "path not found"


# ---- folding ----


def test_a_clean_repo_shows_its_rows_once_it_turns_dirty():
    clean = _state("api")
    first = build_workspace_rows([clean], set())

    dirty = _dirty("api", 2)
    later = build_workspace_rows([dirty], set())

    assert [row.kind for row in first] == ["repo"]
    assert [row.kind for row in later] == ["repo", "file", "file"]


def test_an_unusable_repo_shows_no_file_rows():
    rows = build_workspace_rows([_state("gone", state="missing")], set())

    assert [row.kind for row in rows] == ["repo"]
    assert rows[0].collapsed is True


# ---- rows ----


def test_rows_keep_config_order_and_group_files_under_their_repo():
    rows = build_workspace_rows([_dirty("web", 2), _dirty("api", 1)], set())

    assert [row.kind for row in rows] == ["repo", "file", "file", "repo", "file"]
    assert [row.repo_name for row in rows] == ["web", "web", "web", "api", "api"]
    assert rows[1].rel == "web/file0.py"
    assert rows[1].label == "Modified"


def test_folded_repo_shows_no_file_rows():
    rows = build_workspace_rows([_dirty("api", 3)], {"api"})

    assert [row.kind for row in rows] == ["repo"]
    assert rows[0].collapsed is True


def test_every_file_gets_a_row_however_long_the_list_is():
    rows = build_workspace_rows([_dirty("api", 20)], set())

    assert [row.kind for row in rows] == ["repo"] + ["file"] * 20
    assert len({row.identity() for row in rows}) == len(rows)


def test_focus_marks_the_open_repository():
    rows = build_workspace_rows(
        [_dirty("api", 1), _dirty("web", 1)],
        set(),
        focus_path="/work/web",
    )

    assert [row.focused for row in rows if row.kind == "repo"] == [False, True]


def test_row_identity_tells_a_file_row_from_its_repo_row():
    rows = build_workspace_rows([_dirty("api", 20)], set())

    assert rows[0].identity() == ("api", "")
    assert rows[1].identity() == ("api", "api/file0.py")
    assert len({row.identity() for row in rows}) == len(rows)
