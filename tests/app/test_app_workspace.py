"""
Module: tests/app/test_app_workspace.py
Description: Workspace-mode wiring: startup, unusable config, switcher, overview tab.
Author: Zev
Date: 2026-12-08
"""

from __future__ import annotations

import shutil
import subprocess
from unittest.mock import MagicMock, Mock, patch

import pytest

from pigit.app import PigitApplication
from pigit.config_data import AppConfig
from pigit.workspace_config import WorkspaceConfig, WorkspaceRepo

needs_git = pytest.mark.skipif(
    shutil.which("git") is None, reason="git is required for this test"
)


def _git_api(roots: dict[str, str] | None = None):
    """GitApi double whose ``confirm_repo`` answers per path.

    Args:
        roots: Mapping of requested path to confirmed repository root. Missing
            paths confirm as "not a repository".
    """
    roots = roots or {}
    git_api = Mock()
    git_api.confirm_repo.side_effect = lambda path=None: (roots.get(path, ""), {})
    git_api.bind_path.side_effect = lambda path: Mock()
    git_api.executor = Mock()
    return git_api


def _workspace(default: str = "", **members: str) -> WorkspaceConfig:
    """Workspace whose members are the given ``name=path`` keyword pairs."""
    return WorkspaceConfig(
        root="/workspace",
        repos=[WorkspaceRepo(name=name, path=path) for name, path in members.items()],
        default=default,
        path="/workspace/.pigit-workspace.toml",
    )


def _app(workspace: WorkspaceConfig | None, git_api=None) -> PigitApplication:
    """Build an app in workspace mode with a mocked git API."""
    return PigitApplication(
        git_api=git_api or _git_api(),
        managed_repos=Mock(),
        config=AppConfig(repo_observe=False),
        workspace=workspace,
    )


# ---- initial session ----


def test_workspace_opens_the_resolved_repo():
    workspace = _workspace(default="web", api="/repo/api", web="/repo/web")
    git_api = _git_api({"/repo/web": "/repo/web"})

    with patch("pigit.app.first_usable_repo", return_value="/repo/web"):
        app = _app(workspace, git_api)

    assert app._repo_path == "/repo/web"


def test_workspace_without_usable_repo_does_not_bind_the_cwd():
    """``confirm_repo("")`` means ".", so an empty path must never reach it."""
    workspace = _workspace(api="/repo/api")
    git_api = _git_api()

    with patch("pigit.app.first_usable_repo", return_value=""):
        app = _app(workspace, git_api)

    assert app._repo_path == ""
    assert "" not in [call.args[0] for call in git_api.confirm_repo.call_args_list]


def test_single_repo_mode_still_discovers_from_cwd():
    git_api = _git_api({None: "/cwd/repo"})

    app = _app(None, git_api)

    assert app._repo_path == "/cwd/repo"
    git_api.confirm_repo.assert_called_once_with(None)


# ---- unusable workspace ----


def _unusable_app(states) -> PigitApplication:
    """App whose workspace has no usable repo, with a fixed probe result."""
    with patch("pigit.app.first_usable_repo", return_value=""):
        app = _app(_workspace(api="/repo/api"), _git_api())
    app._snapshots = Mock()
    app._snapshots.probe.return_value = states
    return app


def test_run_lists_each_member_with_its_reason():
    from pigit.workspace import WorkspaceRepoState

    app = _unusable_app(
        [
            WorkspaceRepoState(
                name="api",
                path="/repo/api",
                state="not_repo",
                error="not a git repository",
            ),
            WorkspaceRepoState(name="gone", path="/repo/gone", state="missing"),
        ]
    )

    with patch("pigit.app.Console") as console:
        app.run()

    printed = "\n".join(
        str(call.args[0])
        for call in console.return_value.echo_plain.call_args_list
        if call.args
    )
    assert "not a git repository" in printed
    assert "/repo/gone" in printed
    assert "/workspace/.pigit-workspace.toml" in printed
    titles = [str(call.args[0]) for call in console.return_value.echo.call_args_list]
    assert any("no usable repository in workspace" in text for text in titles)


def test_run_explains_a_workspace_with_no_members():
    with patch("pigit.app.first_usable_repo", return_value=""):
        app = _app(_workspace(), _git_api())
    app._snapshots = Mock()
    app._snapshots.probe.return_value = []

    with patch("pigit.app.Console") as console:
        app.run()

    printed = "\n".join(
        str(call.args[0])
        for call in console.return_value.echo_plain.call_args_list
        if call.args
    )
    assert "/workspace" in printed
    assert "/workspace/.pigit-workspace.toml" in printed


# ---- switcher ----


def test_switcher_lists_workspace_members_only():
    workspace = _workspace(default="api", api="/repo/api", web="/repo/web")
    app = _app(workspace, _git_api({"/repo/api": "/repo/api"}))

    with patch("pigit.app_repo_switcher.RepoSwitcherSheet") as sheet_cls:
        with patch("pigit.app.show_sheet", return_value=None):
            with patch("pigit.app.run_async"):
                app.open_repo_switcher()

    entries = sheet_cls.call_args.kwargs["entries"]
    assert [entry.name for entry in entries] == ["api", "web"]
    assert not any(entry.kind == "add_current" for entry in entries)
    assert sheet_cls.call_args.kwargs["on_switch"] == app._switch_repo


def test_switcher_rows_carry_no_meta_before_probing():
    workspace = _workspace(api="/repo/api")
    app = _app(workspace, _git_api({"/repo/api": "/repo/api"}))

    assert app._workspace_switcher_repos == {"api": {"path": "/repo/api", "meta": {}}}


def _open_switcher(app: PigitApplication) -> tuple[dict, MagicMock, MagicMock]:
    """Open the switcher with the background probe captured, not executed."""
    captured: dict = {}

    def fake_run_async(work, apply, **_kwargs):
        captured["work"] = work
        captured["apply"] = apply
        return Mock()

    sheet = MagicMock(open=True)
    with patch("pigit.app_repo_switcher.RepoSwitcherSheet") as sheet_cls:
        with patch("pigit.app.show_sheet", return_value=sheet):
            with patch("pigit.app.run_async", side_effect=fake_run_async):
                app.open_repo_switcher()
    return captured, sheet, sheet_cls


def test_switcher_refresh_applies_probed_meta():
    app = _app(_workspace(api="/repo/api"), _git_api({"/repo/api": "/repo/api"}))
    captured, _sheet, sheet_cls = _open_switcher(app)
    app._snapshots = Mock()
    app._snapshots.as_managed_map.return_value = {
        "api": {"path": "/repo/api", "meta": {"branch": "main", "dirty": True}}
    }

    captured["apply"](app._snapshots.as_managed_map())

    entries = sheet_cls.return_value.set_entries.call_args.args[0]
    assert entries[0].meta["branch"] == "main"


def test_switcher_refresh_is_dropped_when_the_sheet_closed():
    app = _app(_workspace(api="/repo/api"), _git_api({"/repo/api": "/repo/api"}))
    captured, sheet, sheet_cls = _open_switcher(app)
    sheet.open = False

    captured["apply"]({"api": {"path": "/repo/api", "meta": {"branch": "main"}}})

    sheet_cls.return_value.set_entries.assert_not_called()


def test_switcher_refresh_is_dropped_after_a_repo_switch():
    app = _app(_workspace(api="/repo/api"), _git_api({"/repo/api": "/repo/api"}))
    captured, _sheet, sheet_cls = _open_switcher(app)
    app._repo_token = object()  # another repo switch happened meanwhile

    captured["apply"]({"api": {"path": "/repo/api", "meta": {"branch": "main"}}})

    sheet_cls.return_value.set_entries.assert_not_called()


# ---- the overview page as a tab ----


def _mounted(tmp_path, workspace: WorkspaceConfig | None):
    """Build the app tree over a real repository, without starting the loop.

    A real ``GitApi`` is used because the panels' ``mount`` loads their lists
    synchronously; the workspace only decides which repository that is.
    """
    from pigit.git.api import GitApi
    from pigit.termui._runtime_context import RuntimeContext, _runtime_ctx
    from pigit.termui.root import ComponentRoot

    repo = tmp_path / "api"
    repo.mkdir()
    for command in (
        ("init", "-q"),
        ("symbolic-ref", "HEAD", "refs/heads/main"),
        ("commit", "-q", "--allow-empty", "-m", "init"),
    ):
        result = subprocess.run(
            ["git", "-c", "user.email=t@example.com", "-c", "user.name=T", *command],
            cwd=str(repo),
            text=True,
            capture_output=True,
        )
        assert result.returncode == 0, result.stderr
    repo = repo.resolve()

    ctx = RuntimeContext()
    token = _runtime_ctx.set(ctx)
    try:
        with patch("pigit.app.first_usable_repo", return_value=str(repo)):
            app = PigitApplication(
                git_api=GitApi(),
                managed_repos=Mock(),
                config=AppConfig(repo_observe=False, icons="off"),
                workspace=workspace,
            )
            app._repo_path = app._repo_path or str(repo)
        body = app.build_root()
        root = ComponentRoot(
            body,
            ctx.registry,
            event_bus=app._event_bus,
            key_handlers=app._key_handlers,
        )
        ctx.overlay_host = root
        ctx.focus_manager = root._focus_manager
        root._app_on_event = app.on_event
        app._root = root
        root.mount()
        root.resize((92, 24))
    finally:
        _runtime_ctx.reset(token)
    return app


@needs_git
def test_workspace_mode_adds_the_overview_page_as_tab_six(tmp_path):
    app = _mounted(tmp_path, _workspace(api=str(tmp_path / "api")))
    app.goto_workspace()

    assert app._workspace_panel is not None
    assert app._workspace_panel.is_mounted() is True
    assert app._workspace_panel.tab_key == "6"
    ring = app._panel_nav.panel_ring()
    assert len(ring) == 6
    assert ring[-1] is app._workspace_panel


@needs_git
def test_single_repo_mode_keeps_five_pages(tmp_path):
    app = _mounted(tmp_path, None)

    assert app._workspace_panel is None
    assert len(app._panel_nav.panel_ring()) == 5


@needs_git
def test_goto_workspace_needs_a_workspace(tmp_path):
    app = _mounted(tmp_path, None)
    app._tab_view.route_to("status")

    app.goto_workspace()  # must not raise, and must not move the page

    assert app._tab_view.visible is app._status_panel


@needs_git
def test_goto_workspace_routes_to_the_overview(tmp_path):
    app = _mounted(tmp_path, _workspace(api=str(tmp_path / "api")))
    app._tab_view.route_to("status")

    app.goto_workspace()

    assert app._tab_view.visible is app._workspace_panel


@needs_git
def test_ctrl_p_toggles_the_diff_preview_on_the_overview(tmp_path, monkeypatch):
    monkeypatch.setattr("pigit.app.terminal_size", lambda: (140, 24))
    app = _mounted(tmp_path, _workspace(api=str(tmp_path / "api")))
    app._is_large_screen = True
    app._tab_view.route_to("workspace")
    app._apply_body_widths(140)
    assert "preview" in [child.id for child in app._split_pane.children]

    app._root._handle_event("ctrl p")

    assert app._diff_preview_wanted is False
    assert "preview" not in [child.id for child in app._split_pane.children]


@needs_git
def test_entering_the_repo_that_is_already_open_does_not_rebuild_it(tmp_path):
    """The overview opens on the live repo; rebuilding it would dispose the
    session, drop every open sheet and lose the panel state."""
    app = _mounted(tmp_path, _workspace(api=str(tmp_path / "api")))
    open_path = app._repo_path
    session = app._session
    app._tab_view.route_to("workspace")

    with patch.object(PigitApplication, "_can_switch", return_value=True):
        with patch("pigit.app.RepoSession.build") as build:
            app._switch_repo(open_path)

    build.assert_not_called()
    assert app._session is session
    assert app._tab_view.visible is app._status_panel


# ---- repository-wide actions are refused on the overview page ----

_OVERVIEW_REFUSED = (
    "push_upstream",
    "pull_upstream",
    "fetch_remote",
    "rebase_continue",
    "rebase_abort",
    "rebase_skip",
    "cherry_pick_continue",
    "cherry_pick_abort",
    "cherry_pick_skip",
    "continue_merge_action",
)


@needs_git
def test_repository_actions_are_refused_while_the_overview_has_the_keyboard(tmp_path):
    """The cursor there usually sits on a different repository than the one the
    action would write to."""
    app = _mounted(tmp_path, _workspace(api=str(tmp_path / "api")))
    app.goto_workspace()

    with patch.object(app, "_network_git") as network:
        with patch.object(app, "_sequencer") as sequencer:
            with patch.object(app, "_merge_workflow") as merge:
                with patch("pigit.app.show_toast") as toast:
                    for name in _OVERVIEW_REFUSED:
                        getattr(app, name)()
                    app.reverse_last_action()
                    app.open_recent_actions()
                    app.open_bisect_sheet()
                    app.open_inspector()

    assert network.method_calls == []
    assert sequencer.method_calls == []
    assert merge.method_calls == []
    assert toast.call_count == len(_OVERVIEW_REFUSED) + 4


@needs_git
def test_the_same_actions_run_on_a_panel_that_shows_one_repository(tmp_path):
    app = _mounted(tmp_path, _workspace(api=str(tmp_path / "api")))
    app._tab_view.route_to("status")

    with patch.object(app, "_network_git") as network:
        with patch("pigit.app.show_toast") as toast:
            app.push_upstream()

    assert network.run.called
    assert toast.call_count == 0


@needs_git
def test_the_overview_does_not_widen_the_help_key_column(tmp_path):
    """One binding with six keys pushed every description in Help a column left."""
    app = _mounted(tmp_path, _workspace(api=str(tmp_path / "api")))
    app.goto_workspace()

    rows = [row for _title, group in app.get_help_groups() for row in group]

    assert max(len(row.keys_display) for row in rows) <= len("Shift+Tab")
