"""
Module: pigit/workspace.py
Description: Parallel status snapshots for the member repos of a workspace.
Author: Zev
Date: 2026-12-08
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Literal

from .app_types import DiffType
from .ext.executor import DECODE, REPLY, WAITING
from .workspace_config import WorkspaceConfig, WorkspaceRepo

#: ``git status --porcelain=v1 --branch`` puts the branch line first, prefixed.
_BRANCH_HEADER = "## "
#: ``--porcelain`` status letters that put the rename/copy source on its own record.
_SECOND_PATH_CODES = ("R", "C")
#: Untracked marker in both the index and worktree column.
_UNTRACKED = "??"
#: What ``load_file_diff`` returns when it cannot produce a diff.
_NO_DIFF = "Can't get diff."
#: A column with no change, and the column separator of a porcelain record.
_UNCHANGED = " "
#: Conflict pairs git reports both ways round.
CONFLICT_CODES = frozenset(
    ("DD", "AU", "UD", "UA", "DU", "AA", "UU")
)
#: Detached HEAD as the branch header spells it.
_DETACHED = "HEAD (no branch)"
#: Prefix of the branch header for a repository without a first commit.
_UNBORN_PREFIX = "No commits yet on "
#: Upper bound on the per-repo file list kept in memory. Counts stay exact:
#: only the stored paths are truncated, and the overview renders a few anyway.
MAX_TRACKED_FILES = 200
#: Cap on concurrent ``git status`` children; a 40-repo workspace must not
#: spawn 40 at once, and one repo on a hung mount must not block the rest.
MAX_PROBE_WORKERS = 8

RepoState = Literal["pending", "ok", "missing", "not_a_dir", "not_repo"]


@dataclass
class WorkspaceRepoState:
    """One workspace member's status, as last read from disk.

    Attributes:
        name: Display name from the workspace config.
        path: Absolute repository directory.
        state: ``ok`` once probed; the other values explain why it is not.
        branch: Current branch, ``detached``, or ``""`` when unknown.
        upstream: Tracking branch name, or ``""`` when the branch has none.
        ahead: Commits ahead of upstream, or ``None`` when there is no upstream.
        behind: Commits behind upstream, or ``None`` when there is no upstream.
        staged: Files with index changes.
        modified: Files with worktree changes.
        untracked: Untracked entries (git collapses new directories to one).
        conflicts: Files in a conflicted state.
        files: ``(XY, path)`` pairs, in git's order, capped at
            :data:`MAX_TRACKED_FILES`; see ``file_count`` for the real total.
        file_count: Number of status entries, uncapped.
        error: Why a non-``ok`` state happened, for the row's tooltip.
    """

    name: str
    path: str
    state: RepoState = "pending"
    branch: str = ""
    upstream: str = ""
    ahead: int | None = None
    behind: int | None = None
    staged: int = 0
    modified: int = 0
    untracked: int = 0
    conflicts: int = 0
    files: list[tuple[str, str]] = field(default_factory=list)
    file_count: int = 0
    error: str = ""

    @property
    def dirty(self) -> bool:
        """True when anything in the working tree differs from HEAD."""
        return bool(self.staged or self.modified or self.untracked or self.conflicts)

    def changes(self) -> int:
        """Total number of changed entries."""
        return self.staged + self.modified + self.untracked + self.conflicts

    def meta(self) -> dict:
        """Managed-repo style ``meta`` dict for the repo switcher rows.

        Keeps :func:`pigit.app_repo_switcher.format_repo_switcher_row` usable
        unchanged: it reads exactly these keys and already tolerates ``None``
        for the tracking counts.
        """
        return {
            "branch": self.branch,
            "ahead": self.ahead,
            "behind": self.behind,
            "dirty": self.dirty,
            "staged": bool(self.staged),
            "untracked": bool(self.untracked),
            "commit_msg": "",
        }


class WorkspaceSnapshots:
    """Probe every member repo of a workspace in one parallel sweep."""

    def __init__(self, config: WorkspaceConfig, executor) -> None:
        self._config = config
        self._executor = executor

    @property
    def config(self) -> WorkspaceConfig:
        """The workspace these snapshots describe."""
        return self._config

    def probe(self) -> list[WorkspaceRepoState]:
        """Read every member's status.

        One ``git status`` per repository, capped concurrency. Runs on a
        worker: ``exec_parallel`` drives its own event loop, which the UI
        thread cannot do.

        Returns:
            One state per member, in config order.
        """
        states = [self._initial_state(repo) for repo in self._config.repos]
        pending = [state for state in states if state.state == "pending"]
        if not pending:
            return states

        results = self._executor.exec_parallel(
            *([_STATUS_COMMAND] * len(pending)),
            orders=[{"cwd": state.path} for state in pending],
            flags=REPLY | DECODE | WAITING,
            max_concurrent=min(len(pending), MAX_PROBE_WORKERS),
        )
        for state, (code, err, out) in zip(pending, results, strict=True):
            self._apply_status(state, code, err, out)
        return states

    def as_managed_map(self) -> dict[str, dict]:
        """Snapshot as ``{name: {"path": …, "meta": …}}``.

        The repo switcher already renders that shape, so the workspace list
        needs no new row formatter.

        Returns:
            Mapping in config order, entries that failed to probe included with
            whatever meta is known.
        """
        return {
            state.name: {"path": state.path, "meta": state.meta()}
            for state in self.probe()
        }

    @staticmethod
    def _initial_state(repo: WorkspaceRepo) -> WorkspaceRepoState:
        """Classify a member from the filesystem alone, before any git call."""
        if not os.path.exists(repo.path):
            return WorkspaceRepoState(
                name=repo.name, path=repo.path, state="missing", error="path not found"
            )
        if not os.path.isdir(repo.path):
            return WorkspaceRepoState(
                name=repo.name, path=repo.path, state="not_a_dir", error="not a directory"
            )
        return WorkspaceRepoState(name=repo.name, path=repo.path)

    @staticmethod
    def _apply_status(state: WorkspaceRepoState, code, err, out) -> None:
        """Fill *state* from one ``git status`` result."""
        text = out if isinstance(out, str) else ""
        detail = (err or "").strip()
        if code is None:
            # The executor could not spawn git at all (missing binary, cwd gone).
            state.state = "not_repo"
            state.error = detail or "could not run git"
            return
        if code != 0 or not text:
            state.state = "not_repo"
            state.error = detail or f"git status exited {code}"
            return
        parsed = parse_porcelain_status(text)
        state.state = "ok"
        state.branch = parsed.branch
        state.upstream = parsed.upstream
        state.ahead = parsed.ahead
        state.behind = parsed.behind
        state.staged = parsed.staged
        state.modified = parsed.modified
        state.untracked = parsed.untracked
        state.conflicts = parsed.conflicts
        state.files = parsed.files
        state.file_count = parsed.file_count


@dataclass
class ParsedStatus:
    """Result of parsing one ``--porcelain=v1 -z --branch`` output."""

    branch: str = ""
    upstream: str = ""
    ahead: int | None = None
    behind: int | None = None
    staged: int = 0
    modified: int = 0
    untracked: int = 0
    conflicts: int = 0
    files: list[tuple[str, str]] = field(default_factory=list)
    file_count: int = 0


#: NUL-terminated ``git status``. ``-z`` also stops git quoting odd paths;
#: ``-u`` lists untracked files individually instead of collapsing a new
#: directory into one entry, which keeps the counts identical to the Status
#: panel and keeps every row previewable (git cannot diff a directory).
_STATUS_COMMAND = "git status --porcelain=v1 -z --branch -u"


def parse_porcelain_status(text: str) -> ParsedStatus:
    """Parse ``git status --porcelain=v1 -z --branch`` output.

    Three shapes matter and none of them is guessable from the path alone:
    the first record is the branch line, a rename/copy entry spends *two*
    records (destination, then source), and an untracked directory arrives
    collapsed as a single ``?? dir/`` entry.

    Args:
        text: Raw stdout with ``-z`` separators preserved.

    Returns:
        Counts per status kind plus the file list in git's order.
    """
    records = text.split("\0")
    branch = upstream = ""
    ahead = behind = None
    index = 0
    if records and records[0].startswith(_BRANCH_HEADER):
        branch, upstream, ahead, behind = _parse_branch_line(
            records[0][len(_BRANCH_HEADER):]
        )
        index = 1

    staged = modified = untracked = conflicts = 0
    files: list[tuple[str, str]] = []
    file_count = 0
    while index < len(records):
        record = records[index]
        index += 1
        if len(record) < 4:
            continue
        xy, path = record[:2], record[3:]
        if xy[0] in _SECOND_PATH_CODES and index < len(records):
            index += 1  # the rename/copy source path, not a file of its own

        if xy in CONFLICT_CODES:
            conflicts += 1
        elif xy == _UNTRACKED:
            untracked += 1
        else:
            if xy[0] != _UNCHANGED:
                staged += 1
            if xy[1] != _UNCHANGED:
                modified += 1
        file_count += 1
        if len(files) < MAX_TRACKED_FILES:
            files.append((xy, path))

    return ParsedStatus(
        branch=branch,
        upstream=upstream,
        ahead=ahead,
        behind=behind,
        staged=staged,
        modified=modified,
        untracked=untracked,
        conflicts=conflicts,
        files=files,
        file_count=file_count,
    )


def _parse_branch_line(text: str) -> tuple[str, str, int | None, int | None]:
    """Parse the part of a branch line after ``## ``.

    Handles the four shapes git emits: ``main``, ``main...origin/main [ahead 1,
    behind 2]``, ``HEAD (no branch)`` and ``No commits yet on main``.

    Args:
        text: Branch line without its ``## `` prefix.

    Returns:
        ``(branch, upstream, ahead, behind)``; the counts are ``None`` when the
        branch tracks nothing.
    """
    tracking = ""
    head, separator, tail = text.partition(" [")
    if separator and tail.endswith("]"):
        tracking = tail[:-1]
        text = head

    local, _, remote = text.partition("...")
    local = local.strip()
    if local == _DETACHED:
        local = "detached"
    elif local.startswith(_UNBORN_PREFIX):
        local = local[len(_UNBORN_PREFIX):].strip()

    ahead = behind = None
    for part in tracking.split(","):
        label, _, value = part.strip().partition(" ")
        if value.isdigit():
            if label == "ahead":
                ahead = int(value)
            elif label == "behind":
                behind = int(value)
    # Tracking something means in sync counts as 0/0, not "unknown": ``None``
    # is reserved for a branch with no upstream at all.
    if remote.strip():
        ahead = ahead or 0
        behind = behind or 0
    return local, remote.strip(), ahead, behind


def printable(text: str) -> str:
    """Replace control characters before the text reaches a terminal.

    Paths and branch names are untrusted input: an escape sequence would
    repaint the screen and a newline would shift every row below it. Only the
    display is sanitised — the raw value stays in the data, because ``git``
    has to be addressed with the real path.

    Args:
        text: Any text read from git or from the config file.

    Returns:
        The same text with control characters replaced by ``?``.
    """
    if text.isprintable():
        return text
    return "".join(char if char.isprintable() else "?" for char in text)


def load_diff(
    git_api, repo_path: str, rel: str, xy: str
) -> tuple[list[str], DiffType]:
    """One file's diff in any repository, from its porcelain status.

    Mirrors the derivation ``StatusViewModel`` does privately: a file whose
    only changes are in the index diffs against the index, anything else
    against the worktree. No ``File`` object and no view model is involved,
    which is what lets the overview preview a repository the session has not
    opened.

    Args:
        git_api: Unbound ``GitApi``; the path is passed per call.
        repo_path: Repository the file belongs to.
        rel: Repository-relative path of the file.
        xy: The two-column porcelain status of that file.

    Returns:
        The diff lines and the side they were taken from.
    """
    staged_only = len(xy) > 1 and xy[0] != _UNCHANGED and xy[1] == _UNCHANGED
    text = git_api.load_file_diff(
        rel,
        tracked=xy != _UNTRACKED,
        cached=staged_only,
        plain=True,
        path=repo_path,
    )
    if text == _NO_DIFF:
        # ``load_file_diff`` reports its own failure as text; showing that
        # sentence as the diff body would look like a one-line change.
        return [], DiffType.UNSTAGED
    diff_type = DiffType.STAGED if staged_only else DiffType.UNSTAGED
    return text.splitlines(), diff_type


def first_usable_repo(workspace: WorkspaceConfig, git_api) -> str:
    """Confirmed repository root a session should open first.

    ``default`` wins when it is usable; otherwise the first member that exists
    and confirms as a repository. A ``default`` pointing at a directory nobody
    cloned must not stop the session from opening one of the others — the
    overview lists every member anyway, and refusing to start would hide them.

    Args:
        workspace: Resolved workspace config.
        git_api: Unbound ``GitApi`` used for the confirmation probes.

    Returns:
        Absolute repository root, or ``""`` when no member is a repository.
    """
    candidates = [workspace.default_path(), *workspace.repo_paths()]
    tried: set[str] = set()
    for path in candidates:
        if not path or path in tried:
            continue
        tried.add(path)
        if not os.path.isdir(path):
            continue
        confirmed, _config_path = git_api.confirm_repo(path)
        if confirmed:
            return confirmed
    return ""
