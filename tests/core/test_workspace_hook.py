"""
Module: tests/core/test_workspace_hook.py
Description: Startup hook registration in workspace mode.
Author: Zev
Date: 2026-12-08
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from pigit.hook import before_hook
from pigit.workspace_config import WorkspaceConfig, WorkspaceRepo


def _ctx(auto_append: bool = True) -> MagicMock:
    """Context double with the config surface ``before_hook`` reads."""
    ctx = MagicMock()
    ctx.config.get.return_value.repo.auto_append = auto_append
    ctx.git_api.confirm_repo.return_value = ("/cwd/repo", {})
    return ctx


def _workspace(*paths: str) -> WorkspaceConfig:
    """Workspace with one member per path."""
    return WorkspaceConfig(
        root="/workspace",
        repos=[
            WorkspaceRepo(name=f"r{index}", path=path)
            for index, path in enumerate(paths)
        ],
        path="/workspace/.pigit-workspace.toml",
    )


def test_workspace_registers_the_repo_the_app_will_open():
    ctx = _ctx()

    with patch("pigit.hook.first_usable_repo", return_value="/repo/web"):
        before_hook(ctx, workspace=_workspace("/repo/api", "/repo/web"))

    # confirm=False: the resolver already confirmed this path.
    ctx.managed_repos.add_repos.assert_called_once_with(["/repo/web"], confirm=False)
    ctx.git_api.confirm_repo.assert_not_called()


def test_workspace_skips_registration_without_a_usable_repo():
    ctx = _ctx()

    with patch("pigit.hook.first_usable_repo", return_value=""):
        before_hook(ctx, workspace=_workspace("/repo/api"))

    ctx.managed_repos.add_repos.assert_not_called()


def test_workspace_respects_auto_append_setting():
    ctx = _ctx(auto_append=False)

    with patch("pigit.hook.first_usable_repo", return_value="/repo/api") as resolver:
        before_hook(ctx, workspace=_workspace("/repo/api"))

    resolver.assert_not_called()
    ctx.managed_repos.add_repos.assert_not_called()


def test_single_repo_mode_is_unchanged():
    ctx = _ctx()

    before_hook(ctx)

    ctx.git_api.confirm_repo.assert_called_once_with()
    ctx.managed_repos.add_repos.assert_called_once_with(
        ["/cwd/repo"], confirm=False
    )


def test_failure_is_logged_not_raised():
    ctx = _ctx()
    ctx.managed_repos.add_repos.side_effect = OSError("disk full")

    with patch("pigit.hook.first_usable_repo", return_value="/repo/api"):
        before_hook(ctx, workspace=_workspace("/repo/api"))

    ctx.log.debug.assert_called_once()
