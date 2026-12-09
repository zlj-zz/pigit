from __future__ import annotations

import json
import logging
import os
import pprint
from collections import Counter
from itertools import count
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from collections.abc import Generator

from pigit.ext.executor import WAITING, REPLY, DECODE, Executor

_logger = logging.getLogger(__name__)


def iter_managed_repo_names(repos: dict[str, dict]) -> list[str]:
    """Return managed repo names sorted by Unicode code points (stable across platforms)."""

    return sorted(repos.keys())


def _fuzzy_match(text: str, query: str) -> bool:
    """Check if all characters of `query` appear in `text` in order (case-insensitive)."""
    if not query:
        return True
    text = text.lower()
    query = query.lower()
    idx = 0
    for ch in query:
        idx = text.find(ch, idx)
        if idx == -1:
            return False
        idx += 1
    return True


class ManagedRepos:
    """Persisted multi-repo registry (`repos.json`) and bulk commands."""

    @staticmethod
    def _repo_parallel_workers() -> int:
        """Max concurrent subprocesses for multi-repo commands.

        Override with env ``PIGIT_REPO_MAX_WORKERS`` (integer, clamped to 1..32).
        Default ``4`` keeps load predictable; see ``docs/optimization.md``.
        """
        raw = os.environ.get("PIGIT_REPO_MAX_WORKERS", "").strip()
        if raw.isdigit():
            return max(1, min(int(raw), 32))
        return 4

    def __init__(
        self,
        executor: Executor,
        repo_json_path: str | None = None,
    ) -> None:
        self.executor = executor
        self.repo_json_path = (
            Path("./repos.json") if repo_json_path is None else Path(repo_json_path)
        )
        self.repo_json_path.parent.mkdir(parents=True, exist_ok=True)
        self._git_api = None

    @property
    def _git(self):
        if self._git_api is None:
            from .api import GitApi

            self._git_api = GitApi(executor=self.executor)
        return self._git_api

    @staticmethod
    def _make_repo_name(path: str, repos: dict[str, dict], name_counts: Counter) -> str:
        """
        Given a new repo `path`, create a repo name. By default, basename is used.
        If name collision exists, further include parent path name.

        Args:
            path (str): repo path.
            repos (list[str]): path list of exist repos.
            name_counts (Counter): generated default name.

        Returns:
            (str): final repo name.
        """

        name: str = os.path.basename(os.path.normpath(path))
        if name in repos or name_counts[name] > 1:
            # path has no trailing /
            par_name = os.path.basename(os.path.dirname(path))
            return os.path.join(par_name, name)
        return name

    def load_repos(self) -> dict[str, dict]:
        """Load repos info from cache file.

        A missing file is ordinary — nothing has been registered yet. A file
        that will not parse is not: treating it as "no repos" lets the next
        write replace it for good, and ``before_hook`` writes on every TUI
        start, so one corrupt read would silently erase the registry. The
        unreadable file is moved aside first so it stays recoverable.
        """

        try:
            with self.repo_json_path.open(mode="r") as fp:
                return json.load(fp)
        except FileNotFoundError:
            return {}
        except json.JSONDecodeError as e:
            _logger.warning("Repos file is unreadable: %s", e)
            kept = self._set_aside_corrupt_repos()
            if kept is not None:
                _logger.warning("Kept the unreadable file as %s", kept)
            return {}

    def _set_aside_corrupt_repos(self) -> Path | None:
        """Move an unparseable repos file to a free ``.corrupt`` name.

        The suffix is numbered because a fixed name loses the first backup to
        the second corruption — exactly when the first one is worth most.
        """
        for n in count(1):
            candidate = self.repo_json_path.with_name(
                f"{self.repo_json_path.name}.corrupt{n}"
            )
            if candidate.exists():
                continue
            try:
                self.repo_json_path.replace(candidate)
            except OSError as e:
                _logger.error("Could not set aside the unreadable file: %s", e)
                return None
            return candidate
        return None  # unreachable: the loop returns on the first free name

    def dump_repos(self, repos: dict) -> bool:
        """Dump repos info to cache file, by atomic replace.

        The file is written beside its destination and moved into place, so a
        crash mid-write leaves the previous contents intact rather than a
        truncated file. Concurrent writers still race — last one wins, which
        can drop an auto-appended entry; only a cross-process lock fixes that,
        and it is not worth one for a cache. See :meth:`load_repos` for the
        damage a truncated file used to do.
        """

        # Per-process name: two pigit runs would otherwise write the same temp
        # file and could replace the destination with each other's half.
        tmp = self.repo_json_path.with_name(
            f"{self.repo_json_path.name}.tmp{os.getpid()}"
        )
        try:
            with tmp.open(mode="w") as fp:
                json.dump(repos, fp, indent=2)
            os.replace(tmp, self.repo_json_path)
            return True
        except (OSError, TypeError) as e:
            _logger.error("Failed to dump repos: %s", e)
            return False
        finally:
            # os.replace consumed it on the happy path; anything that failed
            # first would otherwise leave the temp file behind for good.
            tmp.unlink(missing_ok=True)

    def clear_repos(self) -> None:
        self.repo_json_path.unlink(missing_ok=True)

    def report_repos(self, author: str, since: str, until: str) -> str:
        """Generate report of repos.

        range e.g.:
            git log --since="2023-01-01"  --until="2023-12-31"
            git log --since="1 month ago" --until="1 day ago"
            git log --since="1672531200"  --until="1675212800"
        """
        exist_repos = self.load_repos()
        if len(exist_repos) == 0:
            return "No repo(s) managed."

        command = f"git log --color=never --oneline"
        if author != "":
            command += f' --author="{author}"'
        if since != "":
            command += f' --since="{since}"'
        if until != "":
            command += f' --until="{until}"'
        if since == "" and until == "":
            command += " -30"

        items = list(exist_repos.items())
        workers = self._repo_parallel_workers()
        orders = [{"cwd": prop["path"]} for _, prop in items]
        cmds = [command] * len(items)
        results = self.executor.exec_parallel(
            *cmds,
            orders=orders,
            flags=REPLY | DECODE,
            max_concurrent=workers,
        )

        report_dict = {}
        for (repo_name, _prop), (_code, _err, resp) in zip(items, results, strict=True):
            commits = []
            for line in (resp or "").split("\n"):
                if line == "":
                    continue

                line = line.split(" ", maxsplit=1)[1]
                if line.startswith("Merge branch"):
                    continue

                commits.append(line)

            report_dict[repo_name] = commits
        pprint.pprint(report_dict)
        return ""

    @staticmethod
    def _format_repo_row(repo_name: str, repo_path: str, meta: dict) -> list[tuple]:
        symbols = (
            f"{'*' if meta.get('dirty') else ' '}"
            f"{'+' if meta.get('staged') else ' '}"
            f"{'?' if meta.get('untracked') else ' '}"
        )
        author_name = meta.get("commit_author", "")
        author_email = meta.get("commit_author_email", "")
        if author_name and author_email:
            author_display = f"{author_name} <{author_email}>"
        else:
            author_display = author_name or author_email

        return [
            (repo_name, ""),
            ("Branch", f"{meta.get('branch', '')} {symbols}"),
            ("Status", meta.get("status", "")),
            ("Commit Hash", meta.get("commit_hash", "")),
            ("Commit Msg", meta.get("commit_msg", "")),
            ("Author", author_display),
            ("Local Path", repo_path),
        ]

    def ll_repos(
        self, reverse: bool = False, filter_query: str = ""
    ) -> Generator[list[tuple], None, None]:
        exist_repos = self.load_repos()

        for repo_name in iter_managed_repo_names(exist_repos):
            if filter_query and not _fuzzy_match(repo_name, filter_query):
                continue
            prop = exist_repos[repo_name]
            repo_path = prop["path"]
            meta = prop.get("meta")

            if meta and self._is_meta_fresh(repo_path, meta):
                yield self._format_repo_row(repo_name, repo_path, meta)
                continue

            head = self._git.get_head(repo_path)

            # jump invalid repo.
            if head is None:
                if reverse:
                    yield [
                        (repo_name, ""),
                        ("Local Path", repo_path),
                    ]
                continue

            if not reverse:
                meta = self._fetch_repo_meta(repo_path)
                if meta:
                    yield self._format_repo_row(repo_name, repo_path, meta)

    def add_repos(
        self,
        paths: list[str],
        dry_run: bool = False,
        *,
        confirm: bool = True,
    ) -> list:
        """Traverse the incoming paths. If it is not saved and is a git
        directory, add it to repos.

        Args:
            paths (list[str]): incoming paths.
            dry_run (bool, optional): Show but not really execute. Defaults to False.
            confirm (bool, optional): Re-probe each path with confirm_repo.
                Callers that already confirmed the path (e.g. ``before_hook``)
                pass False to skip the duplicate probe. Defaults to True.
        """

        exist_repos = self.load_repos()
        exist_paths_set = {r["path"] for r in exist_repos.values()}

        new_git_paths = []
        for path in paths:
            if confirm:
                repo_path, _ = self._git.confirm_repo(path)
            else:
                repo_path = str(Path(path).resolve())
            if repo_path and repo_path not in exist_paths_set:
                new_git_paths.append(repo_path)

        if dry_run:
            return new_git_paths

        if not new_git_paths:
            return []

        name_counts = Counter(
            os.path.basename(os.path.normpath(p)) for p in new_git_paths
        )
        for path in new_git_paths:
            name = self._make_repo_name(path, exist_repos, name_counts)
            exist_repos[name] = {"path": path}
            new_meta = self._fetch_repo_meta(path)
            if new_meta:
                exist_repos[name]["meta"] = new_meta

        self.dump_repos(exist_repos)
        return new_git_paths

    def refresh_meta(
        self,
        names: list[str] | None = None,
        *,
        force: bool = False,
    ) -> Generator[str, None, None]:
        """Refresh cached metadata for managed repos, yielding each refreshed name.

        Args:
            names: Repo names to refresh. If None, refresh all managed repos.
            force: When True, always re-fetch metadata regardless of cache freshness.

        Yields:
            Repo name whose metadata was successfully refreshed.
        """
        exist_repos = self.load_repos()
        if not exist_repos:
            return

        targets = {
            name: info
            for name, info in exist_repos.items()
            if names is None or name in names
        }
        if not targets:
            return

        # Pre-filter skipped repos (cache fresh and not forced).
        to_refresh: dict[str, str] = {}
        for name, info in targets.items():
            repo_path = info.get("path")
            if not repo_path:
                continue
            if not force:
                meta = info.get("meta")
                if meta and self._is_meta_fresh(repo_path, meta):
                    continue
            to_refresh[name] = repo_path

        if not to_refresh:
            return

        def _fetch_one(item: tuple[str, str]) -> tuple[str, dict | None]:
            name, repo_path = item
            try:
                return name, self._fetch_repo_meta(repo_path)
            except Exception:
                # A single repo (e.g. a vanished git binary or unreadable
                # path) must not abort the batch; skip it like a failed fetch.
                return name, None

        refreshed: list[str] = []
        try:
            with ThreadPoolExecutor(max_workers=self._repo_parallel_workers()) as pool:
                futures = {
                    pool.submit(_fetch_one, item): item[0]
                    for item in to_refresh.items()
                }
                for future in as_completed(futures):
                    name, new_meta = future.result()
                    if new_meta:
                        exist_repos[name]["meta"] = new_meta
                        refreshed.append(name)
                        yield name
        finally:
            if refreshed:
                self.dump_repos(exist_repos)

    def rm_repos(self, repos: list[str], use_path: bool = False) -> list[tuple]:
        exist_repos = self.load_repos()

        del_repos = []
        del_paths = []
        if use_path:
            del_repos.extend(
                repo for repo, info in exist_repos.items() if info["path"] in repos
            )
        else:
            del_repos.extend(repo for repo in repos if exist_repos.get(repo))

        for repo in del_repos:
            del_paths.append(exist_repos[repo]["path"])
            del exist_repos[repo]

        self.dump_repos(exist_repos)
        return list(zip(del_repos, del_paths, strict=True))

    def rename_repo(self, repo: str, name: str) -> tuple[bool, str]:
        """Rename repo

        Args:
            repo (str): exist repo name
            name (str): new name

        Returns:
            tuple[bool, str]: whether rename successful, tip msg.
        """

        exist_repos = self.load_repos()

        if name == repo:
            return False, "The same name do nothing!"
        elif name in exist_repos:
            return False, f"'{name}' is already in use!"
        elif repo not in exist_repos:
            return False, f"'{repo}' is not a valid repo name!"
        else:
            prop = exist_repos[repo]
            del exist_repos[repo]
            exist_repos[name] = prop

            self.dump_repos(exist_repos)
            return True, f"rename successful, `{repo}`->`{name}`."

    def resolve_repo_path(self, repo_name: str) -> str | None:
        """Return the filesystem path for a managed repo by name.

        Args:
            repo_name: Managed repo name.

        Returns:
            Path string if found, otherwise ``None``.
        """
        exist = self.load_repos()
        return exist.get(repo_name, {}).get("path")

    def get_repo_names(self) -> list[str]:
        """Return sorted list of managed repo names.

        Returns:
            Names sorted by Unicode code points.
        """
        return iter_managed_repo_names(self.load_repos())

    def process_repos_option(
        self, repos: list[str] | None, cmd: str
    ) -> list[tuple[str, int, str, str]]:
        """Run ``cmd`` across selected managed repos in parallel.

        Returns:
            One entry per repo: ``(repo_name, exit_code, stderr, stdout)``.
        """
        exist_repos = self.load_repos()

        if repos:
            exist_repos = {k: v for k, v in exist_repos.items() if k in repos}

        if not exist_repos:
            return []

        repo_items = list(exist_repos.items())
        cmds = [cmd] * len(repo_items)
        orders = [{"cwd": prop["path"]} for _, prop in repo_items]
        results = self.executor.exec_parallel(
            *cmds,
            orders=orders,
            flags=REPLY | DECODE | WAITING,
            max_concurrent=self._repo_parallel_workers(),
        )

        return [
            (name, code, err, out)
            for (name, _), (code, err, out) in zip(repo_items, results, strict=True)
        ]

    # --- Metadata caching helpers ---

    def _resolve_git_dir(self, repo_path: str) -> str:
        try:
            return self._git.get_git_dir(repo_path)
        except Exception:
            return os.path.join(repo_path, ".git")

    def _is_meta_fresh(self, repo_path: str, meta: dict) -> bool:
        """Check whether cached metadata is still valid.

        Both ``.git/index`` and ``.git/HEAD`` mtimes must match the cached
        values: the index covers stage/status changes while HEAD covers
        branch switches (``git checkout`` does not touch the index).
        """
        cached_index = meta.get("index_mtime")
        cached_head = meta.get("head_mtime")
        if not isinstance(cached_index, int) or not isinstance(cached_head, int):
            return False
        git_dir = self._resolve_git_dir(repo_path)
        try:
            index_mtime = int(os.path.getmtime(os.path.join(git_dir, "index")))
            head_mtime = int(os.path.getmtime(os.path.join(git_dir, "HEAD")))
        except OSError:
            return False
        return index_mtime == cached_index and head_mtime == cached_head

    def _fetch_repo_meta(self, repo_path: str) -> dict | None:
        """Fetch git metadata for a single repo and return a cacheable dict."""
        head = self._git.get_head(repo_path)
        if not head:
            return None

        _, _, status_out = self.executor.exec(
            "git status --porcelain", flags=REPLY | DECODE, cwd=repo_path
        )
        has_unstaged = False
        has_staged = False
        has_untracked = False
        status_text = status_out if isinstance(status_out, str) else ""
        for line in status_text.splitlines():
            if not line:
                continue
            xy = line[:2]
            if "?" in xy:
                has_untracked = True
                continue
            if xy[0] != " ":
                has_staged = True
            if xy[1] != " ":
                has_unstaged = True

        commit_hash = self._git.get_first_pushed_commit(
            path=repo_path, branch_name=head
        )
        commit = self._git.load_log(
            limit=1,
            arg_str="--format='%s (%cd)||%at||%d||%an||%ae%n' --date=relative --color",
            path=repo_path,
        )

        commit_msg, commit_time, branch_status = "", 0, ""
        author_name, author_email = "", ""
        if "||" in commit:
            parts = commit.strip().split("||", 4)
            commit_msg = parts[0]
            commit_time = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
            branch_status = parts[2] if len(parts) > 2 else ""
            author_name = parts[3] if len(parts) > 3 else ""
            author_email = parts[4] if len(parts) > 4 else ""
        else:
            commit_msg = commit.strip()

        ahead, behind = "?", "?"
        for branch in self._git.load_branches(path=repo_path, scope="local"):
            if branch.is_head:
                ahead = branch.ahead
                behind = branch.behind
                break

        git_dir = self._resolve_git_dir(repo_path)
        try:
            index_mtime = int(os.path.getmtime(os.path.join(git_dir, "index")))
        except OSError:
            index_mtime = 0
        try:
            head_mtime = int(os.path.getmtime(os.path.join(git_dir, "HEAD")))
        except OSError:
            head_mtime = 0

        return {
            "branch": head,
            "status": branch_status,
            "commit_hash": commit_hash,
            "commit_msg": commit_msg,
            "commit_time": commit_time,
            "commit_author": author_name,
            "commit_author_email": author_email,
            "ahead": ahead,
            "behind": behind,
            "dirty": bool(has_unstaged or has_staged or has_untracked),
            "staged": bool(has_staged),
            "untracked": bool(has_untracked),
            "index_mtime": index_mtime,
            "head_mtime": head_mtime,
        }
