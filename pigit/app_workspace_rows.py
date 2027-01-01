"""
Module: pigit/app_workspace_rows.py
Description: Row model for the workspace overview panel.
Author: Zev
Date: 2026-12-08
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .app_theme import THEME
from .workspace import CONFLICT_CODES, WorkspaceRepoState

#: Porcelain marker for an untracked entry.
UNTRACKED = "??"
#: Porcelain marker for a column with no change.
UNCHANGED = " "

RowKind = Literal["repo", "file"]


@dataclass(frozen=True)
class WorkspaceRow:
    """One painted row of the overview.

    Attributes:
        kind: What the row is; the panel switches on it when painting.
        repo_index: Index into the state list this row belongs to.
        repo_name: Display name of the owning repository.
        repo_path: Absolute path of the owning repository.
        xy: Porcelain status of a file row.
        rel: Repository-relative path of a file row.
        label: Right-hand status label of a file row.
        collapsed: Whether the owning repository is folded.
        focused: Whether the owning repository is the open session.
        summary: Right-hand text of a repo row.
    """

    kind: RowKind
    repo_index: int
    repo_name: str
    repo_path: str
    xy: str = ""
    rel: str = ""
    label: str = ""
    collapsed: bool = False
    focused: bool = False
    summary: str = ""

    def identity(self) -> tuple[str, str]:
        """Key that survives a refresh, so the cursor can be put back.

        Returns:
            ``(repo_name, rel)`` for a file row, ``(repo_name, "")`` for a repo
            row.
        """
        if self.kind == "repo":
            return self.repo_name, ""
        return self.repo_name, self.rel


def file_label(xy: str) -> str:
    """Human-readable status of one porcelain entry.

    Mirrors the Status panel's vocabulary rather than inventing a second one:
    the same words in both places are what let a user map a row to the file
    list they will land on.

    Args:
        xy: The two-column porcelain status.

    Returns:
        One of the six labels, or ``""`` for a staged-only deletion edge case.
    """
    if len(xy) < 2:
        return ""
    if xy in CONFLICT_CODES:
        return "Conflict"
    if xy == UNTRACKED:
        return "Untracked"
    staged, unstaged = xy[0], xy[1]
    if "D" in (staged, unstaged):
        return "Deleted"
    if staged != UNCHANGED and unstaged != UNCHANGED:
        return "Mixed"
    if staged != UNCHANGED:
        return "Staged"
    if unstaged != UNCHANGED:
        return "Modified"
    return ""


def label_fg(label: str) -> tuple[int, int, int]:
    """Colour for a status label, matching the Status panel's mapping."""
    match label:
        case "Staged":
            return THEME.fg_success
        case "Untracked":
            return THEME.fg_info
        case "Mixed":
            return THEME.fg_warning
        case "Conflict" | "Deleted" | "Modified":
            return THEME.fg_danger
        case _:
            return THEME.fg_muted


def status_fg(xy: str, column: int) -> tuple[int, int, int]:
    """Colour for one column of the porcelain status.

    Args:
        xy: The two-column porcelain status.
        column: ``0`` for the index column, ``1`` for the worktree column.

    Returns:
        The colour the Status panel would use for that character.
    """
    char = xy[column] if len(xy) > column else UNCHANGED
    if char in "RC":
        return THEME.fg_warning
    if char == "?":
        return THEME.fg_info
    if char == "U":
        return THEME.fg_danger
    if column == 0 and char in "MA":
        return THEME.fg_success
    if column == 1 and char in "MD":
        return THEME.fg_danger
    return THEME.fg_muted


def repo_summary(state: WorkspaceRepoState) -> str:
    """Right-hand text of a repo row.

    Args:
        state: The repository's last snapshot.

    Returns:
        ``clean``, the change breakdown, or the reason the repo is unusable.
    """
    if state.state != "ok":
        return state.error or state.state
    if not state.dirty:
        return "clean"
    parts: list[str] = []
    if state.conflicts:
        parts.append(f"{state.conflicts} conflict")
    if state.staged:
        parts.append(f"{state.staged} staged")
    if state.modified:
        parts.append(f"{state.modified} modified")
    if state.untracked:
        parts.append(f"{state.untracked} untracked")
    return " · ".join(parts) if parts else "changed"


def build_workspace_rows(
    states: list[WorkspaceRepoState],
    folded: set[str],
    focus_path: str = "",
) -> list[WorkspaceRow]:
    """Flatten the snapshots into the rows the panel paints.

    Every changed file gets a row: a row nobody can see cannot be selected or
    previewed, and the list scrolls instead of hiding the tail. A repository
    is only short of rows when the reader folds it.

    Args:
        states: Repositories in config order — the order is never re-sorted,
            because a row that jumps under the cursor is worse than a scroll.
        folded: Names the reader folded.
        focus_path: Path of the repository the session has open.

    Returns:
        Repo rows in order, each followed by every file row of that repo.
    """
    rows: list[WorkspaceRow] = []

    for index, state in enumerate(states):
        nothing_to_show = state.state != "ok" or not state.dirty
        rows.append(
            WorkspaceRow(
                kind="repo",
                repo_index=index,
                repo_name=state.name,
                repo_path=state.path,
                collapsed=nothing_to_show or state.name in folded,
                focused=bool(state.path) and state.path == focus_path,
                summary=repo_summary(state),
            )
        )
        if nothing_to_show or state.name in folded:
            continue

        for xy, rel in state.files:
            rows.append(
                WorkspaceRow(
                    kind="file",
                    repo_index=index,
                    repo_name=state.name,
                    repo_path=state.path,
                    xy=xy,
                    rel=rel,
                    label=file_label(xy),
                )
            )

    return rows
