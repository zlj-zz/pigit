# -*- coding: utf-8 -*-
"""
Module: pigit/hook.py
Description: Lifecycle hooks for pigit startup.
Author: Zev
Date: 2026-05-21
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .workspace import first_usable_repo

if TYPE_CHECKING:
    from .context import Context
    from .workspace_config import WorkspaceConfig


def before_hook(ctx: "Context", workspace: "WorkspaceConfig | None" = None) -> None:
    """Auto-append the repo in use to the managed repos if enabled.

    A workspace has no current repository — the directory the TUI was started
    from is usually not one — so the repository the session focuses first is
    registered instead. Skipping the append entirely would leave ``pigit repo
    ll`` empty after a session spent inside a workspace, with no way to fix it
    from there: ``pigit repo add .`` cannot confirm a non-repository directory.

    Args:
        ctx: Runtime context holding the git API and the managed repo list.
        workspace: Resolved workspace, or ``None`` for the single-repo mode.
    """
    if not ctx.config.get().repo.auto_append:
        return
    try:
        if workspace is not None:
            # Same resolver the app uses for its first session, so the repo
            # registered here is the repo the TUI opens.
            repo_path = first_usable_repo(workspace, ctx.git_api)
            if repo_path:
                ctx.managed_repos.add_repos([repo_path], confirm=False)
            return

        repo_path = ctx.git_api.confirm_repo()[0]
        if repo_path:
            # The path was just confirmed above; skip the duplicate probe.
            ctx.managed_repos.add_repos([repo_path], confirm=False)
    except Exception:
        ctx.log.debug("auto_append failed", exc_info=True)
