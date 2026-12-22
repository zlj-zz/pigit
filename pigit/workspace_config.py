"""
Module: pigit/workspace_config.py
Description: Discovery and parsing of the per-directory workspace config file.
Author: Zev
Date: 2026-12-08
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

#: File that turns a plain directory into a pigit workspace.
WORKSPACE_FILE_NAME = ".pigit-workspace.toml"
#: Set to ``1`` to ignore workspace config entirely (escape hatch for a stray
#: file above a repository that should keep starting in single-repo mode).
NO_WORKSPACE_ENV = "PIGIT_NO_WORKSPACE"
#: Seconds between overview refreshes when the file does not say otherwise.
DEFAULT_REFRESH_SEC = 5
#: Upper bound for ``refresh_sec``; a typo must not stop refreshes for a day.
MAX_REFRESH_SEC = 3600
#: ``refresh_sec`` value that switches the overview timer off.
NO_REFRESH = 0


@dataclass(frozen=True)
class WorkspaceRepo:
    """One workspace member.

    Attributes:
        name: Display name, unique within the workspace.
        path: Absolute, resolved repository directory.
    """

    name: str
    path: str


@dataclass
class WorkspaceConfig:
    """A usable workspace: at least one member repository.

    Attributes:
        root: Directory holding the config file; relative ``repos`` resolve here.
        repos: Members in config order — the overview never re-sorts them,
            because a row that jumps under the cursor is worse than a scroll.
        default: Name of the repo to focus first, or ``""`` for the first member.
        refresh_sec: Overview refresh interval; ``NO_REFRESH`` disables the timer.
        path: Absolute path of the config file, for logs and warnings.
    """

    root: str
    repos: list[WorkspaceRepo] = field(default_factory=list)
    default: str = ""
    refresh_sec: int = DEFAULT_REFRESH_SEC
    path: str = ""

    def default_name(self) -> str:
        """Name of the repo the TUI should focus first.

        Returns:
            ``default`` when it names a member, else the first member's name,
            else ``""`` when the workspace has no member.
        """
        if not self.repos:
            return ""
        for repo in self.repos:
            if repo.name == self.default:
                return repo.name
        return self.repos[0].name

    def default_path(self) -> str:
        """Absolute path of the repo the TUI should focus first."""
        for repo in self.repos:
            if repo.name == self.default_name():
                return repo.path
        return ""

    def repo_paths(self) -> list[str]:
        """Absolute paths of every member, in config order."""
        return [repo.path for repo in self.repos]


@dataclass
class WorkspaceResolution:
    """Outcome of resolving a workspace from a directory.

    ``config`` is ``None`` when the directory is not a workspace. ``warnings``
    always describes why, because a rejected config file is otherwise
    indistinguishable from no file at all — and a silent fallback to the
    single-repository mode is the failure users cannot diagnose.
    """

    config: WorkspaceConfig | None = None
    warnings: list[str] = field(default_factory=list)


def workspace_file_in(directory: str) -> str | None:
    """Return the ``.pigit-workspace.toml`` in *directory*, if it has one.

    Only that directory is consulted. A config above it is deliberately not
    picked up: the workspace is the place you start pigit, so a repository
    inside one still opens as a repository -- you are working in it, and the
    overview is one ``cd ..`` away. Searching upwards would make the file
    reachable from every repository underneath it, which is the opposite of
    what a member checkout is for.

    Args:
        directory: Directory to look in.

    Returns:
        Absolute path of the config file, or ``None`` when there is none.
    """
    try:
        # Resolved, not just absolute: a symlinked cwd must still find the
        # config next to its physical parent.
        current = Path(directory).expanduser().resolve()
    except OSError:
        return None
    if not current.is_dir():
        return None
    candidate = current / WORKSPACE_FILE_NAME
    return str(candidate) if candidate.is_file() else None


def load_workspace(path: str) -> WorkspaceResolution:
    """Parse one ``.pigit-workspace.toml``.

    Args:
        path: Path of the config file.

    Returns:
        A resolution whose ``config`` is ``None`` when the file declares no
        usable repository, with ``warnings`` explaining every rejection.
    """
    try:
        with open(path, "rb") as handle:
            raw = tomllib.load(handle)
    except OSError as exc:
        return WorkspaceResolution(
            None, [f"{path}: cannot read ({exc.strerror or exc})"]
        )
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        # A file saved as UTF-16/GBK is a config mistake, not a crash.
        return WorkspaceResolution(None, [f"{path}: invalid TOML ({exc})"])

    section = raw.get("workspace")
    if not isinstance(section, dict):
        return WorkspaceResolution(
            None,
            [
                f"{path}: no [workspace] section. pigit reads only [workspace]"
                " from this file; per-directory app settings are not supported."
            ],
        )

    entries = section.get("repos")
    if not isinstance(entries, list) or not entries:
        return WorkspaceResolution(
            None,
            [
                f"{path}: [workspace].repos is missing or empty; list the repos to include."
            ],
        )

    root = str(Path(path).resolve().parent)
    warnings: list[str] = []
    repos = _build_repos(entries, root, warnings)
    if not repos:
        return WorkspaceResolution(None, warnings)

    config = WorkspaceConfig(
        root=root,
        repos=repos,
        default=_resolve_default(section.get("default"), repos, root, warnings),
        refresh_sec=_coerce_refresh_sec(section.get("refresh_sec"), warnings),
        path=str(Path(path).expanduser().resolve()),
    )
    return WorkspaceResolution(config, warnings)


def resolve_workspace(
    explicit: str | None = None,
    start: str | None = None,
) -> WorkspaceResolution:
    """Resolve the workspace rooted at ``start`` (default: the current directory).

    ``explicit`` is the ``--workspace`` argument: a directory holding the config
    file, or the config file itself. It never falls back to discovery — a user
    who names a workspace and gets a different one would not know which.

    Args:
        explicit: Path from ``--workspace``, or ``None`` to look in ``start``.
        start: Where discovery begins; defaults to the current directory.

    Returns:
        The resolution for ``start``; ``config`` is ``None`` when the directory
        is not a workspace.
    """
    if os.environ.get(NO_WORKSPACE_ENV, "") == "1":
        return WorkspaceResolution()
    if explicit:
        target = Path(os.path.abspath(os.path.expanduser(explicit)))
        if target.is_dir():
            target = target / WORKSPACE_FILE_NAME
        if not target.is_file():
            return WorkspaceResolution(
                None, [f"--workspace {explicit}: no {WORKSPACE_FILE_NAME} there"]
            )
        return load_workspace(str(target))

    found = workspace_file_in(start if start is not None else os.getcwd())
    if found is None:
        return WorkspaceResolution()
    return load_workspace(found)


def _build_repos(entries: list, root: str, warnings: list[str]) -> list[WorkspaceRepo]:
    """Turn raw ``[workspace].repos`` entries into unique members.

    Paths are resolved (so ``api`` and ``./api`` are one repo), and names fall
    back to ``-2``/``-3`` suffixes because two checkouts of the same project are
    common and the overview needs to tell their rows apart.

    Args:
        entries: Raw TOML values; non-strings and blanks are rejected.
        root: Directory that relative entries resolve against.
        warnings: Collects one line per rejected or renamed entry.

    Returns:
        Members in the order they were declared.
    """
    repos: list[WorkspaceRepo] = []
    seen_paths: set[str] = set()
    base_counts: dict[str, int] = {}
    used_names: set[str] = set()

    for item in entries:
        if isinstance(item, (list, dict)):
            warnings.append(
                f"[workspace].repos: {item!r} is a nested {type(item).__name__},"
                ' not a path. Write a flat list: repos = ["a", "b"].'
            )
            continue
        if not isinstance(item, str):
            warnings.append(
                f"[workspace].repos: {item!r} is not a path string; skipped."
            )
            continue
        if not item.strip():
            warnings.append(
                "[workspace].repos: empty entry skipped; remove it or name a path."
            )
            continue
        declared = item.strip()
        path = os.path.realpath(os.path.join(root, os.path.expanduser(declared)))
        if path == root:
            warnings.append(
                f"[workspace].repos: {declared!r} resolves to the workspace root"
                " itself; skipped."
            )
            continue
        if path in seen_paths:
            warnings.append(
                f"[workspace].repos: {declared!r} repeats an earlier entry; skipped."
            )
            continue
        seen_paths.add(path)

        # The name the user wrote, not the symlink target's: ``client-a`` ->
        # ``/data/api`` must still read as ``client-a`` in the overview.
        base = (
            os.path.basename(declared.rstrip("/\\")) or os.path.basename(path) or path
        )
        count = base_counts.get(base, 0) + 1
        name = base if count == 1 else f"{base}-{count}"
        # ``-2`` must not collide with a member really named ``api-2``.
        while name in used_names:
            count += 1
            name = f"{base}-{count}"
        base_counts[base] = count
        used_names.add(name)
        if count > 1:
            warnings.append(
                f"[workspace].repos: {declared!r} shares the name {base!r} with an"
                f" earlier entry; shown as {name!r}."
            )
        repos.append(WorkspaceRepo(name=name, path=path))

    return repos


def _resolve_default(
    raw: object, repos: list[WorkspaceRepo], root: str, warnings: list[str]
) -> str:
    """Map ``[workspace].default`` to a member name.

    Accepts the entry as written in ``repos``, the resolved path, or the
    (possibly suffixed) display name, because any of the three is what a user
    would copy from the file they just edited.

    Args:
        raw: Raw TOML value of ``default``; anything but a string is ignored.
        repos: Members to match against.
        root: Directory that a relative ``default`` resolves against.
        warnings: Collects the unmatched-literal warning.

    Returns:
        The matching member's name, or ``""`` to use the first member.
    """
    if raw is None:
        return ""
    if not isinstance(raw, str) or not raw.strip():
        warnings.append("[workspace].default: expected a repo path or name; ignored.")
        return ""

    wanted = raw.strip()
    resolved = os.path.realpath(os.path.join(root, os.path.expanduser(wanted)))
    for repo in repos:
        if wanted in (repo.name, repo.path) or repo.path == resolved:
            return repo.name

    warnings.append(
        f"[workspace].default: {wanted!r} matches no repo; the first repo is used."
    )
    return ""


def _coerce_refresh_sec(raw: object, warnings: list[str]) -> int:
    """Return a usable overview refresh interval in seconds.

    ``0`` disables the timer on purpose. A negative or unparsable value falls
    back to the default instead of silently stopping refreshes, and the upper
    bound keeps one typo from freezing the overview for a day.

    Args:
        raw: Raw TOML value of ``refresh_sec``.
        warnings: Collects the line that says the value was not usable.

    Returns:
        Seconds between refreshes, or ``NO_REFRESH``.
    """
    if raw is None:
        return DEFAULT_REFRESH_SEC
    if isinstance(raw, bool):  # bool is an int subclass; ``true`` is not 1 second
        warnings.append(
            "[workspace].refresh_sec: expected seconds, not a boolean; ignored."
        )
        return DEFAULT_REFRESH_SEC
    try:
        value = int(raw)
    except (TypeError, ValueError):
        warnings.append(
            f"[workspace].refresh_sec: {raw!r} is not a number of seconds; ignored."
        )
        return DEFAULT_REFRESH_SEC
    if value < 0:
        warnings.append(
            f"[workspace].refresh_sec: {value} is negative; using {DEFAULT_REFRESH_SEC}."
        )
        return DEFAULT_REFRESH_SEC
    if value == NO_REFRESH:
        return NO_REFRESH
    return min(value, MAX_REFRESH_SEC)
